"""Enter other models against the live forecast, and rank them all in public.

Run right after forecast.py. The R models (competition.R) forecast the same periods
from the same data as the live model, as does Chronos with temperature, and join it in an append-only log,
data/competition-YYYY.csv. If they miss their turn they miss that day: a forecast
made later would have seen more data. When forecast.py updates its forecast with newer
data, they do so too, in data/update.csv: shown, never scored. data/leaderboard.json and
data/entries.json are derived for the page, and so is data/temperature.json.

Usage:
  competition.py           enter today's forecasts and update the ranking
  competition.py --test    run every model once, save nothing
  competition.py --replay  add missing past days to data/competition-replayed.csv.gz: the
                           same models on the days the live model has a forecast for but
                           the competition does not. They count in the ranking until live
                           days replace them. Delete the file first to rebuild it.
"""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

import forecast
import temperature
import transformer
from forecast import DATA, ZONE, history, horizon, label

ROOT = DATA.parent
KINDS = ["hourly", "daily"]
# Raise a version when a model changes, and those of its averages: it then starts a new
# record. Run --replay after that, to simulate its past days again.
# LightGBM: 2 knows bridge days, 3 has a wider range. Average with temperature: 3 has the
# Chronos that sees temperature, 4 also has the GAM with temperature for hourly, 5 also has
# the Transformer for daily. The monthly training of that one does not change its version.
VERSIONS = {
    "chronos": 1, "gam": 1, "lightgbm": 3, "average": 2, "naive": 1,
    "lightgbm_temperature": 3, "average_temperature": 5, "chronos_temperature": 1,
    "gam_temperature": 1, "transformer_temperature": 1,
}
AVERAGES = {
    "average": ["chronos", "gam", "lightgbm"],
    "average_temperature": ["chronos_temperature", "lightgbm_temperature", "gam_temperature", "transformer_temperature"],
}
# In the two-year test the GAM made the hourly average better, but not clearly the daily one.
LEFT_OUT = {("daily", "average_temperature"): ["gam_temperature"]}
# The Transformer was not good enough for hourly load.
ONLY = {"transformer_temperature": ["daily"]}
# LightGBM's own 80% range held only about 70% of the values. Both sides are made this much
# wider, which gave 80% on two years of forecasts before 20 September 2026. The averages use
# the original ranges: theirs are close to 80% already.
WIDER = {
    ("hourly", "lightgbm"): 1.30, ("hourly", "lightgbm_temperature"): 1.30,
    ("daily", "lightgbm"): 1.29, ("daily", "lightgbm_temperature"): 1.36,
}
# All that run here. The plain Chronos is the live model: forecast.py runs it.
ENTRANTS = [m for m in VERSIONS if m != "chronos" and m not in AVERAGES]
WITH_TEMPERATURE = ["lightgbm_temperature", "chronos_temperature", "gam_temperature", "transformer_temperature"]
IN_PYTHON = ["chronos_temperature", "transformer_temperature"]
SAME_RUN = pd.Timedelta(minutes=30)
COLUMNS = ["made", "kind", "model", "version", "target", "p10", "p50", "p90"]
BANDS = ["p10", "p50", "p90"]
REPLAYED = DATA / "competition-replayed.csv.gz"
REASONS = ["season", "calendar", "temperature", "recent"]
WHY = DATA / "why.json"
KEEP_WHY = pd.Timedelta(days=100)  # a little more than the slider shows
# Ranks are withheld until this many mornings have been scored.
MIN_MORNINGS = 28
RANKED_DAYS = 90  # the ranking looks this far back
# Neighbouring forecasts share days, so they are resampled in blocks of mornings.
BLOCK = {"hourly": 7, "daily": 14}
# A big change: these models together expect the load to differ from last week by at least
# this many percent. Known in advance, so it does not favour models that always predict
# drama. The cutoffs mark the top 20% in the two-year benchmark, and stay fixed.
EXPECTED_BY = ["chronos", "gam", "lightgbm"]
BIG_CHANGE = {"hourly": 8.5, "daily": 5.7}
MIN_BIG_DAYS = 28


