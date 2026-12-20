import csv
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "cities.py")


def run(*args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, check=True).stdout


def test_cities_csv_is_valid():
    from osm2network import rules
    with open(os.path.join(ROOT, "benchmarks", "cities.csv"), newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    names = [r["city"] for r in rows]
    assert len(names) == len(set(names)) >= 8
    for r in rows:
        assert r["source"].startswith("https://download.geofabrik.de/") and r["source"].endswith(".osm.pbf")
        x0, y0, x1, y1 = map(float, r["bbox"].split(","))
        assert -180 <= x0 < x1 <= 180 and -90 <= y0 < y1 <= 90
        assert r["profile"] in rules.SPEED_PROFILES
        assert int(r["pairs"]) > 0 and r["bands"]
    # the Saudi CSVs were generated with the Saudi profile
    assert {r["city"]: r["profile"] for r in rows}["khobar"] == "Saudi Arabia"


def test_commands():
    names = json.loads(run("names"))
    assert names[:2] == ["khobar", "riyadh"]
    assert len(run("sources").splitlines()) == len(names)
    settings = dict(line.split("=", 1) for line in run("settings", "london").splitlines())
    assert settings == {"profile": "Generic", "pairs": "150", "bands": "0.5-3,3-10,10-30"}
