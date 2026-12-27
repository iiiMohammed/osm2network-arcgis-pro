"""Test Move Streets off Plots and Sidewalks in Merge Streets With OSM in ArcGIS Pro.

    propy tests/arcgis/merge_shift_test.py <work_folder>

Draws one OSM street and, in a projected coordinate system, two new streets that leave it 8 m beside their true place:
one between building plots, one between sidewalks. Runs the tool without the option, with plots, and with plots and
sidewalks, and measures where the new streets lie in the merged file. The user's layer must stay as it is.
Writes <work_folder>/merge_shift_result.json. Exit code 0 means pass.
"""
import json
import os
import sys
import xml.etree.ElementTree as ET

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fresh import fresh  # noqa: E402
from merge_parcels_test import UTM, X, Y, lonlat  # noqa: E402
from merge_test import REPO, WGS84, write_osm  # noqa: E402

TRUE = {"plots": 400.0, "sidewalks": 800.0}
OFF = 8.0


def rectangle(x1, y1, x2, y2):
    return arcpy.Polygon(arcpy.Array([arcpy.Point(X + a, Y + b) for a, b in ((x1, y1), (x1, y2), (x2, y2), (x2, y1))]), UTM)


def places(path):
    """Metres between each new street and its true place, at the points more than 60 m from the OSM street."""
    root = ET.parse(path).getroot()
    change = arcpy.ListTransformations(UTM, WGS84)
    at = {}
    for n in root.iter("node"):
        p = arcpy.PointGeometry(arcpy.Point(float(n.get("lon")), float(n.get("lat"))), WGS84).projectAs(UTM, *change[:1])
        at[n.get("id")] = p.firstPoint.X - X, p.firstPoint.Y - Y
    out = {}
    for w in root.iter("way"):
        for nd in w.iter("nd"):
            x, y = at[nd.get("ref")]
            if y > 60:
                name = min(TRUE, key=lambda k: abs(TRUE[k] - x))
                out[name] = max(out.get(name, 0.0), abs(x - TRUE[name]))
    return {k: round(v, 2) for k, v in out.items()}


def main(work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    osm, gdb = os.path.join(work, "street.osm"), os.path.join(work, "shift.gdb")
    write_osm(osm, [(1, {"highway": "residential", "name": "Main"}, [1, 2])], {1: lonlat(0, 0), 2: lonlat(1200, 0)})
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "shift.gdb")
    lines = arcpy.management.CreateFeatureclass(gdb, "Lines", "POLYLINE", spatial_reference=UTM)[0]
    arcpy.management.AddField(lines, "CLASS", "TEXT", field_length=20)
    with arcpy.da.InsertCursor(lines, ["SHAPE@", "CLASS"]) as cur:
        for x in TRUE.values():
            cur.insertRow((arcpy.Polyline(arcpy.Array([arcpy.Point(X + x + OFF, Y + y) for y in (0, 150, 300)]), UTM),
                           "residential"))
    land = arcpy.management.CreateFeatureclass(gdb, "Parcels", "POLYGON", spatial_reference=UTM)[0]
    arcpy.management.AddField(land, "LANDUSE", "TEXT", field_length=20)
    with arcpy.da.InsertCursor(land, ["SHAPE@", "LANDUSE"]) as cur:
        x = TRUE["plots"]
        for y in range(10, 300, 25):
            cur.insertRow((rectangle(x - 40, y, x - 6, y + 25), "Residential"))
            cur.insertRow((rectangle(x + 6, y, x + 40, y + 25), "Residential"))
        cur.insertRow((rectangle(TRUE["sidewalks"] + 6, 10, TRUE["sidewalks"] + 40, 300), "Park"))      # no plot: ignored
    walks = arcpy.management.CreateFeatureclass(gdb, "Sidewalks", "POLYGON", spatial_reference=UTM)[0]
    with arcpy.da.InsertCursor(walks, ["SHAPE@"]) as cur:
        x = TRUE["sidewalks"]
        cur.insertRow((rectangle(x - 9, 10, x - 6, 300),))
        cur.insertRow((rectangle(x + 6, 10, x + 9, 300),))

    def shapes():
        with arcpy.da.SearchCursor(lines, ["SHAPE@WKT"]) as cur:
            return [s for s, in cur]

    before, result, ok = shapes(), {"cases": {}}, True
    plots = {"in_parcels": land, "parcel_use_field": "LANDUSE"}
    for case, extra, want in (("off", plots, {}), ("plots", dict(plots, shift_streets=True), {"plots"}),
                              ("both", dict(plots, shift_streets=True, in_sidewalks=walks), {"plots", "sidewalks"})):
        review, merged = os.path.join(gdb, "Review_" + case), fresh(work, "merged_%s.osm" % case)
        ran = arcpy.osm2network.MergeStreetsWithOSM(osm, lines, merged, out_review=review, **extra)
        got = places(merged)
        with arcpy.da.SearchCursor(review, ["issue", "detail"]) as cur:
            moved = [d for i, d in cur if i == "moved off plots or sidewalks"]
        good = set(got) == set(TRUE) and all(v < 1.5 if k in want else abs(v - OFF) < 1.0 for k, v in got.items())
        good = good and len(moved) == len(want)
        ok = ok and good
        result["cases"][case] = {"metres_off": got, "review": moved, "pass": good, "messages": ran.getMessages().splitlines()}
    result["layer_kept"] = shapes() == before
    result["pass"] = bool(ok and result["layer_kept"])
    with open(os.path.join(work, "merge_shift_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
