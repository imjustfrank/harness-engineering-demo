"""Core domain models for token-ledger."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class UsageRecord:
    """Single AI model usage event using non-overlapping standard token counts."""

    timestamp: str
    tool: str
    project: str
    session_id: str
    model: str
    routing_strategy: str
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    step_index: int = -1

    def __post_init__(self) -> None:
        for field_name in (
            "input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "output_tokens",
        ):
            val = getattr(self, field_name)
            if val < 0:
                raise ValueError(f"{field_name} must be >= 0, got {val}")

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.output_tokens


@dataclass(frozen=True)
class SummaryRow:
    """Aggregated usage, cost, and cache hit rate for one grouping bucket."""

    group_key: str
    request_count: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_nano_usd: int
    cost_nano_cny: int
    cache_hit_rate: float | None
    cache_savings_nano_usd: int = 0
    cache_savings_nano_cny: int = 0
