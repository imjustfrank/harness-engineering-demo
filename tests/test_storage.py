"""Unit tests for config loading and SQLite storage layer."""

from __future__ import annotations

from pathlib import Path

import pytest

from token_ledger.config import load_config
from token_ledger.core.models import UsageRecord
from token_ledger.storage.db import LedgerDB


def _sample_record(
    *,
    tool: str = "antigravity",
    project: str = "ai-notes",
    model: str = "gemini-pro",
    strategy: str = "single-sticky",
    input_tokens: int = 1000,
    cache_read_tokens: int = 4000,
    cache_write_tokens: int = 500,
    output_tokens: int = 300,
) -> UsageRecord:
    return UsageRecord(
        timestamp="2026-12-18T10:00:00Z",
        tool=tool,
        project=project,
        session_id="sess-001",
        model=model,
        routing_strategy=strategy,
        input_tokens=input_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
        output_tokens=output_tokens,
    )


def test_insert_and_filter_records(tmp_path: Path) -> None:
    """[存储读写] 批量入库并按 tool / project / strategy 精确过滤查询"""
    db = LedgerDB(tmp_path / "ledger.db")
    r1 = _sample_record(tool="antigravity", project="ai-notes", strategy="single-sticky")
    r2 = _sample_record(tool="claude-code", project="other", strategy="per-turn-route")

    inserted = db.insert_many([r1, r2])
    assert inserted == 2
    assert len(db.list_records()) == 2
    assert db.list_records(tool="antigravity") == [r1]
    assert db.list_records(project="other") == [r2]
    assert db.list_records(strategy="single-sticky") == [r1]


def test_negative_tokens_rejected() -> None:
    """[非法拦截] 负数 Token 字段直接抛出 ValueError 拒绝入库"""
    with pytest.raises(ValueError, match="input_tokens"):
        _sample_record(input_tokens=-1)
    with pytest.raises(ValueError, match="cache_read_tokens"):
        _sample_record(cache_read_tokens=-10)


def test_load_custom_config(tmp_path: Path) -> None:
    """[配置驱动] 从自定义 config.toml 正确加载币种、汇率、开关与模型单价"""
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        """
[display]
default_currency = "BOTH"
show_cny = true
usd_to_cny = 7.30

[metrics]
enable_cache_hit_rate = false

[tools]
presets = ["antigravity", "claude-code"]

[pricing."gemini-flash"]
input_per_1m = 0.30
cache_read_per_1m = 0.03
cache_write_per_1m = 0.30
output_per_1m = 2.50
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.default_currency == "BOTH"
    assert cfg.usd_to_cny_milli == 7_300
    assert cfg.enable_cache_hit_rate is False
    assert "antigravity" in cfg.tool_presets
    assert cfg.price_for("gemini-flash").cache_read_nano_per_token == 30


def test_idempotent_dedup_by_step_index(tmp_path: Path) -> None:
    """[幂等去重] 相同 (tool, session_id, step_index) 重复写入绝不重复记账"""
    db = LedgerDB(tmp_path / "dedup.db")
    r1 = UsageRecord(
        timestamp="2026-12-18T10:00:00Z",
        tool="antigravity",
        project="ai-notes",
        session_id="conv-1",
        model="gemini-4-neon-medium",
        routing_strategy="session-start",
        input_tokens=1000,
        cache_read_tokens=0,
        cache_write_tokens=0,
        output_tokens=200,
        step_index=1,
    )
    r2 = UsageRecord(
        timestamp="2026-12-18T10:01:00Z",
        tool="antigravity",
        project="ai-notes",
        session_id="conv-1",
        model="gemini-4-neon-medium",
        routing_strategy="same-model-sticky",
        input_tokens=500,
        cache_read_tokens=1200,
        cache_write_tokens=0,
        output_tokens=150,
        step_index=3,
    )
    assert db.insert_many([r1, r2]) == 2
    # Re-inserting identical (tool, session_id, step_index) must insert 0 new rows
    assert db.insert_many([r1, r2]) == 0
    assert db.insert_record(r1) == 0
    assert len(db.list_records()) == 2


def test_upsert_upgrades_streaming_tokens_when_total_grows(tmp_path: Path) -> None:
    """[流式终态] 相同主键 Token 增长时自动 UPSERT 更新终态，相同或更小值保持幂等"""
    db = LedgerDB(tmp_path / "upsert.db")
    partial = UsageRecord(
        timestamp="2026-12-18T10:00:00Z",
        tool="claude-code",
        project="demo",
        session_id="sess-stream",
        model="claude-sonnet",
        routing_strategy="session-start",
        input_tokens=500,
        cache_read_tokens=0,
        cache_write_tokens=1000,
        output_tokens=120,
        step_index=0,
    )
    final = UsageRecord(
        timestamp="2026-12-18T10:00:01Z",
        tool="claude-code",
        project="demo",
        session_id="sess-stream",
        model="claude-sonnet",
        routing_strategy="session-start",
        input_tokens=500,
        cache_read_tokens=0,
        cache_write_tokens=1000,
        output_tokens=150,
        step_index=0,
    )
    assert db.insert_many([partial]) == 1
    assert db.insert_many([final]) == 1
    assert db.insert_many([final]) == 0
    assert db.insert_many([partial]) == 0

    stored = db.list_records(tool="claude-code")
    assert len(stored) == 1
    assert stored[0].output_tokens == 150
