"""End-to-end CLI tests for add, import, and summary commands."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from token_ledger.cli.main import app

runner = CliRunner()


def test_cli_add_and_summary_with_usd_and_cny(tmp_path: Path) -> None:
    """[CLI 记账] add 写入记录并在 summary 同时展示 USD/CNY 与缓存命中率"""
    db_file = tmp_path / "test.db"
    res = runner.invoke(
        app,
        [
            "add",
            "--tool",
            "antigravity",
            "--project",
            "ai-notes",
            "--model",
            "gemini-pro",
            "--strategy",
            "single-sticky",
            "--input",
            "10000",
            "--cache-read",
            "90000",
            "--cache-write",
            "0",
            "--output",
            "2000",
            "--db",
            str(db_file),
        ],
    )
    assert res.exit_code == 0
    assert "antigravity" in res.stdout
    assert "90.0%" in res.stdout

    sum_res = runner.invoke(
        app,
        ["summary", "--group-by", "tool", "--currency", "both", "--db", str(db_file)],
    )
    assert sum_res.exit_code == 0
    assert "antigravity" in sum_res.stdout
    assert "$" in sum_res.stdout
    assert "¥" in sum_res.stdout


def test_cli_import_jsonl_and_group_by_strategy(tmp_path: Path) -> None:
    """[CLI 导入] import 批量导入 JSONL 并按路由策略汇总人民币费用与命中率"""
    db_file = tmp_path / "test.db"
    jsonl_file = tmp_path / "logs.jsonl"
    rows = [
        {
            "tool": "claude-code",
            "project": "ai-notes",
            "model": "claude-sonnet",
            "routing_strategy": "single-sticky",
            "input_tokens": 1000,
            "cache_read_tokens": 9000,
            "cache_write_tokens": 0,
            "output_tokens": 500,
        },
        {
            "tool": "codex",
            "project": "ai-notes",
            "model": "gpt-5-codex",
            "routing_strategy": "per-turn-route",
            "input_tokens": 9000,
            "cache_read_tokens": 1000,
            "cache_write_tokens": 0,
            "output_tokens": 500,
        },
    ]
    jsonl_file.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    imp = runner.invoke(app, ["import", str(jsonl_file), "--db", str(db_file)])
    assert imp.exit_code == 0
    assert "2 条记录" in imp.stdout

    rep = runner.invoke(
        app,
        ["summary", "--group-by", "strategy", "--currency", "cny", "--db", str(db_file)],
    )
    assert rep.exit_code == 0
    assert "single-sticky" in rep.stdout
    assert "per-turn-route" in rep.stdout
    assert "90.0%" in rep.stdout
    assert "10.0%" in rep.stdout


def test_cli_sync_and_stop_hook_antigravity(tmp_path: Path) -> None:
    """[CLI 采集回调] sync 同步真实日志，Stop 回调静默幂等写入并输出 {}"""
    ag_dir = tmp_path / "ag"
    tpath = ag_dir / "brain" / "conv-xyz" / ".system_generated" / "logs" / "transcript.jsonl"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    tpath.write_text(
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "step_index": 2,
                "created_at": "2026-12-18T10:00:00Z",
                "model": "gemini-4-neon-medium",
                "input_tokens": 2000,
                "cache_read_tokens": 18000,
                "output_tokens": 300,
                "status": "DONE",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    db_file = tmp_path / "global.db"
    res = runner.invoke(
        app,
        ["sync", "antigravity", "--source-dir", str(ag_dir), "--db", str(db_file)],
    )
    assert res.exit_code == 0
    assert "新增入库 1 条记录" in res.stdout

    hook_payload = json.dumps(
        {
            "conversationId": "conv-xyz",
            "transcriptPath": str(tpath),
            "workspacePaths": ["/Users/zmf/frank_project/zhaojian"],
        }
    )
    hook_res = runner.invoke(
        app,
        ["hook", "antigravity", "--db", str(db_file)],
        input=hook_payload,
    )
    assert hook_res.exit_code == 0
    assert hook_res.stdout.strip() == "{}"


def test_cli_sync_and_stop_hook_claude_code(tmp_path: Path) -> None:
    """[CLI Claude] sync claude-code 同步日志，Stop 回调静默幂等入库"""
    cc_dir = tmp_path / ".claude"
    jpath = cc_dir / "projects" / "-Users-zmf-demo" / "sess-1.jsonl"
    jpath.parent.mkdir(parents=True, exist_ok=True)
    jpath.write_text(
        json.dumps(
            {
                "type": "assistant",
                "uuid": "u-1",
                "sessionId": "sess-1",
                "cwd": "/Users/zmf/demo",
                "timestamp": "2026-12-18T14:00:00Z",
                "message": {
                    "id": "msg_demo_1",
                    "model": "claude-sonnet",
                    "usage": {
                        "input_tokens": 1000,
                        "cache_creation_input_tokens": 5000,
                        "cache_read_input_tokens": 4000,
                        "output_tokens": 300,
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    db_file = tmp_path / "global.db"
    res = runner.invoke(
        app,
        ["sync", "claude-code", "--source-dir", str(cc_dir), "--db", str(db_file)],
    )
    assert res.exit_code == 0
    assert "新增入库 1 条记录" in res.stdout

    hook_payload = json.dumps(
        {
            "session_id": "sess-1",
            "transcript_path": str(jpath),
            "cwd": "/Users/zmf/demo",
        }
    )
    hook_res = runner.invoke(
        app,
        ["hook", "claude-code", "--db", str(db_file)],
        input=hook_payload,
    )
    assert hook_res.exit_code == 0


def test_cli_summary_warns_on_unmatched_model_pricing(tmp_path: Path) -> None:
    """[单价告警] summary 遇到 config.toml 未匹配单价的模型时输出回退 default 告警"""
    db_file = tmp_path / "warn.db"
    add_res = runner.invoke(
        app,
        [
            "add",
            "--tool",
            "antigravity",
            "--model",
            "unknown-model-x",
            "--input",
            "1000",
            "--output",
            "200",
            "--db",
            str(db_file),
        ],
    )
    assert add_res.exit_code == 0

    sum_res = runner.invoke(app, ["summary", "--db", str(db_file)])
    assert sum_res.exit_code == 0
    assert "unknown-model-x" in sum_res.stdout
    assert "未在 config.toml 匹配到单价" in sum_res.stdout
