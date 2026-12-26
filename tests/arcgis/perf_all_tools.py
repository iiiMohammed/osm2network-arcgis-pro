"""Time every tool of the OSM2Network toolbox on one OSM extract in ArcGIS Pro.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/perf_all_tools.py <input.osm.pbf> <work_folder> <label>
          [speed profile] [time zone] [extract URL]

Runs the tools the way a user does (through the toolbox), in this order, and
records the wall time, the peak memory of the process and whether each tool
succeeded:

  1. Download OSM Extract (only when an extract URL is given)
  2. Check OSM Data Quality
  3. Import OSM Roads, 4. Add OSM Attribute Indexes, 5. Build OSM Network Dataset (step by step)
  6. Create OSM Network Dataset
  7. Check OSM Network (50 routes per travel mode)
  8. Update OSM Network Dataset (with the same extract)
  9. Publish OSM Routing Services: ArcGIS Enterprise mode without a portal (writes the request and
     copies the geodatabase to a data store folder), then the service definition (.sd)

A tool that fails is recorded with its error and the run goes on with the next
one that does not depend on it. Writes <work_folder>/<label>_tools.json.
"""
import json
import os
import shutil
import sys
import time
import traceback

import arcpy

from fresh import fresh

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def peak_mb():
    try:
        import psutil
        info = psutil.Process().memory_info()
        return round(getattr(info, "peak_wset", info.rss) / 1e6)
    except Exception:  # noqa: BLE001
        return None


def size_mb(path):
    total = 0
    if os.path.isfile(path):
        return round(os.path.getsize(path) / 1e6, 1)
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return round(total / 1e6, 1)


def new_gdb(work, name):
    gdb = os.path.join(work, name)
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, name)
    return gdb


def main(osm, work, label, profile="Saudi Arabia", time_zone="Arab Standard Time", url=None):
    work = os.path.abspath(work)
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    tb = arcpy.osm2network
    result = {"label": label, "arcgis_pro": arcpy.GetInstallInfo()["Version"], "tools": []}

    def run(name, fn):
        t = time.perf_counter()
        entry = {"tool": name}
        try:
            fn()
            entry["ok"] = True
        except Exception as e:  # noqa: BLE001
            entry["ok"] = False
            entry["error"] = "%s: %s" % (type(e).__name__, str(e)[-800:])
            traceback.print_exc()
        entry["s"] = round(time.perf_counter() - t, 1)
        entry["peak_mb"] = peak_mb()
        result["tools"].append(entry)
        print(json.dumps(entry))
        with open(os.path.join(work, label + "_tools.json"), "w") as f:
            json.dump(result, f, indent=2)
        return entry["ok"]

    if url:
        dl = fresh(work, label + "_download.osm.pbf")
        run("1. Download OSM Extract", lambda: tb.DownloadOSMExtract(url, dl))
    result["osm_mb"] = size_mb(osm)

    qgdb = new_gdb(work, label + "_quality.gdb")
    run("Check OSM Data Quality", lambda: tb.CheckOSMDataQuality(
        osm, os.path.join(qgdb, "Issues"), fresh(work, label + "_quality.md")))

    sgdb = new_gdb(work, label + "_steps.gdb")
    roads = os.path.join(sgdb, "OSM", "Roads")
    if run("2. Import OSM Roads", lambda: tb.ImportOSMRoads(osm, sgdb, "OSM", None, True, True,
                                                            speed_profile=profile)):
        result["edges"] = int(arcpy.management.GetCount(roads)[0])
        if run("3. Add OSM Attribute Indexes", lambda: tb.AddOSMAttributeIndexes(roads)):
            run("4. Build OSM Network Dataset", lambda: tb.BuildOSMNetworkDataset(
                roads, "OSM_ND", fresh(work, label + "_template.xml"), time_zone))

    gdb = new_gdb(work, label + ".gdb")
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    if run("Create OSM Network Dataset", lambda: tb.CreateOSMNetworkDataset(
            osm, gdb, "OSM", "OSM_ND", None, True, True, time_zone, speed_profile=profile)):
        result["gdb_mb_after_create"] = size_mb(gdb)
        run("Check OSM Network", lambda: tb.CheckOSMNetwork(nd, 50, 42, os.path.join(gdb, "CheckRoutes")))
        if run("Update OSM Network Dataset", lambda: tb.UpdateOSMNetworkDataset(nd, osm, True,
                                                                                speed_profile=profile)):
            result["gdb_mb_after_update"] = size_mb(gdb)
        store = os.path.join(work, label + "_datastore")
        shutil.rmtree(store, ignore_errors=True)
        os.makedirs(store)
        out = os.path.join(work, label + "_publish")
        os.makedirs(out, exist_ok=True)
        run("Publish OSM Routing Services (Enterprise, no portal)", lambda: tb.PublishOSMRoutingServices(
            nd, "ArcGIS Enterprise routing services", out, None, None, None, None, None, store, True, None,
            "Routing", None, None))
        if run("Publish OSM Routing Services (.sd)", lambda: tb.PublishOSMRoutingServices(
                nd, "Service definition with network analysis (.sd)", out, None, None, None, None, None, None,
                False, None, None, None, "OSM_Routing_" + label)):
            result["sd_mb"] = size_mb(os.path.join(out, "OSM_Routing_%s.sd" % label))

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(2)
    main(*sys.argv[1:])
