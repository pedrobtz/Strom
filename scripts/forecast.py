"""Forecast Swiss electricity load, log the forecast, and score earlier ones.

Three series are forecast from data/load-*.csv: hourly (next 3 days, MW),
daily (next 14 days, GWh) and weekly (next 8 weeks, GWh). Each gets a median and
an 80% range from a small pretrained model, plus a simple baseline to beat.

data/forecasts-YYYY.csv is an append-only log: a day's forecast is written once,
only for periods that have not started, and never changed afterwards.
data/forecast.json is derived from the log and the load files for the web page.

Usage:
  forecast.py             forecast (once per day) and score
  forecast.py --backtest  test the same method on the past year, data/backtest.json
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
# steps ahead; how many steps back the baseline looks; past periods on the chart
KINDS = {
    "hourly": {"steps": 72, "season": 168, "show": 96},
    "daily": {"steps": 14, "season": 7, "show": 42},
    "weekly": {"steps": 8, "season": 52, "show": 26},
}
COLUMNS = ["made", "kind", "target", "p10", "p50", "p90", "baseline"]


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
    daily = daily.asfreq("D")
    monday = daily.index - pd.to_timedelta(daily.index.day_of_week, unit="D")
    groups = daily.groupby(monday)
    weekly = groups.agg(lambda v: v.sum(skipna=False))
    weekly[groups.size() != 7] = np.nan
    weekly = weekly.asfreq("7D")
    return {"hourly": hourly, "daily": daily, "weekly": weekly}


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
    return np.stack([np.sort(np.asarray(q).reshape(steps, 3), axis=1) for q in quantiles])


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


def make_forecasts(series, now):
    log = read_log()
    made = now.strftime("%Y-%m-%dT%H:%MZ")
    local_now = now.tz_convert(ZONE).tz_localize(None)
    model, rows, stale = None, [], []
    for kind, spec in KINDS.items():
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
        if done:
            print(f"{kind}: already forecast, left unchanged")
            continue
        targets = pd.date_range(past.index[-1] + step, periods=spec["steps"] + 200, freq=step)
        skip = int((targets <= clock).sum())
        steps = skip + spec["steps"]
        model = model or load_model()
        values = past.to_numpy()
        bands = predict(model, [values], steps)[0]
        base = baseline(values, steps, spec["season"])
        for h in range(skip, steps):
            low, mid, high = bands[h]
            numbers = [f"{v:.0f}" if kind == "hourly" else f"{v:.1f}" for v in (low, mid, high, base[h])]
            rows.append([made, kind, label(kind, targets[h]), *numbers])
        print(f"{kind}: {spec['steps']} steps from {label(kind, targets[skip])}")
    if rows:
        path = DATA / f"forecasts-{now.year}.csv"
        pd.DataFrame(rows, columns=COLUMNS).to_csv(
            path, mode="a", header=not path.exists(), index=False, lineterminator="\n"
        )
    return stale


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
    for kind, spec in KINDS.items():
        actual = series[kind].dropna()
        known = {label(kind, t): v for t, v in actual.items()}
        rows = log[log["kind"] == kind].sort_values("made")
        latest = rows[rows["made"] == rows["made"].max()]
        since = label(kind, actual.index[-1] - pd.Timedelta(days=SCORE_DAYS[kind]))
        scored = rows[rows["target"].isin(known) & (rows["target"] > since)]
        # For the chart: the last forecast made before each past period.
        final = scored.drop_duplicates("target", keep="last").sort_values("target").tail(spec["show"])
        # Ahead: the newest forecast, plus an earlier one for the period now under way.
        ahead = rows[rows["target"] > label(kind, actual.index[-1])]
        ahead = ahead.drop_duplicates("target", keep="last").sort_values("target")
        columns = ["target", "p10", "p50", "p90"]
        digits = 0 if kind == "hourly" else 1
        page[kind] = {
            "made": latest["made"].max() if len(latest) else None,
            "actual": [[label(kind, t), round(v, digits)] for t, v in actual.tail(spec["show"]).items()],
            "past": final[columns].values.tolist(),
            "forecast": ahead[columns].values.tolist(),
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
    args = parser.parse_args()
    series = load_series()
    if args.backtest:
        backtest(series)
        return
    stale = make_forecasts(series, pd.Timestamp.now(tz="UTC"))
    write_page_data(series)
    if "hourly" in stale:  # the source has stopped, not just skipped some hours
        raise SystemExit("No recent load data")


if __name__ == "__main__":
    main()
