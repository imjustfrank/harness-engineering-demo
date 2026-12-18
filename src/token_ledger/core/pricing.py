"""Exact integer pricing, USD->CNY conversion, and cache hit rate aggregation."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from token_ledger.config import MILLI_SCALE, NANO_PER_USD, LedgerConfig
from token_ledger.core.models import SummaryRow, UsageRecord

VALID_GROUP_BY = frozenset({"model", "tool", "project", "strategy"})


def calculate_cost_nano_usd(record: UsageRecord, config: LedgerConfig) -> int:
    """Compute exact cost in integer nano-USD (1 USD = 1_000_000_000 nano-USD)."""
    price = config.price_for(record.model)
    return (
        record.input_tokens * price.input_nano_per_token
        + record.cache_read_tokens * price.cache_read_nano_per_token
        + record.cache_write_tokens * price.cache_write_nano_per_token
        + record.output_tokens * price.output_nano_per_token
    )


def convert_usd_to_cny_nano(cost_nano_usd: int, usd_to_cny_milli: int) -> int:
    """Convert nano-USD to nano-CNY using integer arithmetic."""
    return (cost_nano_usd * usd_to_cny_milli) // MILLI_SCALE


def calculate_cache_savings_nano_usd(record: UsageRecord, config: LedgerConfig) -> int:
    """Net USD savings from caching in nano-USD (vs. billing cache tokens at base input rate)."""
    price = config.price_for(record.model)
    without_cache = (record.cache_read_tokens + record.cache_write_tokens) * (
        price.input_nano_per_token
    )
    actual_cache = (
        record.cache_read_tokens * price.cache_read_nano_per_token
        + record.cache_write_tokens * price.cache_write_nano_per_token
    )
    return without_cache - actual_cache


def calculate_cache_hit_rate(
    input_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
) -> float:
    """Compute cache hit rate = cache_read / (input + cache_read + cache_write)."""
    total_input = input_tokens + cache_read_tokens + cache_write_tokens
    if total_input == 0:
        return 0.0
    return cache_read_tokens / total_input


def format_money(cost_nano: int, symbol: str = "$") -> str:
    """Format nano currency amount to 4 decimal places without float drift."""
    dec = (Decimal(cost_nano) / Decimal(NANO_PER_USD)).quantize(
        Decimal("0.0001"),
        rounding=ROUND_HALF_UP,
    )
    return f"{symbol}{dec}"


def _extract_group_key(record: UsageRecord, group_by: str) -> str:
    if group_by == "model":
        return record.model
    if group_by == "tool":
        return record.tool
    if group_by == "project":
        return record.project
    if group_by == "strategy":
        return record.routing_strategy
    raise ValueError(f"Unsupported group_by: {group_by}. Expected one of {sorted(VALID_GROUP_BY)}")


def summarize_records(
    records: Iterable[UsageRecord],
    config: LedgerConfig,
    *,
    group_by: str = "model",
) -> list[SummaryRow]:
    """Group usage records and aggregate tokens, exact USD/CNY cost, and cache hit rate."""
    if group_by not in VALID_GROUP_BY:
        raise ValueError(
            f"Unsupported group_by: {group_by}. Expected one of {sorted(VALID_GROUP_BY)}"
        )

    buckets: dict[str, list[UsageRecord]] = defaultdict(list)
    for rec in records:
        buckets[_extract_group_key(rec, group_by)].append(rec)

    rows: list[SummaryRow] = []
    for key, items in buckets.items():
        inp = sum(r.input_tokens for r in items)
        c_read = sum(r.cache_read_tokens for r in items)
        c_write = sum(r.cache_write_tokens for r in items)
        out = sum(r.output_tokens for r in items)
        cost_usd = sum(calculate_cost_nano_usd(r, config) for r in items)
        cost_cny = convert_usd_to_cny_nano(cost_usd, config.usd_to_cny_milli)
        savings_usd = (
            sum(calculate_cache_savings_nano_usd(r, config) for r in items)
            if config.enable_cache_savings
            else 0
        )
        savings_cny = convert_usd_to_cny_nano(savings_usd, config.usd_to_cny_milli)
        hit_rate = (
            calculate_cache_hit_rate(inp, c_read, c_write) if config.enable_cache_hit_rate else None
        )
        rows.append(
            SummaryRow(
                group_key=key,
                request_count=len(items),
                input_tokens=inp,
                cache_read_tokens=c_read,
                cache_write_tokens=c_write,
                output_tokens=out,
                cost_nano_usd=cost_usd,
                cost_nano_cny=cost_cny,
                cache_hit_rate=hit_rate,
                cache_savings_nano_usd=savings_usd,
                cache_savings_nano_cny=savings_cny,
            )
        )

    rows.sort(key=lambda r: (-r.cost_nano_usd, r.group_key))
    return rows
