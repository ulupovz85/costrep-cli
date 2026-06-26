"""Typed records used by the cost reporter."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class PriceEntry:
    """Per-million-token prices for a single model."""

    model: str
    input_price: float
    output_price: float


@dataclass(frozen=True)
class UsageEvent:
    """One API call taken from a JSONL usage log."""

    day: date
    model: str
    input_tokens: int
    output_tokens: int


@dataclass
class CostBucket:
    """Accumulated call count, tokens, and cost for one grouping key."""

    key: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0

    def add(self, event: UsageEvent, price: PriceEntry) -> None:
        """Fold one usage event into this bucket."""
        self.calls += 1
        self.input_tokens += event.input_tokens
        self.output_tokens += event.output_tokens
        self.cost += cost_of(event, price)

    @property
    def total_tokens(self) -> int:
        """Combined prompt and completion tokens."""
        return self.input_tokens + self.output_tokens

    def as_dict(self) -> dict[str, float | int | str]:
        """Serialisable view used by the JSON output mode."""
        return {
            "key": self.key,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": round(self.cost, 6),
        }


def cost_of(event: UsageEvent, price: PriceEntry) -> float:
    """Cost in USD for one event at the given per-million-token prices."""
    return (
        event.input_tokens / 1_000_000 * price.input_price
        + event.output_tokens / 1_000_000 * price.output_price
    )
