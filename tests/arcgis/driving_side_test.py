"""Driving side in ArcGIS Pro: left-hand traffic swaps the right and left turn delays.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/driving_side_test.py <input.osm.pbf> <work_folder>

Use an extract from a left-hand traffic country (for example a small county of
England). Builds the network twice, with Driving Side Right and Left, solves the
same car trips on both and checks that every trip solves, that the travel modes
are the same, and that the times differ on some trips (the turn delays differ).
Writes <work_folder>/driving_side_result.json. Exit code 0 means pass.
"""
import json
import os
import random
import sys

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TRIPS = 20


def build(osm_file, work, side):
    gdb = os.path.join(work, "side_%s.gdb" % side.lower())
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, os.path.basename(gdb))
    arcpy.osm2network.CreateOSMNetworkDataset(osm_file, gdb, "OSM", "OSM_ND", None, True, True,
                                              driving_side=side)
    print(arcpy.GetMessages())
    return os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "OSM", "Roads")


def minutes(nd, a, b):
    r = arcpy.nax.Route(nd)
    r.travelMode = "Driving"
    cur = r.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"])
    cur.insertRow(["A", a])
    cur.insertRow(["B", b])
    del cur
    res = r.solve()
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    return [row[0] for row in res.searchCursor(arcpy.nax.RouteOutputDataType.Routes, ["Total_Minutes"])][0]


def main(osm_file, work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"]}
    right_nd, roads = build(osm_file, work, "Right")
    left_nd, _ = build(osm_file, work, "Left")
    assert sorted(arcpy.nax.GetTravelModes(right_nd)) == sorted(arcpy.nax.GetTravelModes(left_nd))

    ends = []
    with arcpy.da.SearchCursor(roads, ["SHAPE@"], "car_ok = 1") as cur:
        for (shape,) in cur:
            if shape.getLength("GEODESIC", "METERS") > 50:
                ends.append(shape.positionAlongLine(0.5, True))
    rng = random.Random(7)
    trips = []
    for _ in range(TRIPS):
        a, b = rng.sample(ends, 2)
        trips.append({"right_min": round(minutes(right_nd, a, b), 3), "left_min": round(minutes(left_nd, a, b), 3)})
    result["trips"] = trips
    differ = sum(1 for t in trips if abs(t["right_min"] - t["left_min"]) > 0.001)
    result["trips_that_differ"] = differ
    assert differ > 0, trips

    result["passed"] = True
    with open(os.path.join(work, "driving_side_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