def models_for(kind, models=VERSIONS):
    return [m for m in models if kind in ONLY.get(m, KINDS)]


def temperature_for(kind, made, index, steps, past, forecasts):
    """What was known about temperature at `made`, on the periods of one series."""
    hourly = temperature.known_at(made, past, forecasts)
    if kind == "hourly":
        wanted = pd.date_range(index[0], periods=len(index) + steps, freq="h")
        return hourly.reindex(wanted)
    local = hourly.tz_convert(ZONE)
    day = local.index.tz_localize(None).normalize()
    daily = local.groupby(day).mean()
    # The last day is only partly covered by the forecast.
    daily = daily[local.groupby(day).size() >= 23]
    return daily.reindex(pd.date_range(index[0], periods=len(index) + steps, freq="D"))


def temperature_rows(kind, made, ahead, started):
    """The part of the temperatures that was a forecast at `made`."""
    # The hour of `made` was measured; its day was only partly over.
    ahead = ahead.iloc[started if kind == "hourly" else max(started - 1, 0) :].dropna()
    return [[made.strftime("%Y-%m-%dT%H:%MZ"), kind, label(kind, t), round(v, 1)] for t, v in ahead.items()]


def widen(rows, back=False):
    """Make the ranges of the LightGBM models wider, or undo that."""
    factor = pd.Series([WIDER.get(pair, 1) for pair in zip(rows["kind"], rows["model"])], index=rows.index, dtype=float)
    factor = 1 / factor if back else factor
    return rows.assign(**{b: rows["p50"] + factor * (rows[b] - rows["p50"]) for b in ("p10", "p90")})


def chronos_with_temperature(pipeline, values, celsius, steps):
    """Return (steps, [p10, p50, p90]), as forecast.predict does, from load and temperature.

    `celsius` covers the known load and the steps ahead. Beyond the weather forecast it is
    the seasonal normal: the yearly pattern of the measured temperatures.
    """
    year = 2 * np.pi * celsius.index.day_of_year.to_numpy() / 365.25
    waves = np.column_stack([np.ones(len(year)), *(wave(i * year) for i in (1, 2, 3) for wave in (np.sin, np.cos))])
    celsius, n = celsius.to_numpy(float), len(values)
    seen = ~np.isnan(celsius[:n])
    normal = waves @ np.linalg.lstsq(waves[:n][seen], celsius[:n][seen], rcond=None)[0]
    celsius = np.where(np.isnan(celsius), normal, celsius).astype(np.float32)
    first = max(n - forecast.CONTEXT, 0)
    task = {
        "target": values.to_numpy(np.float32)[first:],
        "past_covariates": {"temperature": celsius[first:n]},
        "future_covariates": {"temperature": celsius[n:]},
    }
    quantiles, _ = pipeline.predict_quantiles([task], prediction_length=steps, quantile_levels=[0.1, 0.5, 0.9])
    return np.sort(np.asarray(quantiles[0]).reshape(steps, 3), axis=1).clip(min=0)


