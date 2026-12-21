"""Run with propy tests/arcgis/ferry_test.py ferry. Writes ferry/ferry_result.json.

Check the Amsterdam ferry in both directions before and after Update. The
test traffic profile slows the approaches at 17:30 but must leave the crossing
at seven minutes. Check direction codes independently of the installed language.
"""
import datetime
import json
import os
import sys
import tempfile

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(REPO, "tests", "data")
FERRY = 690687300
WAYS = [799426461, FERRY, 1197161159]
STOPS = [(4.82689435, 52.41800525), (4.82657112, 52.42138183)]


def solve(nd, mode, ways, reverse, hour=None):
    route = arcpy.nax.Route(nd)
    route.travelMode = mode
    route.returnRouteEdges = True
    route.returnDirections = True
    if hour is not None:
        route.timeOfDay = datetime.datetime(2026, 12, 20, hour, 30)
        route.timeZone = arcpy.nax.TimeZoneUsage.LocalTimeAtLocations
    sr = arcpy.SpatialReference(4326)
    step = -1 if reverse else 1
    with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cur:
        for name, xy in zip(("A", "B"), STOPS[::step]):
            cur.insertRow([name, arcpy.PointGeometry(arcpy.Point(*xy), sr)])
    res = route.solve()
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    out = arcpy.nax.RouteOutputDataType
    edges = sorted(res.searchCursor(out.RouteEdges, ["ObjectID", "SourceOID", "Attr_Minutes"]))
    path = [ways[oid] for _, oid, _ in edges]
    assert path == WAYS[::step], path
    crossing = edges[1][2]
    assert abs(crossing - 7) < 0.001, edges
    [(total,)] = list(res.searchCursor(out.Routes, ["Total_Minutes"]))
    assert 7 < total < 8, total
    # Type 10 also means estimated arrival time on a directions string.
    maneuvers = [t for sub, t in res.searchCursor(out.Directions, ["SubItemType", "Type"]) if sub == 1]
    assert 10 in maneuvers, (path, maneuvers)
    return {"ways": path, "minutes": total, "ferry_minutes": crossing, "maneuvers": maneuvers}


def check(nd):
    fds = os.path.dirname(nd)
    fields = ["OID@", "osm_id", "highway", "toll", "car_min", "walk_min", "bike_min"]
    with arcpy.da.SearchCursor(os.path.join(fds, "Roads"), fields) as cur:
        rows = list(cur)
    ways = {row[0]: int(row[1]) for row in rows}
    assert sorted(ways.values()) == sorted(WAYS), rows
    [(_, _, highway, toll, *minutes)] = [r for r in rows if r[1] == FERRY]
    assert highway == "ferry" and toll == 1 and all(abs(t - 7) < 0.001 for t in minutes), rows

    join = os.path.join(os.path.dirname(fds), "OSM_Roads_DailyProfiles")
    with arcpy.da.SearchCursor(join, ["EdgeFID", "EdgeFrmPos", "EdgeToPos"]) as cur:
        traffic = sorted((ways[oid], a, b) for oid, a, b in cur)
    assert traffic == sorted((wid, a, 1 - a) for wid in WAYS if wid != FERRY for a in (0, 1)), traffic

    modes = arcpy.nax.GetTravelModes(nd)
    assert modes["Driving"].impedance == "TravelTime"
    result = {"highway": highway, "toll": toll, "minutes": minutes, "traffic": traffic}
    for direction, reverse in (("north", False), ("south", True)):
        trips = {name: solve(nd, modes[name], ways, reverse) for name in ("Driving", "Walking", "Cycling")}
        trips["night"] = solve(nd, modes["Driving"], ways, reverse, 3)
        trips["peak"] = solve(nd, modes["Driving"], ways, reverse, 17)
        assert trips["peak"]["minutes"] > trips["night"]["minutes"], trips
        result[direction] = trips
    return result


def main(work):
    work = os.path.abspath(work)
    os.makedirs(work, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="ferry_", dir=work)
    arcpy.management.CreateFileGDB(folder, "ferry.gdb")
    gdb = os.path.join(folder, "ferry.gdb")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    osm = os.path.join(DATA, "amsterdam-car-ferry.osm")
    arcpy.osm2network.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND", time_zone="W. Europe Standard Time",
                                             traffic_profiles=os.path.join(DATA, "traffic_test.csv"))
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "create": check(nd)}
    arcpy.osm2network.UpdateOSMNetworkDataset(nd, osm)
    result["update"] = check(nd)
    result["passed"] = True
    with open(os.path.join(work, "ferry_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))
    print("PASS")


if __name__ == "__main__":
    main(*sys.argv[1:])
