"""Unit tests for Claude Code JSONL collector and Stop hook handler."""

from __future__ import annotations

import json
from pathlib import Path

from token_ledger.collectors.claude_code import (
    handle_claude_stop_hook_payload,
    install_claude_stop_hook,
    parse_claude_transcript,
    sync_claude_code,
    uninstall_claude_stop_hook,
)
from token_ledger.storage.db import LedgerDB


def _write_claude_jsonl(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    events = [
        {"type": "user", "uuid": "u1", "sessionId": "sess-cc-1", "cwd": "/Users/zmf/cpp-notes"},
        # Duplicate message.id entries (multi-block streaming chunks) -> must count ONCE
        {
            "type": "assistant",
            "uuid": "a1",
            "sessionId": "sess-cc-1",
            "cwd": "/Users/zmf/cpp-notes",
            "timestamp": "2026-12-18T10:00:00Z",
            "message": {
                "id": "msg_001",
                "model": "claude-sonnet",
                "usage": {
                    "input_tokens": 500,
                    "cache_creation_input_tokens": 10000,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 120,
                },
            },
        },
        {
            "type": "assistant",
            "uuid": "a2",
            "sessionId": "sess-cc-1",
            "cwd": "/Users/zmf/cpp-notes",
            "timestamp": "2026-12-18T10:00:01Z",
            "message": {
                "id": "msg_001",
                "model": "claude-sonnet",
                "usage": {
                    "input_tokens": 500,
                    "cache_creation_input_tokens": 10000,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 150,
                },
            },
        },
        # Second turn with same model -> cache hit + sticky
        {
            "type": "assistant",
            "uuid": "a3",
            "sessionId": "sess-cc-1",
            "cwd": "/Users/zmf/cpp-notes",
            "timestamp": "2026-12-18T10:01:00Z",
            "message": {
                "id": "msg_002",
                "model": "claude-sonnet",
                "usage": {
                    "input_tokens": 200,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 10500,
                    "output_tokens": 300,
                },
            },
        },
        # Third turn switching model
        {
            "type": "assistant",
            "uuid": "a4",
            "sessionId": "sess-cc-1",
            "cwd": "/Users/zmf/cpp-notes",
            "timestamp": "2026-12-18T10:02:00Z",
            "message": {
                "id": "msg_003",
                "model": "claude-opus",
                "usage": {
                    "input_tokens": 11000,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 400,
                },
            },
        },
    ]
    path.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")


def test_claude_parse_deduplicates_message_id_and_tracks_strategy(tmp_path: Path) -> None:
    """[Claude 解析] 按 message.id 合并流式重复块，正确识别缓存写入/读取与切模型"""
    jpath = tmp_path / "sess-cc-1.jsonl"
    _write_claude_jsonl(jpath)

    records = parse_claude_transcript(jpath)
    assert len(records) == 3
    assert records[0].tool == "claude-code"
    assert records[0].project == "cpp-notes"
    assert records[0].output_tokens == 150
    assert records[0].cache_write_tokens == 10000
    assert records[1].cache_read_tokens == 10500
    assert [r.routing_strategy for r in records] == [
        "session-start",
        "same-model-sticky",
        "model-switched",
    ]


def test_claude_sync_and_stop_hook_are_idempotent(tmp_path: Path) -> None:
    """[Claude 幂等] sync 与 Stop 回调混跑同一会话绝不重复入库"""
    claude_dir = tmp_path / ".claude"
    jpath = claude_dir / "projects" / "-Users-zmf-cpp-notes" / "sess-cc-1.jsonl"
    _write_claude_jsonl(jpath)

    db = LedgerDB(tmp_path / "ledger.db")
    scanned, inserted = sync_claude_code(db, claude_dir=claude_dir)
    assert scanned == 1
    assert inserted == 3

    _, inserted_again = sync_claude_code(db, claude_dir=claude_dir)
    assert inserted_again == 0

    hook_inserted = handle_claude_stop_hook_payload(
        {
            "session_id": "sess-cc-1",
            "transcript_path": str(jpath),
            "cwd": "/Users/zmf/cpp-notes",
        },
        db,
    )
    assert hook_inserted == 0
    assert len(db.list_records(tool="claude-code")) == 3


def test_claude_install_and_uninstall_stop_hook(tmp_path: Path) -> None:
    """[Claude 回调] 安装/卸载 Stop Hook 自动备份并保留既有 settings.json 配置"""
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps({"model": "sonnet", "hooks": {"PreToolUse": [{"matcher": "Bash"}]}}),
        encoding="utf-8",
    )

    cmd = "/path/to/token-ledger hook claude-code --db /tmp/ledger.db"
    install_claude_stop_hook(settings, command=cmd)
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["model"] == "sonnet"
    assert "PreToolUse" in data["hooks"]
    assert len(data["hooks"]["Stop"]) == 1
    assert settings.with_suffix(".json.bak").exists()

    # Re-installing must stay idempotent (no duplicate Stop entries)
    install_claude_stop_hook(settings, command=cmd)
    data2 = json.loads(settings.read_text(encoding="utf-8"))
    assert len(data2["hooks"]["Stop"]) == 1

    assert uninstall_claude_stop_hook(settings) is True
    data3 = json.loads(settings.read_text(encoding="utf-8"))
    assert data3["hooks"]["Stop"] == []
    assert data3["model"] == "sonnet"


def test_claude_subagent_transcript_does_not_collide_with_parent(tmp_path: Path) -> None:
    """[子代理隔离] Claude Code subagents 日志共享父 sessionId 时命名空间隔离不丢数据"""
    claude_dir = tmp_path / ".claude"
    parent_path = claude_dir / "projects" / "-Users-zmf-demo" / "sess-cc-1.jsonl"
    sub_path = (
        claude_dir / "projects" / "-Users-zmf-demo" / "sess-cc-1" / "subagents" / "agent-a1.jsonl"
    )
    _write_claude_jsonl(parent_path)
    _write_claude_jsonl(sub_path)

    db = LedgerDB(tmp_path / "ledger.db")
    scanned, inserted = sync_claude_code(db, claude_dir=claude_dir)
    assert scanned == 2
    assert inserted == 6

    all_rows = db.list_records(tool="claude-code")
    assert len(all_rows) == 6
    session_ids = {r.session_id for r in all_rows}
    assert session_ids == {"sess-cc-1", "sess-cc-1::agent-a1"}
