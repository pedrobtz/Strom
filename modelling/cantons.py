"""Prepare the canton map of the modelling page: modelling/cantons.json.

Consumption comes from data/cantons.csv. Swissgrid publishes some cantons only as a group, so
everything here is added up to the same 18 areas. Needs Node for mapshaper, which joins the
borders and makes them simpler. Usage, from the repository root: python modelling/cantons.py
"""

import csv
import json
import subprocess
import tempfile
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADERS = {"User-Agent": "strom-data-updater", "Content-Type": "application/json"}
BFS = "https://www.pxweb.bfs.admin.ch/api/v1/{0}/{1}/{1}.px"
JOBS = BFS.format("de", "px-x-0602010000_103")  # full-time jobs by canton and industry
PEOPLE = BFS.format("en", "px-x-0102010000_101")  # permanent residents at the end of the year
BORDERS = ("https://api3.geo.admin.ch/rest/services/all/MapServer/"
           "ch.swisstopo.swissboundaries3d-kanton-flaeche.fill/{}?geometryFormat=geojson&sr=2056")
YEAR, JOBS_YEAR = "2025", "2024"
# In the official order, which the jobs table uses.
CANTONS = ("ZH BE LU UR SZ OW NW GL ZG FR SO BS BL SH AR AI SG GR AG TG TI VD VS NE GE JU").split()
HEAVY = {17, 20, 23, 24}  # paper, chemicals, cement and glass, metals: they need the most energy per job
METRES = 250  # per unit of the map


def get(url, query=None):
    body = None
    if query:
        items = [{"code": c, "selection": {"filter": "item", "values": v}} for c, v in query.items()]
        body = json.dumps({"query": items, "response": {"format": "json-stat2"}}).encode()
    with urllib.request.urlopen(urllib.request.Request(url, body, HEADERS), timeout=60) as response:
        return json.load(response)


def people():
    place, *others = [v["code"] for v in get(PEOPLE)["variables"][1:]]
    answer = get(PEOPLE, {"Jahr": [YEAR], place: CANTONS} | dict(zip(others, [["1"]] + [["-99999"]] * 3)))
    return dict(zip(CANTONS, answer["value"], strict=True))


def jobs():
    """Full-time jobs in manufacturing, and in the industries that need much energy."""
    codes = [c for c in get(JOBS)["variables"][2]["values"] if c != "999999" and 100000 <= int(c) < 340000]
    answer = get(JOBS, {"Jahr": [JOBS_YEAR], "Kanton": [str(i + 1) for i in range(26)],
                        "Wirtschaftsart": codes, "Beobachtungseinheit": ["5"]})
    every, heavy = defaultdict(float), defaultdict(float)
    for i, value in enumerate(answer["value"]):  # empty: none, or too few to publish
        canton, code = CANTONS[i // len(codes)], int(codes[i % len(codes)])
        every[canton] += value or 0
        heavy[canton] += (value or 0) * (code // 10000 in HEAVY)
    return every, heavy


def borders(area_of):
    """Return {area: SVG path}, the size of the map, and {canton: km2, with its lakes}."""
    with ThreadPoolExecutor(4) as pool:
        found = [f["feature"] for f in pool.map(lambda i: get(BORDERS.format(i)), range(1, 27))]
    size = {f["properties"]["ak"]: f["properties"]["flaeche"] / 100 for f in found}
    shapes = [{"type": "Feature", "properties": {"area": area_of[f["properties"]["ak"]]}, "geometry": f["geometry"]} for f in found]
    with tempfile.TemporaryDirectory() as folder:
        before, after = Path(folder, "in.json"), Path(folder, "out.json")
        before.write_text(json.dumps({"type": "FeatureCollection", "features": shapes}))
        subprocess.run(["npx", "-y", "mapshaper@0.8.32", before, "snap", "-dissolve", "area", "-simplify", "3%", "keep-shapes",
                        "-filter-islands", "min-area=3000000", "-o", after, "format=geojson"], check=True)
        merged = json.loads(after.read_text())["features"]
    polygons = {f["properties"]["area"]: f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon" else [f["geometry"]["coordinates"]] for f in merged}
    points = [p for area in polygons.values() for polygon in area for ring in polygon for p in ring]
    left, top = min(p[0] for p in points), max(p[1] for p in points)
    place = lambda p: f"{(p[0] - left) / METRES:.0f},{(top - p[1]) / METRES:.0f}"
    paths = {a: "".join("M" + "L".join(place(p) for p in ring[:-1]) + "Z" for polygon in area for ring in polygon) for a, area in polygons.items()}
    return paths, [round((max(p[0] for p in points) - left) / METRES), round((top - min(p[1] for p in points)) / METRES)], size


def main():
    with (ROOT / "data" / "cantons.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    areas = [k for k in rows[0] if k != "date"]
    area_of = {canton: area for area in areas for canton in area.split("+")}
    assert sorted(area_of) == sorted(CANTONS)
    residents, (industry, heavy), (paths, size, km2) = people(), jobs(), borders(area_of)
    months = sorted({r["date"][:7] for r in rows})
    by_month = {m: [r for r in rows if r["date"][:7] == m] for m in months}
    mean = lambda area, chosen: sum(float(r[area]) for r in chosen) / len(chosen)
    of_year = lambda year: [r for r in rows if r["date"][:4] == year]
    assert len(of_year(YEAR)) == 365
    out = []
    for area in areas:
        members = area.split("+")
        out.append({
            "id": area, "path": paths[area],
            "residents": sum(residents[c] for c in members), "km2": round(sum(km2[c] for c in members)),
            "industry": round(sum(industry[c] for c in members)), "heavy": round(sum(heavy[c] for c in members)),
            "gwh": round(sum(float(r[area]) for r in of_year(YEAR)), 1), "before": round(mean(area, of_year("2015")), 3),
            "months": [round(mean(area, by_month[m]), 2) for m in months],
        })
    result = {"year": YEAR, "jobs_year": JOBS_YEAR, "first_month": months[0], "size": size, "areas": out}
    path = ROOT / "modelling" / "cantons.json"
    path.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    print(f"{sum(a['residents'] for a in out):,} residents, {sum(a['industry'] for a in out):,} jobs in industry, {path.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main()