def run_entrants(series, turns, processes, models=ENTRANTS, keep=True):
    """Run the entrants for each (kind, made, n known values).

    Return their entries, and their forecasts of periods that had already started.
    The temperature forecasts they used are saved if `keep`.
    """
    models, used = list(models), []
    past, pipeline, ours = None, None, []
    if set(models) & set(WITH_TEMPERATURE):
        try:
            made = [turn[1] for turn in turns]
            past = temperature.update_past(pd.Timestamp.now(tz="UTC"))
            forecasts = temperature.fetch_forecasts(min(made), max(made))
        except Exception as error:  # the other models do not need it
            print(f"::warning::No temperature ({type(error).__name__}: {error}); those models sit out")
            models = [m for m in models if m not in WITH_TEMPERATURE]
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        jobs, targets = [], {}
        for i, (kind, made, n) in enumerate(turns):
            moments, skip = horizon(kind, series[kind].iloc[:n], made)
            steps = skip + forecast.KINDS[kind]["steps"]
            entered = models_for(kind, models)
            if set(entered) & set(WITH_TEMPERATURE):
                try:
                    known = temperature_for(kind, made, series[kind].index[:n], steps, past, forecasts)
                    known.round(3).to_csv(folder / f"temperature-{i}.csv", index=False, header=["celsius"], na_rep="NA")
                    used += temperature_rows(kind, made, known.iloc[n:], skip)
                except ValueError as error:
                    print(f"::warning::{error}; the temperature models sit out")
                    entered = [m for m in entered if m not in WITH_TEMPERATURE]
            for model in [m for m in IN_PYTHON if m in entered]:
                entered.remove(model)
                load = series[kind].iloc[:n]
                try:  # one failing model must not stop the others
                    if model == "chronos_temperature":
                        pipeline = pipeline or forecast.load_model()
                        bands = chronos_with_temperature(pipeline, load, known, steps)
                    else:
                        bands = transformer.predict(transformer.load_networks(load.index[-1]), load, known, steps)
                    ours.append(pd.DataFrame(bands, columns=BANDS).assign(job=i, model=model, h=range(1, steps + 1)))
                except Exception as error:
                    print(f"::warning::{model} ({kind}) failed: {type(error).__name__}: {error}")
            jobs.append([i, kind, n, steps, " ".join(entered)])
            targets[i] = [(label(kind, moments[h]), h < skip) for h in range(steps)]
        jobs = [job for job in jobs if job[-1]]  # some have no R model to run
        pd.DataFrame(jobs, columns=["job", "kind", "n", "steps", "models"]).to_csv(folder / "jobs.csv", index=False)
        for kind in {turn[0] for turn in turns}:
            known = series[kind]
            pd.DataFrame({"time": [label(kind, t) for t in known.index], "y": known.to_numpy()}).to_csv(
                folder / f"{kind}.csv", index=False
            )
        command = ["Rscript", "scripts/competition.R", str(folder)]
        needed = min(processes, len(jobs))
        running = [subprocess.Popen([*command, str(p), str(needed)], cwd=ROOT) for p in range(needed)]
        if any([process.wait() for process in running]):
            raise SystemExit("The R models failed")
        parts = sorted(folder.glob("out-*.csv"))
        if not parts and not ours:
            raise SystemExit("No model produced a forecast")
        out = pd.concat([*(pd.read_csv(p) for p in parts), *ours], ignore_index=True)
        why = [pd.read_csv(p) for p in sorted(folder.glob("why-*.csv"))]
    if keep and used:
        temperature.save_forecasts(used)
    out[["target", "started"]] = [targets[j][h - 1] for j, h in zip(out["job"], out["h"])]
    if keep and why:
        save_why(pd.concat(why, ignore_index=True).merge(out[["job", "model", "h", "p50"]]), turns, targets)
    out["kind"] = [turns[j][0] for j in out["job"]]
    out["made"] = [turns[j][1].strftime("%Y-%m-%dT%H:%MZ") for j in out["job"]]
    out = widen(out)
    started = out["started"].astype(bool)
    return out[~started], out[started]


