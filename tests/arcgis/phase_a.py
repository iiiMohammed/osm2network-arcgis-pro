"""Run with propy tests/arcgis/phase_a.py <new work folder>. Results in phase_a_result.json.

Check movements using traversed source features, including a gate 11 m from a
parallel road. Refresh the same network, then restore its original inputs.
"""
import gc
import json
import math
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "data" / "phase-a.osm"


def mutate(root):
    """Three independent faults. Preserve IDs on all surviving features."""
    root.remove(root.find("relation[@id='101']"))
    root.find("way[@id='31']/tag[@k='oneway']").set("v", "-1")
    root.find("way[@id='32']/tag[@k='maxspeed']").set("v", "40")


# Independent, interior WGS84 control locations. Never use a junction as a stop.
POINT = {
    11: (5.199, 52.5), 12: (5.2, 52.499), 13: (5.201, 52.5), 14: (5.2, 52.501),
    21: (5.209, 52.5), 22: (5.21, 52.499), 23: (5.211, 52.5), 24: (5.21, 52.501),
    32: (5.2209, 52.5004), 33: (5.2191, 52.5004), 34: (5.2202, 52.5032),
    41: (5.229, 52.5), 42: (5.231, 52.5),
}


def cases(changed):
    """Expected ways in travel order. Only one restriction changes on refresh."""
    for a, b, bypass in [(11, 13, [14, 15]), (12, 13, [14, 15]), (23, 21, [25, 24]), (23, 22, [25, 24])]:
        name = "%d-%d" % (a, b)
        via = [] if changed and b == 13 else bypass
        yield name, "Driving", a, b, [a, *via, b]
        yield name + "-bike", "Cycling", a, b, [a, b]
    yield "allowed-entry", "Driving", 14, 13, [14, 13]
    yield "allowed-exit", "Driving", 23, 24, [23, 24]
    yield "forward", "Driving Distance", 33, 32, [33, 32] if changed else [33, 31, 32]
    yield "reverse", "Driving Distance", 32, 33, [32, 31, 33] if changed else [32, 33]
    yield "cost", "Driving", 32, 34, [32]
    yield "gate", "Driving Distance", 41, 42, [41, 42, 43, 44, 41]
    yield "gate-walk", "Walking", 41, 42, [41, 41]


def verify(observed, changed):
    for name, _, _, _, expected in cases(changed):
        row = observed["routes"][name]
        assert row["ways"] == expected, (name, row, expected)
        assert math.isfinite(row["total"]) and row["total"] > 0, (name, row)
    assert observed["routes"]["gate"]["oids"][0] != observed["routes"]["gate"]["oids"][-1]
    pairs = [[102, 23, 21], [102, 23, 22]]
    if not changed:
        pairs += [[101, 11, 13], [101, 12, 13]]
    assert sorted(observed["turns"]) == sorted(pairs), observed["turns"]


def compare(before, after, restored):
    for result, changed in ((before, False), (after, True), (restored, False)):
        verify(result, changed)
    original, refreshed = before["routes"], after["routes"]
    for name, row in original.items():
        assert math.isclose(row["total"], restored["routes"][name]["total"], rel_tol=0.001), name
        if name in ("11-13", "12-13", "reverse"):
            assert refreshed[name]["total"] < row["total"] * 0.75, name
        elif name == "forward":
            assert refreshed[name]["total"] > row["total"] * 1.5, name
        elif name == "cost":
            assert refreshed[name]["total"] < row["total"] * 0.8, name
        else:
            assert math.isclose(row["total"], refreshed[name]["total"], rel_tol=0.001), name


def _solve(nd, mode, a, b, ways):
    import arcpy

    na = arcpy.nax
    route = na.Route(nd)
    route.travelMode = mode
    route.returnRouteEdges = True
    route.ignoreInvalidLocations = False
    route.searchTolerance = 2
    route.searchToleranceUnits = na.DistanceUnits.Meters
    sr = arcpy.SpatialReference(4326)
    with route.insertCursor(na.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cursor:
        for point in (a, b):
            cursor.insertRow([str(point), arcpy.PointGeometry(arcpy.Point(*POINT[point]), sr)])
    result = route.solve()
    assert result.solveSucceeded and not result.isPartialSolution, result.solverMessages(na.MessageSeverity.All)
    output = na.RouteOutputDataType
    edges = sorted(result.searchCursor(output.RouteEdges, ["ObjectID", "SourceOID"]))
    oids = [oid for _, oid in edges]
    unit = "Kilometers" if mode == "Driving Distance" else "Minutes"
    [(total,)] = list(result.searchCursor(output.Routes, ["Total_" + unit]))
    return dict(ways=[ways[oid] for oid in oids], oids=oids, total=total, unit=unit, mode=mode)


def exercise(nd, changed=False):
    """Run while holding a Network Analyst license. Re-resolve OIDs after each build."""
    import arcpy
    from osm2network import arcgis_ops as ops

    roads = ops._line_source(nd)
    with arcpy.da.SearchCursor(roads, ["OID@", "osm_id"]) as cur:
        ways = {oid: int(wid) for oid, wid in cur}
    turns = []
    fields = ["osm_id", "edge_count", "car_r", "bike_r", "Edge1FID", "Edge2FID"]
    with arcpy.da.SearchCursor(ops.extra_names(roads)[1], fields) as cur:
        for rid, n, car, bike, first, second in cur:
            if int(rid) in (101, 102):
                assert (n, car, bike) == (2, 1, 0), (rid, n, car, bike)
                turns.append([int(rid), ways[first], ways[second]])
    routes = {name: _solve(nd, mode, a, b, ways) for name, mode, a, b, _ in cases(changed)}
    result = dict(turns=turns, routes=routes)
    verify(result, changed)
    return result


def main(work):
    import arcpy

    sys.path.insert(0, str(REPO))
    from osm2network import arcgis_ops as ops

    if not __debug__:
        raise RuntimeError("This test requires Python assertions.")
    work.mkdir(parents=True, exist_ok=True)
    gdb = work / "moves.gdb"
    if gdb.exists():
        raise FileExistsError(gdb)
    tree = ET.parse(FIXTURE)
    mutate(tree.getroot())
    changed = work / "changed.osm"
    tree.write(changed, encoding="utf-8", xml_declaration=True)
    arcpy.management.CreateFileGDB(str(work), gdb.name)
    nd = ops.complete(str(FIXTURE), str(gdb), keep_connected=False, time_zone="W. Europe Standard Time")
    evidence = {"passed": False, "pro": arcpy.GetInstallInfo()["Version"]}
    output = work / "phase_a_result.json"
    try:
        for label, source in (("before", None), ("after", changed), ("restored", FIXTURE)):
            if source:
                assert ops.update_network(nd, str(source), keep_connected=False) == nd
            arcpy.CheckOutExtension("Network")
            try:
                evidence[label] = exercise(nd, label == "after")
            finally:
                arcpy.CheckInExtension("Network")
                gc.collect()
                arcpy.management.ClearWorkspaceCache()
        compare(evidence["before"], evidence["after"], evidence["restored"])
        evidence["passed"] = True
    finally:
        output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
