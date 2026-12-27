"""Ways to copy the roads and to compare them with their copy. Reads a built network, writes only to a new geodatabase.

    propy tests/arcgis/perf_edits.py <network.gdb> <new_work_folder>

Writes <new_work_folder>/perf_edits.json. Stops when that folder exists.
"""
import json
import os
import sys
import time

import arcpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from osm2network import arcgis_ops as ops  # noqa: E402
from osm2network import changes as C  # noqa: E402

source, work = sys.argv[1:3]
os.makedirs(work)       # stops when it exists: nothing is replaced
gdb = arcpy.management.CreateFileGDB(work, "perf_edits.gdb")[0]
roads = os.path.join(source, "OSM", "Roads")
fds = arcpy.management.CreateFeatureDataset(gdb, "OSM", arcpy.Describe(roads).spatialReference)[0]
out = {"pro": arcpy.GetInstallInfo()["Version"], "rows": int(arcpy.management.GetCount(roads)[0]), "seconds": {}}


def size():
    return sum(os.path.getsize(os.path.join(gdb, f)) for f in os.listdir(gdb) if os.path.isfile(os.path.join(gdb, f))) / 1e6


def run(label, work_of, times=2):
    for n in range(times):
        before, start = size(), time.perf_counter()
        try:
            work_of(n)
            said = round(time.perf_counter() - start, 2)
        except Exception as exc:  # noqa: BLE001
            said = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        out["seconds"].setdefault(label, []).append(said)
        grown = round(size() - before, 1)
        if grown > 1:
            out.setdefault("grown_mb", {})[label] = grown
        print(label, said, grown, flush=True)


def drain(cursor):
    n = 0
    with cursor as rows:
        for _ in rows:
            n += 1
    return n


m, da = arcpy.management, arcpy.da
base = os.path.join(fds, "Base")
run("CopyFeatures into the feature dataset", lambda n: m.CopyFeatures(roads, base if n == 0 else base + str(n)))
run("AddField SHORT on a full copy", lambda n: m.AddField(base if n == 0 else base + str(n), "mark", "SHORT"))
run("CopyFeatures to the root", lambda n: m.CopyFeatures(roads, os.path.join(gdb, "Root%d" % n)))
run("ExportFeatures", lambda n: arcpy.conversion.ExportFeatures(roads, os.path.join(fds, "Export%d" % n)))
run("CopyRows, no geometry", lambda n: m.CopyRows(roads, os.path.join(gdb, "Rows%d" % n)))
run("Copy", lambda n: m.Copy(base, os.path.join(fds, "Copied%d" % n)))


def empty_then_append(n):
    path = os.path.join(fds, "Made%d" % n)
    m.CreateFeatureclass(fds, os.path.basename(path), "POLYLINE", template=base)
    m.Append(roads, path, "NO_TEST")


run("Create from template and Append", empty_then_append)

was, now, keys = ops._compared_fields(roads, base)
run("SearchCursor all fields and WKB", lambda n: drain(da.SearchCursor(roads, ["SHAPE@WKB"] + now)))
run("SearchCursor all fields", lambda n: drain(da.SearchCursor(roads, now)))
run("SearchCursor WKB", lambda n: drain(da.SearchCursor(roads, ["SHAPE@WKB"])))
run("_layer_rows", lambda n: sum(1 for _ in ops._layer_rows(roads, now, keys)))
run("C.find now", lambda n: len(C.find(ops._layer_rows(base, was, keys), ops._layer_rows(roads, now, keys), now)))
shape = arcpy.Describe(roads).shapeFieldName
run("Arrow all fields and WKB", lambda n: da.TableToArrowTable(roads, now + [shape], "", "WKB"))
run("Arrow all fields and ESRISHAPE", lambda n: da.TableToArrowTable(roads, now + [shape], "", "ESRISHAPE"))
run("Arrow all fields", lambda n: da.TableToArrowTable(roads, now))
run("Arrow geometry", lambda n: da.TableToArrowTable(roads, [shape], "", "WKB"))


def arrow_compare(n):
    a, b = (da.TableToArrowTable(path, now + [shape], "", "WKB") for path in (roads, base))
    start = time.perf_counter()
    same = [a.column(i).combine_chunks().equals(b.column(i).combine_chunks()) for i in range(a.num_columns)]
    out["arrow equal columns"] = [sum(same), len(same)]
    out["arrow compare only"] = round(time.perf_counter() - start, 3)
    out["arrow schema"] = str(a.schema)[:3000]


run("Arrow read both and compare", arrow_compare)
import pyarrow  # noqa: E402
out["pyarrow"] = pyarrow.__version__
with open(os.path.join(work, "perf_edits.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, indent=1)
print(json.dumps(out, indent=1))