def save_why(rows, turns, targets):
    """Keep why the LightGBM models forecast what they did, for the page.

    Per forecast: the mean load of the last week, and how far each group of inputs moves the
    forecast away from it, in MW or GWh. The parts add up to the forecast.
    """
    saved = json.loads(WHY.read_text()) if WHY.exists() else {}
    for (job, model), part in rows.groupby(["job", "model"]):
        kind, made, _ = turns[job]
        part = part.sort_values("h")
        level = part["level"].iloc[0]
        effects = part[REASONS].dropna(axis=1)
        # The model works in logarithms: share the difference in proportion to its effects.
        total = effects.sum(axis=1)
        effects = effects.mul(level * np.expm1(total) / total.where(total != 0, 1), axis=0)
        # Usually zero. It is not when the middle forecast had crossed an edge of the range.
        effects["recent"] += part["p50"] - level - effects.sum(axis=1)
        digits = 0 if kind == "hourly" else 1
        saved.setdefault(kind, {}).setdefault(model, {})[made.strftime("%Y-%m-%dT%H:%MZ")] = {
            "start": targets[job][0][0],
            "level": round(level, digits),
            **{name: [round(v, digits) for v in effects[name]] for name in effects},
        }
    for models in saved.values():
        newest = max(pd.Timestamp(made) for forecasts in models.values() for made in forecasts)
        for model, forecasts in models.items():
            models[model] = {m: w for m, w in sorted(forecasts.items()) if newest - pd.Timestamp(m) < KEEP_WHY}
    WHY.write_text(json.dumps(saved, separators=(",", ":")) + "\n")


def add_started(begun, replace=False):
    """Save what all models said about periods that had started. Shown, never scored.

    `replace` is for a replay: a changed model then also replaces its earlier version here.
    """
    if begun.empty:
        return
    saved = forecast.read_started()
    turns = set(zip(begun["kind"], begun["made"]))
    if replace:
        fresh = set(begun["model"])
        fresh |= {name for name, members in AVERAGES.items() if fresh & set(members)}
        text = pd.read_csv(forecast.STARTED, dtype=str)
        stale = text["model"].isin(fresh) & np.array([turn in turns for turn in zip(text["kind"], text["made"])])
        text[~stale].to_csv(forecast.STARTED, index=False, lineterminator="\n")
    saved = saved[[turn in turns for turn in zip(saved["kind"], saved["made"])]]
    ours = saved[saved["model"].isin(ENTRANTS) & ~saved["model"].isin(begun["model"])]
    forecast.save_started(complete(pd.concat([begun, ours]), saved[saved["model"] == "chronos"]))


def complete(entries, live):
    """Add the live model and the averages; return log rows."""
    chronos = live[live["kind"].isin(KINDS)].assign(model="chronos")
    both = pd.concat([entries, chronos])[["made", "kind", "model", "target", *BANDS]]
    both[BANDS] = both[BANDS].astype(float)
    means, original = [], widen(both, back=True)
    for name, members in AVERAGES.items():
        for kind in KINDS:
            used = [m for m in models_for(kind, members) if m not in LEFT_OUT.get((kind, name), [])]
            group = original[original["model"].isin(used) & (original["kind"] == kind)].groupby(["made", "kind", "target"])
            means.append(group[BANDS].mean()[group.size() == len(used)].reset_index().assign(model=name))
    both = pd.concat([both, *means], ignore_index=True)
    both["version"] = both["model"].map(VERSIONS)
    both["order"] = both["model"].map(list(VERSIONS).index)
    both = both.sort_values(["made", "kind", "order", "target"], ignore_index=True)
    digits = both["kind"].map({"hourly": 0, "daily": 1})
    for band in BANDS:
        both[band] = [f"{v:.{d}f}" for v, d in zip(both[band], digits)]
    return both[COLUMNS]


def read_competition():
    files = sorted(DATA.glob("competition-2*.csv"))
    if not files:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat([pd.read_csv(f) for f in files], ignore_index=True)


def current(rows):
    """Leave out what earlier versions of a model said."""
    return rows[rows["version"].astype(int) == rows["model"].map(VERSIONS)]


