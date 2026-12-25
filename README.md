# Strom

A daily forecast of Swiss electricity load, scored in public:
<https://pedrobtz.github.io/Strom/>

A slider under the chart goes back to earlier forecasts and shows each one against
what happened.

`index.html` is a static page with no build step. A GitHub Action
([update.yml](.github/workflows/update.yml)) refreshes the files in `data/` every
morning, and again in the afternoon in case a source was down. If the hourly load
cannot be fetched, the forecast uses the data already saved, up to five days old.

## Data

| Source | Used for |
|---|---|
| [energy-charts.info](https://www.energy-charts.info/), hourly, CC BY 4.0 | `data/load-YYYY.csv`, average MW per hour (UTC), input for the forecast |
| [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/), hourly | Backup: fills missing hours in `data/load-YYYY.csv` while energy-charts.info is down |
| [Swissgrid energy statistic](https://www.swissgrid.ch/en/home/operation/grid-data/generation.html), 15 minutes | `data/cantons.csv`, consumption by canton per day in GWh. Collected, not shown on the page |

The backup needs a free ENTSO-E API token in the repository secret `ENTSOE_TOKEN`.
It is used only if it matches the hours already saved (median difference up to 3%), and
energy-charts.info replaces its values if it is back within 14 days.

The hourly load is available the same day, but on average it runs 4-11% above the
official national consumption (*Landesverbrauch*), depending on the year.

## Forecast

[Chronos-2-small](https://huggingface.co/autogluon/chronos-2-small), a pretrained
time series model with 28 million parameters, runs on the CPU of the GitHub runner.
It sees past load only, not the weather or public holidays.

| Series | Ahead | Made | Baseline to beat |
|---|---|---|---|
| Hourly, MW | 3 days | every day | same hour last week |
| Daily, GWh | 14 days | every day | same weekday last week |
| Weekly, GWh | 8 weeks | once a week | same week last year |

Each forecast has a median and an 80% range. `data/forecasts-YYYY.csv` is an
append-only log: a forecast is written once, only for periods that have not started,
and is never changed. The page compares the log with what happened: average error,
error of the baseline, and how often the actual value fell inside the range.
`data/replayed.csv` holds what the same method would have said on earlier mornings,
rebuilt with `forecast.py --replay`. The slider shows these as "reconstructed"; they
are never scored, and saved forecasts replace them day by day. `data/backtest.json` holds the same scores for a test on the past 12 months.

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python scripts/update_data.py            # last 14 days; --since 2015 for everything
python scripts/forecast.py               # forecast once per day, then score
python scripts/forecast.py --backtest    # test on the past 12 months
python scripts/update_cantons.py         # only when a new month is out
python3 -m http.server 8000              # then open http://localhost:8000
```
