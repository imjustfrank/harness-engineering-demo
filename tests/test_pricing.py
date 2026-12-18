"""Unit tests for integer pricing, CNY conversion, and cache hit rate metrics."""

from __future__ import annotations

from dataclasses import replace

import pytest

from token_ledger.config import default_config
from token_ledger.core.models import UsageRecord
from token_ledger.core.pricing import (
    calculate_cache_hit_rate,
    calculate_cache_savings_nano_usd,
    calculate_cost_nano_usd,
    convert_usd_to_cny_nano,
    format_money,
    summarize_records,
)


def _record(
    *,
    tool: str = "antigravity",
    model: str = "default",
    strategy: str = "single-sticky",
    inp: int = 0,
    c_read: int = 0,
    c_write: int = 0,
    out: int = 0,
) -> UsageRecord:
    return UsageRecord(
        timestamp="2026-12-18T10:00:00Z",
        tool=tool,
        project="ai-notes",
        session_id="sess-1",
        model=model,
        routing_strategy=strategy,
        input_tokens=inp,
        cache_read_tokens=c_read,
        cache_write_tokens=c_write,
        output_tokens=out,
    )


def test_exact_integer_pricing_and_cny_conversion() -> None:
    """[计费精度] 整数纳美元精确计费与美元→人民币换算无浮点误差"""
    cfg = default_config()
    # default: input=3000, cache_read=300, cache_write=3750, output=15000 nano-USD/token
    rec = _record(inp=100_000, c_read=800_000, c_write=100_000, out=10_000)
    cost_usd = calculate_cost_nano_usd(rec, cfg)
    # 0.30 + 0.24 + 0.375 + 0.15 = 1.065 USD = 1_065_000_000 nano-USD
    assert cost_usd == 1_065_000_000
    assert format_money(cost_usd, "$") == "$1.0650"

    # usd_to_cny = 7.25 -> 1.065 * 7.25 = 7.72125 -> 7.7213 CNY
    cost_cny = convert_usd_to_cny_nano(cost_usd, cfg.usd_to_cny_milli)
    assert cost_cny == 7_721_250_000
    assert format_money(cost_cny, "¥") == "¥7.7213"


def test_cache_hit_rate_normal_and_zero_boundary() -> None:
    """[缓存边界] 缓存命中率正常计算，且总输入为 0 时安全返回 0.0%"""
    assert calculate_cache_hit_rate(0, 0, 0) == 0.0
    assert calculate_cache_hit_rate(1000, 8000, 1000) == pytest.approx(0.8)


def test_summarize_respects_cache_metric_toggle_and_group_by() -> None:
    """[指标开关] 按路由策略汇总及 config.toml 缓存命中率开关生效"""
    cfg = default_config()
    r1 = _record(tool="antigravity", strategy="single-sticky", inp=1000, c_read=9000, out=100)
    r2 = _record(tool="claude-code", strategy="per-turn-route", inp=9000, c_read=1000, out=100)

    by_strategy = summarize_records([r1, r2], cfg, group_by="strategy")
    assert len(by_strategy) == 2
    by_key = {row.group_key: row for row in by_strategy}
    assert by_key["single-sticky"].cache_hit_rate == pytest.approx(0.9)
    assert by_key["per-turn-route"].cache_hit_rate == pytest.approx(0.1)

    cfg_no_cache = replace(cfg, enable_cache_hit_rate=False)
    rows_disabled = summarize_records([r1], cfg_no_cache, group_by="tool")
    assert rows_disabled[0].cache_hit_rate is None


def test_net_cache_savings_accounts_for_write_surcharge() -> None:
    """[缓存净省钱] 精确扣除 cache_write 溢价后计算缓存净节省金额"""
    cfg = default_config()
    # default: input=3000, cache_read=300 (saves 2700/tok), cache_write=3750 (costs +750/tok)
    rec = _record(c_read=1_000_000, c_write=100_000)
    # 1M * 2700 - 100k * 750 = 2.70 USD - 0.075 USD = 2.625 USD
    savings = calculate_cache_savings_nano_usd(rec, cfg)
    assert savings == 2_625_000_000
    assert format_money(savings, "$") == "$2.6250"


def test_prefix_model_pricing_and_unknown_fallback() -> None:
    """[单价匹配] 带版本后缀的模型自动前缀匹配单价，未知模型回退 default 并标记未命中"""
    from token_ledger.config import ModelPrice

    base = default_config()
    opus_price = ModelPrice(15_000, 1_500, 18_750, 75_000)
    cfg = replace(base, pricing={**base.pricing, "claude-opus": opus_price})

    price, matched = cfg.resolve_price("claude-opus-4-5-20251101")
    assert matched is True
    assert price == opus_price

    fallback, matched_unknown = cfg.resolve_price("unknown-model-x")
    assert matched_unknown is False
    assert fallback == cfg.pricing["default"]