def enter(series, now):
    log, done = forecast.read_log(), read_competition()
    turns = []
    for kind in KINDS:
        made = log[log["kind"] == kind]["made"].max()
        if pd.isna(made) or now - pd.Timestamp(made) > SAME_RUN:
            print(f"{kind}: no live forecast in this run, nothing to enter")
        elif ((done["kind"] == kind) & (done["made"] == made)).any():
            print(f"{kind}: already entered, left unchanged")
        else:
            turns.append((kind, pd.Timestamp(made), len(series[kind])))
    if not turns:
        return
    entries, begun = run_entrants(series, turns, len(turns))
    live = pd.concat([
        log[(log["kind"] == kind) & (log["made"] == made.strftime("%Y-%m-%dT%H:%MZ"))] for kind, made, _ in turns
    ])
    rows = complete(entries, live)
    path = DATA / f"competition-{now.year}.csv"
    rows.to_csv(path, mode="a", header=not path.exists(), index=False, lineterminator="\n")
    add_started(begun)
    print(rows.groupby(["kind", "model"]).size().to_string())


def enter_update(series, now):
    """Follow the live model when it has made its forecast again from newer data."""
    update = forecast.read_update()
    turns = []
    for kind in KINDS:
        mine = update[update["kind"] == kind]
        made = mine[mine["model"] == "chronos"]["made"].max()
        if pd.isna(made) or now - pd.Timestamp(made) > SAME_RUN:
            continue
        if not (mine[mine["model"] != "chronos"]["made"] == made).any():
            turns.append((kind, pd.Timestamp(made), len(series[kind])))
    if not turns:
        return
    entries, begun = run_entrants(series, turns, len(turns))
    kinds = [turn[0] for turn in turns]
    live = update[(update["model"] == "chronos") & update["kind"].isin(kinds)]
    forecast.save_update(complete(pd.concat([entries, begun]), live))
    print(f"Updated with newer data, not scored: {', '.join(kinds)}")


def everyone(rows):
    """How many models there are for the kind of each row."""
    return rows["kind"].map({kind: len(models_for(kind)) for kind in KINDS})


def replay(series, processes):
    replayed, log, entered = pd.read_csv(DATA / "replayed.csv"), forecast.read_log(), current(read_competition())
    # A live day counts only if all models of today entered it. Otherwise it is simulated.
    entered = entered[entered.groupby(["kind", "made"])["model"].transform("nunique") == everyone(entered)]
    log = log[~log["made"].str[:10].isin([*replayed["made"].str[:10], *entered["made"].str[:10]])]
    live = pd.concat([replayed, log])
    live = live[live["kind"].isin(KINDS)]
    old = current(pd.read_csv(REPLAYED, dtype=str)) if REPLAYED.exists() else pd.DataFrame(columns=COLUMNS)
    # Run only what is missing, so that a new model can join without repeating the others.
    known = set(zip(old["kind"], old["made"], old["model"]))
    pairs = live[["kind", "made"]].drop_duplicates()
    missing = [m for m in ENTRANTS if any(
        (k, t, m) not in known for k, t in pairs.itertuples(index=False) if m in models_for(k)
    )]
    wanted = [*missing, *AVERAGES]  # an average can be new without a new model for that kind
    live = live[[any((k, t, m) not in known for m in models_for(k, wanted)) for k, t in zip(live["kind"], live["made"])]]
    if live.empty:
        print("No missing days")
        return
    turns = []
    for kind, made in live[["kind", "made"]].drop_duplicates().itertuples(index=False):
        now = pd.Timestamp(made)
        past = series[kind].loc[: forecast.known_until(kind, now)]
        targets, skip = horizon(kind, past, now)
        first = live[(live["kind"] == kind) & (live["made"] == made)]["target"].min()
        assert label(kind, targets[skip]) == first, (kind, made)
        turns.append((kind, now, len(past)))
    fresh, begun = run_entrants(series, turns, min(processes, len(turns)), missing)
    add_started(begun, replace=True)
    before = old[old["model"].isin(ENTRANTS) & ~old["model"].isin(missing)]
    before = before[[pair in {(k, t.strftime("%Y-%m-%dT%H:%MZ")) for k, t, _ in turns}
                     for pair in zip(before["kind"], before["made"])]]
    rows = complete(pd.concat([fresh, before]), live)
    rows = rows[[key not in known for key in zip(rows["kind"], rows["made"], rows["model"])]]
    print(f"{len(turns)} forecasts replayed")
    if len(old):
        rows = pd.concat([old, rows.astype(str)])
    # No timestamp in the archive, so an unchanged replay is an unchanged file.
    rows.to_csv(REPLAYED, index=False, lineterminator="\n", compression={"method": "gzip", "mtime": 0})


