"""PreToolUse hard guardrail for AI agents in harness-engineering-demo.

Blocks dangerous git operations and unauthorized tampering with existing tests
before the tool call executes (unless ALLOW_TEST_MODIFY=1 is explicitly set).
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

DANGEROUS_CMD_PATTERNS = (
    re.compile(r"\bgit\s+reset\s+--hard\b"),
    re.compile(r"\bgit\s+push\b[^\n]*(?:--force|-f)\b"),
    re.compile(r"\brm\s+-rf\s+(?:/|~|\$HOME)\b"),
)


def evaluate_tool_call(payload: dict[str, Any]) -> tuple[str, str]:
    """Return ('allow'|'deny', reason) for a PreToolUse hook payload."""
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return "allow", ""

    name = str(tool_call.get("name") or "")
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return "allow", ""

    if name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        for pat in DANGEROUS_CMD_PATTERNS:
            if pat.search(cmd):
                return "deny", f"安全红线拦截高危命令: {cmd}"
        return "allow", ""

    if os.environ.get("ALLOW_TEST_MODIFY") == "1":
        return "allow", ""

    target_path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or "")
    if "/tests/" in target_path or target_path.startswith("tests/"):
        replacement = str(
            args.get("Replacement") or args.get("ReplacementContent") or args.get("Content") or ""
        )
        if re.search(r"pytest\.mark\.(?:skip|xfail)|pytest\.skip", replacement):
            return "deny", "禁止在测试文件中新增 skip/xfail 绕过失败断言（需人工授权）"
        target_text = str(args.get("Target") or args.get("TargetContent") or "")
        if "assert " in target_text and "assert " not in replacement:
            return "deny", "禁止未授权删除既有测试断言（如确需修改请设置 ALLOW_TEST_MODIFY=1）"

    return "allow", ""


def main() -> int:
    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        print(json.dumps({"decision": "allow"}))
        return 0

    decision, reason = evaluate_tool_call(payload)
    out: dict[str, str] = {"decision": decision}
    if reason:
        out["reason"] = reason
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
