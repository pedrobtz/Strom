"""Fetch hourly electricity load for Switzerland and keep only what we need.

Writes one small file per year, data/load-YYYY.csv, with the columns
`time` (UTC, start of the hour) and `mw` (average load in megawatts).
Uses only the standard library.

The source is energy-charts.info. While it is down, missing hours come from the
ENTSO-E Transparency Platform if the environment variable ENTSOE_TOKEN is set, and
energy-charts.info replaces them when it is back within 14 days.

Usage:
  update_data.py              refresh the last 14 days (sources revise recent hours)
  update_data.py --since 2015 download the full history from that year
  update_data.py --check-backup only compare ENTSO-E with the saved data
"""

import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

API = "https://api.energy-charts.info/public_power?country=ch&start={}&end={}"
BACKUP_API = "https://web-api.tp.entsoe.eu/api"
SWITZERLAND = "10YCH-SWISSGRIDZ"
DATA = Path(__file__).resolve().parent.parent / "data"
# Anything outside this range is a reporting error, not Swiss demand.
PLAUSIBLE_MW = (2_500, 13_500)
# The backup is used only if it matches the saved hours this closely (median difference).
MAX_BACKUP_DIFFERENCE = 0.03
MIN_SHARED_HOURS = 48


class SourceDown(Exception):
    """The API did not answer properly, which it usually does again later."""


class BackupUnusable(Exception):
    """ENTSO-E gave no data, or data that does not fit what is saved."""


