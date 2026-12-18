"""Configuration loading from config.toml using standard-library tomllib."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

NANO_PER_USD = 1_000_000_000
MILLI_SCALE = 1_000


def _per_1m_usd_to_nano_per_token(value: Any) -> int:
    """Convert USD per 1M tokens to exact integer nano-USD per single token."""
    dec = Decimal(str(value))
    if dec < 0:
        raise ValueError(f"Price must be non-negative, got {value}")
    return int((dec * Decimal(MILLI_SCALE)).to_integral_value())


def _rate_to_milli(value: Any) -> int:
    """Convert exchange rate (e.g. 7.25) to exact integer milli-units (7250)."""
    dec = Decimal(str(value))
    if dec <= 0:
        raise ValueError(f"Exchange rate must be positive, got {value}")
    return int((dec * Decimal(MILLI_SCALE)).to_integral_value())


@dataclass(frozen=True)
class ModelPrice:
    """Exact per-token prices in integer nano-USD."""

    input_nano_per_token: int
    cache_read_nano_per_token: int
    cache_write_nano_per_token: int
    output_nano_per_token: int


@dataclass(frozen=True)
class LedgerConfig:
    """Runtime configuration for token-ledger."""

    default_currency: str
    show_cny: bool
    usd_to_cny_milli: int
    enable_cache_hit_rate: bool
    tool_presets: tuple[str, ...]
    pricing: dict[str, ModelPrice]
    enable_cache_savings: bool = True

    def resolve_price(self, model: str) -> tuple[ModelPrice, bool]:
        """Resolve exact or longest-prefix model pricing; return (price, matched)."""
        if model in self.pricing:
            return self.pricing[model], True

        best_key: str | None = None
        for key in self.pricing:
            if key == "default":
                continue
            if model.startswith(key) and (
                len(model) == len(key) or model[len(key)] in {"-", ".", "_", "/"}
            ):
                if best_key is None or len(key) > len(best_key):
                    best_key = key

        if best_key is not None:
            return self.pricing[best_key], True
        return self.pricing["default"], False

    def price_for(self, model: str) -> ModelPrice:
        """Return model-specific pricing or fall back to default pricing."""
        price, _ = self.resolve_price(model)
        return price


DEFAULT_PRICING: dict[str, ModelPrice] = {
    "default": ModelPrice(
        input_nano_per_token=3_000,
        cache_read_nano_per_token=300,
        cache_write_nano_per_token=3_750,
        output_nano_per_token=15_000,
    ),
}


def default_config() -> LedgerConfig:
    """Build built-in fallback configuration."""
    return LedgerConfig(
        default_currency="USD",
        show_cny=True,
        usd_to_cny_milli=7_250,
        enable_cache_hit_rate=True,
        enable_cache_savings=True,
        tool_presets=("claude-code", "codex", "gemini-cli", "antigravity"),
        pricing=dict(DEFAULT_PRICING),
    )


def _resolve_config_path(path: Path | None) -> Path | None:
    if path is not None:
        return path
    cwd_cfg = Path.cwd() / "config.toml"
    if cwd_cfg.exists():
        return cwd_cfg
    repo_cfg = Path(__file__).resolve().parents[2] / "config.toml"
    if repo_cfg.exists():
        return repo_cfg
    return None


def load_config(path: Path | None = None) -> LedgerConfig:
    """Load LedgerConfig from TOML file, falling back to built-in defaults."""
    resolved = _resolve_config_path(path)
    if resolved is None:
        return default_config()

    raw = tomllib.loads(resolved.read_text(encoding="utf-8"))
    display = raw.get("display", {})
    metrics = raw.get("metrics", {})
    tools = raw.get("tools", {})
    raw_pricing = raw.get("pricing", {})

    pricing: dict[str, ModelPrice] = dict(DEFAULT_PRICING)
    for model_name, spec in raw_pricing.items():
        pricing[model_name] = ModelPrice(
            input_nano_per_token=_per_1m_usd_to_nano_per_token(spec["input_per_1m"]),
            cache_read_nano_per_token=_per_1m_usd_to_nano_per_token(spec["cache_read_per_1m"]),
            cache_write_nano_per_token=_per_1m_usd_to_nano_per_token(spec["cache_write_per_1m"]),
            output_nano_per_token=_per_1m_usd_to_nano_per_token(spec["output_per_1m"]),
        )

    currency = str(display.get("default_currency", "USD")).upper()
    if currency not in {"USD", "CNY", "BOTH"}:
        raise ValueError(f"Unsupported default_currency: {currency}")

    return LedgerConfig(
        default_currency=currency,
        show_cny=bool(display.get("show_cny", True)),
        usd_to_cny_milli=_rate_to_milli(display.get("usd_to_cny", 7.25)),
        enable_cache_hit_rate=bool(metrics.get("enable_cache_hit_rate", True)),
        enable_cache_savings=bool(metrics.get("enable_cache_savings", True)),
        tool_presets=tuple(
            tools.get("presets", ["claude-code", "codex", "gemini-cli", "antigravity"])
        ),
        pricing=pricing,
    )
