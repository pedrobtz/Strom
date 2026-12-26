# What we have tried

Every method, input and data source tested for the forecasts, including the ones that did
not help. **Read this before testing an idea, and add a row after every test**, also when
the result is "no".

How to read it:

- Changes are in the ranking score (pinball loss, which judges the middle forecast and the
  80% range together). **Minus is better.** "Range" is how often the real value fell inside
  the 80% range; the ideal is 80%.
- Unless noted, tests use the benchmark's starting points: 88 daily forecasts (14 days ahead)
  and 102 hourly ones (3 days ahead) over two years, with only what was known at the time.
- "Current average" is the mean of the plain Chronos and LightGBM + temperature, as it was
  until 26 December 2026.
- PR numbers link to the details. Tests without one were run by hand and their scripts were
  not kept.

## In use

| Idea | Result | Since |
| --- | --- | --- |
| Chronos-2-small, not trained on our data | Beats repeating last week for hourly and daily load. For weekly load it does not, and its range is too narrow (63%) | 2026-12-23, [#1](https://github.com/pedrobtz/Strom/pull/1) |
| GAM and LightGBM | Level with Chronos in the [benchmark](https://pedrobtz.github.io/Strom/benchmark/); all three beat last week by 18-26% | 2026-12-25, [#6](https://github.com/pedrobtz/Strom/pull/6), [#7](https://github.com/pedrobtz/Strom/pull/7) |
| Temperature in LightGBM | -4 to -5%. Daily, days 1-7: -9 to -11%. No gain on days 8-14, where only the seasonal normal is known | 2026-12-25, [#9](https://github.com/pedrobtz/Strom/pull/9) |
| Plain average of Chronos and LightGBM + temperature | -5% daily and -7% hourly against LightGBM + temperature; -6% and -7% against Chronos | 2026-12-25, [#9](https://github.com/pedrobtz/Strom/pull/9) |
| Temperature given to Chronos-2 | Chronos -4.5% daily and -4.2% hourly. In the average with LightGBM + temperature, instead of the plain Chronos: -1.7% daily and -2.5% hourly, better in both years. No help on holidays | 2026-12-26 |
| Official daily totals where ours are missing or faulty | Fixed 5 and 13 December 2026 and filled missing days | 2026-12-25, [#14](https://github.com/pedrobtz/Strom/pull/14) |
| Bridge days in LightGBM | -24% daily and -22% hourly on the 8 bridge days since 2023, no change on other days. Small sample | 2026-12-26, [#23](https://github.com/pedrobtz/Strom/pull/23) |
| LightGBM ranges about 30% wider, fixed factor | Range from about 70% to 76-82%, score the same or slightly better | 2026-12-26, [#24](https://github.com/pedrobtz/Strom/pull/24) |

## Promising, not in use yet

| Idea | Result | Tested |
| --- | --- | --- |
| Temperature and calendar (holidays, bridge days, year end) given to Chronos-2 | Chronos -3.5% daily and -6.4% hourly. The current average with it: -0.8% daily (could be chance) and -3.7% hourly, but most of that came from the first year (-7.3%, then -1.3%) | 2026-12-26 |

## Tried and left out

| Idea | Result | Tested |
| --- | --- | --- |
| Calendar alone given to Chronos-2 | -1% daily and hourly, could be chance. Public holidays outside Christmas: Chronos -26%, but LightGBM + temperature stays better there. 24 December to 2 January: no gain | 2026-12-26 |
| Chronos's forecast as an input to LightGBM ("stacking") | Better than LightGBM alone (hourly -5 to -8%), but 1-4% worse than the plain average in all four tests, and its range is less reliable. One simple version tested | 2026-12-25 |
| More weight in the average for recently better models | No difference hourly. Daily: a small gain in the last 90 days, not over two years | 2026-12-26 |
| Range width learned from the last 30-60 days only | Weaker than a fixed factor: daily range stays at 67-69%. About a year of results is needed | 2026-12-26 |
| The same holiday in earlier years as an input to LightGBM | 24 December to 2 January: -6%, nearly all from one winter. Other public holidays: +18% | 2026-12-26 |
| Half the forecast, half the same holiday in earlier years | Christmas period -1%, other public holidays +21% | 2026-12-26 |
| Smaller leaves in LightGBM, for rare days | -2% on holidays, too small to rely on | 2026-12-26 |
| Sunshine in LightGBM | +1.7% hourly, +1.5% daily. No help at midday, in summer or with perfect sunshine forecasts | 2026-12-26 |
| Temperature in the GAM | Hourly -4%, daily days 1-7 -4 to -7%, but no gain over all 14 days (-1 and +3%) | 2026-12-25 |
| Weekly pattern removed first and added back | -2 to +1% for Chronos and daily LightGBM, all could be chance. Hourly LightGBM not tested | 2026-12-25 |
| ETS and ARIMA with calendar | Behind Chronos, the GAM and LightGBM in the benchmark. Hourly, both were worse than repeating last week | 2026-12-25, [#6](https://github.com/pedrobtz/Strom/pull/6) |

## Data sources

| Source | Finding |
| --- | --- |
| energy-charts.info | In use for hourly load. Faulty hours, more often since 2023, and outages |
| Federal energy dashboard | In use for daily totals. No token needed. No hourly values found. It also publishes its own daily forecast, not compared yet |
| opendata.swiss file of daily consumption | Not usable: ends in July 2025, and hundreds of dates have conflicting values |
| ENTSO-E | Waiting for an access token. Backup prepared in [#5](https://github.com/pedrobtz/Strom/pull/5), tested only with simulated responses |

## Not tried yet

- LightGBM that corrects the errors of Chronos.
- Chronos-2 trained further on our data, or the full-size Chronos-2.
- XGBoost and CatBoost.
- A readable LightGBM: one input per tree, plus a few chosen pairs.
- Wider ranges on rare days only.
- School holidays.
- Comparison with the official forecasts of ENTSO-E and the federal dashboard.
