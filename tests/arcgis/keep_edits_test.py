"""The edits of a user on the roads are saved, and put into the new roads, when ArcGIS Pro replaces them.

    propy tests/arcgis/keep_edits_test.py <input.osm.pbf> <work_folder>

Creates a network, edits it as a user does, and replaces it with Overwrite, Refresh, Upgrade and an upgraded copy. After
each step it reads the roads and the layer of edits.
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
    fields = ["osm_id", "change", "field", "state", "original", "mine", "SHAPE@LENGTH"]
    with arcpy.da.SearchCursor(path, fields) as cursor:
        return [tuple(row) for row in cursor]


PUT, OUT = "in the network", "not in the network"


def edit(roads, used):
    """One edit of each kind, on streets that are not in used. Returns what must be reported."""
    line = arcpy.Describe(roads).spatialReference
    with arcpy.da.SearchCursor(roads, ["OID@", "osm_id", "SHAPE@LENGTH"], "car_ok = 1") as cursor:
        found = Counter()
        streets = []
        for oid, way, length in cursor:
            found[way] += 1
            streets.append((oid, way, length))
    single = [s for s in streets if found[s[1]] == 1 and s[2] > 50 and s[1] not in used][:5]
    used.update(s[1] for s in single)
    named, slow, gone, moved, cut = single
    expected = []
    editor = arcpy.da.Editor(os.path.dirname(os.path.dirname(roads)))
    editor.startEditing(False, False)
    editor.startOperation()

    def update(street, fields, change):
        with arcpy.da.UpdateCursor(roads, fields, "OBJECTID = %d" % street[0]) as cursor:
            for row in cursor:
                change(cursor, row)

    update(named, ["name", "checked"], lambda c, r: c.updateRow(["Edited by hand", 3]))
    expected += [(named[1], "value", "name", PUT), (named[1], "value", "checked", PUT)]
    update(slow, ["car_kph"], lambda c, r: c.updateRow([7.0]))
    expected.append((slow[1], "value", "car_kph", PUT))
    update(gone, ["OID@"], lambda c, r: c.deleteRow())
    expected.append((gone[1], "deleted", None, PUT))

    def move(cursor, row):
        points = [p for part in row[0] for p in part]
        points.insert(1, arcpy.Point(points[0].X + 3, points[0].Y + 4))
        cursor.updateRow([arcpy.Polyline(arcpy.Array(points), line)])
    update(moved, ["SHAPE@"], move)
    expected.append((moved[1], "shape", None, OUT))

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
    # the first has no class of road, so the tool cannot put it back
    expected.append((None, "added", None, OUT))
    with arcpy.da.InsertCursor(roads, ["SHAPE@", "name", "highway", "checked", "foot_ok"]) as cursor:
        cursor.insertRow([arcpy.Polyline(arcpy.Array([start, arcpy.Point(start.X - 15, start.Y - 15)]), line), "Drawn by hand",
                          "service", 3, 0])
    expected.append((None, "added", None, PUT))
    editor.stopOperation()
    editor.stopEditing(True)
    return expected


def main(osm, work):
    os.makedirs(work, exist_ok=True)
    arcpy.CheckOutExtension("Network")
    for name in ("_find_edits", "_save_edits", "_save_originals", "_finish_edits", "complete", "update_network"):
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

    backups = os.path.join(work, "backups")
    os.makedirs(backups, exist_ok=True)
    actions = {"overwrite": create, "refresh": lambda: ops.update_network(nd, osm),
               "upgrade": lambda: ops.update_network(nd, osm, action=ops.ACTION_UPGRADE, backup_folder=backups)}
    create(False)
    for layer in ("Roads", "Roads_Barriers", "Roads_Turns"):
        check("record of " + layer, layer.lower() in {name for name, _ in ops._records(roads)})
    with arcpy.EnvManager(extent=arcpy.Extent(0, 0, 1, 1), outputCoordinateSystem=arcpy.SpatialReference(3857)):
        create()        # the environment must not cut or move the record
    check("nothing is reported without edits, overwrite", tables() == [], tables())
    actions["refresh"]()
    check("nothing is reported without edits, refresh", tables() == [], tables())
    # a field of the user with a domain, and the fields that editor tracking fills on every write
    arcpy.management.CreateDomain(gdb, "Checked", "Checked by", "SHORT", "CODED")
    arcpy.management.AddCodedValueToDomain(gdb, "Checked", 3, "On the street")
    arcpy.management.AddField(roads, "checked", "SHORT", field_domain="Checked")
    used, expected = set(), []

    def look(label, layer, table):
        got = [r[:4] for r in rows(table)]
        want = [(None if way is None else str(int(way)), *rest) for way, *rest in expected]
        check("each edit has its state, " + label, sorted(got, key=repr) == sorted(want, key=repr), {"got": got, "want": want})
        check("edits have their lines, " + label, all(r[-1] and r[-1] > 1 for r in rows(table)))
        with arcpy.da.SearchCursor(layer, ["osm_id", "name", "checked", "car_kph", "car_min", "length_m"]) as cursor:
            found = {row[0]: row[1:] for row in cursor}
        wrong = [way for way, change, field, _ in expected if
                 change == "deleted" and way in found or
                 field == "name" and found[way][0] != "Edited by hand" or field == "checked" and found[way][1] != 3 or
                 field == "car_kph" and abs(found[way][3] - found[way][4] / 1000 / 7 * 60) > 1e-3]
        check("the roads have the edits, " + label, not wrong, wrong)
        with arcpy.da.SearchCursor(layer, ["checked", "foot_ok", "car_ok", "car_min", "SHAPE@LENGTH"],
                                   "name = 'Drawn by hand'") as cursor:
            drawn = list(cursor)
        count = sum(change == "added" and state == PUT for _, change, _, state in expected)
        check("the drawn streets are there, " + label, len(drawn) == count and all(
            row[:3] == (3, 0, 1) and row[3] and 5 < row[4] < 25 for row in drawn), drawn)
        check("no other street has them, " + label, sum(v[0] == "Edited by hand" for v in found.values()) ==
              sum(field == "name" for _, _, field, _ in expected))

    for label, action in actions.items():
        expected += edit(roads, used)
        action()
        look(label, roads, saved)
        routes(label)
        if label == "refresh":
            arcpy.management.EnableEditorTracking(roads, "made_by", "made_on", "edited_by", "edited_on", "ADD_FIELDS", "UTC")
    actions["overwrite"]()
    look("overwrite again without new edits", roads, saved)
    check("the field of the user keeps its domain", [f.domain for f in arcpy.ListFields(roads, "checked")] == ["Checked"])
    target = os.path.join(work, "keep_edits_copy.gdb")
    if arcpy.Exists(target):
        arcpy.management.Delete(target)
    arcpy.management.CreateFileGDB(work, "keep_edits_copy.gdb")
    copied = ops.update_network(nd, osm, action=ops.ACTION_COPY, target_gdb=target)
    look("upgraded copy", os.path.join(os.path.dirname(copied), "Roads"), os.path.join(target, "Roads_Edits"))

    # a barrier that the user edited
    barriers = roads + "_Barriers"
    if int(arcpy.management.GetCount(barriers)[0]):
        with ops._editing(gdb), arcpy.da.UpdateCursor(barriers, ["car_ok"]) as cursor:
            for (value,) in cursor:
                cursor.updateRow([1 - value])
                break
        create()
        found = tables()
        check("an edited barrier layer is saved", sum(n.startswith("Roads_Barriers_Edited_") for n in found) == 1, found)

    # a network of an older version has no record. A marked street keeps its values
    ops._empty_originals(roads)
    arcpy.management.Delete(saved)
    named = expected[0][0]
    with ops._editing(gdb), arcpy.da.UpdateCursor(roads, ["osm_id", "keep_edit"]) as cursor:
        for way, _ in cursor:
            if way == named:
                cursor.updateRow([way, 1])
    actions["refresh"]()
    with arcpy.da.SearchCursor(roads, ["osm_id", "name"], "name = 'Edited by hand'") as cursor:
        found = [way for way, _ in cursor]
    check("only the marked street of an older network keeps its name", found == [named], found)
    check("the layers of an older network are saved", sum("_Before_" in n for n in tables()) == 3, tables())
    check("and have a record from then on", len(ops._records(roads)) == 3)

    result.update(failed=failed, seconds={k: round(v, 1) for k, v in SECONDS.items()},
                  roads=int(arcpy.management.GetCount(roads)[0]))
    with open(os.path.join(work, "keep_edits_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print("%d checks, %d failed" % (len(result["checks"]), len(failed)), result["seconds"])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
