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

    def test_fred_text_fallback(self):
        body = "Series ID: WRESBAL\nDATE VALUE\n2026-12-02 2905422\n2026-12-09 .\n"
        self.assertEqual(monitor.fred_text_series(body, "WRESBAL", .001),
                         {date(2026, 12, 2): 2905.422})
        with self.assertRaises(ValueError):
            monitor.fred_text_series(body, "WTREGEN")

    def test_fresh_reuse_requires_all_and_recent_observations(self):
        now = datetime(2026, 12, 9, 7, 43, tzinfo=monitor.ZoneInfo("Asia/Seoul"))
        floors = monitor.expected_morning_dates(now)
        snapshot = {"updated_kst": (now-timedelta(minutes=28)).isoformat(),
                    "verified": 8, "risk_current": "관찰", "risk_recent": "주의",
                    "indicators": [{"id": key, "date": day.isoformat(), "status": "확인"}
                                   for key, day in floors.items()]}
        self.assertTrue(monitor.fresh_for_reuse(snapshot, now))
        snapshot["verified"] = 7
        self.assertFalse(monitor.fresh_for_reuse(snapshot, now))
        snapshot["verified"] = 8
        snapshot["indicators"][0]["date"] = "2026-12-01"
        self.assertFalse(monitor.fresh_for_reuse(snapshot, now))

    def test_cached_observations_not_counted_as_verified(self):
        last = date(2026, 12, 8)
        collected = {key: ({}, "https://example.com", "조회 실패", []) for key in monitor.SOURCES}
        with tempfile.TemporaryDirectory() as path:
            output = Path(path)
            previous = output / "old.csv"
            previous.write_text("indicator,date,value,unit\nreserves,2026-12-02,2905.422,십억 달러\n",
                                encoding="utf-8")
            result = monitor.publish(output, previous, datetime.now(timezone.utc), collected, True)
            reserves = next(item for item in result["indicators"] if item["id"] == "reserves")
            self.assertEqual(result["verified"], 0)
            self.assertIsNone(reserves["value"])
            self.assertEqual(reserves["last_verified"]["value"], 2905.422)
            self.assertIsNone(result["risk_current"])

    def test_current_and_recent_risk_separation(self):
        last = date(2026, 12, 8)
        days = [last-timedelta(days=n) for n in (6, 5, 4, 1, 0)]
        values = {"srf": dict.fromkeys(days, 0),
                  "spread": dict(zip(days, [12, 12, 5, 2, 1])),
                  "reserves": {last-timedelta(days=28): 3000, last: 2990},
                  "tga": {last-timedelta(days=7): 900, last: 960},
                  "hy": {last: 350}, "vix": {last: 20}}
        changes = {key: monitor.trends(series, key in monitor.WEEKLY)
                   for key, series in values.items()}
        statuses = dict.fromkeys(values, "확인")
        self.assertEqual(monitor.score(values, changes, statuses)[0], "주의")
        self.assertEqual(monitor.score(values, changes, statuses, current=True)[0], "관찰")
