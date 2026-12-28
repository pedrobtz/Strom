"""Prepare the series and test points for the benchmark, and run the foundation model.

Uses the same data preparation and model as the live forecast (scripts/forecast.py).
Run this before run.R.

The live forecast is daily only since 26 December 2026. To run the hourly part of this benchmark
too, use the scripts/ of commit 3b9cb1f.
"""

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import forecast  # noqa: E402

OUT = HERE / "results"
# Periods in a year, and a gap between test points that moves through the week.
PLAN = {"daily": (365, 8)}


def main():
    OUT.mkdir(exist_ok=True)
    series = forecast.load_series()
    model = forecast.load_model()
    origins, rows, seconds = [], [], []
    for kind, (year, gap) in PLAN.items():
        observed = series[kind].loc[: series[kind].last_valid_index()]
        filled = forecast.history(series[kind])
        values, steps = filled.to_numpy(), forecast.KINDS[kind]["steps"]
        pd.DataFrame({
            "time": [forecast.label(t) for t in filled.index],
            "y": filled.to_numpy().round(3),
            "observed": observed.notna().astype(int).to_numpy(),
        }).to_csv(OUT / f"series-{kind}.csv", index=False)
        test_end = len(values) - steps
        for period, last in (("validation", test_end - year), ("test", test_end)):
            # n = how many values are known when the forecast is made
            for n in sorted(range(last, last + steps - year, -gap)):
                origins.append([kind, period, n])
                started = time.perf_counter()
                bands = forecast.predict(model, [values[:n]], steps)[0]
                seconds.append([kind, period, time.perf_counter() - started])
                rows += [[kind, period, "chronos", n, h + 1, *bands[h].round(3)] for h in range(steps)]
        print(kind, "done", flush=True)
    pd.DataFrame(origins, columns=["kind", "period", "n"]).to_csv(OUT / "origins.csv", index=False)
    pd.DataFrame(rows, columns=["kind", "period", "model", "n", "h", "p10", "p50", "p90"]).to_csv(
        OUT / "forecasts-chronos.csv", index=False
    )
    times = pd.DataFrame(seconds, columns=["kind", "period", "seconds"])
    times.groupby(["kind", "period"], as_index=False).mean().round(3).to_csv(OUT / "seconds-chronos.csv", index=False)


if __name__ == "__main__":
    main()
