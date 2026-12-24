"""Test Import OSM Stations and Find Nearest Stations in ArcGIS Pro.

    propy tests/arcgis/stations_test.py <work_folder> [input.osm.pbf]

1. A small made-up street with two metro stations and a bus stop, where every distance is known.
2. With an extract (not filtered to roads): 100 random origins per travel mode. The stations and
   times must equal those of a solve that ranks every station point, and no time may be below the
   one of an origin-destination cost matrix.

Writes <work_folder>/stations_result.json. Exit code 0 means pass.
"""
import json
import os
import random
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import rules  # noqa: E402

LAT = 24.7
DEG_Y = 1 / 110768.0  # one meter on the WGS 84 ellipsoid at this latitude
DEG_X = 1 / 101194.0
WGS84 = arcpy.SpatialReference(4326)


def at(x, y):
    return 46.7 + x * DEG_X, LAT + y * DEG_Y


def write_town(path):
    metro = {"railway": "station", "station": "subway"}
    nodes = {k: (x, 0, {}) for k, x in enumerate([0, 400, 1000, 1200, 2500, 3000], 1)}
    nodes[5] = (2500, 0, dict(metro, name="B"))
    nodes[10] = (1000, 50, {"railway": "subway_entrance", "ref": "1"})
    nodes[11] = (1200, 50, {"railway": "subway_entrance", "ref": "2"})
    nodes[12] = (1100, 150, dict(metro, name="A"))
    nodes[13] = (400, 5, {"highway": "bus_stop", "name": "Stop"})
    ways = [([1, 2, 3, 4, 5, 6], "residential"), ([3, 10], "footway"), ([4, 11], "footway")]
    with open(path, "w", encoding="utf-8") as f:
        f.write("<osm version='0.6'>\n")
        for nid, (x, y, tags) in nodes.items():
            f.write("<node id='%d' lon='%.7f' lat='%.7f'>%s</node>\n" % (
                (nid,) + at(x, y) + ("".join("<tag k='%s' v='%s'/>" % kv for kv in tags.items()),)))
        for wid, (refs, highway) in enumerate(ways, 100):
            f.write("<way id='%d'>%s<tag k='highway' v='%s'/></way>\n" % (
                wid, "".join("<nd ref='%d'/>" % r for r in refs), highway))
        f.write("</osm>\n")


def make_points(gdb, name, points, spatial_ref=WGS84):
    fc = os.path.join(gdb, name)
    arcpy.management.CreateFeatureclass(gdb, name, "POINT", spatial_reference=spatial_ref)
    with arcpy.da.InsertCursor(fc, ["SHAPE@XY"]) as cur:
        for p in points:
            cur.insertRow([p])
    return fc


def read_routes(fc):
    fields = ["origin_id", "rank", "station", "name", "ref", "minutes", "meters", "origin_gap", "end_gap"]
    with arcpy.da.SearchCursor(fc, fields) as cur:
        return sorted((dict(zip(fields, r)) for r in cur), key=lambda r: (r["origin_id"], r["rank"]))


def new_gdb(work, name):
    gdb = os.path.join(work, name)
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, name)
    return gdb


