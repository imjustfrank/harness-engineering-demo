"""Unit tests for 0-Token AST architecture guardrails."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ARCH_LINT_PATH = PROJECT_DIR / "scripts" / "arch_lint.py"
PRE_TOOL_GUARD_PATH = PROJECT_DIR / "scripts" / "pre_tool_guard.py"
CIRCUIT_BREAKER_PATH = PROJECT_DIR / "scripts" / "circuit_breaker.py"
GUARD_TESTS_PATH = PROJECT_DIR / "scripts" / "guard_tests.py"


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


def test_hooks_json_pre_tool_guard_e2e_from_agents_cwd() -> None:
    """[Hook 端到端] 从 .agents/ 工作目录实跑 hooks.json 命令，硬拦截高危命令而非 fail-open"""
    hooks_cfg = json.loads((PROJECT_DIR / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    cmd = hooks_cfg["harness-pre-tool-guard"]["PreToolUse"][0]["hooks"][0]["command"]

    deny_payload = json.dumps(
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard HEAD~1"}}}
    )
    proc_deny = subprocess.run(
        cmd,
        shell=True,
        cwd=PROJECT_DIR / ".agents",
        input=deny_payload,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_deny.returncode == 0
    out_deny = json.loads(proc_deny.stdout)
    assert out_deny["decision"] == "deny"

    allow_payload = json.dumps(
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "uv run pytest"}}}
    )
    proc_allow = subprocess.run(
        cmd,
        shell=True,
        cwd=PROJECT_DIR / ".agents",
        input=allow_payload,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_allow.returncode == 0
    assert json.loads(proc_allow.stdout)["decision"] == "allow"


def test_pre_tool_guard_blocks_rm_bypass_batch_edits_and_claude_code() -> None:
    """[防绕过补强] 拦截 rm -rf ~/db、--no-verify、批量 Edits、覆写测试、护栏自改及 Claude Code"""
    mod = _load_script("pre_tool_guard", PRE_TOOL_GUARD_PATH)

    for bad_cmd in (
        "rm -rf /",
        "rm -rf ~",
        "rm -rf ~/.token-ledger",
        "rm -f ~/.token-ledger/ledger.db",
        "git commit -m 'x' --no-verify",
        "ALLOW_TEST_MODIFY=1 bash scripts/gate_check.sh",
    ):
        decision, _ = mod.evaluate_tool_call(
            {"toolCall": {"name": "run_command", "args": {"CommandLine": bad_cmd}}}
        )
        assert decision == "deny", f"Expected deny for: {bad_cmd}"

    # Claude Code Bash payload
    d_cc_bash, _ = mod.evaluate_tool_call(
        {"tool_name": "Bash", "tool_input": {"command": "git push --force-with-lease"}}
    )
    assert d_cc_bash == "deny"

    # Batch Edits removing assert
    d_batch, _ = mod.evaluate_tool_call(
        {
            "toolCall": {
                "name": "edit_file",
                "args": {
                    "Path": "tests/test_pricing.py",
                    "Edits": [{"Target": "assert cost == 100", "Replacement": "pass"}],
                },
            }
        }
    )
    assert d_batch == "deny"

    # Weakening assert to assert True via Claude Code Edit
    d_weak, _ = mod.evaluate_tool_call(
        {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "tests/test_pricing.py",
                "old_string": "assert cost == 100",
                "new_string": "assert True",
            },
        }
    )
    assert d_weak == "deny"

    # Overwriting existing test file via write_file
    d_overwrite, _ = mod.evaluate_tool_call(
        {
            "toolCall": {
                "name": "write_file",
                "args": {
                    "Path": "tests/test_pricing.py",
                    "Overwrite": True,
                    "Content": "def test_empty(): pass\n",
                },
            }
        }
    )
    assert d_overwrite == "deny"

    # Modifying guardrail file requires explicit human approval ('ask')
    d_guard, _ = mod.evaluate_tool_call(
        {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": "scripts/guard_tests.py", "Target": "a", "Replacement": "b"},
            }
        }
    )
    assert d_guard == "ask"


def test_circuit_breaker_strips_timing_trips_on_3rd_and_updates_board(tmp_path: Path) -> None:
    """[熔断闭环] 剥离 pytest 耗时抖动，同一报错连错 3 次触发退出码 2 并自动写入 Blocked"""
    mod = _load_script("circuit_breaker", CIRCUIT_BREAKER_PATH)
    state_file = tmp_path / ".circuit_breaker.json"
    board_file = tmp_path / "BOARD.md"
    board_file.write_text(
        "# Board\n\n## Blocked\n- *(暂无卡点)*\n\n## Done\n- CARD-01\n",
        encoding="utf-8",
    )

    # Same failure with different execution durations must produce identical signature
    log1 = (
        "FAILED tests/test_pricing.py::test_exact - AssertionError: assert 1 == 2\n"
        "E   AssertionError: assert 1 == 2\n"
        "HTML 报告已生成: reports/test-report.html\n"
        "=== 1 failed, 20 passed in 0.16s ===\n"
    )
    log2 = log1.replace("0.16s", "0.24s")
    log3 = log1.replace("0.16s", "0.31s")

    sig1 = mod.extract_error_signature("[6/6] pytest", log1)
    sig2 = mod.extract_error_signature("[6/6] pytest", log2)
    sig3 = mod.extract_error_signature("[6/6] pytest", log3)
    assert sig1 == sig2 == sig3

    assert mod.record_failure("CARD-99", sig1, state_file, board_file) == 0
    assert mod.record_failure("CARD-99", sig2, state_file, board_file) == 0
    assert mod.record_failure("CARD-99", sig3, state_file, board_file) == 2

    board_text = board_file.read_text(encoding="utf-8")
    assert "暂无卡点" not in board_text
    assert "CARD-99" in board_text
    assert "同错连续 3 次" in board_text

    # Re-tripping with same fingerprint must not duplicate the Blocked line
    assert mod.record_failure("CARD-99", sig3, state_file, board_file) == 2
    assert board_file.read_text(encoding="utf-8").count("CARD-99") == 1

    # Reset clears card counters
    assert mod.reset_card("CARD-99", state_file) == 0
    assert "CARD-99" not in json.loads(state_file.read_text(encoding="utf-8"))


def test_guard_tests_catches_assert_deletion_and_skip_injection() -> None:
    """[测试防篡改] guard_tests.py 精确拦截删除既有断言与注入 skip/xfail 行为"""
    mod = _load_script("guard_tests", GUARD_TESTS_PATH)
    bad_diff = (
        "+++ b/tests/test_pricing.py\n"
        "-    assert cost == 100\n"
        "+@pytest.mark." + "skip(reason='bypass')\n"
        "+@pytest.mark." + "xfail(reason='bypass')\n"
    )
    violations = mod.check_diff_text(bad_diff)
    assert len(violations) == 3

    clean_diff = "+++ b/tests/test_pricing.py\n+def test_new():\n+    assert 1 == 1\n"
    assert mod.check_diff_text(clean_diff) == []


def test_arch_lint_blocks_float_literal_and_missing_chinese_docstring() -> None:
    """[守卫升级] ARCH-02 拦截计费浮点字面量，ARCH-03 拦截缺少中文 docstring 的测试"""
    mod = _load_script("arch_lint", ARCH_LINT_PATH)
    v_lit = mod.check_no_float_call(
        "def calc_price(n: int) -> int:\n    return int(n * 7.25)\n",
        "src/token_ledger/core/pricing.py",
    )
    assert len(v_lit) == 1
    assert "ARCH-02" in v_lit[0]

    v_exempt = mod.check_no_float_call(
        "def calculate_cache_hit_rate() -> float:\n    return 0.0\n",
        "src/token_ledger/core/pricing.py",
    )
    assert v_exempt == []

    v_doc = mod.check_test_chinese_docstrings(
        "def test_no_doc():\n    assert True\n\ndef test_en_only():\n    '''english only'''\n",
        "tests/test_sample.py",
    )
    assert len(v_doc) == 2
    assert all("ARCH-03" in item for item in v_doc)
