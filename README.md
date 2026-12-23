# Strom

Electricity consumption in Switzerland, on one page: <https://pedrobtz.github.io/Strom/>

It is a single static `index.html` with no build step and no dependencies. The
browser loads the data directly from the Swiss Federal Office of Energy (SFOE),
so the page follows the source without any scheduled job.

## Data

| Dataset | Used for |
|---|---|
| [ogd35, monthly electricity balance](https://www.bfe-ogd.ch/ogd35/ogd35_schweizerische_elektrizitaetsbilanz_monatswerte.csv) | Last 12 months, annual totals since 2000 |
| [ogd103, daily consumption (Swissgrid)](https://www.bfe-ogd.ch/ogd103/ogd103_stromverbrauch_swissgrid_lv_und_endv.csv) | Daily chart since 2017 |

All figures are national consumption (*Landesverbrauch*): what consumers use plus
grid losses. The two datasets are compiled separately, so their yearly totals
differ by a few percent.

## Run locally

```bash
python3 -m http.server 8000
```

Then open <http://localhost:8000>.
