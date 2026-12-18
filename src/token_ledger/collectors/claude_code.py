"""Claude Code JSONL transcript collector and Stop-hook callback handler."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from token_ledger.core.models import UsageRecord
from token_ledger.storage.db import LedgerDB

DEFAULT_CLAUDE_DIR = Path.home() / ".claude"
DEFAULT_CLAUDE_SETTINGS_PATH = DEFAULT_CLAUDE_DIR / "settings.json"
HOOK_MARKER = "token-ledger"


def _project_from_cwd(raw_cwd: str | None, fallback_path: Path) -> str:
    if raw_cwd:
        name = Path(raw_cwd.rstrip("/")).name
        if name:
            return name
    parent_name = fallback_path.parent.name
    if parent_name:
        parts = [p for p in parent_name.split("-") if p]
        if parts:
            return parts[-1]
    return "default"


def parse_claude_transcript(
    transcript_path: Path,
    *,
    session_id: str | None = None,
    project: str | None = None,
) -> list[UsageRecord]:
    """Parse assistant usage events from a Claude Code JSONL transcript.

    Deduplicates repeated content-block entries sharing the same message.id
    (keeping the last entry per message.id to capture final token counts).
    """
    if not transcript_path.exists():
        return []

    dedup_order: list[str] = []
    dedup_entries: dict[str, dict[str, Any]] = {}
    resolved_session = session_id or transcript_path.stem
    resolved_project = project

    for idx, raw_line in enumerate(
        transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
    ):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue

        if obj.get("type") != "assistant":
            continue
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            continue

        if obj.get("sessionId") and not session_id:
            resolved_session = str(obj["sessionId"])
        if obj.get("cwd") and resolved_project is None:
            resolved_project = _project_from_cwd(str(obj["cwd"]), transcript_path)

        msg_key = str(msg.get("id") or obj.get("requestId") or obj.get("uuid") or f"line-{idx}")
        if msg_key not in dedup_entries:
            dedup_order.append(msg_key)
        dedup_entries[msg_key] = obj

    final_session = resolved_session
    if transcript_path.parent.name == "subagents":
        suffix = f"::{transcript_path.stem}"
        if not final_session.endswith(suffix):
            final_session = f"{final_session}{suffix}"

    final_project = resolved_project or _project_from_cwd(None, transcript_path)
    records: list[UsageRecord] = []
    prev_model: str | None = None

    for step_idx, msg_key in enumerate(dedup_order):
        obj = dedup_entries[msg_key]
        msg = obj["message"]
        usage = msg["usage"]

        model = str(msg.get("model") or "default")
        input_tokens = int(usage.get("input_tokens") or 0)
        cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
        cache_write_tokens = int(usage.get("cache_creation_input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)

        if input_tokens < 0 or cache_read_tokens < 0 or cache_write_tokens < 0 or output_tokens < 0:
            continue
        if (input_tokens + cache_read_tokens + cache_write_tokens + output_tokens) == 0:
            continue

        if prev_model is None:
            strategy = "session-start"
        elif model == prev_model:
            strategy = "same-model-sticky"
        else:
            strategy = "model-switched"
        prev_model = model

        records.append(
            UsageRecord(
                timestamp=str(obj.get("timestamp") or ""),
                tool="claude-code",
                project=final_project,
                session_id=final_session,
                model=model,
                routing_strategy=strategy,
                input_tokens=input_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=cache_write_tokens,
                output_tokens=output_tokens,
                step_index=step_idx,
            )
        )

    return records


def discover_claude_transcripts(
    claude_dir: Path = DEFAULT_CLAUDE_DIR,
) -> list[Path]:
    """Find all session JSONL files under ~/.claude/projects/."""
    projects_dir = claude_dir / "projects"
    if not projects_dir.exists():
        return []
    return sorted(projects_dir.rglob("*.jsonl"))


def sync_claude_code(
    db: LedgerDB,
    claude_dir: Path = DEFAULT_CLAUDE_DIR,
) -> tuple[int, int]:
    """Scan all local Claude Code session JSONLs and idempotently insert new steps."""
    transcripts = discover_claude_transcripts(claude_dir)
    total_inserted = 0
    for path in transcripts:
        records = parse_claude_transcript(path)
        total_inserted += db.insert_many(records)
    return len(transcripts), total_inserted


def handle_claude_stop_hook_payload(payload: dict[str, Any], db: LedgerDB) -> int:
    """Process a Claude Code Stop hook JSON payload idempotently."""
    transcript_raw = payload.get("transcript_path") or payload.get("transcriptPath")
    if not transcript_raw:
        return 0
    transcript_path = Path(str(transcript_raw)).expanduser()
    session_id = str(payload.get("session_id") or payload.get("sessionId") or transcript_path.stem)
    cwd_raw = payload.get("cwd")
    project = _project_from_cwd(str(cwd_raw) if cwd_raw else None, transcript_path)
    records = parse_claude_transcript(transcript_path, session_id=session_id, project=project)
    return db.insert_many(records)


def _entry_is_token_ledger(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    nested = entry.get("hooks")
    if not isinstance(nested, list):
        return False
    return any(
        isinstance(h, dict)
        and HOOK_MARKER in str(h.get("command", ""))
        and "claude-code" in str(h.get("command", ""))
        for h in nested
    )


def install_claude_stop_hook(
    settings_path: Path = DEFAULT_CLAUDE_SETTINGS_PATH,
    *,
    command: str,
) -> Path:
    """Safely merge a Claude Code Stop hook into ~/.claude/settings.json."""
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if settings_path.exists():
        shutil.copy2(settings_path, settings_path.with_suffix(".json.bak"))
        raw = settings_path.read_text(encoding="utf-8").strip()
        if raw:
            loaded = json.loads(raw)
            if not isinstance(loaded, dict):
                raise ValueError(f"{settings_path} root must be a JSON object")
            data = loaded

    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"{settings_path} 'hooks' field must be an object")
    stop_list = hooks.setdefault("Stop", [])
    if not isinstance(stop_list, list):
        raise ValueError(f"{settings_path} 'hooks.Stop' field must be a list")

    stop_list[:] = [item for item in stop_list if not _entry_is_token_ledger(item)]
    stop_list.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": command,
                }
            ]
        }
    )

    settings_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return settings_path


def uninstall_claude_stop_hook(
    settings_path: Path = DEFAULT_CLAUDE_SETTINGS_PATH,
) -> bool:
    """Remove token-ledger Stop hook from ~/.claude/settings.json if present."""
    if not settings_path.exists():
        return False
    raw = settings_path.read_text(encoding="utf-8").strip()
    if not raw:
        return False
    data = json.loads(raw)
    if not isinstance(data, dict):
        return False
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not isinstance(hooks.get("Stop"), list):
        return False

    before = len(hooks["Stop"])
    hooks["Stop"] = [item for item in hooks["Stop"] if not _entry_is_token_ledger(item)]
    if len(hooks["Stop"]) == before:
        return False

    shutil.copy2(settings_path, settings_path.with_suffix(".json.bak"))
    settings_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return True
