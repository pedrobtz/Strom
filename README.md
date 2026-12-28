# Strom

A daily forecast of Swiss electricity load, scored in public:
<https://pedrobtz.github.io/Strom/>

It shows the forecast of the model that currently ranks first, with a leaderboard below.
A slider under the chart goes back to earlier forecasts and shows each one against
what happened.

`index.html` is a static page with no build step. A GitHub Action
([update.yml](.github/workflows/update.yml)) refreshes the files in `data/` every
morning, and again in the afternoon for newer data, or in case a source was down. If the hourly load
cannot be fetched, the forecast uses the data already saved, up to five days old.

## Data

| Source | Used for |
|---|---|
| [energy-charts.info](https://www.energy-charts.info/), hourly, CC BY 4.0 | `data/load-YYYY.csv`, average MW per hour (UTC), input for the forecast |
| [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/), hourly | Backup: fills missing hours in `data/load-YYYY.csv` while energy-charts.info is down |
| [Energy dashboard](https://energiedashboard.admin.ch/) of the Swiss Federal Office of Energy, daily, free to use with attribution | `data/official-daily.csv`, GWh per day. Used for daily and weekly values when a day is missing in the hourly data or more than 2% off |
| [Open-Meteo](https://open-meteo.com/), hourly, CC BY 4.0, free for non-commercial use | `data/temperature-YYYY.csv`, average of eight cities (UTC), and temperature forecasts, for the leaderboard models that use them |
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
A forecast starts right after the last known value. Periods that had already started when
it was made are in `data/started.csv`: the chart shows them, and they are never scored.
If newer data arrives later, all models forecast again from it. The page shows this update
(`data/update.csv`) until the next saved forecast. It is never scored: the first one counts.
`data/replayed.csv` holds what the same method would have said on earlier mornings,
rebuilt with `forecast.py --replay`. The slider shows these as "reconstructed"; they
are never scored as live, and saved forecasts replace them day by day. `data/backtest.json` holds the same scores for a test on the past 12 months.

## Leaderboard

The page opens on the top-ranked model and lists the ranking below the chart. It compares
Chronos with a GAM and LightGBM (both in R), the average of the three, LightGBM with
temperature, Chronos with temperature, a GAM with temperature, a small Transformer with
temperature (daily only), an average of these, and "same as last week", for the hourly and daily forecasts. `scripts/competition.py` runs right after the live forecast, on the
same data, and adds every entry to the append-only log `data/competition-YYYY.csv`.
A model that misses its turn misses that day. The ranking covers the last 90 days.

Both LightGBM models know bridge days: a single working day between a public holiday and a
weekend. Their 80% ranges are also made about 30% wider (`WIDER` in `scripts/competition.py`),
because the original ones held only about 70% of the values. The middle forecast is not
affected, and the averages use the original ranges. The benchmark below was run without
bridge days and wider ranges.

The GAM with temperature also keeps adjusting: with every new day, a Kalman filter updates how
much each of its effects counts. It is part of the average with temperature for hourly load
only, where tests showed a gain.

The Transformer (`scripts/transformer.py`) is a small neural network trained only on Swiss
load, the mean of three. The nightly action trains it further once a month, on the newest
data, and keeps the trained networks in `data/transformer/`. It is part of the average with
temperature for daily load only. Hourly it was not good enough.
[An article of the R package zulm](https://pedrobtz.github.io/zulm/articles/electricity.html) trains
almost the same network in R, from the data in this repository.

The temperature models use the forecast available at that moment for up to 7 days, and the
seasonal normal after that. If Open-Meteo is down they sit out, and that day is not ranked.
The strip below the chart shows measured temperature and those forecasts, which are kept
for the slider in `data/weather-forecasts.csv`.

"Why this forecast?" shows what moved a LightGBM forecast away from the mean of the last 7
days: the season, the calendar, temperature and recent load. These are the SHAP values of
the middle forecast, converted to MW or GWh so that they add up to it. `data/why.json` keeps
them for the last 100 days. The other models have no such chart.

"Big changes" is the same score on the periods where Chronos, the GAM and LightGBM together
expected the load to differ from last week by a fixed percentage (`BIG_CHANGE`). They are
chosen from the forecasts, not from what happened. It is extra information and does not
affect the ranking.

Settings are frozen. To change a model, raise its version in `competition.py`: it then
starts a new record. Then run `competition.py --replay`, which simulates its past days again.
`data/competition-replayed.csv.gz` holds simulated entries for past
days (`competition.py --replay`). They fill the 90 days until live days replace them one by
one, and the page says how many of each there are. Weekly forecasts come from Chronos only.

## Benchmark

[Which model forecasts best?](https://pedrobtz.github.io/Strom/benchmark/) compares this
model with ETS, ARIMA, a GAM and LightGBM, all in R, on the past 12 months. The code and
every forecast are in `benchmark/`. It is run by hand, not by the nightly action.

[What we have tried](benchmark/experiments.md) lists every method, input and data source
tested so far, including what did not help. Read it before testing an idea, and add the
result afterwards.

## Modelling guide

[How to build a forecast, step by step](https://pedrobtz.github.io/Strom/modelling/) explains the
whole project for learners, with charts to play with: data, quality checks, exploration, models,
selection, diagnosis and monitoring. The steps follow [dazflow](https://github.com/pedrobtz/py-dazflow),
the daily benchmark is the selection step. It is a snapshot: `Rscript modelling/prepare.R` computes
`modelling/data.json` again (about 2 minutes; `--quick` uses two test points only).
`python modelling/cantons.py` does the same for the canton map (`modelling/cantons.json`: population and
jobs from the Federal Statistical Office, borders from swisstopo; needs Node).

## Energy page

[Energy in Switzerland](https://pedrobtz.github.io/Strom/energy/) shows where the electricity comes from,
when the country imports, and who uses it, by sector. The forecasts do not use this data.
`python energy/prepare.py` downloads the yearly and monthly statistics of the Swiss Federal Office of
Energy, checks that they add up and writes `energy/data.json`. It is not part of the scheduled action.

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python scripts/update_data.py            # last 14 days; --since 2015 for everything
python scripts/forecast.py               # forecast once per day, then score
python scripts/competition.py --test     # run the competing models (needs R, mgcv, lightgbm)
python scripts/forecast.py --backtest    # test on the past 12 months
python scripts/update_cantons.py         # only when a new month is out
python3 -m http.server 8000              # then open http://localhost:8000
```
