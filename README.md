# Strom

Electricity consumption in Switzerland, by day, year and canton, with a forecast
that is scored in public: <https://pedrobtz.github.io/Strom/>

`index.html` is a static page with no build step. A GitHub Action
([update.yml](.github/workflows/update.yml)) refreshes the files in `data/` every
morning, and again in the afternoon in case a source was down. If the hourly load
cannot be fetched, the forecast uses the data already saved, up to five days old.

## Data

| Source | Used for |
|---|---|
| SFOE [ogd35](https://www.bfe-ogd.ch/ogd35/ogd35_schweizerische_elektrizitaetsbilanz_monatswerte.csv), monthly | Last 12 months, totals by year. Loaded live by the page |
| SFOE [ogd103](https://www.bfe-ogd.ch/ogd103/ogd103_stromverbrauch_swissgrid_lv_und_endv.csv), daily | Switzerland by day and month. Loaded live by the page |
| [Swissgrid energy statistic](https://www.swissgrid.ch/en/home/operation/grid-data/generation.html), 15 minutes | `data/cantons.csv`, one row per day in GWh, updated about monthly |
| [energy-charts.info](https://www.energy-charts.info/), hourly, CC BY 4.0 | `data/load-YYYY.csv`, average MW per hour (UTC), input for the forecast |

The SFOE figures are national consumption (*Landesverbrauch*): what consumers use
plus grid losses. The hourly load is available the same day, but on average it runs
4-11% above them, depending on the year. Forecasts are therefore scored against the
hourly load only, never against the SFOE figures.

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
`data/backtest.json` holds the same scores for a test on the past 12 months.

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
