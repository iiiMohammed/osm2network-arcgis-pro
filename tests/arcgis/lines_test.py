"""Test Import OSM Transit Lines and Order Stops Along Lines in ArcGIS Pro.

    propy tests/arcgis/lines_test.py <work_folder> <input.osm.pbf> [type ...]

Runs the tool and checks the written features, by default for metro lines:
1. They hold what osm2network.lines read, in the same order.
2. The two directions of a line visit the same stations in opposite order.
3. Every stop is linked to a station and lies within 50 m of its line.

It also orders the stops of a small made-up bus line that goes out and back on one street, with
fields of different types.

Points 2 and 3 also depend on the OSM data, so the exceptions are listed. Exit code 0 means that
point 1 and the made-up line passed; <work_folder>/lines_result.json has the rest.
"""
import json
import os
import sys

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import lines as L  # noqa: E402


def order_known_line(gdb):
    """Stops of a line in Web Mercator, given in the wrong order."""
    mercator = arcpy.SpatialReference(3857)
    east, north = 5200000, 2840000
    lines, stops = os.path.join(gdb, "Bus_Lines"), os.path.join(gdb, "Bus_Stops")
    arcpy.management.CreateFeatureclass(gdb, "Bus_Lines", "POLYLINE", spatial_reference=mercator)
    arcpy.management.AddFields(lines, [["line", "DOUBLE"], ["direction", "SHORT"]])
    course = [arcpy.Point(east + x, north + y) for x, y in ((0, 0), (1000, 0), (1000, 4), (0, 4))]
    with arcpy.da.InsertCursor(lines, ["SHAPE@", "line", "direction"]) as cur:
        cur.insertRow([arcpy.Polyline(arcpy.Array(course), mercator), 16.0, 1])
    arcpy.management.CreateFeatureclass(gdb, "Bus_Stops", "POINT", spatial_reference=mercator)
    arcpy.management.AddFields(stops, [["line", "TEXT", "", 10], ["direction", "TEXT", "", 10],
                                       ["stop_name", "TEXT", "", 50]])
    with arcpy.da.InsertCursor(stops, ["SHAPE@XY", "line", "direction", "stop_name"]) as cur:
        for name, x, y in (("back 2", 200, 12), ("out 2", 700, -9), ("back 1", 700, 12), ("out 1", 200, -9)):
            cur.insertRow([(east + x, north + y), "16", "1", name])
        cur.insertRow([(east, north), "99", "1", "other line"])
    out = os.path.join(gdb, "Bus_Order")
    arcpy.osm2network.OrderStopsAlongLines(lines, ["line", "direction"], stops, ["line", "direction"], out, "stop_name")
    print(arcpy.GetMessages())
    with arcpy.da.SearchCursor(out, ["stop_order", "name"]) as cur:
        return [name for _, name in sorted(cur)]


def main(work, osm, *types):
    types = list(types) or ["Metro"]
    os.makedirs(work, exist_ok=True)
    gdb = os.path.join(work, "lines.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "lines.gdb")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    lines_fc, stops_fc = os.path.join(gdb, "Lines"), os.path.join(gdb, "Line_Stops")
    arcpy.osm2network.ImportOSMTransitLines(osm, lines_fc, stops_fc, types)
    messages = arcpy.GetMessages().splitlines()

    expected = {n.osm_id: n for n in L.read_lines(osm, types, log=lambda *_: None)}
    fields = ["line_id", "master_id", "ref", "stops", "ways_missing", "stops_missing", "SHAPE@"]
    with arcpy.da.SearchCursor(lines_fc, fields) as cur:
        rows = {int(r[0]): r[1:] for r in cur}
    stops = {}
    with arcpy.da.SearchCursor(stops_fc, ["line_id", "stop_order", "station", "name", "osm_id", "SHAPE@"]) as cur:
        for line, order, *rest in cur:
            stops.setdefault(int(line), []).append((order, *rest))
    for found in stops.values():
        found.sort(key=lambda r: r[0])
    same = set(rows) == set(expected) and all(
        [(k, s.key, s.osm_id) for k, s in enumerate(expected[i].stops, 1)]
        == [(r[0], r[1], int(r[3])) for r in stops.get(i, [])] and rows[i][2] == len(expected[i].stops) for i in rows)

    known = order_known_line(gdb)
    report, by_master = [], {}
    for i, (master, ref, count, ways_missing, stops_missing, shape) in sorted(rows.items(), key=lambda r: str(r[1][1])):
        far = [(r[2], round(r[4].angleAndDistanceTo(shape.queryPointAndDistance(r[4])[0], "GEODESIC")[1]))
               for r in stops.get(i, []) if shape is not None]
        report.append({"line": i, "ref": ref, "stops": count, "parts": shape.partCount if shape else 0,
                       "km": round(shape.getLength("GEODESIC", "KILOMETERS"), 1) if shape else None,
                       "missing": [ways_missing, stops_missing],
                       "first": stops[i][0][2] if i in stops else None, "last": stops[i][-1][2] if i in stops else None,
                       "no_station": [r[2] or r[3] for r in stops.get(i, []) if r[1] == "node/%d" % r[3]],
                       "over_50_m": [f for f in far if f[1] > 50]})
        if master:
            by_master.setdefault(int(master), []).append(i)
    opposite = {rows[ids[0]][1]: [r[1] for r in stops.get(ids[0], [])] == [r[1] for r in stops.get(ids[1], [])][::-1]
                for ids in by_master.values() if len(ids) == 2}
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "known_line": known,
              "pass": same and bool(rows) and known == ["out 1", "out 2", "back 1", "back 2"],
              "opposite_order": opposite, "lines": report, "messages": messages}
    with open(os.path.join(work, "lines_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
