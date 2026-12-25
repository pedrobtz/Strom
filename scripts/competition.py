"""Enter other models against the live forecast, and rank them all in public.

Run right after forecast.py. The R models (competition.R) forecast the same periods
from the same data as the live model, and join it in an append-only log,
data/competition-YYYY.csv. If they miss their turn they miss that day: a forecast
made later would have seen more data. data/leaderboard.json and
data/entries.json are derived for the page.

Usage:
  competition.py           enter today's forecasts and update the ranking
  competition.py --test    run every model once, save nothing
  competition.py --replay  add missing past days to data/competition-replayed.csv.gz: the
                           same models on the days the live model has a forecast for but
                           the competition does not. Ranked separately. Delete the file
                           first to rebuild it.
"""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

import forecast
from forecast import DATA, history, horizon, label

ROOT = DATA.parent
KINDS = ["hourly", "daily"]
# Raise a version when a model changes: it then starts a new record.
VERSIONS = {"chronos": 1, "gam": 1, "lightgbm": 1, "average": 1, "naive": 1}
AVERAGED = ["chronos", "gam", "lightgbm"]
SAME_RUN = pd.Timedelta(minutes=30)
COLUMNS = ["made", "kind", "model", "version", "target", "p10", "p50", "p90"]
BANDS = ["p10", "p50", "p90"]
REPLAYED = DATA / "competition-replayed.csv.gz"
# Ranks are withheld until this many mornings have been scored.
MIN_MORNINGS = 28
# Neighbouring forecasts share days, so they are resampled in blocks of mornings.
BLOCK = {"hourly": 7, "daily": 14}


