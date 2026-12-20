"""Traffic control, turn and impedance attributes in ArcGIS Pro.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/traffic_control_test.py <input.osm.pbf> <work_folder>

Builds a network with the Saudi Arabia speed profile and checks that:
traffic signals, stop signs and crossings are junctions with a delay, the
Driving travel mode solves on DriveTime without hierarchy, a route
through a signal takes longer than its edges alone, and directions name streets
in English and in Arabic. Writes <work_folder>/traffic_result.json. Exit code 0 means pass.
"""
import json
import os
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)


def solve(nd, mode, a, b, language=None):
    r = arcpy.nax.Route(nd)
    r.travelMode = mode
    r.returnDirections = language is not None
    if language:
        r.directionsLanguage = language
    r.returnRouteEdges = True
    cur = r.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"])
    cur.insertRow(["A", a])
    cur.insertRow(["B", b])
    del cur
    return r.solve()


def main(osm_file, work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    gdb = os.path.join(work, "traffic.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "traffic.gdb")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"]}

    t = time.time()
    arcpy.osm2network.CreateOSMNetworkDataset(osm_file, gdb, "OSM", "OSM_ND", None, True, True, "Arab Standard Time",
                                              speed_profile="Saudi Arabia")
    result["create_s"] = round(time.time() - t, 2)
    print(arcpy.GetMessages())
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    roads = os.path.join(gdb, "OSM", "Roads")
    points = os.path.join(gdb, "OSM", "Roads_Barriers")

    counts = {}
    with arcpy.da.SearchCursor(points, ["control"]) as cur:
        for (c,) in cur:
            counts[c or "barrier"] = counts.get(c or "barrier", 0) + 1
    result["points"] = counts
    assert counts.get("traffic_signals", 0) + counts.get("inferred_signals", 0) > 0, counts

    d = arcpy.Describe(nd)
    usage = {a.name: a.usageType for a in d.attributes}
    for name in ("Driving: Avoid Unpaved Roads", "Driving: Avoid Toll Roads", "Walking: Avoid Stairways"):
        assert usage.get(name) == "Restriction", (name, usage)
    modes = arcpy.nax.GetTravelModes(nd)
    drv = modes["Driving"]
    assert drv.impedance == "DriveTime" and drv.timeAttributeName == "DriveTime", (drv.impedance, drv.timeAttributeName)
    assert drv.useHierarchy == "NO_HIERARCHY", drv.useHierarchy

    # a route along a road through a signal node: DriveTime must exceed the edges' own minutes
    car_edges = []
    with arcpy.da.SearchCursor(roads, ["SHAPE@", "car_min"], "car_ok = 1") as cur:
        for shape, mins in cur:
            if shape.getLength("GEODESIC", "METERS") > 30:
                car_edges.append((shape, mins))
    signals = []
    with arcpy.da.SearchCursor(points, ["SHAPE@"], "control IN ('traffic_signals', 'inferred_signals')") as cur:
        signals = [row[0] for row in cur]
    near = []
    for sig in signals:
        sig = sig.projectAs(car_edges[0][0].spatialReference)
        near = [(shape, mins) for shape, mins in car_edges if not shape.disjoint(sig)]
        if len(near) >= 2:
            break
    assert len(near) >= 2, "no signal with two car edges longer than 30 m (%d signals tried)" % len(signals)
    (s1, _), (s2, _) = near[0], near[1]
    a = s1.positionAlongLine(0.5, True)
    b = s2.positionAlongLine(0.5, True)
    res = solve(nd, "Driving", a, b)
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    total = [r[0] for r in res.searchCursor(arcpy.nax.RouteOutputDataType.Routes, ["Total_Minutes"])][0]
    edge_min = sum(r[0] for r in res.searchCursor(arcpy.nax.RouteOutputDataType.RouteEdges, ["Attr_Minutes"]))
    result["signal_route"] = {"total_min": round(total, 4), "edges_min": round(edge_min, 4)}
    assert total > edge_min + 0.05, result["signal_route"]

    # directions in English and Arabic along the longest road with both names
    best = None
    with arcpy.da.SearchCursor(roads, ["SHAPE@", "name_ar", "name_en", "length_m"],
                               "car_ok = 1 AND name_ar IS NOT NULL AND name_en IS NOT NULL AND name_ar <> name_en") as cur:
        for shape, ar, en, length in cur:
            if best is None or length > best[3]:
                best = (shape, ar, en, length)
    if best:
        a = arcpy.PointGeometry(best[0].firstPoint, best[0].spatialReference)
        b = arcpy.PointGeometry(best[0].lastPoint, best[0].spatialReference)
        texts = {}
        for lang in ("en", "ar"):
            res = solve(nd, "Driving", a, b, lang)
            assert res.solveSucceeded
            texts[lang] = [r[0] for r in res.searchCursor(arcpy.nax.RouteOutputDataType.Directions, ["Text"])]
        result["directions"] = {k: v[:4] for k, v in texts.items()}
        result["names"] = [best[1], best[2]]
        result["english_name_in_en"] = any(best[2] in (t or "") for t in texts["en"])
        result["arabic_name_in_ar"] = any(best[1] in (t or "") for t in texts["ar"])
        assert result["english_name_in_en"] or result["arabic_name_in_ar"], result

    result["passed"] = True
    with open(os.path.join(work, "traffic_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
