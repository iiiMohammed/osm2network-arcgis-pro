"""Alternative routes in ArcGIS Pro: travel modes and scaled-cost line barriers.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/alternatives_test.py <input.osm.pbf> <work_folder>

Builds a network with the Saudi Arabia speed profile, finds car trips whose
Driving route uses a limited access road (motorway), and checks that:

- "Driving Avoiding Highways" solves and uses fewer limited access edges,
- "Driving With Hierarchy" solves,
- a second route found with the first route loaded as a scaled-cost line barrier
  (BarrierType 1, ScaledTimeFactor 3; ArcGIS Pro: Route input data types) shares
  less than the whole of the first route, so a service can offer it as an
  alternative. (Its reported time includes the scaling on shared streets.)

Writes <work_folder>/alternatives_result.json. Exit code 0 means pass.
"""
import json
import os
import random
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

SCALE = 3.0
TRIPS = 5


def solve(nd, mode, a, b, barrier=None):
    r = arcpy.nax.Route(nd)
    r.travelMode = mode
    r.returnRouteEdges = True
    cur = r.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"])
    cur.insertRow(["A", a])
    cur.insertRow(["B", b])
    del cur
    if barrier is not None:
        cur = r.insertCursor(arcpy.nax.RouteInputDataType.LineBarriers,
                             ["Name", "BarrierType", "ScaledTimeFactor", "SHAPE@"])
        cur.insertRow(["first route", 1, SCALE, barrier])
        del cur
    res = r.solve()
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    return res


def summary(res, limited):
    shape, minutes = [r for r in res.searchCursor(arcpy.nax.RouteOutputDataType.Routes,
                                                  ["SHAPE@", "Total_Minutes"])][0]
    oids = [r[0] for r in res.searchCursor(arcpy.nax.RouteOutputDataType.RouteEdges, ["SourceOID"])]
    return {"shape": shape, "minutes": minutes, "edges": set(oids),
            "limited_edges": sum(1 for o in oids if o in limited)}


def main(osm_file, work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    gdb = os.path.join(work, "alternatives.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "alternatives.gdb")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"]}

    t = time.time()
    arcpy.osm2network.CreateOSMNetworkDataset(osm_file, gdb, "OSM", "OSM_ND", None, True, True,
                                              speed_profile="Saudi Arabia")
    result["create_s"] = round(time.time() - t, 2)
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    roads = os.path.join(gdb, "OSM", "Roads")

    modes = arcpy.nax.GetTravelModes(nd)
    for name in ("Driving Avoiding Highways", "Driving With Hierarchy"):
        assert name in modes, sorted(modes)
    assert modes["Driving With Hierarchy"].useHierarchy == "USE_HIERARCHY"
    assert modes["Driving"].useHierarchy == modes["Driving Avoiding Highways"].useHierarchy == "NO_HIERARCHY"

    limited, ends = set(), []
    with arcpy.da.SearchCursor(roads, ["OID@", "limited", "car_ok", "SHAPE@"]) as cur:
        for oid, lim, ok, shape in cur:
            if lim == 1:
                limited.add(oid)
            elif ok == 1 and shape.getLength("GEODESIC", "METERS") > 50:
                ends.append(shape)
    result["limited_edges"] = len(limited)
    assert limited, "no limited access roads in the data"

    rng = random.Random(42)
    trips = []
    for _ in range(200):
        if len(trips) == TRIPS:
            break
        s1, s2 = rng.sample(ends, 2)
        a, b = s1.positionAlongLine(0.5, True), s2.positionAlongLine(0.5, True)
        if a.angleAndDistanceTo(b, "GEODESIC")[1] < 5000:
            continue
        first = summary(solve(nd, "Driving", a, b), limited)
        if not first["limited_edges"]:
            continue
        avoid = summary(solve(nd, "Driving Avoiding Highways", a, b), limited)
        hier = summary(solve(nd, "Driving With Hierarchy", a, b), limited)
        alt = summary(solve(nd, "Driving", a, b, first["shape"]), limited)
        shared = len(alt["edges"] & first["edges"]) / float(len(first["edges"]))
        trips.append({
            "driving_min": round(first["minutes"], 2), "driving_limited_edges": first["limited_edges"],
            "avoid_min": round(avoid["minutes"], 2), "avoid_limited_edges": avoid["limited_edges"],
            "hierarchy_min": round(hier["minutes"], 2),
            "alternative_min": round(alt["minutes"], 2), "alternative_shared_edges": round(shared, 3),
        })
    result["trips"] = trips
    assert len(trips) == TRIPS, "found %d trips over a limited access road" % len(trips)
    assert all(t["avoid_limited_edges"] <= t["driving_limited_edges"] for t in trips), trips
    assert any(t["avoid_limited_edges"] < t["driving_limited_edges"] for t in trips), trips
    assert any(t["alternative_shared_edges"] < 1.0 for t in trips), trips

    result["passed"] = True
    with open(os.path.join(work, "alternatives_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
