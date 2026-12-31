import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

from costrep.models import CostBucket, PriceEntry, UsageEvent, cost_of
from costrep.report import (
    UsageError,
    aggregate,
    format_table,
    load_prices,
    load_usage,
    main,
)

PRICES = {
    "models": {
        "alpha": {"input": 1.0, "output": 2.0},
        "beta": {"input": 0.5, "output": 1.5},
    }
}

USAGE = [
    {
        "timestamp": "2025-03-01T10:00:00Z",
        "model": "alpha",
        "input_tokens": 1_000_000,
        "output_tokens": 500_000,
    },
    {
        "timestamp": "2025-03-01T12:30:00Z",
        "model": "beta",
        "input_tokens": 200_000,
        "output_tokens": 100_000,
    },
    {
        "timestamp": "2025-03-02T09:15:00Z",
        "model": "alpha",
        "input_tokens": 500_000,
        "output_tokens": 0,
    },
]


class Workspace:
    """Temporary directory holding a prices file and a usage log."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def __enter__(self) -> "Workspace":
        return self

    def __exit__(self, *_exc) -> None:
        self._tmp.cleanup()

    def prices(self, payload: dict | None = None) -> Path:
        path = self.root / "prices.json"
        path.write_text(json.dumps(payload or PRICES), encoding="utf-8")
        return path

    def usage(self, records: list[dict] | None = None) -> Path:
        rows = records if records is not None else USAGE
        body = "\n".join(json.dumps(row) for row in rows) + "\n"
        path = self.root / "usage.jsonl"
        path.write_text(body, encoding="utf-8")
        return path


class CostOfTest(unittest.TestCase):
    def test_charges_per_million_tokens(self):
        price = PriceEntry("alpha", 1.0, 2.0)
        event = UsageEvent(date(2025, 3, 1), "alpha", 1_000_000, 500_000)
        self.assertAlmostEqual(cost_of(event, price), 2.0)

    def test_zero_tokens_cost_nothing(self):
        price = PriceEntry("alpha", 1.0, 2.0)
        event = UsageEvent(date(2025, 3, 1), "alpha", 0, 0)
        self.assertEqual(cost_of(event, price), 0.0)


class LoadPricesTest(unittest.TestCase):
    def test_reads_models(self):
        with Workspace() as work:
            prices = load_prices(work.prices())
        self.assertEqual(sorted(prices), ["alpha", "beta"])
        self.assertEqual(prices["alpha"].output_price, 2.0)

    def test_rejects_empty_models(self):
        with Workspace() as work:
            with self.assertRaises(UsageError):
                load_prices(work.prices({"models": {}}))

    def test_rejects_non_numeric_price(self):
        with Workspace() as work:
            with self.assertRaises(UsageError):
                load_prices(work.prices({"models": {"alpha": {"input": "free"}}}))


class LoadUsageTest(unittest.TestCase):
    def test_skips_blank_lines(self):
        with Workspace() as work:
            path = work.usage()
            path.write_text(path.read_text(encoding="utf-8") + "\n\n", encoding="utf-8")
            events = load_usage(path, load_prices(work.prices()))
        self.assertEqual(len(events), 3)

    def test_rejects_unknown_model(self):
        record = {"timestamp": "2025-03-01T10:00:00Z", "model": "gamma", "input_tokens": 1}
        with Workspace() as work:
            prices = load_prices(work.prices())
            with self.assertRaises(UsageError):
                load_usage(work.usage([record]), prices)

    def test_rejects_negative_tokens(self):
        record = {"timestamp": "2025-03-01T10:00:00Z", "model": "alpha", "input_tokens": -5}
        with Workspace() as work:
            prices = load_prices(work.prices())
            with self.assertRaises(UsageError):
                load_usage(work.usage([record]), prices)


class AggregateTest(unittest.TestCase):
    def test_groups_by_day(self):
        with Workspace() as work:
            prices = load_prices(work.prices())
            events = load_usage(work.usage(), prices)
        buckets = aggregate(events, prices, "day")
        self.assertEqual([bucket.key for bucket in buckets], ["2025-03-01", "2025-03-02"])
        self.assertEqual(buckets[0].calls, 2)

    def test_groups_by_model_and_totals_cost(self):
        with Workspace() as work:
            prices = load_prices(work.prices())
            events = load_usage(work.usage(), prices)
        buckets = aggregate(events, prices, "model")
        self.assertEqual([bucket.key for bucket in buckets], ["alpha", "beta"])
        self.assertAlmostEqual(buckets[0].cost, 2.5)
        self.assertAlmostEqual(buckets[1].cost, 0.25)

    def test_empty_log_yields_no_buckets(self):
        with Workspace() as work:
            prices = load_prices(work.prices())
            events = load_usage(work.usage([]), prices)
        self.assertEqual(aggregate(events, prices, "day"), [])


class FormatTableTest(unittest.TestCase):
    def test_table_has_header_and_total(self):
        buckets = [CostBucket(key="alpha", calls=1, input_tokens=10, output_tokens=5, cost=0.25)]
        text = format_table(buckets, "model")
        self.assertIn("cost_usd", text)
        self.assertIn("total", text)
        self.assertIn("0.2500", text)

    def test_empty_buckets_get_placeholder_line(self):
        self.assertEqual(format_table([], "day"), "day: no usage recorded")


class MainTest(unittest.TestCase):
    def test_json_output_groups_by_model(self):
        with Workspace() as work:
            argv = [
                str(work.usage()),
                "--prices",
                str(work.prices()),
                "--group",
                "model",
                "--json",
            ]
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(argv)
        self.assertEqual(code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual([row["key"] for row in payload["model"]], ["alpha", "beta"])

    def test_json_output_groups_by_day_only(self):
        with Workspace() as work:
            argv = [
                str(work.usage()),
                "--prices",
                str(work.prices()),
                "--group",
                "day",
                "--json",
            ]
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(argv)
        self.assertEqual(code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(sorted(payload), ["day"])
        self.assertEqual([row["key"] for row in payload["day"]], ["2025-03-01", "2025-03-02"])

    def test_missing_price_file_returns_two(self):
        with Workspace() as work:
            argv = [str(work.usage()), "--prices", str(work.root / "missing.json")]
            code = main(argv)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
