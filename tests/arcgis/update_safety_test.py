"""Check in ArcGIS Pro that an update never loses data, and that tiny edges connect.

    propy.bat tests\\arcgis\\update_safety_test.py khobar.osm.pbf C:\\GIS\\work [v0.1.1 checkout] [owner.sde]

- Refresh of a network made by version 0.1.x (needs a checkout of that version).
- Two networks in one geodatabase, only the first with traffic: updating the second keeps
  the traffic rows, and updating the first refreshes them.
- A road with two nodes 7 mm apart can be driven end to end.
- In place update of an enterprise geodatabase (needs an empty .sde connection for tests): a
  failure after the delete keeps every row, and the update succeeds afterwards. The test
  deletes its feature dataset at the end.
"""
import json
import os
import subprocess
import sys

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import arcgis_ops as A  # noqa: E402
from osm2network import template as T  # noqa: E402

TEST_CSV = os.path.join(REPO, "tests", "data", "traffic_test.csv")


def count(table):
    return int(arcpy.management.GetCount(table)[0])


def new_gdb(work, name):
    gdb = os.path.join(work, name)
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, name)
    return gdb


def join_rows(gdb):
    with arcpy.da.SearchCursor(os.path.join(gdb, T.TRAFFIC_JOIN_TABLE), ["EdgeFCID", "EdgeFID"]) as cur:
        return sorted(cur)


def solved(nd):
    return all(ok == tried and tried for ok, tried in A.check_network(nd, pairs=20).values())


def legacy(osm, work, repo):
    gdb = new_gdb(work, "legacy.gdb")
    code = "import sys; from osm2network import arcgis_ops as A; print(A.complete(sys.argv[1], sys.argv[2]))"
    subprocess.run([sys.executable, "-c", code, osm, gdb], cwd=repo, check=True)
    fds = os.path.join(gdb, A.DEFAULT_FDS)
    roads = os.path.join(fds, A.DEFAULT_ROADS)
    old = not arcpy.ListFields(roads, "car_prv")
    before = count(roads)
    nd = A.update_network(os.path.join(fds, A.DEFAULT_NETWORK), osm)
    return {"lacks_new_fields": old, "before": before, "after": count(roads),
            "pass": old and count(roads) > 0 and solved(nd)}


def shared_traffic(osm, work):
    gdb = new_gdb(work, "shared.gdb")
    first = A.complete(osm, gdb, time_zone="Arab Standard Time", traffic=TEST_CSV)
    supports = bool(arcpy.Describe(first).supportsHistoricalTrafficData)
    rows = join_rows(gdb)
    roads = A.import_osm(osm, gdb, "OSM_Second", "Roads_Second")
    second = A.create_network(roads, "Second_ND", time_zone=None)
    plain = bool(arcpy.Describe(second).supportsHistoricalTrafficData)
    A.update_network(second, osm)
    kept = join_rows(gdb) == rows
    A.update_network(first, osm)
    refreshed = len(join_rows(gdb)) == len(rows)
    return {"rows": len(rows), "kept": kept, "refreshed": refreshed, "describe": [supports, plain],
            "pass": bool(rows) and kept and refreshed and [supports, plain] == [True, False]
            and solved(first) and solved(second)}


def tiny_edge(work):
    path = os.path.join(work, "tiny.osm")
    lons = ["0.0", "0.0050000", "0.0050001", "0.01", "0.0050000", "0.0050001"]
    lats = ["51.5"] * 4 + ["51.505", "51.495"]
    nodes = "".join('<node id="%d" version="1" lon="%s" lat="%s"/>' % (i, x, y)
                    for i, (x, y) in enumerate(zip(lons, lats), 1))
    ways = "".join('<way id="%d" version="1">%s<tag k="highway" v="residential"/></way>'
                   % (w, "".join('<nd ref="%d"/>' % n for n in refs))
                   for w, refs in ((1, (1, 2, 3, 4)), (2, (2, 5)), (3, (3, 6))))
    with open(path, "w", encoding="utf-8") as f:
        f.write('<osm version="0.6">%s%s</osm>' % (nodes, ways))
    nd = A.complete(path, new_gdb(work, "tiny.gdb"), keep_connected=False)
    route = arcpy.nax.Route(nd)
    route.travelMode = arcpy.nax.GetTravelModes(nd)["Driving"]
    wgs84 = arcpy.SpatialReference(4326)
    with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["RouteName", "Sequence", "SHAPE@"]) as cur:
        for seq, lon in ((1, 0.001), (2, 0.009)):
            cur.insertRow(["tiny", seq, arcpy.PointGeometry(arcpy.Point(lon, 51.5), wgs84)])
    ok = bool(route.solve().solveSucceeded)
    return {"edges": count(os.path.join(os.path.dirname(nd), A.DEFAULT_ROADS)), "pass": ok}


def in_place(osm, sde):
    name = "OSM_Safety"
    nd = A.complete(osm, sde, fds_name=name)
    roads = A._line_source(nd)
    tables = [roads] + list(A.extra_names(roads))
    before = [count(t) for t in tables]
    write = A._write_extras

    def broken(*_):
        raise arcpy.ExecuteError("forced failure")

    A._write_extras = broken
    try:
        A.update_network(nd, osm, method=A.UPDATE_IN_PLACE)
        failed = False
    except arcpy.ExecuteError as exc:
        failed = "forced failure" in str(exc)
    finally:
        A._write_extras = write
    arcpy.management.ClearWorkspaceCache()
    after_failure = [count(t) for t in tables]
    A.update_network(nd, osm, method=A.UPDATE_IN_PLACE)
    after = [count(t) for t in tables]
    good = failed and before == after_failure == after and before[0] > 0 and solved(nd)
    arcpy.management.Delete(os.path.dirname(nd))
    return {"before": before, "after_failure": after_failure, "after": after, "pass": good}


def main(osm, work, old_repo=None, sde=None):
    os.makedirs(work, exist_ok=True)
    result = {"tiny_edge": tiny_edge(work), "shared_traffic": shared_traffic(osm, work)}
    if old_repo:
        result["legacy"] = legacy(osm, work, old_repo)
    if sde:
        result["in_place"] = in_place(osm, sde)
    ok = all(r["pass"] for r in result.values())
    with open(os.path.join(work, "update_safety_result.json"), "w") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