def get(url, tries=5):
    request = urllib.request.Request(url, headers={"User-Agent": "strom-data-updater"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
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
    payload = json.loads(get(API.format(start, end)))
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


def parse_entsoe(xml):
    """Return {hour start (UTC): mean MW} from an ENTSO-E load document."""
    root = ET.fromstring(xml)
    for element in root.iter():
        element.tag = element.tag.split("}")[-1]  # the namespace changes between versions
    buckets = defaultdict(dict)
    for series in root.iter("TimeSeries"):
        # In curve type A03, a point that repeats the previous value is left out.
        repeats = series.findtext("curveType") == "A03"
        for period in series.iter("Period"):
            minutes = {"PT15M": 15, "PT30M": 30, "PT60M": 60, "PT1H": 60}[period.findtext("resolution")]
            start, end = (
                datetime.fromisoformat(period.findtext(f"timeInterval/{edge}").replace("Z", "+00:00"))
                for edge in ("start", "end")
            )
            points = {int(p.findtext("position")): float(p.findtext("quantity")) for p in period.iter("Point")}
            value = None
            for i in range(round((end - start) / timedelta(minutes=minutes))):
                value = points.get(i + 1, value if repeats else None)
                if value is not None and PLAUSIBLE_MW[0] <= value <= PLAUSIBLE_MW[1]:
                    moment = start + timedelta(minutes=minutes * i)
                    buckets[moment.replace(minute=0)][moment.minute] = (value, minutes)
    now = datetime.now(timezone.utc)
    return {
        hour: sum(value for value, _ in parts.values()) / len(parts)
        for hour, parts in buckets.items()
        if sum(minutes for _, minutes in parts.values()) == 60 and hour + timedelta(hours=1) <= now
    }


def request_backup(start, end, token):
    """Return ENTSO-E's hours as they are."""
    query = {
        "securityToken": token,
        "documentType": "A65",  # total load
        "processType": "A16",  # realised
        "outBiddingZone_Domain": SWITZERLAND,
        "periodStart": f"{start:%Y%m%d}0000",
        "periodEnd": f"{end + timedelta(days=1):%Y%m%d}0000",
    }
    try:
        hours = parse_entsoe(get(f"{BACKUP_API}?{urllib.parse.urlencode(query)}", tries=3))
    except urllib.error.HTTPError as error:
        raise BackupUnusable(f"HTTP {error.code}") from None  # keep the token out of the log
    except (SourceDown, ET.ParseError, KeyError, ValueError, TypeError, AttributeError) as error:
        raise BackupUnusable(f"{type(error).__name__}: {error}") from None
    if not hours:
        raise BackupUnusable("no load values")
    return hours


def fetch_backup_hours(start, end, token):
    """Return ENTSO-E's hours, after checking them against the saved ones."""
    hours = request_backup(start, end, token)
    saved = read_saved(range(start.year, end.year + 1))
    differences = [mw / saved[hour] - 1 for hour, mw in hours.items() if hour in saved]
    if len(differences) < MIN_SHARED_HOURS:
        raise BackupUnusable(f"only {len(differences)} hours to compare with the saved data")
    typical = median(abs(d) for d in differences)
    print(
        f"ENTSO-E: {len(hours)} hours, latest {max(hours):%Y-%m-%d %H:%M} UTC; {len(differences)} shared with "
        f"the saved data, median difference {median(differences):+.1%} (absolute {typical:.1%})"
    )
    if typical > MAX_BACKUP_DIFFERENCE:
        raise BackupUnusable(f"it differs from the saved data by {typical:.1%}")
    return hours


def compare_backup(start, end, token):
    """Print, per month, how ENTSO-E compares with the saved hours and the official days."""
    hours = request_backup(start, end, token)
    saved = read_saved(range(start.year, end.year + 1))
    with open(DATA / "official-daily.csv", newline="") as file:
        official = {row[0]: float(row[1]) for row in list(csv.reader(file))[1:]}
    zone = ZoneInfo("Europe/Zurich")
    ratios, days = defaultdict(list), defaultdict(lambda: ([], []))
    for hour, mw in hours.items():
        if hour in saved:
            local = hour.astimezone(zone)
            ratios[f"{local:%Y-%m}"].append(mw / saved[hour])
            ratios[f"hour {local:%H}"].append(mw / saved[hour])
            days[f"{local:%Y-%m-%d}"][0].append(mw / 1000)
            days[f"{local:%Y-%m-%d}"][1].append(saved[hour] / 1000)
    gaps = defaultdict(list)
    for day, (backup, main_source) in days.items():
        if day in official and len(backup) >= 23:
            gaps[day[:7]].append((sum(backup) / official[day], sum(main_source) / official[day]))
    print("Period   | ENTSO-E / saved, hourly: median, 5%, 95% | days | ENTSO-E / official | saved / official")
    for key in sorted(ratios):
        values = sorted(ratios[key])
        low, high = values[len(values) // 20], values[-1 - len(values) // 20]
        text = f"{key:8} | {median(values):.3f} {low:.3f} {high:.3f}"
        if gaps[key]:
            text += f" | {len(gaps[key])} | {median(g[0] for g in gaps[key]):.3f} | {median(g[1] for g in gaps[key]):.3f}"
        print(text)
    typical = median(r for key, values in ratios.items() if key[0] == "2" for r in values)
    left = sorted(abs(mw / saved[h] / typical - 1) for h, mw in hours.items() if h in saved)
    print(f"After dividing by {typical:.3f}: median difference {median(left):.1%}, 95% within {left[len(left) * 95 // 100]:.1%}")


def use_backup(start, end, token):
    """Fill the hours we do not have; never replace a value from the main source."""
    hours = fetch_backup_hours(start, end, token)
    saved = read_saved(range(start.year, end.year + 1))
    new = {hour: mw for hour, mw in hours.items() if hour not in saved}
    save(new)
    print(f"Added {len(new)} hours from ENTSO-E")


def read_saved(years):
    return {
        datetime.strptime(moment, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc): float(mw)
        for year in years
        for moment, mw in read_year(DATA / f"load-{year}.csv").items()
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
    parser.add_argument("--check-backup", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("ENTSOE_TOKEN", "").strip()
    DATA.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).date()
    if args.check_backup:
        if not token:
            print("::warning::ENTSOE_TOKEN is not set, so the backup source was not tested")
            return
        compare_backup(today - timedelta(days=364), today, token)
        fetch_backup_hours(today - timedelta(days=30), today, token)
        return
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
            print(f"::warning::energy-charts.info is unavailable ({error})")
            if not token:
                print("::warning::ENTSOE_TOKEN is not set; keeping the existing data")
                return
            try:
                use_backup(start, end, token)
            except BackupUnusable as problem:
                print(f"::warning::ENTSO-E cannot be used ({problem}); keeping the existing data")
            return
        if not hours:
            raise ValueError(f"No load values for {start} to {end}")
        save(hours)
        print(f"{start} to {end}: {len(hours)} hours, latest {max(hours):%Y-%m-%d %H:%M} UTC", flush=True)


if __name__ == "__main__":
    main()