def run_r(series, turns, processes):
    """Run the R entrants for each (kind, made, n known values)."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        jobs, targets = [], {}
        for i, (kind, made, n) in enumerate(turns):
            moments, skip = horizon(kind, series[kind].iloc[:n], made)
            steps = skip + forecast.KINDS[kind]["steps"]
            jobs.append([i, kind, n, steps])
            targets[i] = [None if h < skip else label(kind, moments[h]) for h in range(steps)]
        pd.DataFrame(jobs, columns=["job", "kind", "n", "steps"]).to_csv(folder / "jobs.csv", index=False)
        for kind in {turn[0] for turn in turns}:
            known = series[kind]
            pd.DataFrame({"time": [label(kind, t) for t in known.index], "y": known.to_numpy()}).to_csv(
                folder / f"{kind}.csv", index=False
            )
        command = ["Rscript", "scripts/competition.R", str(folder)]
        running = [subprocess.Popen([*command, str(p), str(processes)], cwd=ROOT) for p in range(processes)]
        if any([process.wait() for process in running]):
            raise SystemExit("The R models failed")
        parts = sorted(folder.glob("out-*.csv"))
        if not parts:
            raise SystemExit("No R model produced a forecast")
        out = pd.concat([pd.read_csv(p) for p in parts], ignore_index=True)
    out["target"] = [targets[j][h - 1] for j, h in zip(out["job"], out["h"])]
    out["kind"] = [turns[j][0] for j in out["job"]]
    out["made"] = [turns[j][1].strftime("%Y-%m-%dT%H:%MZ") for j in out["job"]]
    return out.dropna(subset="target")


def complete(entries, live):
    """Add the live model and the average; return log rows."""
    chronos = live[live["kind"].isin(KINDS)].assign(model="chronos")
    both = pd.concat([entries, chronos])[["made", "kind", "model", "target", *BANDS]]
    both[BANDS] = both[BANDS].astype(float)
    group = both[both["model"].isin(AVERAGED)].groupby(["made", "kind", "target"])
    mean = group[BANDS].mean()[group.size() == len(AVERAGED)].reset_index().assign(model="average")
    both = pd.concat([both, mean], ignore_index=True)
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
    entries = run_r(series, turns, len(turns))
    live = pd.concat([
        log[(log["kind"] == kind) & (log["made"] == made.strftime("%Y-%m-%dT%H:%MZ"))] for kind, made, _ in turns
    ])
    rows = complete(entries, live)
    path = DATA / f"competition-{now.year}.csv"
    rows.to_csv(path, mode="a", header=not path.exists(), index=False, lineterminator="\n")
    print(rows.groupby(["kind", "model"]).size().to_string())


def replay(series, processes):
    replayed, log, entered = pd.read_csv(DATA / "replayed.csv"), forecast.read_log(), read_competition()
    log = log[~log["made"].str[:10].isin([*replayed["made"].str[:10], *entered["made"].str[:10]])]
    live = pd.concat([replayed, log])
    live = live[live["kind"].isin(KINDS)]
    old = pd.read_csv(REPLAYED) if REPLAYED.exists() else pd.DataFrame(columns=COLUMNS)
    known = set(zip(old["kind"], old["made"]))
    live = live[[turn not in known for turn in zip(live["kind"], live["made"])]]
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
    rows = complete(run_r(series, turns, min(processes, len(turns))), live)
    print(f"{len(turns)} forecasts replayed")
    if len(old):
        rows = pd.concat([pd.read_csv(REPLAYED, dtype=str), rows.astype(str)])
    # No timestamp in the archive, so an unchanged replay is an unchanged file.
    rows.to_csv(REPLAYED, index=False, lineterminator="\n", compression={"method": "gzip", "mtime": 0})


def pinball(actual, value, q):
    return np.maximum(q * (actual - value), (q - 1) * (actual - value))


def rank(rows, kind, actual):
    """Score all models on the periods that every one of them forecast."""
    rows = rows[(rows["kind"] == kind) & (rows["version"] == rows["model"].map(VERSIONS))]
    rows = rows.assign(actual=rows["target"].map(actual)).dropna(subset="actual")
    size = rows.groupby(["made", "target"])["model"].transform("nunique")
    rows = rows[size == len(VERSIONS)].copy()
    if rows.empty:
        return None
    rows[BANDS] = rows[BANDS].astype(float)
    a = rows["actual"]
    rows["loss"] = sum(pinball(a, rows[b], q) for b, q in zip(BANDS, (0.1, 0.5, 0.9))) / 3
    rows["error"] = (rows["p50"] - a).abs() / a * 100
    rows["inside"] = (a >= rows["p10"]) & (a <= rows["p90"])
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
        })
    return {
        "mornings": n,
        "from": loss.index[0][:10],
        "to": loss.index[-1][:10],
        "ranked": n >= MIN_MORNINGS,
        "table": table,
    }


def write_page_data(series):
    live = read_competition()
    live = live[live["version"] == live["model"].map(VERSIONS)]
    replayed = pd.read_csv(REPLAYED)
    # The live model's own forecasts are in forecast.json.
    entries = {
        kind: {
            model: forecast.recent_origins(
                kind, *(d[(d["kind"] == kind) & (d["model"] == model)] for d in (live, replayed))
            )
            for model in VERSIONS if model != "chronos"
        }
        for kind in KINDS
    }
    (DATA / "entries.json").write_text(json.dumps(entries, separators=(",", ":")) + "\n")
    board = {"needed": MIN_MORNINGS, "entered": {}, "live": {}, "simulated": {}}
    for kind in KINDS:
        actual = {label(kind, t): v for t, v in series[kind].dropna().items()}
        board["entered"][kind] = int(live[live["kind"] == kind]["made"].nunique())
        board["live"][kind] = rank(live, kind, actual)
        board["simulated"][kind] = rank(replayed, kind, actual)
    (DATA / "leaderboard.json").write_text(json.dumps(board, separators=(",", ":")) + "\n")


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
        ran = run_r(filled, turns, len(turns)).groupby(["kind", "model"]).size()
        print(ran.to_string())
        missing = {(k, m) for k in KINDS for m in VERSIONS if m not in ("chronos", "average")} - set(ran.index)
        if missing:
            raise SystemExit(f"Did not run: {sorted(missing)}")
        write_page_data(observed)
        return
    if args.replay:
        replay(filled, args.processes)
    else:
        enter(filled, now)
    write_page_data(observed)


if __name__ == "__main__":
    main()
