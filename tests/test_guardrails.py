"""Unit tests for 0-Token AST architecture guardrails."""

from __future__ import annotations

import importlib.util
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ARCH_LINT_PATH = PROJECT_DIR / "scripts" / "arch_lint.py"
PRE_TOOL_GUARD_PATH = PROJECT_DIR / "scripts" / "pre_tool_guard.py"


def _load_script(name: str, path: Path):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_arch_lint_blocks_cross_layer_sqlite_and_float() -> None:
    """[0-Token 守卫] AST 静态拦截跨层 import sqlite3 与计费层 float() 调用"""
    mod = _load_script("arch_lint", ARCH_LINT_PATH)
    v_sql = mod.check_no_sqlite_import("import sqlite3\n", "src/token_ledger/cli/main.py")
    v_float = mod.check_no_float_call("price = float('1.2')\n", "src/token_ledger/core/pricing.py")
    assert len(v_sql) == 1
    assert "ARCH-01" in v_sql[0]
    assert len(v_float) == 1
    assert "ARCH-02" in v_float[0]


def test_arch_lint_passes_clean_project() -> None:
    """[架构合规] 当前项目源码 100% 通过 0-Token AST 架构守卫检查"""
    mod = _load_script("arch_lint", ARCH_LINT_PATH)
    assert mod.audit_project(PROJECT_DIR) == []


def test_pre_tool_guard_blocks_dangerous_cmd_and_test_tampering() -> None:
    """[事前拦截] PreToolUse 钩子硬拦截强推/硬重置及删改测试断言行为"""
    mod = _load_script("pre_tool_guard", PRE_TOOL_GUARD_PATH)

    d1, _ = mod.evaluate_tool_call(
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard HEAD~1"}}}
    )
    assert d1 == "deny"

    d2, _ = mod.evaluate_tool_call(
        {
            "toolCall": {
                "name": "edit_file",
                "args": {
                    "Path": "tests/test_pricing.py",
                    "Target": "assert cost == 100",
                    "Replacement": "pass",
                },
            }
        }
    )
    assert d2 == "deny"

    d3, _ = mod.evaluate_tool_call(
        {
            "toolCall": {
                "name": "edit_file",
                "args": {
                    "Path": "tests/test_pricing.py",
                    "Target": "pass",
                    "Replacement": "@pytest.mark." + "skip\ndef test_x(): pass",
                },
            }
        }
    )
    assert d3 == "deny"

    d4, _ = mod.evaluate_tool_call(
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "uv run pytest"}}}
    )
    assert d4 == "allow"
