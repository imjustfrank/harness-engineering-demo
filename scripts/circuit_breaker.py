"""Circuit breaker to stop runaway AI retry loops before they burn token budgets.

Trips when:
1. The same error signature occurs MAX_CONSECUTIVE_SAME_ERROR times in a row (default: 3).
2. Total attempts for a card exceed MAX_ATTEMPTS_PER_CARD (default: 8).

When tripped, records the tripped state in `.agents/.circuit_breaker.json` and
automatically appends an idempotent Blocked entry to `kanban/BOARD.md`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_CONSECUTIVE_SAME_ERROR = 3
MAX_ATTEMPTS_PER_CARD = 8

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_STATE_FILE = PROJECT_DIR / ".agents" / ".circuit_breaker.json"
DEFAULT_BOARD_FILE = PROJECT_DIR / "kanban" / "BOARD.md"

VOLATILE_TIMING_RE = re.compile(r"\bin\s+\d+(?:\.\d+)?s\b|\(\d+(?:\.\d+)?m?s\)")
VOLATILE_TMP_PATH_RE = re.compile(r"(?:/private)?/var/folders/\S+|/tmp/pytest-\S+")
PYTEST_FAIL_LINE_RE = re.compile(r"^(?:FAILED|ERROR)\s+\S+")
PYTEST_ASSERT_LINE_RE = re.compile(r"^E\s+\S+")
NOISE_LINE_PREFIXES = (
    "HTML 报告已生成:",
    "- Generated html report:",
    "===",
    "---",
)


def _normalize_line(line: str) -> str:
    cleaned = VOLATILE_TIMING_RE.sub("", line)
    cleaned = VOLATILE_TMP_PATH_RE.sub("<tmp>", cleaned)
    return " ".join(cleaned.strip().split())


def extract_error_signature(step_label: str, raw_output: str) -> str:
    """Extract a deterministic error signature from gate command output."""
    lines = [ln.rstrip() for ln in raw_output.splitlines()]

    pytest_fails = [_normalize_line(ln) for ln in lines if PYTEST_FAIL_LINE_RE.match(ln.strip())]
    if pytest_fails:
        assert_lines = [
            _normalize_line(ln) for ln in lines if PYTEST_ASSERT_LINE_RE.match(ln.strip())
        ][:3]
        parts = pytest_fails[:5] + assert_lines
        return f"{step_label}: " + " | ".join(parts)

    meaningful: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(NOISE_LINE_PREFIXES):
            continue
        norm = _normalize_line(stripped)
        if norm:
            meaningful.append(norm)

    if meaningful:
        return f"{step_label}: " + " | ".join(meaningful[:5])
    return f"{step_label}: <empty-error>"


def _fingerprint(error_text: str) -> str:
    normalized = _normalize_line(error_text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def _load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return dict(json.loads(path.read_text(encoding="utf-8")))


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def append_blocked_to_board(
    board_file: Path,
    *,
    card_id: str,
    fp: str,
    reason: str,
    error_summary: str,
) -> bool:
    """Idempotently append a circuit-breaker Blocked entry into kanban/BOARD.md."""
    if not board_file.exists():
        return False

    lines = board_file.read_text(encoding="utf-8").splitlines()
    blocked_start: int | None = None
    blocked_end = len(lines)

    for idx, line in enumerate(lines):
        if line.strip() == "## Blocked":
            blocked_start = idx
            continue
        if blocked_start is not None and line.startswith("## "):
            blocked_end = idx
            break

    if blocked_start is None:
        return False

    section = lines[blocked_start + 1 : blocked_end]
    marker = f"`{fp}`"
    if any(card_id in ln and marker in ln for ln in section):
        return False

    cleaned_section = [ln for ln in section if "暂无卡点" not in ln]
    while cleaned_section and not cleaned_section[-1].strip():
        cleaned_section.pop()

    short_summary = " ".join(error_summary.split())
    if len(short_summary) > 120:
        short_summary = short_summary[:117] + "..."
    ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%MZ")
    entry_line = f"- **`{card_id}`** [熔断: {reason} | 指纹 `{fp}` | {ts}]: {short_summary}"
    cleaned_section.append(entry_line)
    if blocked_end < len(lines):
        cleaned_section.append("")

    updated = lines[: blocked_start + 1] + cleaned_section + lines[blocked_end:]
    board_file.write_text("\n".join(updated) + "\n", encoding="utf-8")
    return True


def record_failure(
    card_id: str,
    error_text: str,
    state_file: Path = DEFAULT_STATE_FILE,
    board_file: Path | None = DEFAULT_BOARD_FILE,
) -> int:
    """Record a failed attempt; trip and update BOARD.md if thresholds are reached."""
    state = _load_state(state_file)
    fp = _fingerprint(error_text)
    entry = state.get(
        card_id,
        {"attempts": 0, "last_fp": "", "consecutive": 0, "tripped": False},
    )
    entry["attempts"] += 1
    if entry["last_fp"] == fp:
        entry["consecutive"] += 1
    else:
        entry["last_fp"] = fp
        entry["consecutive"] = 1

    trip_reason: str | None = None
    if entry["consecutive"] >= MAX_CONSECUTIVE_SAME_ERROR:
        trip_reason = f"同错连续 {entry['consecutive']} 次"
    elif entry["attempts"] >= MAX_ATTEMPTS_PER_CARD:
        trip_reason = f"总重试达上限 {entry['attempts']}/{MAX_ATTEMPTS_PER_CARD}"

    if trip_reason is not None:
        entry["tripped"] = True
        state[card_id] = entry
        _save_state(state_file, state)
        wrote_board = False
        if board_file is not None:
            wrote_board = append_blocked_to_board(
                board_file,
                card_id=card_id,
                fp=fp,
                reason=trip_reason,
                error_summary=error_text,
            )
        board_note = (
            f"并已自动写入 {board_file} 的 Blocked 列。" if wrote_board else "请立即移入 Blocked。"
        )
        print(
            f"[CIRCUIT-BREAKER TRIPPED] 卡片 {card_id} 触发熔断（{trip_reason}，指纹 {fp}）！"
            f"{board_note}"
        )
        return 2

    entry["tripped"] = False
    state[card_id] = entry
    _save_state(state_file, state)
    print(
        f"[circuit_breaker] 卡片 {card_id} 记录失败: "
        f"连续同错={entry['consecutive']}/{MAX_CONSECUTIVE_SAME_ERROR}, "
        f"总次数={entry['attempts']}/{MAX_ATTEMPTS_PER_CARD}, 指纹={fp}"
    )
    return 0


def reset_card(card_id: str, state_file: Path = DEFAULT_STATE_FILE) -> int:
    state = _load_state(state_file)
    state.pop(card_id, None)
    _save_state(state_file, state)
    print(f"[circuit_breaker] 已重置卡片 {card_id} 计数。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Agent retry loop circuit breaker")
    sub = parser.add_subparsers(dest="cmd", required=True)

    rec = sub.add_parser("record", help="Record a failed attempt for a card")
    rec.add_argument("--card", required=True)
    rec.add_argument("--error", default="")
    rec.add_argument("--step", default="gate")
    rec.add_argument("--log-file", type=Path, default=None)
    rec.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)
    rec.add_argument("--board-file", type=Path, default=DEFAULT_BOARD_FILE)
    rec.add_argument("--no-board", action="store_true")

    rst = sub.add_parser("reset", help="Reset counters for a card")
    rst.add_argument("--card", required=True)
    rst.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)

    args = parser.parse_args()
    if args.cmd == "record":
        if args.log_file is not None and args.log_file.exists():
            raw = args.log_file.read_text(encoding="utf-8", errors="replace")
            error_text = extract_error_signature(args.step, raw)
        else:
            error_text = str(args.error)
        board_target = None if args.no_board else args.board_file
        return record_failure(args.card, error_text, args.state_file, board_target)
    return reset_card(args.card, args.state_file)


if __name__ == "__main__":
    raise SystemExit(main())
