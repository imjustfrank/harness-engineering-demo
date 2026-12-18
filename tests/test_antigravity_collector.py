"""Unit tests for Google Antigravity transcript collector and Stop hook handler."""

from __future__ import annotations

import json
from pathlib import Path

from token_ledger.collectors.antigravity import (
    HOOK_KEY,
    handle_stop_hook_payload,
    install_stop_hook,
    parse_transcript,
    sync_antigravity,
    uninstall_stop_hook,
)
from token_ledger.storage.db import LedgerDB


def _write_sample_transcript(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    events = [
        {"type": "USER_INPUT", "step_index": 0, "created_at": "2026-12-18T01:53:00Z"},
        {
            "type": "PLANNER_RESPONSE",
            "step_index": 1,
            "created_at": "2026-12-18T01:53:35Z",
            "model": "gemini-4-carbon-high",
            "input_tokens": 20000,
            "cache_read_tokens": 0,
            "output_tokens": 3000,
            "status": "DONE",
        },
        {
            "type": "PLANNER_RESPONSE",
            "step_index": 5,
            "created_at": "2026-12-18T02:18:03Z",
            "model": "gemini-4-carbon-high",
            "input_tokens": 2000,
            "cache_read_tokens": 25000,
            "output_tokens": 500,
            "status": "DONE",
        },
        {
            "type": "PLANNER_RESPONSE",
            "step_index": 8,
            "created_at": "2026-12-18T02:20:56Z",
            "model": "gemini-4-neon-medium",
            "input_tokens": 30000,
            "cache_read_tokens": 0,
            "output_tokens": 1200,
            "status": "DONE",
        },
        {
            "type": "PLANNER_RESPONSE",
            "step_index": 9,
            "created_at": "2026-12-18T02:21:00Z",
            "model": "gemini-4-neon-medium",
            "input_tokens": 1000,
            "cache_read_tokens": 0,
            "output_tokens": 100,
            "status": "RUNNING",
        },
    ]
    path.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")


def test_parse_transcript_tracks_model_switching(tmp_path: Path) -> None:
    """[日志解析] 识别 DONE 步骤并自动标记 session-start / sticky / model-switched"""
    tpath = tmp_path / "transcript.jsonl"
    _write_sample_transcript(tpath)

    records = parse_transcript(tpath, session_id="conv-abc", project="zhaojian")
    assert len(records) == 3
    assert [r.routing_strategy for r in records] == [
        "session-start",
        "same-model-sticky",
        "model-switched",
    ]
    assert [r.step_index for r in records] == [1, 5, 8]
    assert records[1].cache_read_tokens == 25000
    assert records[2].cache_read_tokens == 0


def test_sync_and_stop_hook_are_idempotent(tmp_path: Path) -> None:
    """[采集幂等] 连续 sync 与 Stop 回调混跑同一会话不产生重复记录"""
    ag_dir = tmp_path / "antigravity"
    tpath = ag_dir / "brain" / "conv-123" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_sample_transcript(tpath)

    db = LedgerDB(tmp_path / "ledger.db")
    scanned, inserted = sync_antigravity(db, antigravity_dir=ag_dir)
    assert scanned == 1
    assert inserted == 3

    # Second sync must insert 0 duplicates
    scanned2, inserted2 = sync_antigravity(db, antigravity_dir=ag_dir)
    assert scanned2 == 1
    assert inserted2 == 0

    # Stop hook on same transcript must also be idempotent
    hook_inserted = handle_stop_hook_payload(
        {
            "conversationId": "conv-123",
            "transcriptPath": str(tpath),
            "workspacePaths": ["/Users/zmf/frank_project/zhaojian"],
        },
        db,
    )
    assert hook_inserted == 0
    assert len(db.list_records()) == 3


def test_install_and_uninstall_stop_hook_preserves_existing(tmp_path: Path) -> None:
    """[回调安装] 安装/卸载 Stop Hook 自动备份并完整保留原有 hooks.json 配置"""
    hooks_file = tmp_path / "hooks.json"
    hooks_file.write_text(json.dumps({"existing-hook": {"PreToolUse": []}}), encoding="utf-8")

    install_stop_hook(hooks_file, "uv run token-ledger hook antigravity")
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert "existing-hook" in data
    assert HOOK_KEY in data
    assert data[HOOK_KEY]["Stop"][0]["command"] == "uv run token-ledger hook antigravity"
    assert hooks_file.with_suffix(".json.bak").exists()

    removed = uninstall_stop_hook(hooks_file)
    assert removed is True
    after = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert "existing-hook" in after
    assert HOOK_KEY not in after
