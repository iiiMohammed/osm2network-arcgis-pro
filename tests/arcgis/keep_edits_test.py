"""The edits of a user on the roads are found and saved before the roads are replaced, in ArcGIS Pro.

    propy tests/arcgis/keep_edits_test.py <input.osm.pbf> <work_folder>

Creates a network, edits it as a user does, replaces it with Overwrite and with Refresh, and reads what was saved.
Nothing may be reported for a network that nobody edited. Writes <work_folder>/keep_edits_result.json with the time that
saving took. Exit code 0 means pass. Needs Network Analyst.
"""
from collections import Counter
import json
import os
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import arcgis_ops as ops  # noqa: E402

SECONDS = Counter()


def timed(name):
    run = getattr(ops, name)

    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        try:
            return run(*args, **kwargs)
        finally:
            SECONDS[name] += time.perf_counter() - start
    setattr(ops, name, wrapper)


def rows(path):
    fields = ["osm_id", "change", "field", "original", "mine", "SHAPE@LENGTH"]
    with arcpy.da.SearchCursor(path, fields) as cursor:
        return [tuple(row) for row in cursor]


def edit(roads):
    """One edit of each kind. Returns what must be reported."""
    line = arcpy.Describe(roads).spatialReference
    with arcpy.da.SearchCursor(roads, ["OID@", "osm_id", "SHAPE@LENGTH"], "car_ok = 1") as cursor:
        found = Counter()
        streets = []
        for oid, way, length in cursor:
            found[way] += 1
            streets.append((oid, way, length))
    single = [s for s in streets if found[s[1]] == 1 and s[2] > 50][:5]
    named, slow, gone, moved, cut = single
    expected = []
    editor = arcpy.da.Editor(os.path.dirname(os.path.dirname(roads)))
    editor.startEditing(False, False)
    editor.startOperation()

    def update(street, fields, change):
        with arcpy.da.UpdateCursor(roads, fields, "OBJECTID = %d" % street[0]) as cursor:
            for row in cursor:
                change(cursor, row)

    update(named, ["name"], lambda c, r: c.updateRow(["Edited by hand"]))
    expected.append((named[1], "value", "name"))
    update(slow, ["car_kph"], lambda c, r: c.updateRow([7.0]))
    expected.append((slow[1], "value", "car_kph"))
    update(gone, ["OID@"], lambda c, r: c.deleteRow())
    expected.append((gone[1], "deleted", None))

    def move(cursor, row):
        points = [p for part in row[0] for p in part]
        points.insert(1, arcpy.Point(points[0].X + 3, points[0].Y + 4))
        cursor.updateRow([arcpy.Polyline(arcpy.Array(points), line)])
    update(moved, ["SHAPE@"], move)
    expected.append((moved[1], "shape", None))

    # what the Split tool of Pro does: two features with the values of the first
    names = [f.name for f in arcpy.ListFields(roads) if f.type not in ("OID", "Geometry") and f.editable]
    halves = []

    def split(cursor, row):
        halves.append([row[0].segmentAlongLine(0.5, 1, True), *row[1:]])
        cursor.updateRow([row[0].segmentAlongLine(0, 0.5, True), *row[1:]])
    update(cut, ["SHAPE@"] + names, split)
    with arcpy.da.InsertCursor(roads, ["SHAPE@"] + names) as cursor:
        cursor.insertRow(halves[0])
    with arcpy.da.InsertCursor(roads, ["SHAPE@", "name"]) as cursor:
        start = halves[0][0].firstPoint
        cursor.insertRow([arcpy.Polyline(arcpy.Array([start, arcpy.Point(start.X + 60, start.Y + 60)]), line), "New street"])
    expected.append((None, "added", None))
    editor.stopOperation()
    editor.stopEditing(True)
    return expected


def main(osm, work):
    os.makedirs(work, exist_ok=True)
    arcpy.CheckOutExtension("Network")
    for name in ("_save_edits", "_save_originals", "complete", "update_network"):
        timed(name)
    path = os.path.join(work, "keep_edits.gdb")
    if arcpy.Exists(path):
        arcpy.management.Delete(path)
    gdb = arcpy.management.CreateFileGDB(work, "keep_edits.gdb")[0]
    roads, nd = os.path.join(gdb, "OSM", "Roads"), os.path.join(gdb, "OSM", "OSM_ND")
    saved = os.path.join(gdb, "Roads_Edits")
    result, failed = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "checks": {}}, []

    def check(label, ok, said=None):
        result["checks"][label] = {"pass": bool(ok), "said": repr(said)[:600]}
        if not ok:
            failed.append(label)
        print("ok  " if ok else "FAIL", label, "" if ok else repr(said)[:600], flush=True)

    def tables():
        with arcpy.EnvManager(workspace=gdb):
            return sorted(n for n in arcpy.ListFeatureClasses() if "_Before_" in n or "_Edited_" in n or n == "Roads_Edits")

    def create(overwrite=True):
        ops.complete(osm, gdb, overwrite=overwrite, time_zone="UTC")

    def routes(label):
        # the network still solves
        check("routes after " + label, bool(ops.check_network(nd, 5, 1)))

    actions = {"overwrite": create, "refresh": lambda: ops.update_network(nd, osm)}
    create(False)
    for layer in ("Roads", "Roads_Barriers", "Roads_Turns"):
        full = os.path.join(gdb, "OSM", layer)
        check("original of " + layer, arcpy.management.GetCount(full)[0] == arcpy.management.GetCount(full + "_Original")[0])
    with arcpy.EnvManager(extent=arcpy.Extent(0, 0, 1, 1), outputCoordinateSystem=arcpy.SpatialReference(3857)):
        create()        # the environment must not cut or move the copies
    check("nothing is reported without edits, overwrite", tables() == [], tables())
    actions["refresh"]()
    check("nothing is reported without edits, refresh", tables() == [], tables())
    for label, action in actions.items():
        expected = edit(roads)
        before = len(rows(saved)) if arcpy.Exists(saved) else 0
        action()
        got = [r[:3] for r in rows(saved)][before:] if arcpy.Exists(saved) else []
        want = [(None if way is None else str(int(way)), change, field) for way, change, field in expected]
        check("edits are saved, " + label, sorted(got, key=repr) == sorted(want, key=repr), {"got": got, "want": want})
        check("edits have their lines, " + label, all(r[5] and r[5] > 1 for r in rows(saved)))
        routes(label)

    # a barrier that the user edited
    barriers = roads + "_Barriers"
    if int(arcpy.management.GetCount(barriers)[0]):
        with ops._editing(gdb), arcpy.da.UpdateCursor(barriers, ["car_ok"]) as cursor:
            for (value,) in cursor:
                cursor.updateRow([1 - value])
                break
        create()
        found = tables()
        check("an edited barrier layer is saved", len(found) == 2 and found[0].startswith("Roads_Barriers_Edited_"), found)

    # a network of an older version has no copies
    ops._delete_originals(roads)
    actions["refresh"]()
    check("the layers of an older network are saved", sum("_Before_" in n for n in tables()) == 3, tables())
    check("and have copies from then on", len(ops._originals(roads)) == 3)

    result.update(failed=failed, seconds={k: round(v, 1) for k, v in SECONDS.items()},
                  roads=int(arcpy.management.GetCount(roads)[0]))
    with open(os.path.join(work, "keep_edits_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print("%d checks, %d failed" % (len(result["checks"]), len(failed)), result["seconds"])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
