"""Run propy tests/arcgis/phase_b.py <new work folder> with Network Analyst.

A synthetic bridge and tunnel meet at the same XY but only a ramp connects
them. Every prohibited trip has matching successful controls on its approaches.
The controls use WGS84 stop positions independent of generated road geometry.
"""
import gc
import json
import math
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "data" / "phase-b.osm"
MODES = ("Driving", "Walking", "Cycling")
ROADS = {71001, 71002, 71003, 71004, 71005, 73001, 73002, 73003, 73011, 74001, 74002, 74003}
ROADS.update(72000 + 10 * j + k for j in range(5) for k in (1, 2, 3))
ARABIC = "\u0637\u0631\u064a\u0642 \u0627\u0644\u0646\u0647\u0631"


def _check_fields(roads):
    import arcpy

    cols = ["OID@", "osm_id", "f_elev", "t_elev", "car_access", "foot_access", "bike_access",
            "ft_delay", "tf_delay", "crossing_min", "wait_min", "ar_source", "en_source", "unpaved"]
    ways = {}
    rows = {k: [] for k in ROADS}
    with arcpy.da.SearchCursor(roads, cols) as cur:
        for oid, wid, *values in cur:
            if wid in rows:
                ways[oid] = int(wid)
                rows[wid].append(dict(zip(cols[2:], values)))
    assert len(ways) == 30 and set(ways.values()) == ROADS, ways
    bridge, tunnel = rows[71001][0]["t_elev"], rows[71003][0]["t_elev"]
    assert bridge == rows[71002][0]["f_elev"] and tunnel == rows[71004][0]["f_elev"] and bridge != tunnel
    assert rows[71002][0]["t_elev"] == rows[71005][0]["f_elev"]
    assert rows[71004][0]["t_elev"] == rows[71005][0]["t_elev"]
    for j, value in enumerate(("private", "destination", "permit")):
        row = rows[72002 + j * 10][0]
        assert all(row[k + "_access"] == value for k in ("car", "foot", "bike")), row
    assert rows[72042][0]["unpaved"] == 1
    assert sum(row["ft_delay"] for row in rows[73002]) == 2
    assert sum(row["tf_delay"] for row in rows[73002]) == 0
    [ferry] = rows[74002]
    assert math.isclose(ferry["crossing_min"], 7, abs_tol=1e-7) and ferry["wait_min"] is None
    assert rows[73011][0]["ar_source"] == "name:ar" and rows[73011][0]["en_source"] == "name:en"
    assert rows[74001][0]["ar_source"] == "name"
    assert rows[71001][0]["ar_source"] is None and rows[71001][0]["en_source"] is None
    return ways