def known_distances(work):
    gdb = new_gdb(work, "town.gdb")
    osm = os.path.join(work, "town.osm")
    write_town(osm)
    tb = arcpy.osm2network
    tb.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND")
    nd, stations = os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "Stations")
    tb.ImportOSMStations(osm, stations)
    print(arcpy.GetMessages())
    origins = make_points(gdb, "Origins", [at(100, 0), at(1900, 0)])
    checks = []

    def check(label, args, expected):
        out = os.path.join(gdb, "R_" + label)
        tb.FindNearestStations(nd, origins, stations, out, *args)
        print(arcpy.GetMessages())
        got = [(r["origin_id"], r["rank"], r["name"], r["ref"], round(r["meters"]), round(r["end_gap"]))
               for r in read_routes(out)]
        same = len(got) == len(expected) and all(
            g[:4] == e[:4] and abs(g[4] - e[4]) <= 6 and abs(g[5] - e[5]) <= 3 for g, e in zip(got, expected))
        checks.append({"case": label, "pass": same, "got": got, "expected": expected})
        return read_routes(out)

    rows = check("walk", ("Walking", 2, None, ["Metro"]), [
        (1, 1, "A", "1", 950, 0), (1, 2, "B", None, 2400, 0),
        (2, 1, "B", None, 600, 0), (2, 2, "A", "2", 750, 0)])
    minutes = 950 / 1000.0 / rules.WALK_SPEED * 60
    checks.append({"case": "walk time", "pass": abs(rows[0]["minutes"] - minutes) < 0.05,
                   "got": rows[0]["minutes"], "expected": minutes})
    # a car stops on the road, 50 m from the entrance at the end of the footway
    check("drive", ("Driving", 1, None, ["Metro"]), [(1, 1, "A", "1", 900, 50), (2, 1, "B", None, 600, 0)])
    check("limit", ("Walking", 2, 8, ["Metro"]), [(2, 1, "B", None, 600, 0)])
    check("bus", ("Walking", 1, None, ["Bus"]), [(1, 1, "Stop", None, 300, 5), (2, 1, "Stop", None, 1500, 5)])
    return checks


def solve_all(solver, nd, mode, inputs, output, fields, name="Name"):
    """Rows of an analysis from every origin to every station point."""
    solver.travelMode = arcpy.nax.GetTravelModes(nd)[mode]
    solver.timeUnits = arcpy.nax.TimeUnits.Minutes
    for kind, rows in inputs:
        with solver.insertCursor(kind, [name, "SHAPE@"]) as cur:
            for oid, shape in rows.items():
                cur.insertRow([str(oid), shape])
    res = solver.solve()
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    with res.searchCursor(output, fields) as cur:
        return list(cur)


def first_stations(nd, mode, origins, points, count):
    """{origin: [(minutes, station)]}: the first stations when every station point is ranked.

    The tool asks for as few points as it can; this asks for all of them. Both rank by the cost of
    the travel mode, which is higher than the time on roads to avoid, such as private roads.
    """
    kinds = arcpy.nax.ClosestFacilityInputDataType
    cf = arcpy.nax.ClosestFacility(nd)
    cf.travelDirection = arcpy.nax.TravelDirection.ToFacility
    cf.routeShapeType = arcpy.nax.RouteShapeType.NoLine
    cf.defaultTargetFacilityCount = len(points)
    rows = solve_all(cf, nd, mode, ((kinds.Facilities, points), (kinds.Incidents, origins)),
                     arcpy.nax.ClosestFacilityOutputDataType.Routes,
                     ["IncidentID", "FacilityRank", "FacilityID", "Total_Minutes"], "ID")
    best = {}
    for origin, _, point, minutes in sorted(rows, key=lambda r: (int(r[0]), r[1])):
        best.setdefault(int(origin), {}).setdefault(STATION[int(point)], minutes)
    return {o: [(m, k) for k, m in t.items()][:count] for o, t in best.items()}


def smallest_times(nd, mode, origins, points):
    """{origin: {station: minutes}} from another solver, the origin-destination cost matrix."""
    kinds = arcpy.nax.OriginDestinationCostMatrixInputDataType
    od = arcpy.nax.OriginDestinationCostMatrix(nd)
    od.lineShapeType = arcpy.nax.LineShapeType.NoLine
    rows = solve_all(od, nd, mode, ((kinds.Origins, origins), (kinds.Destinations, points)),
                     arcpy.nax.OriginDestinationCostMatrixOutputDataType.Lines,
                     ["OriginName", "DestinationName", "Total_Time"])
    best = {}
    for origin, point, minutes in rows:
        times, key = best.setdefault(int(origin), {}), STATION[int(point)]
        times[key] = min(minutes, times.get(key, 1e9))
    return best


