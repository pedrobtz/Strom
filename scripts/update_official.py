"""Fetch recent daily consumption from the energy dashboard of the Swiss Federal Office of Energy.

It backs up and corrects the daily totals from energy-charts.info: see load_series() in
forecast.py. data/official-daily.csv holds the newest value for each day, in whole GWh.
The office revises recent days. If it cannot be reached, the saved values stay.
"""

import json
import urllib.request

import pandas as pd

from forecast import OFFICIAL, ZONE, read_official

URL = (
    "https://energiedashboard.admin.ch/api/v1/datasets/"
    "stromverbrauch-swissgrid-geschaetzt/data?limit=1000&from={}T00:00:00.000Z"
)
PLAUSIBLE_GWH = (80, 350)


def main():
    saved = read_official()
    today = pd.Timestamp.now(tz=ZONE).tz_localize(None).normalize()
    request = urllib.request.Request(
        URL.format((today - pd.Timedelta(days=150)).date()), headers={"User-Agent": "strom-data-updater"}
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            rows = json.load(response)["data"]
        new = pd.Series({pd.Timestamp(r["datum"]): r["landesverbrauch_geschaetzt_sg_gwh"] for r in rows}, dtype=float)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"::warning::The energy dashboard is unavailable ({type(error).__name__}: {error}); keeping the saved days")
        return
    new = new[new.between(*PLAUSIBLE_GWH)]
    new = new[new.index < today]  # finished days only
    if new.empty:
        print("::warning::The energy dashboard returned no usable days; keeping the saved ones")
        return
    days = pd.concat([saved[~saved.index.isin(new.index)], new]).sort_index()
    pd.DataFrame({"date": days.index.strftime("%Y-%m-%d"), "gwh": days.astype(int).to_numpy()}).to_csv(
        OFFICIAL, index=False, lineterminator="\n"
    )
    print(f"{len(new)} official days, latest {new.index[-1]:%Y-%m-%d}")


if __name__ == "__main__":
    main()