def _solve(nd, ways, mode, a, b, expected, language=None):
    import arcpy

    na = arcpy.nax
    route = na.Route(nd)
    route.travelMode = mode
    route.returnRouteEdges = True
    route.ignoreInvalidLocations = False
    route.searchTolerance = 2
    route.searchToleranceUnits = na.DistanceUnits.Meters
    route.returnDirections = language is not None
    if language:
        route.directionsLanguage = language
    sr = arcpy.SpatialReference(4326)
    with route.insertCursor(na.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cur:
        for label, xy in (("A", a), ("B", b)):
            cur.insertRow([label, arcpy.PointGeometry(arcpy.Point(*xy), sr)])
    res = route.solve()
    if expected is None:
        messages = res.solverMessages(na.MessageSeverity.All)
        assert not res.solveSucceeded and messages, (mode, a, b, messages)
        return dict(blocked=True, codes=[code for code, _ in messages])
    assert res.solveSucceeded and not res.isPartialSolution, res.solverMessages(na.MessageSeverity.All)
    out = na.RouteOutputDataType
    stops = sorted(res.searchCursor(out.Stops, ["Name", "SourceOID", "Status", "PosAlong", "DistanceToNetworkInMeters"]))
    assert len(stops) == 2
    assert [ways[s[1]] for s in stops] == [expected[0], expected[-1]], stops
    assert all(status == 0 and 0 < pos < 1 and 0 <= delta < 2 for _, _, status, pos, delta in stops), stops
    edges = sorted(res.searchCursor(out.RouteEdges, ["ObjectID", "SourceOID", "Attr_Minutes"]))
    path = [ways[oid] for _, oid, _ in edges]
    assert path == expected, (mode, a, b, path, expected)
    [(minutes,)] = list(res.searchCursor(out.Routes, ["Total_Minutes"]))
    assert math.isfinite(minutes) and minutes > 0
    result = dict(ways=path, minutes=minutes, stops=stops, edge_minutes=[e[2] for e in edges])
    if language:
        items = list(res.searchCursor(out.Directions, ["SubItemType", "Type", "Text"]))
        result["maneuvers"] = [t for sub, t, _ in items if sub == 1]
        result["directions"] = [s for _, _, s in items if s]
    return result


def exercise(nd):
    """Use the current network's OIDs to audit actual stop locations and traversed edges."""
    import arcpy
    from osm2network import arcgis_ops as ops

    modes = arcpy.nax.GetTravelModes(nd)
    assert all(mode + " Strict" in modes for mode in MODES), list(modes)
    ways = _check_fields(ops._line_source(nd))
    routes = {}

    def solve(name, a, b, path, mode="Driving", lang=None):
        key = "%s-%s" % (mode, name)
        assert key not in routes
        routes[key] = row = _solve(nd, ways, mode, a, b, path, lang)
        return row

    west, east = (5.299, 52.5), (5.301, 52.5)
    south, north = (5.3, 52.499), (5.3, 52.501)
    solve("bridge", west, east, [71001, 71002])
    solve("tunnel", south, north, [71003, 71004])
    ramp = [71001, 71002, 71005, 71004, 71003]
    solve("change-level", west, south, ramp)
    solve("change-level-back", south, west, ramp[::-1])
    for j, kind in enumerate(("private", "destination", "permit", "gate", "unpaved")):
        y = round(52.5 + 0.002 * j, 6)
        a, b = (5.311, y), (5.315, y)
        i = 72000 + 10 * j
        direct = [i + 1, i + 2, i + 3]
        if kind == "gate":
            direct.insert(2, i + 2)
        for mode in MODES:
            strict = mode + " Strict"
            solve(kind, a, b, direct, mode)
            if kind == "unpaved":
                solve(kind, a, b, direct, strict)
                continue
            # Prove both stops locate on the expected open approaches under
            # the same strict mode before testing the blocked movement.
            solve(kind + "-entry", a, (5.3115, y), [i + 1], strict)
            solve(kind + "-exit", (5.3145, y), b, [i + 3], strict)
            solve(kind, a, b, None, strict)

    a, b = (5.321, 52.5), (5.325, 52.5)
    path = [73001, 73002, 73002, 73002, 73003]
    forward = solve("signals", a, b, path)
    reverse = solve("signals-back", b, a, path[::-1])
    signal_s = 60 * (forward["minutes"] - reverse["minutes"])
    assert abs(signal_s - 2) < 0.02, (forward, reverse)
    for language, name in (("en", "River Road"), ("ar", ARABIC)):
        row = solve(language, (5.321, 52.51), (5.325, 52.51), [73011], lang=language)
        assert any(name in text for text in row["directions"]), row
    a, b = (5.331, 52.5), (5.335, 52.5)
    ferry = solve("ferry", a, b, [74001, 74002, 74003], lang="en")
    assert abs(ferry["edge_minutes"][1] - 7) < 0.001 and 10 in ferry["maneuvers"], ferry
    solve("ferry-back", b, a, None)
    solve("ferry-back", b, a, [74003, 74002, 74001], "Walking")
    return dict(routes=routes, signal_seconds=signal_s)


def main(work):
    import arcpy

    sys.path.insert(0, str(REPO))
    from osm2network import arcgis_ops as ops, lineage

    if not __debug__:
        raise RuntimeError("This test requires assertions.")
    work.mkdir(parents=True, exist_ok=True)
    gdb = work / "levels.gdb"
    if gdb.exists():
        raise FileExistsError(gdb)
    evidence = {"passed": False, "pro": arcpy.GetInstallInfo()["Version"]}
    try:
        arcpy.management.CreateFileGDB(str(work), gdb.name)
        nd = ops.complete(str(FIXTURE), str(gdb), keep_connected=False, time_zone="W. Europe Standard Time")
        for phase in ("created", "refreshed"):
            if phase == "refreshed":
                assert ops.update_network(nd, str(FIXTURE), keep_connected=False) == nd
            arcpy.CheckOutExtension("Network")
            try:
                evidence[phase] = exercise(nd)
                lineage.export(ops._line_source(nd), phase, work / (phase + ".csv"))
            finally:
                arcpy.CheckInExtension("Network")
                gc.collect()
                arcpy.management.ClearWorkspaceCache()
        changes = list(lineage.compare(lineage.read(work / "created.csv"), lineage.read(work / "refreshed.csv")))
        assert len(changes) == 60 and all(change == "matched" for change, _, _ in changes), changes
        evidence["matched_keys"] = len(changes)
        evidence["passed"] = True
    finally:
        (work / "phase_b_result.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
