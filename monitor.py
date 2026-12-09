"""Collect official liquidity observations and generate a static Korean dashboard."""

import argparse
import csv
import io
import json
import math
import shutil
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

NY = "https://markets.newyorkfed.org/api"
FRED = "https://fred.stlouisfed.org"
CBOE = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
ROOT = Path(__file__).resolve().parent
LABELS = {
    "srf": ("상설 레포 사용액", "십억 달러"),
    "sofr": ("SOFR", "%"),
    "reserves": ("은행 지급준비금", "십억 달러"),
    "rrp": ("ON RRP", "십억 달러"),
    "tga": ("재무부 일반계정 (TGA)", "십억 달러"),
    "spread": ("SOFR − IORB", "bp"),
    "hy": ("하이일드 신용 스프레드", "bp"),
    "vix": ("Cboe VIX", "포인트"),
}
WEEKLY = {"reserves", "tga"}
LEVELS = ["정상", "관찰", "주의", "경계", "심각"]


def download(url):
    request = Request(url, headers={"User-Agent": "us-liquidity-monitor/1.0"})
    with urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8-sig")


def csv_series(body, date_fields, value_field, factor=1, fmt="%Y-%m-%d"):
    rows = csv.DictReader(io.StringIO(body))
    date_field = next((key for key in date_fields if key in (rows.fieldnames or [])), None)
    if date_field is None or value_field not in rows.fieldnames:
        raise ValueError("CSV 열 이름 불일치")
    values = {}
    for row in rows:
        value = row[value_field]
        if value is None:
            raise ValueError("CSV 행 누락")
        if value.strip() in ("", "."):
            continue
        observed = datetime.strptime(row[date_field], fmt).date()
        if observed in values:
            raise ValueError("중복 관측일")
        values[observed] = float(value) * factor
    return values


def fred(code, factor=1):
    return (
        f"{FRED}/graph/fredgraph.csv?id={code}&cosd={{start}}",
        lambda body: csv_series(body, ("observation_date", "DATE"), code, factor),
    )


def repo_series(body, key, operation_type):
    operations = json.loads(body)["repo"]["operations"]
    totals = defaultdict(float)
    seen = set()
    for row in operations:
        if (row["auctionStatus"], row["operationType"], row["term"]) != (
            "Results", operation_type, "Overnight"
        ):
            continue
        identifier = row["operationId"]
        if identifier in seen:
            raise ValueError("중복 레포 거래")
        seen.add(identifier)
        amount = float(row[key])
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("레포 사용액 오류")
        totals[date.fromisoformat(row["operationDate"])] += amount / 1e9
    return dict(totals)


SOURCES = {
    "srf": [(f"{NY}/rp/results/search.json?startDate={{start}}&endDate={{end}}&operationTypes=Repo",
             lambda body: repo_series(body, "totalAmtAccepted", "Repo")),
            (f"{NY}/rp/repo/all/results/last/500.json",
             lambda body: repo_series(body, "totalAmtAccepted", "Repo"))],
    "sofr": [(f"{NY}/rates/secured/sofr/last/400.json",
              lambda body: {date.fromisoformat(row["effectiveDate"]): float(row["percentRate"])
                            for row in json.loads(body)["refRates"] if row["type"] == "SOFR"}),
             fred("SOFR")],
    "reserves": [fred("WRESBAL", 0.001)],
    "rrp": [fred("RRPONTSYD"), (f"{NY}/rp/reverserepo/all/results/last/400.json",
                               lambda body: repo_series(body, "totalAmtAccepted", "Reverse Repo"))],
    "tga": [fred("WTREGEN", 0.001)],
    "iorb": [fred("IORB")],
    "hy": [fred("BAMLH0A0HYM2", 100)],
    "vix": [(CBOE, lambda body: csv_series(body, ("DATE",), "CLOSE", fmt="%m/%d/%Y")),
            fred("VIXCLS")],
}
RANGES = {"srf": (0, 500), "sofr": (-5, 30), "reserves": (0, 20000),
          "rrp": (0, 10000), "tga": (0, 10000), "iorb": (-5, 30),
          "hy": (0, 10000), "vix": (0.01, 200)}
PERIODS = {"직전": None, "5거래일": 5, "4주": 28, "3개월": 91, "1년": 365}