def pinball(actual, value, q):
    return np.maximum(q * (actual - value), (q - 1) * (actual - value))


def forecast_day(kind, target):
    """The Swiss day a period belongs to."""
    return pd.Timestamp(target).tz_convert(ZONE).date() if kind == "hourly" else target


def combine(live, replayed):
    """Live days, and simulated ones where there is no live day with all models."""
    day = [live["kind"], live["made"].str[:10]]
    full = live[live.groupby(day)["model"].transform("nunique") == everyone(live)]
    days = set(zip(full["kind"], full["made"].str[:10]))
    rest = replayed[[pair not in days for pair in zip(replayed["kind"], replayed["made"].str[:10])]]
    return pd.concat([rest.assign(live=False), full.assign(live=True)], ignore_index=True)


def rank(rows, kind, actual):
    """Score all models on the periods that every one of them forecast, in the last 90 days."""
    rows = rows[(rows["kind"] == kind) & (rows["version"] == rows["model"].map(VERSIONS))]
    rows = rows.assign(actual=rows["target"].map(actual)).dropna(subset="actual")
    size = rows.groupby(["made", "target"])["model"].transform("nunique")
    rows = rows[size == len(models_for(kind))].copy()
    if rows.empty:
        return None
    made = pd.to_datetime(rows["made"].str[:10])
    rows = rows[made > made.max() - pd.Timedelta(days=RANKED_DAYS)].copy()
    rows[BANDS] = rows[BANDS].astype(float)
    a = rows["actual"]
    rows["loss"] = sum(pinball(a, rows[b], q) for b, q in zip(BANDS, (0.1, 0.5, 0.9))) / 3
    rows["error"] = (rows["p50"] - a).abs() / a * 100
    rows["inside"] = (a >= rows["p10"]) & (a <= rows["p90"])
    middle = rows.pivot_table(index=["made", "target"], columns="model", values="p50")
    change = (middle[EXPECTED_BY].mean(axis=1) / middle["naive"] - 1).abs() * 100
    big = change.index[change >= BIG_CHANGE[kind]]
    big_loss = rows.set_index(["made", "target"]).loc[big].groupby("model")["loss"].sum()
    big_days = len({forecast_day(kind, target) for target in big.get_level_values("target")})
    loss = rows.pivot_table(index="made", columns="model", values="loss", aggfunc="sum").sort_index()
    total = loss.sum()
    order = total.sort_values(kind="stable").index
    n = len(loss)
    # Is the gap to the leader more than luck? Resample whole blocks of mornings.
    rng = np.random.default_rng(0)
    block = BLOCK[kind]
    starts = rng.integers(0, n, (2000, int(np.ceil(n / block))))
    picks = ((starts[..., None] + np.arange(block)) % n).reshape(2000, -1)
    table = []
    for model in order:
        mine = rows[rows["model"] == model]
        gap = loss[model].to_numpy() - loss[order[0]].to_numpy()
        clear = bool(np.quantile(gap[picks].sum(axis=1), 0.05) > 0)
        table.append({
            "model": model,
            "error": round(float(mine["error"].mean()), 1),
            "score": round(float(total[model] / mine["actual"].sum() * 100), 2),
            "gain": round(float(1 - total[model] / total["naive"]) * 100),
            "inside": round(float(mine["inside"].mean()) * 100),
            "behind": clear,
            # Extra information, not part of the ranking. Empty until there are enough cases.
            "big": round(float(1 - big_loss[model] / big_loss["naive"]) * 100) if big_days >= MIN_BIG_DAYS else None,
        })
    return {
        "mornings": n,
        "live": int(rows[rows["live"]]["made"].nunique()),
        "from": loss.index[0][:10],
        "to": loss.index[-1][:10],
        "ranked": n >= MIN_MORNINGS,
        "big_days": big_days,
        "table": table,
    }


