import csv
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import monitor


class MonitorTests(unittest.TestCase):
    def test_repo_sums_sessions_and_preserves_reported_zero(self):
        def operation(identifier, day, value):
            return dict(operationId=identifier, operationDate=day,
                        auctionStatus="Results", operationType="Repo",
                        term="Overnight", totalAmtAccepted=value)

        body = json.dumps({"repo": {"operations": [
            operation("morning", "2026-12-03", 2e9),
            operation("afternoon", "2026-12-03", 3e9),
            operation("next", "2026-12-04", 0),
        ]}})
        self.assertEqual(monitor.repo_series(body, "totalAmtAccepted", "Repo"),
                         {date(2026, 12, 3): 5, date(2026, 12, 4): 0})

    def test_retry_and_source_fallback(self):
        calls = []

        def fetch(url):
            calls.append(url)
            if "newyorkfed" in url:
                return '{"refRates":[]}'
            return "observation_date,SOFR\n2026-12-03,3.93\n2026-12-04,.\n"

        values, source, status, errors = monitor.collect("sofr", date(2026, 12, 4),
                                                         fetch=fetch, sleep=lambda _: None)
        self.assertEqual(values, {date(2026, 12, 3): 3.93})
        self.assertIn("fred", source)
        self.assertEqual((status, len(calls), len(errors)), ("확인", 4, 3))

    def test_weekly_comparisons(self):
        last = date(2026, 12, 2)
        series = {last - timedelta(weeks=week): 100 - week for week in range(60)}
        result = monitor.trends(series, True)
        self.assertNotIn("5거래일", result)
        self.assertEqual(result["4주"]["change"], 4)
        self.assertEqual(result["1년"]["change"], 53)

    def test_public_output_excludes_ice_values_and_uses_same_day_spread(self):
        last = date(2026, 12, 4)
        values = {last - timedelta(days=n): 4 for n in range(40)}
        collected = {key: (values, "https://example.com", "확인", []) for key in monitor.SOURCES}
        collected["hy"] = ({last: 9111.2345}, "https://example.com", "확인", [])
        collected["iorb"] = ({last - timedelta(days=1): 3.9}, "https://example.com", "확인", [])
        with tempfile.TemporaryDirectory() as path:
            output = Path(path)
            result = monitor.publish(output, None, datetime.now(timezone.utc), collected, True)
            self.assertIsNone(result["risk"])
            spread = next(item for item in result["indicators"] if item["id"] == "spread")
            self.assertEqual((spread["value"], spread["date"], spread["status"]),
                             (10, "2026-12-03", "관측 지연"))
            with (output / "history.csv").open(encoding="utf-8") as handle:
                self.assertNotIn("hy", {row["indicator"] for row in csv.DictReader(handle)})
            for name in ("report.md", "latest.json"):
                self.assertNotIn("9111", (output / name).read_text(encoding="utf-8"))
