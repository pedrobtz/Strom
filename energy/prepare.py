"""Prepare the energy page: energy/data.json. Only the standard library is needed.

All figures are from the energy statistics of the Swiss Federal Office of Energy, published on
opendata.swiss, free to use with attribution. Usage, from the repository root:
python energy/prepare.py
"""

import csv
import io
import json
import urllib.request
from pathlib import Path

BASE = "https://www.bfe-ogd.ch/"
BY_YEAR = BASE + "ogd32/ogd32_elektrizitaetbilanz_jahreswerte.csv"
BY_MONTH = BASE + "ogd35/ogd35_schweizerische_elektrizitaetsbilanz_monatswerte.csv"
ALL_ENERGY = BASE + "ogd115/ogd115_gest_bilanz.csv"
FIRST_YEAR = 1970  # run-of-river and storage plants are not separate before
GWH = 3.6  # terajoules

SECTORS = {
    "households": "Endverbrauch - Haushalte", "industry": "Endverbrauch - Industrie",
    "services": "Endverbrauch - Dienstleistungen", "transport": "Endverbrauch - Verkehr",
    "other": "Endverbrauch - Statistische Differenz inkl. Landwirtschaft",
}
CARRIERS = {
    "electricity": ["Elektrizität"], "oil": ["Erdölprodukte"], "gas": ["Gas"], "wood": ["Holzenergie"],
    "heat": ["Fernwärme"], "other": ["Kohle", "Müll und Industrieabfälle", "Uebrige erneuerbare Energien"],
}


def read(url):
    request = urllib.request.Request(url, headers={"User-Agent": "strom-data-updater"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))


def number(text):
    return 0.0 if text in ("NA", "NULL", "") else float(text)


def sources(row, names):
    """GWh by source. The last name is a list: everything small, including wind."""
    *single, rest = names
    return [round(number(row[f"Erzeugung_{n}_GWh"])) for n in single] + [round(sum(number(row[f"Erzeugung_{n}_GWh"]) for n in rest))]


def balance(row):
    """Pumps, imports, exports and national consumption (with grid losses, without pumps), GWh."""
    lower = {k.lower(): v for k, v in row.items()}
    return [round(number(lower[k])) for k in ("verbrauch_speicherpumpen_gwh", "einfuhr_gwh", "ausfuhr_gwh", "landesverbrauch_gwh")]


def check(made, rest, what):
    pumps, bought, sold, used = rest
    assert abs(sum(made) - pumps + bought - sold - used) <= 5, f"{what} does not add up"


def main():
    years = []
    for r in read(BY_YEAR):
        if int(r["Jahr"]) >= FIRST_YEAR:
            made = sources(r, ["laufwerk", "speicherwerk", "kernkraftwerk", "photovoltaik", ["andere_total", "holz", "biogas", "wind"]])
            years.append({"year": int(r["Jahr"]), "made": made, "rest": balance(r)})
            check(made, years[-1]["rest"], r["Jahr"])
    months = []
    for r in read(BY_MONTH):
        made = sources(r, ["Laufwerk", "Speicherwerk", "Kernkraftwerk", "Photovoltaik", ["andere", "Thermische", "Windkraft"]])
        months.append({"month": f"{r['Jahr']}-{int(r['Monat']):02d}", "made": made, "rest": balance(r)})
        check(made, months[-1]["rest"], months[-1]["month"])
    table = {(int(r["Jahr"]), r["Rubrik"], r["Energietraeger"]): number(r["TJ"]) for r in read(ALL_ENERGY)}
    energy = []
    for year in sorted({k[0] for k in table}):
        use = [[sum(table[year, rubric, c] for c in names) / GWH for names in CARRIERS.values()] for rubric in SECTORS.values()]
        total = sum(v for (y, rubric, _), v in table.items() if y == year and rubric == "Endverbrauch - Total") / GWH
        assert abs(sum(map(sum, use)) - total) < 1, f"Energy {year} does not add up"
        energy.append({"year": year, "use": [[round(v) for v in row] for row in use]})
    result = {"years": years, "months": months, "sectors": list(SECTORS), "carriers": list(CARRIERS), "energy": energy}
    path = Path(__file__).with_name("data.json")
    path.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    print(f"Years to {years[-1]['year']}, months to {months[-1]['month']}, energy to {energy[-1]['year']}, {path.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main()
