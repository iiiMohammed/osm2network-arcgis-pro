"""Barriers and turn restrictions in ArcGIS Pro.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/turns_barriers_test.py <input.osm.pbf> <work_folder>

Builds a network with the toolbox, checks that the barriers and turns are
network sources, that the turns are linked to their edges, and that
driving routes avoid sampled two-edge "no_*" turns. Checks links again
after Update. See via_way_test.py for multi-edge route checks.
Writes <work_folder>/turns_result.json. Exit code 0 means pass.
"""
import glob
import json
import os
import tempfile
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)


def route_edges(nd, mode, a, b, roads_name):
    """OIDs of the road features the route travels along, in order, or None when it fails.

    RouteTurns lists no rows for turns with only a restriction, so the turn
    check reads the edge sequence instead.
    """
    r = arcpy.nax.Route(nd)
    r.travelMode = mode
    r.returnRouteEdges = True
    cur = r.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"])
    cur.insertRow(["A", a])
    cur.insertRow(["B", b])
    del cur
    res = r.solve()
    if not res.solveSucceeded:
        return None
    out = arcpy.nax.RouteOutputDataType.RouteEdges
    # ObjectID is the travel order (Cumul_Minutes grows with it); RouteEdgeID is the network element id
    rows = sorted(res.searchCursor(out, ["ObjectID", "SourceName", "SourceOID"]))
    return [oid for _, name, oid in rows if name == roads_name]


def passes(edges, e1, e2):
    return any(x == e1 and y == e2 for x, y in zip(edges, edges[1:]))


def turn_build_errors(since):
    """Lines about Roads_Turns in the newest BuildErrors file Pro wrote to TEMP after `since` (the last build)."""
    files = [p for p in glob.glob(os.path.join(tempfile.gettempdir(), "BuildErrors*.txt"))
             if os.path.getmtime(p) >= since]
    if not files:
        return []
    with open(max(files, key=os.path.getmtime), errors="replace") as f:
        return [ln.strip() for ln in f if "Roads_Turns" in ln]


def stop_away_from(line, via, sr):
    """A point on line, 20 % of its length from the end that is not the via junction."""
    first = line.firstPoint
    at_start = abs(first.X - via.X) + abs(first.Y - via.Y) < abs(line.lastPoint.X - via.X) + abs(line.lastPoint.Y - via.Y)
    return line.positionAlongLine(0.8 if at_start else 0.2, True)


def check_links(turns, roads):
    """Validate every required FID. Only two-edge turns can be checked by passes()."""
    slots = arcpy.ListFields(turns, "Edge*FID")
    fields = ["OID@", "SHAPE@", "restriction", "car_r", "edge_count"]
    fields += ["Edge%dFID" % i for i in range(1, len(slots) + 1)]
    with arcpy.da.SearchCursor(roads, ["OID@"]) as cur:
        road_ids = {oid for (oid,) in cur}
    linked = u_turns = 0
    samples = []
    with arcpy.da.SearchCursor(turns, fields) as cur:
        for oid, shape, kind, car, count, *fids in cur:
            assert count is not None and 2 <= count <= len(fids), (oid, count)
            if not all(fid in road_ids for fid in fids[:count]):
                continue
            linked += 1
            if count != 2:
                continue
            e1, e2 = fids[:2]
            u_turns += e1 == e2
            if car and kind and kind.startswith("no_") and e1 != e2 and len(samples) < 30:
                samples.append((oid, shape, e1, e2))
    return linked, u_turns, samples


def main(osm_file, work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    gdb = os.path.join(work, "turns.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "turns.gdb")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"]}

    t = time.time()
    arcpy.osm2network.CreateOSMNetworkDataset(osm_file, gdb, "OSM", "OSM_ND", None, True, True, "Arab Standard Time")
    print(arcpy.GetMessages())
    result["create_s"] = round(time.time() - t, 2)
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    barriers = os.path.join(gdb, "OSM", "Roads_Barriers")
    turns = os.path.join(gdb, "OSM", "Roads_Turns")
    roads = os.path.join(gdb, "OSM", "Roads")
    d = arcpy.Describe(nd)
    result["sources"] = sorted(s.name for s in d.sources)
    assert "Roads_Barriers" in result["sources"] and "Roads_Turns" in result["sources"], result["sources"]
    result["barriers"] = int(arcpy.management.GetCount(barriers)[0])
    with arcpy.da.SearchCursor(barriers, ["car_ok", "foot_ok", "bike_ok"]) as cur:
        result["barriers_closed"] = dict(zip(("car", "foot", "bike"),
                                             [sum(1 for r in rows if not r) for rows in zip(*cur)] or [0, 0, 0]))
    result["turns"] = int(arcpy.management.GetCount(turns)[0])

    linked, u_turns, samples = check_links(turns, roads)
    sr = arcpy.Describe(turns).spatialReference
    result["turns_linked"] = linked
    result["u_turns_linked"] = u_turns
    errors = turn_build_errors(t)
    result["turn_build_errors"] = len(errors)
    assert not errors, errors[:5]
    if result["turns"]:
        assert linked >= 0.95 * result["turns"], (linked, result["turns"])

    # each sampled two-edge no_* turn: stops on its two edges, away from the junction. If driving
    # without the Not Allowed restriction passes the turn, driving with it must not.
    geo = {}
    ids = {e for s_ in samples for e in s_[2:]}
    with arcpy.da.SearchCursor(roads, ["OID@", "SHAPE@"]) as cur:
        for oid, shape in cur:
            if oid in ids:
                geo[oid] = shape
    modes = arcpy.nax.GetTravelModes(nd)
    free = arcpy.nax.TravelMode(modes["Driving"])
    free.name = "Driving, oneway only"
    free.restrictions = [r for r in free.restrictions if "Oneway" in r]
    tested = obeyed = 0
    broken = []
    for oid, shape, e1, e2 in samples:
        via = shape.getPart(0)[1]
        a = stop_away_from(geo[e1], via, sr)
        b = stop_away_from(geo[e2], via, sr)
        free_edges = route_edges(nd, free, a, b, "Roads")
        if not free_edges or not passes(free_edges, e1, e2):
            continue
        tested += 1
        rule_edges = route_edges(nd, modes["Driving"], a, b, "Roads")
        if rule_edges is None or not passes(rule_edges, e1, e2):
            obeyed += 1
        else:
            broken.append(oid)
    result["no_turns_sampled"] = len(samples)
    result["no_turns_tested"] = tested
    result["no_turns_obeyed"] = obeyed
    result["no_turns_broken"] = broken
    assert tested > 0 or not samples, "no sampled turn lies on an unrestricted route"
    assert not broken, broken

    t = time.time()
    arcpy.osm2network.UpdateOSMNetworkDataset(nd, osm_file, True)
    print(arcpy.GetMessages())
    result["update_s"] = round(time.time() - t, 2)
    assert int(arcpy.management.GetCount(turns)[0]) == result["turns"]
    assert int(arcpy.management.GetCount(barriers)[0]) == result["barriers"]

    result["update_turns_linked"] = check_links(turns, roads)[0]
    assert result["update_turns_linked"] == linked, result

    result["passed"] = True
    with open(os.path.join(work, "turns_result.json"), "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("FAIL:", e)
        sys.exit(1)
