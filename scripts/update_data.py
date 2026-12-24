"""Fetch hourly electricity load for Switzerland and keep only what we need.

Writes one small file per year, data/load-YYYY.csv, with the columns
`time` (UTC, start of the hour) and `mw` (average load in megawatts).
Uses only the standard library.

Usage:
  update_data.py              refresh the last 14 days (sources revise recent hours)
  update_data.py --since 2015 download the full history from that year
"""

import argparse
import csv
import json
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

API = "https://api.energy-charts.info/public_power?country=ch&start={}&end={}"
DATA = Path(__file__).resolve().parent.parent / "data"
# Anything outside this range is a reporting error, not Swiss demand.
PLAUSIBLE_MW = (2_500, 13_500)


class SourceDown(Exception):
    """The API did not answer properly, which it usually does again later."""


def get_json(url, tries=5):
    request = urllib.request.Request(url, headers={"User-Agent": "strom-data-updater"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return json.load(response)
        except (urllib.error.URLError, TimeoutError) as error:
            code = getattr(error, "code", None)
            permanent = code is not None and code != 429 and code < 500
            if permanent:
                raise
            if attempt == tries - 1:
                raise SourceDown(str(error)) from error
            time.sleep(15 * 2**attempt)


def fetch_hours(start, end):
    """Return {hour start (UTC): mean MW}, for complete hours only."""
    payload = get_json(API.format(start, end))
    stamps = payload["unix_seconds"]
    load = next(p["data"] for p in payload["production_types"] if p["name"] == "Load")
    if len(stamps) < 2 or len(stamps) != len(load):
        raise ValueError(f"Unexpected response for {start} to {end}")
    per_hour = round(3600 / min(b - a for a, b in zip(stamps, stamps[1:])))
    buckets = defaultdict(list)
    for stamp, value in zip(stamps, load):
        if value is not None and PLAUSIBLE_MW[0] <= value <= PLAUSIBLE_MW[1]:
            buckets[stamp // 3600].append(value)
    return {
        datetime.fromtimestamp(hour * 3600, timezone.utc): sum(v) / len(v)
        for hour, v in buckets.items()
        if len(v) == per_hour
    }


def read_year(path):
    if not path.exists():
        return {}
    with path.open(newline="") as f:
        return {row["time"]: row["mw"] for row in csv.DictReader(f)}


def save(hours):
    by_year = defaultdict(dict)
    for moment, mw in hours.items():
        by_year[moment.year][moment.strftime("%Y-%m-%dT%H:%MZ")] = f"{mw:.0f}"
    for year, new in by_year.items():
        path = DATA / f"load-{year}.csv"
        rows = read_year(path) | new
        with path.open("w", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["time", "mw"])
            writer.writerows(sorted(rows.items()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", type=int, metavar="YEAR")
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).date()
    if args.since:
        spans = [
            (date(y, 1, 1), min(date(y, 12, 31), today))
            for y in range(args.since, today.year + 1)
        ]
    else:
        spans = [(today - timedelta(days=14), today)]
    for i, (start, end) in enumerate(spans):
        if i:
            time.sleep(3)
        try:
            hours = fetch_hours(start, end)
        except SourceDown as error:
            if args.since:
                raise
            # Not fatal: forecast.py works from the data we have and fails if it is too old.
            print(f"::warning::energy-charts.info is unavailable ({error}); keeping the existing data")
            return
        if not hours:
            raise ValueError(f"No load values for {start} to {end}")
        save(hours)
        print(f"{start} to {end}: {len(hours)} hours, latest {max(hours):%Y-%m-%d %H:%M} UTC", flush=True)


if __name__ == "__main__":
    main()
