"""Test Import Parking and Drive, Park and Walk in ArcGIS Pro.

    propy tests/arcgis/parking_test.py <work_folder> [input.osm.pbf]

1. A small made-up town with three parking places, where every distance is known.
2. With an extract (not filtered to roads): 10 origins and 10 destinations. The best places must equal the smallest
   sum over all parking places of an origin-destination cost matrix.

Writes <work_folder>/parking_result.json. Exit code 0 means pass. Needs Network Analyst.
"""
import json
import os
import random
import sys
import time

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stations_test import WGS84, at, make_points, new_gdb  # noqa: E402
from osm2network import parking as K, rules  # noqa: E402

FIELDS = ["origin_id", "dest_id", "rank", "leg", "parking", "name", "capacity", "minutes", "meters", "total_min", "end_gap"]


def write_town(path):
    """A street of 3 km. The area at 2000 m has an aisle, the private one is beside the shop at 2500 m."""
    nodes = {1: (0, 0), 2: (2000, 0), 3: (2500, 0), 4: (3000, 0), 5: (2000, 60), 10: (1980, 20), 11: (2020, 20),
             12: (2020, 80), 13: (1980, 80), 20: (2480, 10), 21: (2520, 10), 22: (2520, 40), 23: (2480, 40)}
    ways = [([1, 2, 3, 4], {"highway": "residential"}), ([2, 5], {"highway": "service"}),
            ([10, 11, 12, 13, 10], {"amenity": "parking", "name": "Public", "capacity": "80"}),
            ([20, 21, 22, 23, 20], {"amenity": "parking", "name": "Staff", "access": "private"})]
    with open(path, "w", encoding="utf-8") as f:
        f.write("<osm version='0.6'>\n")
        for nid, p in nodes.items():
            f.write("<node id='%d' lon='%.7f' lat='%.7f'/>\n" % ((nid,) + at(*p)))
        for wid, (refs, tags) in enumerate(ways, 100):
            f.write("<way id='%d'>%s%s</way>\n" % (wid, "".join("<nd ref='%d'/>" % r for r in refs), "".join(
                "<tag k='%s' v='%s'/>" % kv for kv in tags.items())))
        f.write("</osm>\n")


def rows(fc, fields=FIELDS):
    with arcpy.da.SearchCursor(fc, fields) as cur:
        return [dict(zip(fields, r)) for r in cur]


def known_distances(work):
    gdb, osm = new_gdb(work, "parktown.gdb"), os.path.join(work, "parktown.osm")
    write_town(osm)
    tb = arcpy.osm2network
    tb.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND")
    nd, lots, out = os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "Lots"), os.path.join(gdb, "Trips")
    # the user's layer: an area beside the street at 2300 m, in a projected coordinate system
    utm = arcpy.SpatialReference(32638)
    own = arcpy.management.CreateFeatureclass(gdb, "Own", "POLYGON", spatial_reference=utm)[0]
    arcpy.management.AddField(own, "TITLE", "TEXT")
    arcpy.management.AddField(own, "SPACES", "SHORT")
    ring = arcpy.Array([arcpy.Point(*at(*p)) for p in ((2300, 5), (2310, 10), (2310, 30), (2290, 30), (2290, 10), (2300, 5))])
    with arcpy.da.InsertCursor(own, ["SHAPE@", "TITLE", "SPACES"]) as cur:
        cur.insertRow((arcpy.Polygon(ring, WGS84).projectAs(utm), "Mine", 12))
    origins, shops = make_points(gdb, "Origins", [at(100, 0)]), make_points(gdb, "Shops", [at(2500, 0)])
    checks = []

    def check(label, own_args, args, expected):
        for path in (lots, out):        # the tools never replace data
            if arcpy.Exists(path):
                arcpy.management.Delete(path)
        tb.ImportParking(osm, lots, *own_args)
        print(arcpy.GetMessages())
        tb.DriveParkAndWalk(nd, origins, shops, lots, out, *args)
        print(arcpy.GetMessages())
        got = [(r["rank"], r["leg"], r["name"], r["capacity"], round(r["meters"])) for r in rows(out)]
        same = len(got) == len(expected) and all(g[:4] == e[:4] and abs(g[4] - e[4]) <= 6 for g, e in zip(got, expected))
        checks.append({"case": label, "pass": same, "got": got, "expected": expected})

    # the public place is reached on its aisle, 50 m from the street
    check("osm only", (), (), [(1, "Drive", "Public", 80, 1950), (1, "Walk", "Public", 80, 550)])
    walk = next(r for r in rows(out) if r["leg"] == "Walk")
    minutes = walk["meters"] / 1000.0 / rules.WALK_SPEED * 60
    checks.append({"case": "walk time", "pass": abs(walk["minutes"] - minutes) < 0.05, "got": walk["minutes"],
                   "expected": minutes})
    check("with my layer", (own, "TITLE", "SPACES"), (10, 2), [
        (1, "Drive", "Mine", 12, 2200), (1, "Walk", "Mine", 12, 200),
        (2, "Drive", "Public", 80, 1950), (2, "Walk", "Public", 80, 550)])
    check("short walk", (), (2,), [])
    states = {r["name"]: (r["usable"], r["reached"]) for r in rows(lots, ["name", "usable", "reached"])}
    expected = {"Public": (1, "inside"), "Staff": (0, "road")}
    checks.append({"case": "private place", "pass": states == expected, "got": states, "expected": expected})
    return checks


