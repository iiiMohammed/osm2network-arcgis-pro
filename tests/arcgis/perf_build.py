"""Profile Create and Update OSM Network Dataset stage by stage in ArcGIS Pro.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/perf_build.py <input.osm.pbf> <work_folder> <label> [speed profile] [time zone]

It wraps the functions and geoprocessing tools that Create and Update call with
timers, runs Create (arcgis_ops.complete) and then Update (arcgis_ops.update_network)
on the result, and writes <work_folder>/<label>_build.json with the wall time of
every stage, the edge counts and the geodatabase size. It also exports the
network template and lists the network properties that ArcGIS Pro reports, to
find settings such as the service area index.
"""
import functools
import json
import os
import re
import sys
import time
from collections import OrderedDict

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import arcgis_ops as ops  # noqa: E402
from osm2network import edges as E  # noqa: E402
from osm2network import template as T  # noqa: E402

STAGES = OrderedDict()
_stack = []


def _record(name, secs):
    s = STAGES.setdefault(name, {"calls": 0, "s": 0.0})
    s["calls"] += 1
    s["s"] = round(s["s"] + secs, 3)


def timed(owner, attr, name=None, materialize=False):
    """Replace owner.attr by a wrapper that adds its wall time to STAGES[name]."""
    fn = getattr(owner, attr)
    name = name or attr

    @functools.wraps(fn)
    def wrapper(*a, **k):
        t = time.perf_counter()
        _stack.append(name)
        try:
            out = fn(*a, **k)
            if materialize:
                out = list(out)
            return out
        finally:
            _stack.pop()
            _record(name, time.perf_counter() - t)

    setattr(owner, attr, wrapper)


def instrument():
    timed(E, "read_osm", "read PBF ways+nodes")
    timed(E, "read_extras", "read PBF barriers+turn restrictions")
    timed(E, "build_edges", "split ways into edges + speeds", materialize=True)
    timed(E, "keep_largest_components", "keep largest connected network")
    timed(E, "build_turns", "build turn features")
    timed(ops, "_make_edges", "split + speeds + connected network (incl. the two above)")
    timed(ops, "_insert_edges", "write edges (insert cursor, projected on insert)")
    timed(ops, "_new_roads_fc", "create roads feature class + fields")
    timed(ops, "_load_extras", "write barriers + turns")
    timed(ops, "add_indexes", "attribute indexes")
    timed(ops, "_find_edits", "find the user's edits")
    timed(ops, "_save_edits", "save the user's edits, compare barriers and turns")
    timed(ops, "_save_originals", "record the original roads")
    for name in ("Describe", "Exists", "ListFields"):
        timed(arcpy, name, "every arcpy." + name)
    timed(ops, "_finish_edits", "report the user's edits")
    timed(ops, "_export_template", "export base template")
    timed(ops, "_time_zone_table", "time zone table")
    timed(T, "build_file", "write network template")
    timed(arcpy.management, "Project", "GP Project")
    timed(arcpy.management, "Append", "GP Append")
    timed(arcpy.management, "CreateFeatureDataset", "GP CreateFeatureDataset")
    timed(arcpy.na, "CreateNetworkDataset", "GP CreateNetworkDataset (plain, for template)")
    timed(arcpy.na, "CreateNetworkDatasetFromTemplate", "GP CreateNetworkDatasetFromTemplate")
    timed(arcpy.na, "BuildNetwork", "GP BuildNetwork")
    timed(arcpy.na, "UpdateByGeometry", "GP UpdateByGeometry (link turns)")


def gdb_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def discover(nd, work, label):
    """Network properties that bear on solve speed, as ArcGIS Pro reports them."""
    out = {}
    d = arcpy.Describe(nd)
    for key in ("supportsTurns", "networkType", "buildServiceAreaIndex", "hasServiceAreaIndex",
                "supportsServiceAreaIndex", "isBuildable", "elevationModel"):
        try:
            out[key] = str(getattr(d, key))
        except Exception as e:  # noqa: BLE001
            out[key] = "n/a (%s)" % type(e).__name__
    try:
        out["describe_props"] = sorted(p for p in dir(d) if not p.startswith("_"))
    except Exception:  # noqa: BLE001
        pass
    xml = os.path.join(work, label + "_template.xml")
    if os.path.exists(xml):
        os.remove(xml)
    arcpy.na.CreateTemplateFromNetworkDataset(nd, xml)
    with open(xml, encoding="utf-8-sig") as f:
        text = f.read()
    hits = sorted(set(re.findall(r"<([A-Za-z]*(?:Index|Hierarch|ServiceArea|Dissolv)[A-Za-z]*)>([^<]{0,40})<",
                                 text)))
    out["template_tags"] = ["%s=%s" % h for h in hits]
    return out


def main(osm_file, work, label, profile="Generic", time_zone="UTC"):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    gdb = os.path.join(work, label + ".gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    instrument()
    result = {"label": label, "arcgis_pro": arcpy.GetInstallInfo()["Version"],
              "osm_mb": round(os.path.getsize(osm_file) / 1e6, 2), "speed_profile": profile}

    STAGES.clear()
    t = time.perf_counter()
    nd = ops.complete(osm_file, gdb, "OSM", "OSM_ND", None, True, True, time_zone, profile)
    result["create_s"] = round(time.perf_counter() - t, 2)
    result["create_stages"] = dict(STAGES)
    roads = os.path.join(gdb, "OSM", "Roads")
    result["edges"] = int(arcpy.management.GetCount(roads)[0])
    result["turns"] = int(arcpy.management.GetCount(roads + "_Turns")[0])
    result["barriers"] = int(arcpy.management.GetCount(roads + "_Barriers")[0])
    result["gdb_mb_after_create"] = round(gdb_size(gdb) / 1e6, 1)
    result["discovery"] = discover(nd, work, label)

    STAGES.clear()
    t = time.perf_counter()
    ops.update_network(nd, osm_file, True, profile)
    result["update_s"] = round(time.perf_counter() - t, 2)
    result["update_stages"] = dict(STAGES)
    result["gdb_mb_after_update"] = round(gdb_size(gdb) / 1e6, 1)
    # the network after Update must have the same schema as after Create
    after = discover(nd, work, label + "_after_update")
    with open(os.path.join(work, label + "_template.xml"), encoding="utf-8-sig") as f:
        t_create = f.read()
    with open(os.path.join(work, label + "_after_update_template.xml"), encoding="utf-8-sig") as f:
        t_update = f.read()
    # ids and stamps that a re-created network dataset gets anew
    volatile = r"<(DSID|ClassID|BuildTime)>[^<]*<|<Key>ClientTag</Key><Value[^>]*>[^<]*<"
    result["template_same_after_update"] = re.sub(volatile, "", t_create) == re.sub(volatile, "", t_update)
    result["template_tags_after_update"] = after["template_tags"]
    result["travel_modes_after_update"] = sorted(arcpy.nax.GetTravelModes(nd).keys())

    out = os.path.join(work, label + "_build.json")
    with open(out, "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))
    print("network: " + nd)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(2)
    main(*sys.argv[1:])
