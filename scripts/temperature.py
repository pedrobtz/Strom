"""Temperature for the models that use it, from Open-Meteo (CC BY 4.0, non-commercial use).

One national series: the average of eight cities, roughly weighted by population.
data/temperature-YYYY.csv holds past temperatures (UTC hour, degrees Celsius).
Forecasts are fetched when needed: Open-Meteo keeps what was forecast 1 to 7 days
ahead, so past mornings can be repeated with the forecasts of that time.
data/weather-forecasts.csv keeps the ones the models used, for the page.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

from forecast import DATA

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECASTS = "https://previous-runs-api.open-meteo.com/v1/forecast"
FIRST = "2015-01-01"
# latitude, longitude, weight
CITIES = [
    (47.37, 8.54, 0.30),  # Zurich
    (46.95, 7.45, 0.15),  # Bern
    (47.56, 7.59, 0.12),  # Basel
    (46.52, 6.63, 0.12),  # Lausanne
    (46.20, 6.14, 0.12),  # Geneva
    (47.05, 8.31, 0.08),  # Lucerne
    (47.42, 9.37, 0.07),  # St. Gallen
    (46.00, 8.95, 0.04),  # Lugano
]
LEADS = range(1, 8)  # days ahead
BIAS_DAYS = 30
SAVED = DATA / "weather-forecasts.csv"
KEEP = pd.Timedelta(days=100)  # a little more than the slider shows
# Seconds between tries. The limit on requests is per address, and GitHub's are shared:
# a refusal usually passes within minutes.
WAITS = (20, 60, 120, 240)


def fetch(url, start, end, variables):
    query = urllib.parse.urlencode({
        "latitude": ",".join(str(c[0]) for c in CITIES),
        "longitude": ",".join(str(c[1]) for c in CITIES),
        "hourly": ",".join(variables),
        "start_date": f"{start:%Y-%m-%d}",
        "end_date": f"{end:%Y-%m-%d}",
        "timezone": "GMT",
    }, safe=",")
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": "strom-data-updater"})
    for wait in (*WAITS, None):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                places = json.load(response)
            break
        except (urllib.error.URLError, TimeoutError) as error:
            code = getattr(error, "code", None)
            if wait is None or (code and code < 500 and code != 429):  # asking again will not help
                raise
            print(f"Open-Meteo: {error}; trying again in {wait} seconds", flush=True)
            time.sleep(wait)
    total = 0
    for place, (_, _, weight) in zip(places, CITIES, strict=True):
        hourly = pd.DataFrame(place["hourly"])
        hourly.index = pd.to_datetime(hourly.pop("time"), utc=True)
        total = total + weight * hourly[variables].astype(float)
    return total


def read_past():
    files = sorted(DATA.glob("temperature-2*.csv"))
    if not files:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="UTC"))
    raw = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    return pd.Series(raw["celsius"].to_numpy(float), index=pd.to_datetime(raw["time"], utc=True))


def update_past(now):
    """Fetch what is missing, and the last 14 days again because they are revised."""
    past = read_past()
    start = pd.Timestamp(FIRST, tz="UTC") if past.empty else past.index[-1] - pd.Timedelta(days=14)
    new = fetch(ARCHIVE, start, now, ["temperature_2m"])["temperature_2m"].dropna().round(2)
    new = new[new.index <= now.floor("h")]  # the rest of today is a forecast
    past = pd.concat([past[~past.index.isin(new.index)], new]).sort_index()
    for year in sorted(set(new.index.year)):
        rows = past[past.index.year == year]
        pd.DataFrame({"time": rows.index.strftime("%Y-%m-%dT%H:%MZ"), "celsius": rows.to_numpy()}).to_csv(
            DATA / f"temperature-{year}.csv", index=False, lineterminator="\n"
        )
    return past


def fetch_forecasts(first, last):
    """Hourly temperature as forecast 1 to 7 days ahead, for forecasts made from `first` to `last`."""
    names = [f"temperature_2m_previous_day{i}" for i in LEADS]
    table = fetch(FORECASTS, first - pd.Timedelta(days=BIAS_DAYS + 1), last + pd.Timedelta(days=8), names)
    return table.set_axis(list(LEADS), axis=1)


def known_at(made, past, forecasts):
    """Past temperatures up to `made`, then the forecast of that time for the next 7 days."""
    hour = made.floor("h")
    seen = past.loc[:hour]
    recent = seen.loc[hour - pd.Timedelta(days=BIAS_DAYS) :]
    ahead = pd.date_range(hour + pd.Timedelta(hours=1), periods=7 * 24, freq="h")
    values = np.empty(len(ahead))
    for lead in LEADS:
        part = slice((lead - 1) * 24, lead * 24)
        # The forecast comes from another model than the past values: remove the usual difference.
        bias = (forecasts[lead].reindex(recent.index) - recent).mean()
        values[part] = forecasts[lead].reindex(ahead[part]).to_numpy() - bias
    if np.isnan(values).any() or seen.index[-1] < hour - pd.Timedelta(hours=3):
        raise ValueError(f"temperature is incomplete for {made}")
    return pd.concat([seen, pd.Series(values, index=ahead)])


def read_saved():
    return pd.read_csv(SAVED) if SAVED.exists() else pd.DataFrame(columns=["made", "kind", "target", "celsius"])


def save_forecasts(rows):
    """Keep the temperature forecasts that the models used: [made, kind, target, celsius]."""
    both = pd.concat([read_saved(), pd.DataFrame(rows, columns=["made", "kind", "target", "celsius"])])
    both = both.drop_duplicates(["made", "kind", "target"]).sort_values(["kind", "made", "target"])
    made = pd.to_datetime(both["made"], utc=True)
    both[made > made.max() - KEEP].to_csv(SAVED, index=False, lineterminator="\n", float_format="%.1f")
