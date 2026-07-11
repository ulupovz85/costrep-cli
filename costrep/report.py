"""Aggregate token usage logs into per-day and per-model cost tables."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from .models import CostBucket, PriceEntry, UsageEvent


class UsageError(ValueError):
    """Raised when a usage log or price file cannot be interpreted."""


def load_prices(path: str | Path) -> dict[str, PriceEntry]:
    """Read a prices JSON document into PriceEntry records."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"cannot read prices file: {exc}") from exc
    models = payload.get("models")
    if not isinstance(models, dict) or not models:
        raise UsageError("prices file needs a non-empty 'models' object")
    prices: dict[str, PriceEntry] = {}
    for name, row in models.items():
        if not isinstance(row, dict):
            raise UsageError(f"price entry for {name!r} must be an object")
        try:
            prices[name] = PriceEntry(name, float(row["input"]), float(row["output"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise UsageError(f"price entry for {name!r} needs numeric input and output") from exc
    return prices


def parse_day(raw: str) -> date:
    """Convert an ISO-8601 timestamp or date string into a date."""
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).date()
    except ValueError as exc:
        raise UsageError(f"bad timestamp {raw!r}") from exc


def load_usage(path: str | Path, prices: dict[str, PriceEntry]) -> list[UsageEvent]:
    """Read a JSONL usage log, validating each record against known prices."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise UsageError(f"cannot read usage log: {exc}") from exc
    events: list[UsageEvent] = []
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise UsageError(f"line {number}: invalid JSON") from exc
        if not isinstance(record, dict):
            raise UsageError(f"line {number}: record must be an object")
        model = record.get("model")
        if model not in prices:
            raise UsageError(f"line {number}: no price for model {model!r}")
        if "timestamp" not in record:
            raise UsageError(f"line {number}: missing timestamp")
        day = parse_day(str(record["timestamp"]))
        try:
            input_tokens = int(record.get("input_tokens", 0))
            output_tokens = int(record.get("output_tokens", 0))
        except (TypeError, ValueError) as exc:
            raise UsageError(f"line {number}: token counts must be integers") from exc
        if input_tokens < 0 or output_tokens < 0:
            raise UsageError(f"line {number}: token counts must not be negative")
        events.append(UsageEvent(day, str(model), input_tokens, output_tokens))
    return events


def aggregate(
    events: list[UsageEvent], prices: dict[str, PriceEntry], key: str
) -> list[CostBucket]:
    """Group events by 'day' or 'model' and total their cost."""
    buckets: dict[str, CostBucket] = {}
    for event in events:
        name = event.day.isoformat() if key == "day" else event.model
        bucket = buckets.setdefault(name, CostBucket(key=name))
        bucket.add(event, prices[event.model])
    return sorted(buckets.values(), key=lambda bucket: bucket.key)


def format_table(buckets: list[CostBucket], label: str) -> str:
    """Render one cost table as fixed-width text."""
    if not buckets:
        return f"{label}: no usage recorded"
    width = max([len(label)] + [len(bucket.key) for bucket in buckets])
    lines = [
        f"{label:<{width}}  {'calls':>6}  {'input':>12}  {'output':>12}  {'cost_usd':>10}"
    ]
    for bucket in buckets:
        lines.append(
            f"{bucket.key:<{width}}  {bucket.calls:>6}  {bucket.input_tokens:>12}  "
            f"{bucket.output_tokens:>12}  {bucket.cost:>10.4f}"
        )
    calls = sum(bucket.calls for bucket in buckets)
    input_tokens = sum(bucket.input_tokens for bucket in buckets)
    output_tokens = sum(bucket.output_tokens for bucket in buckets)
    cost = sum(bucket.cost for bucket in buckets)
    lines.append(
        f"{'total':<{width}}  {calls:>6}  {input_tokens:>12}  "
        f"{output_tokens:>12}  {cost:>10.4f}"
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Command line parser for the costrep entry point."""
    parser = argparse.ArgumentParser(
        prog="costrep",
        description="Report token costs from a JSONL usage log.",
    )
    parser.add_argument("usage", help="path to a JSONL usage log")
    parser.add_argument("--prices", required=True, help="path to a prices JSON document")
    parser.add_argument(
        "--group",
        choices=("day", "model", "both"),
        default="both",
        help="grouping for the report (default: both)",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable output")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the reporter and return a process exit code."""
    args = build_parser().parse_args(argv)
    try:
        prices = load_prices(args.prices)
        events = load_usage(args.usage, prices)
    except UsageError as exc:
        print(f"costrep: {exc}", file=sys.stderr)
        return 2
    groups: list[tuple[str, list[CostBucket]]] = []
    if args.group in ("day", "both"):
        groups.append(("day", aggregate(events, prices, "day")))
    if args.group in ("model", "both"):
        groups.append(("model", aggregate(events, prices, "model")))
    if args.json:
        payload = {label: [bucket.as_dict() for bucket in buckets] for label, buckets in groups}
        print(json.dumps(payload, indent=2))
        return 0
    for label, buckets in groups:
        print(format_table(buckets, label))
    return 0
