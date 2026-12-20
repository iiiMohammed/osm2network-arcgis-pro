"""Driving side in ArcGIS Pro: left-hand traffic swaps the right and left turn delays.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/driving_side_test.py <work_folder> [<input.osm.pbf>]

1. Direction check on a synthetic four-way junction (always runs, no download).
   Two residential streets cross at one node; every arm is the same length. The
   trip from the south arm to the east arm makes a right turn and the trip to the
   west arm makes a left turn. With Driving Side Right the left turn must cost
   more (it crosses oncoming traffic); with Left the right turn must cost more,
   by the difference of the Local-Local turn delays (OSRM mirrors the turn bias
   for left-hand driving).
2. Real data (optional): an extract from a left-hand traffic country (for example
   a small county of England). Builds the network twice, solves the same car trips
   on both, and checks that every trip solves, that the travel modes are the same,
   and that the times differ on some trips.
Writes <work_folder>/driving_side_result.json. Exit code 0 means pass.
"""
import json
import os
import random
import sys

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import template  # noqa: E402

TRIPS = 20
# four-way junction (lon, lat); 0.003 deg of latitude and 0.0048 deg of longitude
# at 51.5 N are both about 330 m, so the east and west arms have the same length
LON0, LAT0, DLAT, DLON = -0.1, 51.5, 0.003, 0.0048


def write_junction(path):
    nodes = {1: (LON0, LAT0), 2: (LON0, LAT0 - DLAT), 3: (LON0, LAT0 + DLAT),
             4: (LON0 - DLON, LAT0), 5: (LON0 + DLON, LAT0)}
    lines = ["<?xml version='1.0' encoding='UTF-8'?>", "<osm version='0.6' generator='driving_side_test'>"]
    for nid, (lon, lat) in nodes.items():
        lines.append("<node id='%d' version='1' lat='%.7f' lon='%.7f'/>" % (nid, lat, lon))
    for wid, name, refs in ((10, "North South Street", (2, 1, 3)), (11, "East West Street", (4, 1, 5))):
        lines.append("<way id='%d' version='1'>" % wid)
        lines += ["<nd ref='%d'/>" % r for r in refs]
        lines += ["<tag k='highway' v='residential'/>", "<tag k='name' v='%s'/>" % name, "</way>"]
    lines.append("</osm>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def point(lon, lat):
    return arcpy.PointGeometry(arcpy.Point(lon, lat), arcpy.SpatialReference(4326))


def junction_check(work):
    """Right turn vs left turn at one junction, for both driving sides."""
    osm_file = os.path.join(work, "junction.osm")
    write_junction(osm_file)
    delays = {d[0]: d[4] for d in template.TURN_DELAYS if d[1:3] == ("Local", "Local")}
    step = (delays["Left"] - delays["Right"]) / 60.0  # minutes
    south = point(LON0, LAT0 - DLAT / 2)
    east, west = point(LON0 + DLON / 2, LAT0), point(LON0 - DLON / 2, LAT0)
    out = {}
    for side in ("Right", "Left"):
        nd, _ = build(osm_file, work, side, "junction")
        right_turn, left_turn = minutes(nd, south, east), minutes(nd, south, west)
        out[side] = {"right_turn_min": round(right_turn, 4), "left_turn_min": round(left_turn, 4)}
        # the turn across oncoming traffic costs `step` more; the arms are equal
        expected = step if side == "Right" else -step
        assert abs((left_turn - right_turn) - expected) < 0.01, (side, out[side], expected)
    out["expected_difference_min"] = round(step, 4)
    return out


def build(osm_file, work, side, prefix="side"):
    gdb = os.path.join(work, "%s_%s.gdb" % (prefix, side.lower()))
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


def main(work, osm_file=None):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"]}
    result["junction"] = junction_check(work)
    print(json.dumps(result["junction"], indent=2))
    if osm_file:
        real_data(osm_file, work, result)
    result["passed"] = True
    with open(os.path.join(work, "driving_side_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


def real_data(osm_file, work, result):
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


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
