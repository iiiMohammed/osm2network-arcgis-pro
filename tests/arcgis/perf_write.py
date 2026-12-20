"""Compare ways to write and replace the road features in ArcGIS Pro.

    propy tests/arcgis/perf_write.py <input.osm.pbf> <work_folder> [speed profile] [network gdb]

Write methods (all into a projected feature class, same edges):
  A  WKT into a WGS 84 scratch feature class, then the Project tool (what Create does today)
  B  SHAPE@ polylines in WGS 84 straight into the projected feature class
     (InsertCursor projects automatically when the spatial references differ)
  C  SHAPE@JSON with spatialReference 4326 straight into the projected feature class

Delete methods (with a network gdb made by perf_build.py, on a copy of it):
  cursor     UpdateCursor.deleteRow in an edit session (what Update does today)
  deleterows Delete Rows tool
  truncate   Truncate Table tool

Prints JSON: seconds, feature counts and the largest coordinate difference to A.
"""
import json
import os
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import edges as E  # noqa: E402

WGS84 = arcpy.SpatialReference(4326)


def new_fc(ws, name, sr):
    path = os.path.join(ws, name)
    if arcpy.Exists(path):
        arcpy.management.Delete(path)
    arcpy.management.CreateFeatureclass(ws, name, "POLYLINE", spatial_reference=sr)
    for fname, ftype, length, alias in E.FIELDS:
        arcpy.management.AddField(path, fname, ftype, field_length=length, field_alias=alias)
    return path


def wkt(e):
    return "LINESTRING (" + ", ".join("%.8f %.8f" % c for c in e.coords) + ")"


def method_a(edges, gdb, sr, scratch):
    tmp = new_fc(scratch, "perf_tmp_wgs", WGS84)
    with arcpy.da.InsertCursor(tmp, ["SHAPE@WKT"] + E.FIELD_NAMES) as cur:
        for e in edges:
            cur.insertRow([wkt(e)] + list(e.values))
    out = os.path.join(gdb, "W_A")
    if arcpy.Exists(out):
        arcpy.management.Delete(out)
    arcpy.management.Project(tmp, out, sr)
    arcpy.management.Delete(tmp)
    return out


def method_b(edges, gdb, sr):
    out = new_fc(gdb, "W_B", sr)
    with arcpy.da.InsertCursor(out, ["SHAPE@"] + E.FIELD_NAMES) as cur:
        for e in edges:
            line = arcpy.Polyline(arcpy.Array([arcpy.Point(x, y) for x, y in e.coords]), WGS84)
            cur.insertRow([line] + list(e.values))
    return out


def method_c(edges, gdb, sr):
    out = new_fc(gdb, "W_C", sr)
    with arcpy.da.InsertCursor(out, ["SHAPE@JSON"] + E.FIELD_NAMES) as cur:
        for e in edges:
            js = json.dumps({"paths": [e.coords], "spatialReference": {"wkid": 4326}})
            cur.insertRow([js] + list(e.values))
    return out


def max_diff(a, b):
    """Largest vertex distance between the same features of two feature classes (map units)."""
    worst = 0.0
    with arcpy.da.SearchCursor(a, ["SHAPE@"]) as ca, arcpy.da.SearchCursor(b, ["SHAPE@"]) as cb:
        for k, ((ga,), (gb,)) in enumerate(zip(ca, cb)):
            if k % 50:
                continue
            pa, pb = ga.getPart(0), gb.getPart(0)
            for p, q in zip(pa, pb):
                worst = max(worst, abs(p.X - q.X), abs(p.Y - q.Y))
    return worst


def timed(fn, *a):
    t = time.perf_counter()
    out = fn(*a)
    return out, round(time.perf_counter() - t, 2)


def deletes(net_gdb, work):
    res = {}
    for how in ("cursor", "deleterows", "truncate"):
        copy = os.path.join(work, "perf_del_%s.gdb" % how)
        if arcpy.Exists(copy):
            arcpy.management.Delete(copy)
        arcpy.management.Copy(net_gdb, copy)
        roads = os.path.join(copy, "OSM", "Roads")
        n = int(arcpy.management.GetCount(roads)[0])
        t = time.perf_counter()
        try:
            if how == "cursor":
                ed = arcpy.da.Editor(copy)
                ed.startEditing(False, False)
                ed.startOperation()
                with arcpy.da.UpdateCursor(roads, ["OID@"]) as cur:
                    for _ in cur:
                        cur.deleteRow()
                ed.stopOperation()
                ed.stopEditing(True)
            elif how == "deleterows":
                arcpy.management.DeleteRows(roads)
            else:
                arcpy.management.TruncateTable(roads)
            left = int(arcpy.management.GetCount(roads)[0])
            res[how] = {"s": round(time.perf_counter() - t, 2), "rows": n, "left": left}
        except Exception as e:  # noqa: BLE001
            res[how] = {"error": "%s: %s" % (type(e).__name__, str(e)[:300])}
        arcpy.management.Delete(copy)
    return res


def main(osm_file, work, profile="Generic", net_gdb=None):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    ways, ids, lons, lats = E.read_osm(osm_file, log=lambda *_: None)
    edges = E.keep_largest_components(list(E.build_edges(ways, ids, lons, lats, profile=profile)),
                                      log=lambda *_: None)
    sr = arcpy.SpatialReference(E.utm_epsg(float(sorted(lons)[len(lons) // 2]),
                                           float(sorted(lats)[len(lats) // 2])))
    gdb = os.path.join(work, "perf_write.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "perf_write.gdb")
    out = {"edges": len(edges)}
    a, out["A_wkt_scratch_project_s"] = timed(method_a, edges, gdb, sr, arcpy.env.scratchGDB)
    b, out["B_polyline_autoproject_s"] = timed(method_b, edges, gdb, sr)
    c, out["C_json_autoproject_s"] = timed(method_c, edges, gdb, sr)
    for k, fc in (("B", b), ("C", c)):
        out[k + "_count"] = int(arcpy.management.GetCount(fc)[0])
        out[k + "_max_diff_m"] = max_diff(a, fc)
    out["A_count"] = int(arcpy.management.GetCount(a)[0])
    if net_gdb:
        out["delete"] = deletes(net_gdb, work)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    main(*sys.argv[1:])
