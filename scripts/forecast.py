"""Forecast Swiss electricity load, log the forecast, and score earlier ones.

Three series are forecast from data/load-*.csv: hourly (next 3 days, MW),
daily (next 14 days, GWh) and weekly (next 8 weeks, GWh). Each gets a median and
an 80% range from a small pretrained model, plus a simple baseline to beat.

data/forecasts-YYYY.csv is an append-only log: a day's forecast is written once,
only for periods that have not started, and never changed afterwards.
The forecast itself starts right after the last known value. Its first periods have
often started already: they go to data/started.csv, are shown on the chart, and are
never scored.
If newer data arrives after that, the forecast is made again from it. This update goes to
data/update.csv, which only holds the newest one. The page shows it until the next logged
forecast; only the logged one is scored.
data/forecast.json is derived from the log and the load files for the web page.

Usage:
  forecast.py             forecast (again if newer data has arrived) and score
  forecast.py --backtest  test the same method on the past year, data/backtest.json
  forecast.py --replay    rebuild data/replayed.csv: what the same method would have
                          said on past mornings, for the slider. Never scored.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"
MODEL = "autogluon/chronos-2-small"
REVISION = "ddec01313e50b6bc58ebaa92ede81bc24a3d9f9a"
ZONE = "Europe/Zurich"
CONTEXT = 8192  # the most history the model reads
MAX_LAG = pd.Timedelta(days=5)
SCORE_DAYS = {"hourly": 90, "daily": 90, "weekly": 365}
# steps ahead; how many steps back the baseline looks; past periods on the chart;
# how many days back the slider goes
KINDS = {
    "hourly": {"steps": 72, "season": 168, "show": 96, "slider": 90},
    "daily": {"steps": 14, "season": 7, "show": 42, "slider": 90},
    "weekly": {"steps": 8, "season": 52, "show": 26, "slider": 364},
}
COLUMNS = ["made", "kind", "target", "p10", "p50", "p90", "baseline"]
OFFICIAL = DATA / "official-daily.csv"
# Our daily total is replaced when it is this far from the official one: hours were faulty.
MAX_DIFFERENCE = 0.02
STARTED = DATA / "started.csv"
STARTED_COLUMNS = ["made", "kind", "model", "target", "p10", "p50", "p90"]
UPDATE = DATA / "update.csv"  # same columns


def load_series():
    """Return {kind: series}; NaN where data is missing or a period is incomplete."""
    files = sorted(DATA.glob("load-*.csv"))
    raw = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    hourly = pd.Series(raw["mw"].to_numpy(float), index=pd.to_datetime(raw["time"], utc=True))
    hourly = hourly.sort_index().asfreq("h")
    # The source sometimes skips an hour; bridge up to six so the day still counts.
    # The hourly series keeps the hole: a guessed hour must not score a forecast.
    local = fill_short_gaps(hourly).tz_convert(ZONE)
    day = local.index.tz_localize(None).normalize()
    daily = local.groupby(day).agg(lambda v: v.sum(skipna=False)) / 1000
    # Hours the day should have: 23 or 25 when the clock changes.
    starts = daily.index.tz_localize(ZONE)
    ends = (daily.index + pd.Timedelta(days=1)).tz_localize(ZONE)
    expected = (ends - starts) / pd.Timedelta(hours=1)
    daily[local.groupby(day).size().to_numpy() != expected.to_numpy()] = np.nan
    daily = with_official(daily.asfreq("D"), read_official())
    monday = daily.index - pd.to_timedelta(daily.index.day_of_week, unit="D")
    groups = daily.groupby(monday)
    weekly = groups.agg(lambda v: v.sum(skipna=False))
    weekly[groups.size() != 7] = np.nan
    weekly = weekly.asfreq("7D")
    return {"hourly": hourly, "daily": daily, "weekly": weekly}


def read_official():
    if not OFFICIAL.exists():
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    raw = pd.read_csv(OFFICIAL, parse_dates=["date"])
    return pd.Series(raw["gwh"].to_numpy(float), index=raw["date"])


def with_official(daily, official):
    """Use the official total for days that are missing, or clearly different, in our data."""
    if official.empty:
        return daily
    last = max(daily.index[-1], official.index[-1])
    daily = daily.reindex(pd.date_range(daily.index[0], last, freq="D"))
    official = official.reindex(daily.index)
    wrong = daily.isna() | ((daily / official - 1).abs() > MAX_DIFFERENCE)
    return daily.mask(wrong & official.notna(), official)


def fill_short_gaps(series, longest=6):
    missing = series.isna()
    length = missing.groupby((~missing).cumsum()).transform("sum")
    filled = series.interpolate(limit_area="inside")
    return series.where(~missing | (length > longest), filled)


def history(series):
    """Drop the unfinished tail and fill gaps, so that the model sees no holes."""
    return series.loc[: series.last_valid_index()].interpolate().bfill()


def load_model():
    import torch
    from chronos import BaseChronosPipeline

    torch.manual_seed(0)
    return BaseChronosPipeline.from_pretrained(MODEL, revision=REVISION, device_map="cpu")


def predict(model, contexts, steps):
    """Return an array (series, steps, [p10, p50, p90])."""
    import torch

    inputs = [torch.tensor(c[-CONTEXT:], dtype=torch.float32) for c in contexts]
    quantiles, _ = model.predict_quantiles(
        inputs, prediction_length=steps, quantile_levels=[0.1, 0.5, 0.9]
    )
    # Load cannot be negative, whatever the model makes of odd input.
    return np.stack([np.sort(np.asarray(q).reshape(steps, 3), axis=1).clip(min=0) for q in quantiles])


def baseline(values, steps, season):
    """Repeat the last season: last week, or for weeks the same week last year."""
    return np.array([values[len(values) - season + h % season] for h in range(steps)])


def label(kind, moment):
    return moment.strftime("%Y-%m-%dT%H:%MZ" if kind == "hourly" else "%Y-%m-%d")


def read_log():
    files = sorted(DATA.glob("forecasts-*.csv"))
    if not files:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat([pd.read_csv(f) for f in files], ignore_index=True)


def read_started():
    return pd.read_csv(STARTED) if STARTED.exists() else pd.DataFrame(columns=STARTED_COLUMNS)


def save_started(rows):
    """Add forecasts of periods that had started when they were made. Nothing saved is changed."""
    key = ["made", "kind", "model", "target"]
    known = set(read_started()[key].itertuples(index=False, name=None))
    new = rows[[k not in known for k in rows[key].itertuples(index=False, name=None)]]
    if len(new):
        new[STARTED_COLUMNS].to_csv(
            STARTED, mode="a", header=not STARTED.exists(), index=False, lineterminator="\n"
        )


def read_update():
    return pd.read_csv(UPDATE) if UPDATE.exists() else pd.DataFrame(columns=STARTED_COLUMNS)


def save_update(rows):
    """Replace the updated forecasts of the kinds and models in `rows`."""
    old = read_update()
    replaced = set(zip(rows["kind"], rows["model"]))
    old = old[[pair not in replaced for pair in zip(old["kind"], old["model"])]]
    both = pd.concat([old.astype(str), rows[STARTED_COLUMNS].astype(str)])
    both.to_csv(UPDATE, index=False, lineterminator="\n")


def newest_start(kind, log):
    """The first period of the newest forecast: data from there on was not known to it."""
    made = pd.concat([d[d["kind"] == kind][["made", "target"]] for d in (log, read_started(), read_update())])
    return made[made["made"] == made["made"].max()]["target"].min()


def horizon(kind, past, now):
    """Return the periods after the known data, and how many of them have started by `now`."""
    clock = now if kind == "hourly" else now.tz_convert(ZONE).tz_localize(None)
    step = past.index.freq
    targets = pd.date_range(past.index[-1] + step, periods=KINDS[kind]["steps"] + 200, freq=step)
    return targets, int((targets <= clock).sum())


def forecast_rows(model, kind, past, now):
    """Forecast one series from its last value on: log rows, and rows of periods already started."""
    spec = KINDS[kind]
    targets, skip = horizon(kind, past, now)
    steps = skip + spec["steps"]
    values = past.to_numpy()
    bands = predict(model, [values], steps)[0]
    base = baseline(values, steps, spec["season"])
    rows = []
    for h in range(steps):
        numbers = [f"{v:.0f}" if kind == "hourly" else f"{v:.1f}" for v in (*bands[h], base[h])]
        rows.append([now.strftime("%Y-%m-%dT%H:%MZ"), kind, label(kind, targets[h]), *numbers])
    return rows[skip:], rows[:skip]


def make_forecasts(series, now):
    log = read_log()
    local_now = now.tz_convert(ZONE).tz_localize(None)
    model, rows, started, updates, stale = None, [], [], [], []
    for kind in KINDS:
        past = history(series[kind])
        clock = now if kind == "hourly" else local_now
        step = past.index.freq
        # The current week is always unfinished, so weekly data may lag by one more week.
        allowed = MAX_LAG + pd.Timedelta(days=7 if kind == "weekly" else 0)
        if clock - (past.index[-1] + step) > allowed:
            print(f"::warning::{kind}: data ends at {past.index[-1]}, too old to forecast from")
            stale.append(kind)
            continue
        previous = log[log["kind"] == kind]["made"]
        if kind == "weekly":
            week = local_now.normalize() - pd.Timedelta(days=local_now.weekday())
            done = (pd.to_datetime(previous, utc=True).dt.tz_convert(ZONE).dt.tz_localize(None) >= week).any()
        else:
            done = previous.str.startswith(now.strftime("%Y-%m-%d")).any()
        if done and label(kind, past.index[-1]) < newest_start(kind, log):
            print(f"{kind}: already forecast, no newer data")
            continue
        model = model or load_model()
        new, begun = forecast_rows(model, kind, past, now)
        if done:
            updates += begun + new
            print(f"{kind}: updated with data to {label(kind, past.index[-1])}, not scored")
            continue
        rows += new
        started += begun
        print(f"{kind}: {len(new)} steps from {new[0][2]}")
    if rows:
        path = DATA / f"forecasts-{now.year}.csv"
        pd.DataFrame(rows, columns=COLUMNS).to_csv(
            path, mode="a", header=not path.exists(), index=False, lineterminator="\n"
        )
        save_started(pd.DataFrame(started, columns=COLUMNS).assign(model="chronos"))
    if updates:
        save_update(pd.DataFrame(updates, columns=COLUMNS).assign(model="chronos"))
    return stale


def known_until(kind, now):
    """The last period whose data would normally have arrived by `now`."""
    today = now.tz_convert(ZONE).tz_localize(None).normalize()
    return {
        "hourly": now.floor("h") - pd.Timedelta(hours=5),
        "daily": today - pd.Timedelta(days=1),
        "weekly": today - pd.Timedelta(days=today.day_of_week + 7),
    }[kind]


def replay(series):
    """Repeat past mornings with only the data that had arrived by then."""
    model = load_model()
    last = series["hourly"].last_valid_index().normalize()
    rows, started = [], []
    for kind, spec in KINDS.items():
        for day in pd.date_range(last - pd.Timedelta(days=spec["slider"]), last, freq="D"):
            now = day + pd.Timedelta(hours=4, minutes=43)  # the scheduled time
            today = now.tz_convert(ZONE).tz_localize(None).normalize()
            if kind == "weekly" and today.day_of_week != 0:
                continue
            past = history(series[kind].loc[: known_until(kind, now)])
            new, begun = forecast_rows(model, kind, past, now)
            rows += new
            started += begun
    pd.DataFrame(rows, columns=COLUMNS).to_csv(DATA / "replayed.csv", index=False, lineterminator="\n")
    save_started(pd.DataFrame(started, columns=COLUMNS).assign(model="chronos"))
    print(f"{len(rows)} replayed steps")


def recent_origins(kind, saved, replayed, model="chronos"):
    """The forecasts the slider can go back to, oldest first."""
    spec, digits = KINDS[kind], 0 if kind == "hourly" else 1
    # A forecast that was really saved replaces the replay of the same day.
    replayed = replayed[~replayed["made"].str[:10].isin(saved["made"].str[:10])]
    both = pd.concat([replayed.assign(saved=False), saved.assign(saved=True)])
    if both.empty:  # a model that has just joined
        return []
    newest = pd.Timestamp(both["made"].max())
    oldest = (newest - pd.Timedelta(days=spec["slider"])).strftime("%Y-%m-%d")
    started = read_started()
    started = started[(started["kind"] == kind) & (started["model"] == model)]
    started = dict(list(started.groupby("made")))
    origins = []
    for made, rows in both[both["made"] >= oldest].groupby("made"):
        rows = rows.sort_values("target")
        saved_now = bool(rows["saved"].iloc[0])
        begun = started.get(made)
        if begun is not None:
            rows = pd.concat([begun.sort_values("target"), rows])
        origins.append({
            "made": made,
            "saved": saved_now,
            "started": 0 if begun is None else len(begun),  # leading periods that are not scored
            "start": rows["target"].iloc[0],
            **bands_of(rows, digits),
        })
    update = read_update()
    update = update[(update["kind"] == kind) & (update["model"] == model)].sort_values("target")
    if len(update) and update["made"].iloc[0] > origins[-1]["made"]:
        made = pd.Timestamp(update["made"].iloc[0])
        moment = label(kind, made if kind == "hourly" else made.tz_convert(ZONE))
        origins.append({
            "made": update["made"].iloc[0],
            "saved": True,
            "update": True,
            "started": int((update["target"] <= moment).sum()),
            "start": update["target"].iloc[0],
            **bands_of(update, digits),
        })
    return origins


def bands_of(rows, digits):
    return {q: [round(v, digits) for v in rows[q].astype(float)] for q in ("p10", "p50", "p90")}


def slider_data(kind, series, saved):
    """Everything the chart needs to show any recent forecast against what happened."""
    spec, digits = KINDS[kind], 0 if kind == "hourly" else 1
    path = DATA / "replayed.csv"
    replayed = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=COLUMNS)
    origins = recent_origins(kind, saved, replayed[replayed["kind"] == kind])
    first = pd.Timestamp(origins[0]["start"]) - spec["show"] * series.index.freq
    actual = series.loc[first : series.last_valid_index()]
    return {
        "actual": {
            "start": label(kind, actual.index[0]),
            "values": [None if np.isnan(v) else round(v, digits) for v in actual],
        },
        "origins": origins,
    }


def summarise(actual, low, mid, high, base):
    error = float(np.mean(np.abs(mid - actual) / actual) * 100)
    base_error = float(np.mean(np.abs(base - actual) / actual) * 100)
    inside = float(np.mean((actual >= low) & (actual <= high)) * 100)
    return {
        "checked": int(len(actual)),
        "error": round(error, 1),
        "baseline_error": round(base_error, 1),
        "inside": round(inside),
    }


def write_page_data(series):
    log = read_log()
    page = {"model": MODEL}
    for kind in KINDS:
        actual = series[kind].dropna()
        known = {label(kind, t): v for t, v in actual.items()}
        rows = log[log["kind"] == kind].sort_values("made")
        since = label(kind, actual.index[-1] - pd.Timedelta(days=SCORE_DAYS[kind]))
        scored = rows[rows["target"].isin(known) & (rows["target"] > since)]
        page[kind] = {
            **slider_data(kind, series[kind], rows),
            "score": summarise(
                scored["target"].map(known).to_numpy(float),
                *(scored[c].to_numpy(float) for c in ["p10", "p50", "p90", "baseline"]),
            ) if len(scored) else None,
        }
    (DATA / "forecast.json").write_text(json.dumps(page, separators=(",", ":")) + "\n")


def backtest(series):
    model = load_model()
    result = {}
    for kind, spec in KINDS.items():
        past = history(series[kind])
        values, steps = past.to_numpy(), spec["steps"]
        year = {"hourly": 8760, "daily": 365, "weekly": 52}[kind]
        gap = {"hourly": 24 * 7 + 5, "daily": 8, "weekly": 1}[kind]
        origins = range(len(values) - steps, len(values) - year, -gap)
        bands = np.concatenate([predict(model, [values[:o]], steps) for o in origins])
        base = np.stack([baseline(values[:o], steps, spec["season"]) for o in origins])
        actual = np.stack([values[o : o + steps] for o in origins])
        result[kind] = summarise(actual.ravel(), *(bands[..., q].ravel() for q in range(3)), base.ravel())
        print(kind, result[kind], flush=True)
    result["until"] = label("daily", history(series["daily"]).index[-1])
    (DATA / "backtest.json").write_text(json.dumps(result) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backtest", action="store_true")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    series = load_series()
    if args.replay:
        replay(series)
        write_page_data(series)
        return
    if args.backtest:
        backtest(series)
        return
    stale = make_forecasts(series, pd.Timestamp.now(tz="UTC"))
    write_page_data(series)
    if "hourly" in stale:  # the source has stopped, not just skipped some hours
        raise SystemExit("No recent load data")


if __name__ == "__main__":
    main()