def collect(key, today, fetch=download, sleep=time.sleep):
    errors = []
    stale = None
    start = today - timedelta(days=400)
    for endpoint, parse in SOURCES[key]:
        url = endpoint.format(start=start, end=today)
        for attempt in range(3):
            try:
                values = parse(fetch(url))
                if key == "iorb":
                    # FRED may extend the administered rate beyond today's date.
                    values = {day: value for day, value in values.items() if day <= today}
                low, high = RANGES[key]
                if not values or any(
                    day > today or not math.isfinite(value) or not low <= value <= high
                    for day, value in values.items()
                ):
                    raise ValueError("빈 응답 또는 날짜·단위·값 범위 오류")
                if (today - max(values)).days <= (10 if key in WEEKLY else 6):
                    return values, url, "확인", errors
                if stale is None or max(values) > max(stale[0]):
                    stale = (values, url)
                errors.append(f"{url} · 최근 관측 지연")
            except (OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
                errors.append(f"{url} · {type(exc).__name__}: {exc}")
            if attempt < 2:
                sleep(2 ** (attempt + 1))
    if stale:
        return *stale, "관측 지연", errors
    return {}, SOURCES[key][0][0].format(start=start, end=today), "조회 실패", errors


def trends(values, weekly):
    days = sorted(values)
    if not days:
        return {}
    last = days[-1]
    changes = {}
    for label, period in PERIODS.items():
        if period is None:
            prior = days[-2] if len(days) >= 2 else None
        elif label == "5거래일":
            prior = days[-6] if len(days) >= 6 and not weekly else None
        else:
            target = last - timedelta(days=period)
            prior = max((day for day in days if target - timedelta(days=7) <= day <= target),
                        default=None)
        if prior is not None:
            changes[label] = {"date": prior.isoformat(), "change": round(values[last] - values[prior], 4)}
    return changes


def score(values, changes, severity_dates, current=False):
    def level(value, caution, alert):
        return int(value >= caution) + int(value >= alert)

    def latest(key):
        return values[key][max(values[key])]

    def sustained(key, caution, alert, exclude_month_end=False):
        recent = sorted(values[key])[-(1 if current else 5):]
        if exclude_month_end:
            def month_end(day):
                following = day + timedelta(days=1)
                while following.weekday() >= 5:
                    following += timedelta(days=1)
                return following.month != day.month
            recent = [day for day in recent if not month_end(day)]
        levels = sorted((level(values[key][day], caution, alert) for day in recent), reverse=True)
        if current:
            return levels[0] if levels else 0
        return levels[1] if len(levels) >= 2 else 0

    if any(severity_dates[key] != "확인" for key in ("srf", "spread", "reserves", "tga", "hy", "vix")):
        return None, {}
    reserve_change = changes["reserves"].get("4주")
    tga_change = changes["tga"].get("직전")
    if not reserve_change or not tga_change or (not current and (len(values["spread"]) < 5 or len(values["srf"]) < 5)):
        return None, {}
    reserve_base = latest("reserves") - reserve_change["change"]
    if reserve_base <= 0:
        return None, {}
    signals = {
        "srf": sustained("srf", 10, 30, exclude_month_end=True),
        "spread": sustained("spread", 10, 20),
        "reserves": level(-100 * reserve_change["change"] / reserve_base, 3, 5),
        "tga": level(tga_change["change"], 50, 100),
        "hy": level(latest("hy"), 400, 500),
        "vix": level(latest("vix"), 25, 30),
    }
    # SRF and the spread measure the same funding-risk area.
    grouped = [max(signals['srf'], signals['spread'])] + [signals[key] for key in ('reserves', 'tga', 'hy', 'vix')]
    severe = sum(value == 2 for value in grouped)
    points = sum(grouped)
    rank = 4 if severe >= 3 else 3 if severe or points >= 4 else min(points, 2)
    return LEVELS[rank], signals


def publish(output, previous, now, collected, public):
    output.mkdir(parents=True, exist_ok=True)
    old_rows = defaultdict(dict)
    if previous and previous.is_file():
        with previous.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                old_rows[row["indicator"]][date.fromisoformat(row["date"])] = float(row["value"])
    sofr, sofr_url, sofr_status, sofr_errors = collected["sofr"]
    iorb, iorb_url, iorb_status, iorb_errors = collected["iorb"]
    spread = {day: round((sofr[day] - iorb[day]) * 100, 6) for day in sofr.keys() & iorb.keys()}
    spread_status = "조회 실패"
    if spread:
        spread_status = "확인" if sofr_status == iorb_status == "확인" and max(spread) == max(sofr) else "관측 지연"
    collected["spread"] = (spread, f"{sofr_url} | {iorb_url}", spread_status, sofr_errors + iorb_errors)
    series = {key: collected[key][0] for key in LABELS}
    statuses = {key: collected[key][2] for key in LABELS}
    changes = {key: trends({day: value for day, value in old_rows[key].items()
                            if series[key] and day < min(series[key])} | series[key], key in WEEKLY)
               for key in LABELS}
    risk, signals = score(series, changes, statuses)
    risk_current, current_signals = score(series, changes, statuses, current=True)
    result = {"updated_kst": now.isoformat(timespec="seconds"), "risk": risk, "risk_recent": risk, "risk_current": risk_current,
              "verified": sum(status == "확인" for status in statuses.values()),
              "indicators": [], "schema_version": 1}
    report = ["# 미국 유동성 일일 보고서", "", f"수집 시각(KST) {result['updated_kst']}", "",
              f"**종합 위험도 {risk or '판정 보류'} · 검증 {result['verified']}/8**", "",
              f"현재 관측 위험도: {risk_current or '판정 보류'} · 최근 반복 신호 위험도: {risk or '판정 보류'}", ""]
    if risk in LEVELS[2:]:
        report.extend([f"**경보 · 종합 위험도 {risk}**", ""])
    if result["verified"] != 8:
        report.extend(["**데이터 상태 경고 · 조회 실패와 관측 지연은 지표별 상태를 확인하세요.**", ""])
    report.extend(["| 지표 | 상태 | 관측일 | 값 | 직전 변화 | 5거래일 | 4주 | 3개월 | 1년 |",
                   "|---|---|---|---:|---:|---:|---:|---:|---:|"])
    with (output / "history.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("indicator", "date", "value", "unit"))
        for key, (name, unit) in LABELS.items():
            values, source, status, errors = collected[key]
            restricted = public and key == "hy"
            last = max(values, default=None)
            item = {"id": key, "name": name, "unit": unit, "status": status,
                    "source": source, "date": last.isoformat() if last else None,
                    "value": None if restricted or not last else round(values[last], 6),
                    "trends": {} if restricted else changes[key],
                    "errors": errors, "restricted": restricted,
                    "signal": signals.get(key), "current_signal": current_signals.get(key)}
            if restricted:
                item["source"] = f"{FRED}/series/BAMLH0A0HYM2"
            result["indicators"].append(item)
            display = "출처에서 확인" if restricted else (
                "—" if item["value"] is None else f"{item['value']:,.3f} {unit}")
            moves = [f"{item['trends'][label]['change']:+,.3f} ({item['trends'][label]['date']})" if label in item["trends"] else "—"
                     for label in PERIODS]
            report.append(f"| {name} | {status} | {item['date'] or '—'} | {display} | " + " | ".join(moves) + " |")
            if not restricted:
                archive = old_rows[key] | values
                writer.writerows((key, day.isoformat(), round(archive[day], 6), unit)
                                 for day in sorted(archive))
    report.extend(["", "## 최근 반복 신호 포함 위험 신호", ""])
    active = [f"- {LABELS[key][0]} · {'경계' if value == 2 else '주의'}"
              for key, value in signals.items() if value]
    report.extend(active or ["- 기준을 넘은 신호 없음" if risk else "- 검증된 핵심 관측치 또는 비교 기간 부족"])
    report.extend(["", "## 현재 관측 위험 신호", ""])
    report.extend([f"- {LABELS[key][0]} · {'경계' if value == 2 else '주의'}"
                   for key, value in current_signals.items() if value]
                  or ["- 기준을 넘은 신호 없음" if risk_current else "- 검증된 핵심 관측치 또는 비교 기간 부족"])
    report.extend(["", "## 공식 출처", ""])
    for item in result["indicators"]:
        report.append("- " + item["name"] + " · " + " / ".join(
            f"[공식 데이터 {i}]({url})" for i, url in enumerate(item["source"].split(" | "), 1)))
    report.extend(["", "지급준비금과 TGA는 주간 평균입니다. 관측일은 미국 기준이며 수집 시각은 발표 시각과 다릅니다.",
                   "VIX 출처 Cboe Global Markets (대체 출처는 Cboe via FRED). 경보는 자체 모니터링 기준입니다."])
    if public:
        report.append("HY OAS 원자료는 ICE 이용 조건에 따라 공식 출처에서 확인할 수 있습니다.")
    (output / "latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    (output / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    shutil.copyfile(ROOT / "index.html", output / "index.html")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--public", action="store_true")
    args = parser.parse_args()
    now = datetime.now(ZoneInfo("Asia/Seoul"))
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    with ThreadPoolExecutor(max_workers=5) as pool:
        collected = dict(zip(SOURCES, pool.map(lambda key: collect(key, today), SOURCES)))
    result = publish(args.output, args.previous, now, collected, args.public)
    for item in result["indicators"]:
        print(f"{item['id']}: {item['status']} {item['date'] or '-'}")
        for error in item["errors"]:
            print(f"  {error}")
    print(f"Verified {result['verified']}/8 · Risk {result['risk'] or 'withheld'}")
    return 0 if result["verified"] == 8 else 2


if __name__ == "__main__":
    sys.exit(main())