STATION = {}


def against_matrix(work, osm, count=3):
    gdb = new_gdb(work, "city.gdb")
    tb = arcpy.osm2network
    t = time.time()
    tb.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND")
    create_s = time.time() - t
    nd, stations = os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "Stations")
    t = time.time()
    tb.ImportOSMStations(osm, stations)
    out = [{"case": "import", "pass": True, "create_s": round(create_s, 1), "import_s": round(time.time() - t, 1),
            "messages": arcpy.GetMessages().splitlines()}]
    print("\n".join(out[0]["messages"]))
    with arcpy.da.SearchCursor(stations, ["OID@", "SHAPE@", "station", "types"], "access_pt = 1") as cur:
        points, metro = {}, {}
        for oid, shape, key, types in cur:
            points[oid], STATION[oid] = shape, key
            if "Metro" in types:
                metro[oid] = shape
    roads = os.path.join(gdb, "OSM", "Roads")
    for mode, field in (("Walking", "foot_ok"), ("Driving", "car_ok"), ("Cycling", "bike_ok")):
        with arcpy.da.SearchCursor(roads, ["SHAPE@"], field + " = 1") as cur:
            middles = [s.positionAlongLine(0.5, True).firstPoint for (s,) in cur]
        picked = random.Random(42).sample(middles, min(100, len(middles)))
        origins = make_points(gdb, "O_" + mode, [(p.X, p.Y) for p in picked], arcpy.Describe(roads).spatialReference)
        with arcpy.da.SearchCursor(origins, ["OID@", "SHAPE@"]) as cur:
            shapes = dict(cur)
        for label, types, wanted in ((mode, None, points), (mode + " Metro", ["Metro"], metro)):
            if not wanted:
                continue
            routes = os.path.join(gdb, "N_" + label.replace(" ", "_"))
            t = time.time()
            tb.FindNearestStations(nd, origins, stations, routes, mode, count, None, types)
            secs = time.time() - t
            out.append(compare(label, read_routes(routes), first_stations(nd, mode, shapes, wanted, count),
                               smallest_times(nd, mode, shapes, wanted), secs, wanted))
    return out


def compare(label, rows, expected, matrix, secs, points):
    """One result: the tool's routes against the ranking of all points and the times of the matrix.

    No route may be faster than the matrix. by_time counts the origins whose stations are also the
    fastest ones; the others have a faster station over a road to avoid.
    """
    got = {}
    for r in rows:
        got.setdefault(r["origin_id"], []).append((r["minutes"], r["station"]))
    bad = [o for o in set(expected) | set(got)
           if len(got.get(o, ())) != len(expected.get(o, ()))
           or len({k for _, k in got.get(o, ())}) != len(got.get(o, ()))
           or any(abs(a[0] - b[0]) > 0.02 for a, b in zip(got.get(o, ()), expected.get(o, ())))]
    too_fast = sum(m < matrix[o][k] - 0.02 for o, found in got.items() for m, k in found)
    by_time = sum(all(abs(m - t) <= 0.02 for (m, _), t in zip(found, sorted(matrix[o].values())))
                  for o, found in got.items())
    gaps = sorted(r["end_gap"] for r in rows)
    return {"case": label, "pass": not bad and not too_fast and bool(expected), "reached": len(got),
            "differ": len(bad), "too_fast": too_fast, "by_time": by_time,
            "examples": [(o, got.get(o), expected.get(o)) for o in bad[:3]],
            "tool_s": round(secs, 1), "access_points": len(points), "stations": len({STATION[o] for o in points}),
            "end_gap_median_m": gaps[len(gaps) // 2] if gaps else None,
            "end_gap_over_100_m": sum(g > 100 for g in gaps), "routes": len(gaps)}


def main(work, osm=None):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    checks = known_distances(work)
    if osm:
        checks += against_matrix(work, osm)
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "pass": all(c["pass"] for c in checks), "checks": checks}
    with open(os.path.join(work, "stations_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
