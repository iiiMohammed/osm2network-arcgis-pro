"""Test footbridges and crossings in Merge Streets With OSM in ArcGIS Pro.

    propy tests/arcgis/merge_walking_test.py <work_folder> [input.osm.pbf]

Hides every footbridge and mapped crossing of an extract and gives them back as a layer in a projected coordinate
system, 1 m off and with a coded field for their kind. Runs the tool with its own proposal for the mapping, builds
three networks (complete, with the hidden ways missing, merged) and compares walking times near the hidden ways.

Writes <work_folder>/merge_walking_result.json. Exit code 0 means pass. Needs Network Analyst.
"""
import json
import os
import random
import sys

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fresh import fresh  # noqa: E402
from merge_test import REPO, WGS84, times, write_osm  # noqa: E402
from osm2network import edges as E, merge as M  # noqa: E402

KINDS = {1: "Footbridge", 2: "Crossing"}


def kind(tags):
    """The code of a way in the layer; None for all other ways."""
    if tags.get("highway") in ("footway", "path", "steps", "pedestrian") and tags.get("bridge", "no") != "no":
        return 1
    return 2 if tags.get("highway") == "footway" and tags.get("footway") == "crossing" else None


def write_layer(gdb, ways, nodes):
    lon, lat = (sum(p[k] for p in nodes.values()) / len(nodes) for k in (0, 1))
    utm = arcpy.SpatialReference((32600 if lat >= 0 else 32700) + int((lon + 180) // 6) + 1)
    fc = arcpy.management.CreateFeatureclass(gdb, "WalkingLines", "POLYLINE", spatial_reference=utm)[0]
    arcpy.management.CreateDomain(gdb, "WalkingType", "", "SHORT", "CODED")
    for code, text in KINDS.items():
        arcpy.management.AddCodedValueToDomain(gdb, "WalkingType", code, text)
    arcpy.management.AddField(fc, "TYPE", "SHORT", field_domain="WalkingType")
    with arcpy.da.InsertCursor(fc, ["SHAPE@", "TYPE"]) as cur:
        for _, tags, refs in ways:
            line = arcpy.Polyline(arcpy.Array([arcpy.Point(*nodes[r]) for r in refs]), WGS84).projectAs(utm)
            cur.insertRow((line.move(0.7, 0.7), kind(tags)))
    return fc


def main(work, source):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    ways, ids, lons, lats = E.read_osm(source, extra_tags=M.WAY_TAGS)
    nodes = {int(i): (float(x), float(y)) for i, x, y in zip(ids, lons, lats)}
    ways = [w for w in ways if all(r in nodes for r in w[2])]
    hidden = [w for w in ways if kind(w[1])]
    kept = [w for w in ways if not kind(w[1])]
    full, less, merged = (fresh(work, n) for n in ("full.osm", "less.osm", "merged.osm"))
    write_osm(full, ways, nodes)
    write_osm(less, kept, nodes)
    networks, gdbs = {}, {}
    for name in ("Full", "Less", "Merged"):         # feature class names are unique in a geodatabase
        gdbs[name] = os.path.join(work, name + ".gdb")
        if arcpy.Exists(gdbs[name]):
            arcpy.management.Delete(gdbs[name])
        arcpy.management.CreateFileGDB(work, name + ".gdb")
    layer = write_layer(gdbs["Merged"], hidden, nodes)
    new, review = (os.path.join(gdbs["Merged"], n) for n in ("NewStreets", "Review"))
    ran = arcpy.osm2network.MergeStreetsWithOSM(less, layer, merged, out_streets=new, out_review=review)
    result = {"hidden": {KINDS[k]: sum(kind(w[1]) == k for w in hidden) for k in KINDS},
              "messages": ran.getMessages().splitlines(), "new": int(arcpy.management.GetCount(new)[0]),
              "review_points": int(arcpy.management.GetCount(review)[0])}
    for name, path in (("Full", full), ("Less", less), ("Merged", merged)):
        networks[name] = arcpy.osm2network.CreateOSMNetworkDataset(path, gdbs[name], name, name + "_ND")[0]
    # both sides of hidden ways, where another way goes on
    used = {r for w in kept if w[1].get("highway") for r in w[2]}
    sides = sorted({r for w in hidden for r in (w[2][0], w[2][-1])} & used)
    points = [nodes[r] for r in random.Random(3).sample(sides, min(60, len(sides)))]
    base = times(networks["Full"], points, "Walking")
    for name in ("Less", "Merged"):
        got = times(networks[name], points, "Walking")
        close = [abs(got[k] - t) <= 0.05 * t for k, t in base.items() if t > 0.1 and k in got]
        result[name.lower() + "_within_5_percent"] = round(
            100.0 * sum(close) / max(1, sum(t > 0.1 for t in base.values())), 1)
        result[name.lower() + "_missing"] = sum(k not in got for k in base)
    # what was added is for walking only
    with arcpy.da.SearchCursor(new, ["highway"]) as cur:
        result["classes"] = sorted({c for c, in cur})
    result["pass"] = bool(result["classes"] == ["footway"] and not result["merged_missing"]
                          and result["merged_within_5_percent"] >= 85
                          and result["merged_within_5_percent"] > result["less_within_5_percent"])
    with open(os.path.join(work, "merge_walking_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        REPO, "tests", "data", "amsterdam-centre-roads.osm.pbf")))
