"""PreToolUse hard guardrail for AI agents in harness-engineering-demo.

Supports both Antigravity (`toolCall: {name, args}`) and Claude Code
(`tool_name` / `tool_input`: Bash, Edit, MultiEdit, Write) hook payloads.

Enforces:
1. Blocks dangerous shell commands (hard reset, force push, destructive rm,
   deleting *.db or tests/, --no-verify, or self-injecting ALLOW_TEST_MODIFY=1).
2. Blocks unauthorized tampering with existing tests (skip/xfail injection,
   removing assert/pytest.raises, weakening assertions to `assert True`,
   batch Edits/ReplacementChunks/MultiEdit, or overwriting existing test files).
3. Requires explicit human approval (`decision: "ask"`) before modifying
   guardrail files themselves (scripts/*, .agents/hooks.json, .pre-commit-config.yaml).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

DANGEROUS_CMD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "禁止 git reset --hard"),
    (
        re.compile(r"\bgit\s+push\b[^\n]*(?:--force(?:-with-lease)?|(?<!\S)-[a-zA-Z]*f\b)"),
        "禁止强推分支 (git push --force / -f)",
    ),
    (
        re.compile(r"\bgit\s+commit\b[^\n]*(?:--no-verify|(?<!\S)-n\b)"),
        "禁止使用 --no-verify 绕过 pre-commit 门禁",
    ),
    (
        re.compile(
            r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/(?:\s|$)|~(?:/|\s|$)|\$HOME(?:/|\s|$))"
        ),
        "禁止高危递归删除根目录或家目录",
    ),
    (
        re.compile(
            r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+(?:/(?:\s|$)|~(?:/|\s|$)|\$HOME(?:/|\s|$))"
        ),
        "禁止高危递归删除根目录或家目录",
    ),
    (
        re.compile(r"\brm\b[^\n]*(?:\.db\b|ledger\.db\b|(?<!\S)(?:\./)?tests(?:/|\s|$))"),
        "禁止删除数据库文件或 tests/ 目录",
    ),
    (
        re.compile(r"\bALLOW_TEST_MODIFY\s*=\s*1\b"),
        "禁止在命令中自行注入 ALLOW_TEST_MODIFY=1 绕过测试护栏",
    ),
)

SKIP_OR_XFAIL_RE = re.compile(r"pytest\.mark\.(?:skip|xfail)|pytest\.skip")
ASSERT_OR_RAISES_RE = re.compile(r"\bassert\b|pytest\.raises\b")
TRIVIAL_ASSERT_RE = re.compile(r"^\s*assert\s+(?:True|1)\s*(?:#.*)?$", re.MULTILINE)

SHELL_TOOL_NAMES = frozenset({"run_command", "Bash"})
WRITE_TOOL_NAMES = frozenset({"write_file", "write_to_file", "Write"})

GUARDRAIL_FILES = frozenset(
    {
        ".agents/hooks.json",
        ".pre-commit-config.yaml",
    }
)


def _extract_tool_and_args(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Normalize Antigravity and Claude Code PreToolUse payloads."""
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        name = str(tool_call.get("name") or "")
        args = tool_call.get("args")
        if isinstance(args, dict):
            return name, args

    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if isinstance(tool_name, str) and isinstance(tool_input, dict):
        return tool_name, tool_input

    return "", {}


def _normalize_rel_path(raw_path: str) -> str:
    cleaned = raw_path.replace("\\", "/").strip()
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _is_test_path(raw_path: str) -> bool:
    norm = _normalize_rel_path(raw_path)
    return "/tests/" in norm or norm.startswith("tests/")


def _is_guardrail_path(raw_path: str) -> bool:
    norm = _normalize_rel_path(raw_path)
    if norm in GUARDRAIL_FILES or any(norm.endswith(f"/{g}") for g in GUARDRAIL_FILES):
        return True
    return "/scripts/" in norm or norm.startswith("scripts/")


def _extract_edit_pairs(args: dict[str, Any]) -> list[tuple[str, str]]:
    """Collect all (target, replacement) pairs across single and batch edit tools."""
    pairs: list[tuple[str, str]] = []

    single_target = args.get("Target") or args.get("TargetContent") or args.get("old_string")
    single_repl = (
        args.get("Replacement") or args.get("ReplacementContent") or args.get("new_string")
    )
    if single_target is not None or single_repl is not None:
        pairs.append((str(single_target or ""), str(single_repl or "")))

    for list_key, t_keys, r_keys in (
        ("Edits", ("Target", "TargetContent"), ("Replacement", "ReplacementContent")),
        ("ReplacementChunks", ("TargetContent", "Target"), ("ReplacementContent", "Replacement")),
        ("edits", ("old_string", "Target"), ("new_string", "Replacement")),
    ):
        items = args.get(list_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            t_val = next((item[k] for k in t_keys if k in item and item[k] is not None), "")
            r_val = next((item[k] for k in r_keys if k in item and item[k] is not None), "")
            pairs.append((str(t_val), str(r_val)))

    return pairs


def _check_test_edit_pairs(pairs: list[tuple[str, str]]) -> str | None:
    for target_text, replacement in pairs:
        if SKIP_OR_XFAIL_RE.search(replacement):
            return "禁止在测试文件中新增 skip/xfail 绕过失败断言（需人工授权）"
        if ASSERT_OR_RAISES_RE.search(target_text):
            if not ASSERT_OR_RAISES_RE.search(replacement):
                return "禁止未授权删除既有测试断言或 pytest.raises（如确需修改请人工授权）"
            if TRIVIAL_ASSERT_RE.search(replacement) and not TRIVIAL_ASSERT_RE.search(target_text):
                return "禁止将既有测试断言弱化为 assert True（如确需修改请人工授权）"
    return None


def evaluate_tool_call(payload: dict[str, Any]) -> tuple[str, str]:
    """Return ('allow'|'deny'|'ask', reason) for a PreToolUse hook payload."""
    name, args = _extract_tool_and_args(payload)
    if not name:
        return "allow", ""

    if name in SHELL_TOOL_NAMES:
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        for pat, desc in DANGEROUS_CMD_PATTERNS:
            if pat.search(cmd):
                return "deny", f"安全红线拦截高危命令（{desc}）: {cmd}"
        return "allow", ""

    target_path = str(
        args.get("Path")
        or args.get("TargetFile")
        or args.get("file_path")
        or args.get("path")
        or ""
    )
    if not target_path:
        return "allow", ""

    if _is_guardrail_path(target_path):
        return "ask", f"修改工程护栏文件需要人工确认: {target_path}"

    if os.environ.get("ALLOW_TEST_MODIFY") == "1":
        return "allow", ""

    if _is_test_path(target_path):
        content = args.get("Content") if "Content" in args else args.get("content")
        if content is not None and SKIP_OR_XFAIL_RE.search(str(content)):
            return "deny", "禁止在测试文件中新增 skip/xfail 绕过失败断言（需人工授权）"

        if name in WRITE_TOOL_NAMES:
            overwrite = bool(args.get("Overwrite")) or name == "Write"
            resolved = Path(target_path)
            if overwrite and (resolved.exists() or bool(args.get("Overwrite"))):
                return "deny", f"禁止整文件覆写既有测试文件以防清空断言: {target_path}"

        pairs = _extract_edit_pairs(args)
        reason = _check_test_edit_pairs(pairs)
        if reason is not None:
            return "deny", reason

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