def write_page_data(series):
    live = current(read_competition())
    replayed = pd.read_csv(REPLAYED)
    # The live model's own forecasts are in forecast.json.
    entries = {
        kind: {
            model: forecast.recent_origins(
                kind, *(d[(d["kind"] == kind) & (d["model"] == model)] for d in (live, replayed)), model
            )
            for model in models_for(kind) if model != "chronos"
        }
        for kind in KINDS
    }
    (DATA / "entries.json").write_text(json.dumps(entries, separators=(",", ":")) + "\n")
    board = {"needed": MIN_MORNINGS, "needed_big": MIN_BIG_DAYS, "big_change": BIG_CHANGE, "ranking": {}}
    both = combine(live, replayed)
    for kind in KINDS:
        actual = {label(kind, t): v for t, v in series[kind].dropna().items()}
        board["ranking"][kind] = rank(both, kind, actual)
    (DATA / "leaderboard.json").write_text(json.dumps(board, separators=(",", ":")) + "\n")


def write_temperature():
    """Measured temperature for the periods on the charts, and what the models expected."""
    hourly = temperature.read_past()
    if hourly.empty:
        return
    local = hourly.tz_convert(ZONE)
    day = local.index.tz_localize(None).normalize()
    daily = local.groupby(day).mean()[local.groupby(day).size() >= 23].asfreq("D")
    monday = daily.index - pd.to_timedelta(daily.index.day_of_week, unit="D")
    weekly = daily.groupby(monday).mean()[daily.groupby(monday).count() == 7].asfreq("7D")
    shown = json.loads((DATA / "forecast.json").read_text())
    saved = temperature.read_saved()
    page = {}
    for kind, series in {"hourly": hourly.asfreq("h"), "daily": daily, "weekly": weekly}.items():
        series = series.loc[pd.Timestamp(shown[kind]["actual"]["start"]) :]
        page[kind] = {
            "actual": {
                "start": label(kind, series.index[0]),
                "values": [None if np.isnan(v) else round(v, 1) for v in series],
            },
            "forecasts": {
                made: {"start": rows["target"].iloc[0], "values": rows["celsius"].tolist()}
                for made, rows in saved[saved["kind"] == kind].groupby("made")
            },
        }
    (DATA / "temperature.json").write_text(json.dumps(page, separators=(",", ":")) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--processes", type=int, default=4)
    args = parser.parse_args()
    observed = forecast.load_series()
    filled = {kind: history(observed[kind]) for kind in KINDS}
    now = pd.Timestamp.now(tz="UTC")
    if args.test:
        turns = [(kind, now, len(filled[kind])) for kind in KINDS]
        ran = run_entrants(filled, turns, len(turns), keep=False)[0].groupby(["kind", "model"]).size()
        print(ran.to_string())
        missing = {(k, m) for k in KINDS for m in models_for(k, ENTRANTS)} - set(ran.index)
        if missing:
            raise SystemExit(f"Did not run: {sorted(missing)}")
        write_page_data(observed)
        write_temperature()
        return
    if args.replay:
        replay(filled, args.processes)
    else:
        enter(filled, now)
        enter_update(filled, now)
    write_page_data(observed)
    write_temperature()


if __name__ == "__main__":
    main()
