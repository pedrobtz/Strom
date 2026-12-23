"""Extract daily electricity consumption by canton from Swissgrid's yearly workbooks.

Swissgrid publishes one large workbook per year with 15-minute values, refreshed
about once a month. This keeps one row per day in data/cantons.csv, in GWh.
Some cantons are only published as a group, for example "BE+JU".

Usage:
  update_cantons.py              fetch only if a complete month is missing
  update_cantons.py --since 2015 rebuild from that year
"""

import argparse
import csv
import re
import tempfile
import urllib.request
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from python_calamine import CalamineWorkbook

PAGE = "https://www.swissgrid.ch/en/home/operation/grid-data/generation.html"
OUT = Path(__file__).resolve().parent.parent / "data" / "cantons.csv"
AREAS = [
    "AG", "AI+AR", "BE+JU", "BL+BS", "FR", "GE+VD", "GL", "GR", "LU", "NE",
    "NW+OW+UR", "SG", "SH+ZH", "SO", "SZ+ZG", "TG", "TI", "VS",
]
QUARTER = timedelta(minutes=15)


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (strom-data-updater)"})
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def workbook_urls():
    page = get(PAGE).decode("utf-8", "replace")
    found = re.findall(r'(?:https://www\.swissgrid\.ch)?(/dam/[^"\s]*?EnergieUebersichtCH-(\d{4})\.xlsx?)', page)
    if not found:
        raise ValueError(f"No workbooks linked from {PAGE}")
    return {int(year): "https://www.swissgrid.ch" + path for path, year in found}


def area_columns(header):
    columns = {}
    for i, name in enumerate(header):
        match = re.search(r"Consumption Cantons? ([A-Z]{2}(?:, ?[A-Z]{2})*)\s*$", str(name))
        if match:
            columns["+".join(sorted(re.split(r", ?", match[1])))] = i
    if sorted(columns) != AREAS:
        raise ValueError(f"Canton columns changed: {sorted(columns)}")
    return columns


def parse_time(value):
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):  # midnight
        moment = datetime.combine(value, time())
    else:
        moment = datetime.strptime(str(value).strip(), "%d.%m.%Y %H:%M")
    # Excel stores times as fractions, so 00:15 can arrive as 00:14:59.99.
    return (moment + timedelta(seconds=30)).replace(second=0, microsecond=0)


def read_workbook(year, url):
    with tempfile.NamedTemporaryFile(suffix=Path(url).suffix) as f:
        f.write(get(url))
        f.flush()
        rows = CalamineWorkbook.from_path(f.name).get_sheet_by_name("Zeitreihen0h15").to_python()
    columns = area_columns(rows[0])
    data = [r for r in rows[2:] if r[0] not in ("", None)]
    # Older workbooks stamp the end of each quarter hour, newer ones the start.
    shift = QUARTER if parse_time(data[0][0]).minute == 15 else timedelta(0)
    totals, count = defaultdict(lambda: dict.fromkeys(AREAS, 0.0)), defaultdict(int)
    for row in data:
        if any(not isinstance(row[i], (int, float)) for i in columns.values()):
            continue
        day = (parse_time(row[0]) - shift).date()
        count[day] += 1
        for area, i in columns.items():
            totals[day][area] += row[i] / 1e6
    # 92, 96 or 100 quarter hours: the clock changes twice a year.
    days = {d.isoformat(): {a: f"{v:.3f}" for a, v in t.items()} for d, t in totals.items() if count[d] >= 92 and d.year == year}
    if not days:
        raise ValueError(f"No complete days in {url}")
    return days


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", type=int, metavar="YEAR")
    args = parser.parse_args()
    today = datetime.now(timezone.utc).date()
    known = {}
    if OUT.exists():
        with OUT.open(newline="") as f:
            known = {row.pop("date"): row for row in csv.DictReader(f)}
    if args.since:
        first = args.since
    else:
        if not known:
            parser.error("data/cantons.csv is missing: run once with --since YEAR")
        latest = max(known)
        if latest >= (today.replace(day=1) - timedelta(days=1)).isoformat():
            print(f"Cantons are up to date ({latest})")
            return
        first = (datetime.fromisoformat(latest) + timedelta(days=1)).year
    urls = workbook_urls()
    for year in range(first, today.year + 1):
        if year not in urls:
            print(f"{year}: not published yet")
            continue
        days = read_workbook(year, urls[year])
        known |= days
        print(f"{year}: {len(days)} days, latest {max(days)}", flush=True)
    with OUT.open("w", newline="") as f:
        writer = csv.DictWriter(f, ["date", *AREAS], lineterminator="\n")
        writer.writeheader()
        writer.writerows({"date": d, **known[d]} for d in sorted(known))


if __name__ == "__main__":
    main()
