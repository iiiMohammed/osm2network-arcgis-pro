"""Run docs/merge-your-streets.md in ArcGIS Pro.

    propy tests/arcgis/merge_example_test.py <work_folder>

Merges examples/merge-streets/amsterdam-streets.zip into old-map.osm.pbf with the tables of the guide, builds the
networks of the original, old and merged file, and compares car times between places in the middle of streets.

Writes <work_folder>/merge_example_result.json. Exit code 0 means pass. Needs Network Analyst.
"""
import json
import os
import random
import sys
import zipfile
from collections import Counter

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]
from fresh import fresh  # noqa: E402
from merge_test import REPO, times  # noqa: E402
from osm2network import arcgis_ops, edges as E  # noqa: E402

FIELDS = [["name", "sttNaam"], ["oneway", "rijrichtng"], ["highway", "frc"]]
VALUES = [["highway", "3", "primary"], ["highway", "4", "secondary"], ["highway", "5", "tertiary"],
          ["highway", "6", "residential"], ["highway", "7", "residential"],
          ["oneway", "H", "yes"], ["oneway", "T", "-1"], ["oneway", "B", "no"]]


def main(work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    folder = os.path.join(REPO, "examples", "merge-streets")
    with zipfile.ZipFile(os.path.join(folder, "amsterdam-streets.zip")) as z:
        z.extractall(work)
    streets, old = os.path.join(work, "amsterdam-streets.shp"), os.path.join(folder, "old-map.osm.pbf")
    full, merged = os.path.join(REPO, "tests", "data", "amsterdam-centre-roads.osm.pbf"), fresh(work, "new-map.osm.pbf")
    fields = {k: str(f) for k, f in arcgis_ops.suggest_streets(streets)[0]}
    result = {"proposed_fields": fields}

    networks, gdbs = {}, {}
    for name in ("Full", "Old", "Merged"):
        gdbs[name] = os.path.join(work, name + ".gdb")
        if arcpy.Exists(gdbs[name]):
            arcpy.management.Delete(gdbs[name])
        arcpy.management.CreateFileGDB(work, name + ".gdb")
    new, review = os.path.join(gdbs["Merged"], "NewStreets"), os.path.join(gdbs["Merged"], "Review")
    ran = arcpy.osm2network.MergeStreetsWithOSM(old, streets, merged, FIELDS, VALUES, out_streets=new, out_review=review)
    result["messages"] = ran.getMessages().splitlines()
    result["new_streets"] = int(arcpy.management.GetCount(new)[0])
    with arcpy.da.SearchCursor(review, ["priority"]) as cur:
        result["review_points"] = dict(sorted(Counter(str(p) for p, in cur).items()))
    # a definition query must be respected
    layer = arcpy.management.MakeFeatureLayer(streets, "some_streets", "frc = '5'")[0]
    arcpy.osm2network.MergeStreetsWithOSM(old, layer, fresh(work, "part.osm.pbf"), FIELDS, VALUES,
                                          out_streets=os.path.join(gdbs["Merged"], "Part"))
    with arcpy.da.SearchCursor(os.path.join(gdbs["Merged"], "Part"), ["highway"]) as cur:
        result["classes_with_query"] = sorted({c for c, in cur})
    for name, path in (("Full", full), ("Old", old), ("Merged", merged)):
        networks[name] = arcpy.osm2network.CreateOSMNetworkDataset(path, gdbs[name], name, name + "_ND")[0]

    # a driving speed of the user, with the profile that ignores speed limits
    arcpy.management.AddField(streets, "AVG_KMH", "DOUBLE")
    arcpy.management.CalculateField(streets, "AVG_KMH", "33.5")
    speeds = fresh(work, "speeds.osm.pbf")
    arcpy.osm2network.MergeStreetsWithOSM(old, streets, speeds, FIELDS + [["average_speed", "AVG_KMH"]], VALUES)
    own = os.path.join(work, "Speeds.gdb")
    if arcpy.Exists(own):
        arcpy.management.Delete(own)
    arcpy.management.CreateFileGDB(work, "Speeds.gdb")
    arcpy.osm2network.CreateOSMNetworkDataset(speeds, own, "Speeds", "Speeds_ND", speed_profile="Saudi Arabia")
    roads = [os.path.join(d, f) for d, _, names in arcpy.da.Walk(own, datatype="FeatureClass", type="Polyline")
             for f in names if any(x.name == "car_kph" for x in arcpy.ListFields(os.path.join(d, f)))][0]
    with arcpy.da.SearchCursor(roads, ["osm_id", "car_kph", "car_min", "length_m"], "car_ok = 1") as cur:
        rows = list(cur)
    mine = [r for r in rows if r[1] == 33.5]
    result["own_speed"] = {"edges": len(rows), "with_own_speed": len(mine), "new_without": sum(
        r[0] < 0 and r[1] != 33.5 for r in rows), "wrong_time": sum(abs(r[2] - r[3] * 0.06 / 33.5) > 1e-4 for r in mine)}

    ways, ids, lons, lats = E.read_osm(old)
    nodes = {int(i): (float(x), float(y)) for i, x, y in zip(ids, lons, lats)}
    usual = [w for w in ways if w[1].get("highway") in ("residential", "tertiary", "secondary") and len(w[2]) > 1]
    points = []
    for w in random.Random(3).sample(usual, 60):
        k = len(w[2]) // 2
        a, b = nodes[w[2][k - 1]], nodes[w[2][k]]
        points.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    base = {k: t for k, t in times(networks["Full"], points).items() if t > 0.1}
    for name in ("Old", "Merged"):
        got = times(networks[name], points)
        change = [got[k] / t - 1 for k, t in base.items() if k in got]
        result[name] = {"within_5_percent": round(100.0 * sum(abs(c) <= 0.05 for c in change) / len(base), 1),
                        "slower": round(100.0 * sum(c > 0.05 for c in change) / len(base), 1),
                        "faster": round(100.0 * sum(c < -0.05 for c in change) / len(base), 1),
                        "missing": len(base) - len(change)}
    speed = result["own_speed"]
    result["pass"] = bool(speed["with_own_speed"] > 0.4 * speed["edges"] and not speed["wrong_time"]
                          and not speed["new_without"]
                          and fields == {"name": "sttNaam", "oneway": "rijrichtng"} and result["new_streets"] > 300
                          and result["classes_with_query"] == ["tertiary"] and not result["Merged"]["missing"]
                          and result["Merged"]["slower"] < 0.5 * result["Old"]["slower"])
    with open(os.path.join(work, "merge_example_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
