"""Google Antigravity transcript collector and Stop-hook callback handler."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from token_ledger.core.models import UsageRecord
from token_ledger.storage.db import LedgerDB

DEFAULT_ANTIGRAVITY_DIR = Path.home() / ".gemini" / "antigravity"
DEFAULT_GLOBAL_HOOKS_PATH = Path.home() / ".gemini" / "config" / "hooks.json"
HOOK_KEY = "token-ledger-antigravity"


def _project_from_uri_or_path(raw: str) -> str:
    text = raw.strip()
    if not text:
        return "default"
    if text.startswith("file://"):
        parsed = urlparse(text)
        text = unquote(parsed.path)
    name = Path(text.rstrip("/")).name
    return name or "default"


def _project_from_workspace_uris(raw_uris: str) -> str:
    text = raw_uris.strip()
    if not text:
        return "default"
    if text.startswith("["):
        try:
            items = json.loads(text)
            if isinstance(items, list) and items:
                return _project_from_uri_or_path(str(items[0]))
        except json.JSONDecodeError:
            pass
    first = text.split(",")[0].strip()
    return _project_from_uri_or_path(first)


def load_workspace_map(antigravity_dir: Path = DEFAULT_ANTIGRAVITY_DIR) -> dict[str, str]:
    """Read conversation_id -> project name from conversation_summaries.db (read-only)."""
    summaries_db = antigravity_dir / "conversation_summaries.db"
    if not summaries_db.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{summaries_db}?mode=ro", uri=True, timeout=2.0)
        try:
            rows = conn.execute(
                "SELECT conversation_id, workspace_uris FROM conversation_summaries"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {str(cid): _project_from_workspace_uris(str(uris)) for cid, uris in rows}


def parse_transcript(
    transcript_path: Path,
    *,
    session_id: str,
    project: str = "default",
) -> list[UsageRecord]:
    """Parse DONE PLANNER_RESPONSE steps from an Antigravity transcript.jsonl."""
    if not transcript_path.exists():
        return []

    records: list[UsageRecord] = []
    prev_model: str | None = None

    for raw_line in transcript_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue

        if obj.get("type") != "PLANNER_RESPONSE":
            continue
        if obj.get("status") not in (None, "DONE"):
            continue

        model = str(obj.get("model") or "default")
        input_tokens = int(obj.get("input_tokens") or 0)
        cache_read_tokens = int(obj.get("cache_read_tokens") or 0)
        cache_write_tokens = int(obj.get("cache_write_tokens") or 0)
        output_tokens = int(obj.get("output_tokens") or 0)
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

        step_index = int(obj.get("step_index", -1))
        timestamp = str(obj.get("created_at") or "")
        records.append(
            UsageRecord(
                timestamp=timestamp,
                tool="antigravity",
                project=project,
                session_id=session_id,
                model=model,
                routing_strategy=strategy,
                input_tokens=input_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=cache_write_tokens,
                output_tokens=output_tokens,
                step_index=step_index,
            )
        )

    return records


def discover_transcripts(
    antigravity_dir: Path = DEFAULT_ANTIGRAVITY_DIR,
) -> list[tuple[str, Path]]:
    """Find all (conversation_id, transcript.jsonl) pairs under brain/."""
    brain_dir = antigravity_dir / "brain"
    if not brain_dir.exists():
        return []
    found: list[tuple[str, Path]] = []
    for transcript in sorted(brain_dir.glob("*/.system_generated/logs/transcript.jsonl")):
        conv_id = transcript.parents[2].name
        found.append((conv_id, transcript))
    return found


def sync_antigravity(
    db: LedgerDB,
    antigravity_dir: Path = DEFAULT_ANTIGRAVITY_DIR,
) -> tuple[int, int]:
    """Scan all local Antigravity transcripts and idempotently insert new steps."""
    workspace_map = load_workspace_map(antigravity_dir)
    transcripts = discover_transcripts(antigravity_dir)
    total_inserted = 0
    for conv_id, path in transcripts:
        project = workspace_map.get(conv_id, "default")
        records = parse_transcript(path, session_id=conv_id, project=project)
        total_inserted += db.insert_many(records)
    return len(transcripts), total_inserted


def handle_stop_hook_payload(payload: dict[str, Any], db: LedgerDB) -> int:
    """Process a single Antigravity Stop hook JSON payload idempotently."""
    transcript_raw = payload.get("transcriptPath")
    if not transcript_raw:
        return 0
    transcript_path = Path(str(transcript_raw)).expanduser()
    session_id = str(payload.get("conversationId") or transcript_path.parents[2].name)

    project = "default"
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list) and workspaces:
        project = _project_from_uri_or_path(str(workspaces[0]))
    elif payload.get("cwd"):
        project = _project_from_uri_or_path(str(payload["cwd"]))

    records = parse_transcript(transcript_path, session_id=session_id, project=project)
    return db.insert_many(records)


def install_stop_hook(
    hooks_path: Path,
    command: str,
    *,
    hook_name: str = HOOK_KEY,
) -> Path:
    """Safely merge a Stop hook entry into hooks.json, preserving existing hooks."""
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if hooks_path.exists():
        backup = hooks_path.with_suffix(".json.bak")
        shutil.copy2(hooks_path, backup)
        raw_text = hooks_path.read_text(encoding="utf-8").strip()
        if raw_text:
            loaded = json.loads(raw_text)
            if not isinstance(loaded, dict):
                raise ValueError(f"{hooks_path} root must be a JSON object")
            data = loaded

    data[hook_name] = {
        "Stop": [
            {
                "type": "command",
                "command": command,
                "timeout": 10,
            }
        ]
    }
    hooks_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return hooks_path


def uninstall_stop_hook(hooks_path: Path, *, hook_name: str = HOOK_KEY) -> bool:
    """Remove token-ledger Stop hook entry from hooks.json if present."""
    if not hooks_path.exists():
        return False
    raw_text = hooks_path.read_text(encoding="utf-8").strip()
    if not raw_text:
        return False
    data = json.loads(raw_text)
    if not isinstance(data, dict) or hook_name not in data:
        return False
    backup = hooks_path.with_suffix(".json.bak")
    shutil.copy2(hooks_path, backup)
    del data[hook_name]
    hooks_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return True
