"""Circuit breaker to stop runaway AI retry loops before they burn token budgets.

Trips when:
1. The same error signature occurs MAX_CONSECUTIVE_SAME_ERROR times in a row (default: 3).
2. Total attempts for a card exceed MAX_ATTEMPTS_PER_CARD (default: 8).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

MAX_CONSECUTIVE_SAME_ERROR = 3
MAX_ATTEMPTS_PER_CARD = 8
DEFAULT_STATE_FILE = Path("/tmp/token_ledger_circuit_breaker.json")


def _fingerprint(error_text: str) -> str:
    normalized = " ".join(error_text.strip().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def _load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return dict(json.loads(path.read_text(encoding="utf-8")))


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def record_failure(card_id: str, error_text: str, state_file: Path = DEFAULT_STATE_FILE) -> int:
    state = _load_state(state_file)
    fp = _fingerprint(error_text)
    entry = state.get(card_id, {"attempts": 0, "last_fp": "", "consecutive": 0})
    entry["attempts"] += 1
    if entry["last_fp"] == fp:
        entry["consecutive"] += 1
    else:
        entry["last_fp"] = fp
        entry["consecutive"] = 1
    state[card_id] = entry
    _save_state(state_file, state)

    if entry["consecutive"] >= MAX_CONSECUTIVE_SAME_ERROR:
        print(
            f"[CIRCUIT-BREAKER TRIPPED] 卡片 {card_id} 同一报错指纹({fp})已连续失败 "
            f"{entry['consecutive']} 次！请立即停机，将卡片移入 kanban/BOARD.md 的 Blocked 列。"
        )
        return 2
    if entry["attempts"] >= MAX_ATTEMPTS_PER_CARD:
        print(
            f"[CIRCUIT-BREAKER TRIPPED] 卡片 {card_id} 总重试次数已达上限 "
            f"({entry['attempts']}/{MAX_ATTEMPTS_PER_CARD})！请立即停机交由人工介入。"
        )
        return 2

    print(
        f"[circuit_breaker] 卡片 {card_id} 记录失败: "
        f"连续同错={entry['consecutive']}/{MAX_CONSECUTIVE_SAME_ERROR}, "
        f"总次数={entry['attempts']}/{MAX_ATTEMPTS_PER_CARD}"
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
    rec.add_argument("--error", required=True)
    rec.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)

    rst = sub.add_parser("reset", help="Reset counters for a card")
    rst.add_argument("--card", required=True)
    rst.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)

    args = parser.parse_args()
    if args.cmd == "record":
        return record_failure(args.card, args.error, args.state_file)
    return reset_card(args.card, args.state_file)


if __name__ == "__main__":
    raise SystemExit(main())