def matrix(nd, mode, starts, goals):
    od = arcpy.nax.OriginDestinationCostMatrix(nd)
    od.travelMode = arcpy.nax.GetTravelModes(nd)[mode]
    od.timeUnits = arcpy.nax.TimeUnits.Minutes
    od.lineShapeType = arcpy.nax.LineShapeType.NoLine
    kinds = arcpy.nax.OriginDestinationCostMatrixInputDataType
    for kind, points in ((kinds.Origins, starts), (kinds.Destinations, goals)):
        with od.insertCursor(kind, ["Name", "SHAPE@"]) as cur:
            for oid, shape in points.items():
                cur.insertRow([str(oid), shape])
    res = od.solve()
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    with res.searchCursor(arcpy.nax.OriginDestinationCostMatrixOutputDataType.Lines,
                          ["OriginName", "DestinationName", "Total_Time"]) as cur:
        return {(int(a), int(b)): t for a, b, t in cur}


def against_matrix(work, osm):
    gdb = new_gdb(work, "parkcity.gdb")
    tb = arcpy.osm2network
    tb.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND")
    nd, lots, out = os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "Lots"), os.path.join(gdb, "Trips")
    start = time.time()
    tb.ImportParking(osm, lots)
    result = {"import_s": round(time.time() - start, 1), "import": arcpy.GetMessages().splitlines()}
    with arcpy.da.SearchCursor(lots, ["OID@", "SHAPE@", "parking"], "usable = 1") as cur:
        places = {r[0]: (r[1], r[2]) for r in cur}
    rnd = random.Random(5)
    near = rnd.sample(sorted(places), 20)
    points = [(places[k][0].firstPoint.X + rnd.uniform(-0.002, 0.002),
               places[k][0].firstPoint.Y + rnd.uniform(-0.002, 0.002)) for k in near]
    origins, goals = make_points(gdb, "Origins", points[:10]), make_points(gdb, "Goals", points[10:])
    start = time.time()
    tb.DriveParkAndWalk(nd, origins, goals, lots, out, 10, 3)
    result.update(solve_s=round(time.time() - start, 1), messages=arcpy.GetMessages().splitlines())
    shapes = []
    for layer in (origins, goals):
        with arcpy.da.SearchCursor(layer, ["OID@", "SHAPE@"]) as cur:
            shapes.append(dict(cur))
    where = {k: v[0] for k, v in places.items()}
    walk = {k: t for k, t in matrix(nd, "Walking", where, shapes[1]).items() if t <= 10}
    best = K.best_places(matrix(nd, "Driving", shapes[0], where), walk, 3)
    got, legs = {}, {}
    for r in rows(out):
        got.setdefault((r["origin_id"], r["dest_id"]), {})[r["rank"]] = r["total_min"]
        legs.setdefault((r["origin_id"], r["dest_id"], r["rank"]), []).append(r)
    wrong = [k for k in set(best) | set(got) if len(got.get(k, ())) != len(best.get(k, ())) or any(
        abs(got[k][n] - row[0]) > 0.01 for n, row in enumerate(best[k], 1))]
    parts = [k for k, v in legs.items() if len(v) != 2 or abs(sum(r["minutes"] for r in v) - v[0]["total_min"]) > 0.05]
    result.update(trips=len(best), different_from_matrix=len(wrong), legs_do_not_add_up=len(parts))
    result["pass"] = bool(best and not wrong and not parts)
    return result


def main(work, osm=None):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                     "OSM2Network.pyt"))
    result = {"known": known_distances(work)}
    if osm:
        result["city"] = against_matrix(work, osm)
    result["pass"] = all(c["pass"] for c in result["known"]) and result.get("city", {"pass": True})["pass"]
    with open(os.path.join(work, "parking_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
