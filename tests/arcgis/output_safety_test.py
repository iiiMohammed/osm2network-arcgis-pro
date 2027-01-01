"""No tool replaces or deletes data that exists, in ArcGIS Pro.

    propy tests/arcgis/output_safety_test.py <work_folder>

Gives every tool an output that exists: an old result, one of its own inputs under several spellings of its path, a
road source and the name of a network. With and without overwriteOutput the data must stay as it is.

Writes <work_folder>/output_safety_result.json. Exit code 0 means pass. Needs Network Analyst.
"""
import json
import os
import shutil
import sys

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parking_test import write_town  # noqa: E402
from stations_test import REPO, WGS84, at, new_gdb  # noqa: E402

POINT, LINE, AREA = "POINT", "POLYLINE", "POLYGON"
REFUSALS = ("never replaces data", "already exists", "Same as input", "input file is never changed", "000725")


def make(gdb, name, kind=POINT, folder=None):
    """A layer of the user with three features."""
    folder = folder or gdb
    path = os.path.join(folder, name)
    if arcpy.Exists(path):
        arcpy.management.Delete(path)
    arcpy.management.CreateFeatureclass(folder, name, kind, spatial_reference=WGS84)
    arcpy.management.AddFields(path, [["line", "TEXT"], ["t", "DATE"]])
    with arcpy.da.InsertCursor(path, ["SHAPE@", "line"]) as cur:
        for x in (0, 1000, 2000):
            points = [arcpy.Point(*at(*p)) for p in ((x, 0), (x + 500, 0), (x + 500, 400))]
            cur.insertRow([arcpy.PointGeometry(points[0], WGS84) if kind == POINT else
                           (arcpy.Polyline if kind == LINE else arcpy.Polygon)(arcpy.Array(points), WGS84), "A"])
    return path


def state(path):
    if os.path.splitext(path)[1] in (".osm", ".md", ".xml", ".shp", ".prj", ".cpg", ".shx"):
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            return f.read()
    if not arcpy.Exists(path):
        return None
    with arcpy.da.SearchCursor(path, "*") as cur:
        return sorted(map(repr, cur))


def dots(path):
    base = path[:path.lower().index(".gdb") + 4]
    return os.path.join(base, "..", os.path.basename(base)) + path[len(base):]


def main(work):
    os.makedirs(work, exist_ok=True)
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    tb = arcpy.osm2network
    osm, bad = os.path.join(work, "town.osm"), os.path.join(work, "bad.osm")
    write_town(osm)
    with open(bad, "w") as f:
        f.write("<osm version='0.6'>\n<node id='1' lat='1' lon='1'/>\n")     # cut off
    gdb, net = new_gdb(work, "out.gdb"), new_gdb(work, "net.gdb")
    tb.CreateOSMNetworkDataset(osm, net, "OSM", "OSM_ND")
    nd, roads = os.path.join(net, "OSM", "OSM_ND"), os.path.join(net, "OSM", "Roads")
    arcpy.management.CreateFeatureDataset(gdb, "Sub", WGS84)
    new, merged = os.path.join(gdb, "New"), os.path.join(work, "never.osm")
    os.makedirs(os.path.join(work, "Folder"), exist_ok=True)
    result, failed = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "cases": {}}, []

    def points(name="P"):
        return make(gdb, name)

    def lines():
        return make(gdb, "L", LINE)

    def gps(source, layer, **out):
        return tb.CheckStreetsWithGPSTracks(source, in_points=layer, time_field="t", **out)

    def attempt(label, victim, run, *args):
        before = state(victim)
        try:
            run(*args)
            said = "not refused"
        except Exception as e:
            said = " ".join(str(e).split())[-300:]
        ok = state(victim) == before is not None and any(text in said for text in REFUSALS)
        label = "%s, overwrite %s" % (label, bool(arcpy.env.overwriteOutput))
        result["cases"][label] = {"pass": ok, "said": said}
        if not ok:
            failed.append(label)
            print("FAIL", label, said, flush=True)

    # runs that would fail after the validation
    old_results = {
        "ImportParking": lambda o: tb.ImportParking(bad, o),
        "ImportOSMStations": lambda o: tb.ImportOSMStations(bad, o),
        "ImportOSMTransitLines, lines": lambda o: tb.ImportOSMTransitLines(bad, o, new),
        "ImportOSMTransitLines, stops": lambda o: tb.ImportOSMTransitLines(bad, new, o),
        "OrderStopsAlongLines": lambda o: tb.OrderStopsAlongLines(lines(), ["line", "t"], points(), ["line"], o),
        "FindNearestStations": lambda o: tb.FindNearestStations(nd, points(), points("Q"), o),
        "DriveParkAndWalk": lambda o: tb.DriveParkAndWalk(nd, points(), points("Q"), points("R"), o),
        "MergeStreetsWithOSM, streets": lambda o: tb.MergeStreetsWithOSM(bad, lines(), merged, out_streets=o),
        "MergeStreetsWithOSM, review": lambda o: tb.MergeStreetsWithOSM(bad, lines(), merged, out_review=o),
        "MergeStreetsWithOSM, links": lambda o: tb.MergeStreetsWithOSM(bad, lines(), merged, out_links=o),
        "CheckStreetsWithGPSTracks, streets": lambda o: gps(bad, points(), out_streets=o),
        "CheckStreetsWithGPSTracks, repairs": lambda o: gps(bad, points(), out_repairs=o),
        "CheckOSMDataQuality": lambda o: tb.CheckOSMDataQuality(bad, o),
        "CheckOSMNetwork": lambda o: tb.CheckOSMNetwork(nd, 2, 1, o),
        "SolveODCostMatrix": lambda o: tb.SolveODCostMatrix(nd, points(), points("Q"), o, "No such mode"),
    }
    # the layer is also an input
    own_inputs = {
        "ImportParking": (AREA, lambda v, o: tb.ImportParking(osm, o, v)),
        "OrderStopsAlongLines": (POINT, lambda v, o: tb.OrderStopsAlongLines(lines(), ["line"], v, ["line"], o)),
        "FindNearestStations": (POINT, lambda v, o: tb.FindNearestStations(nd, v, points("Q"), o)),
        "DriveParkAndWalk": (POINT, lambda v, o: tb.DriveParkAndWalk(nd, v, points("Q"), points("R"), o)),
        "MergeStreetsWithOSM, streets": (LINE, lambda v, o: tb.MergeStreetsWithOSM(osm, v, merged, out_streets=o)),
        "MergeStreetsWithOSM, parcels": (AREA, lambda v, o: tb.MergeStreetsWithOSM(osm, lines(), merged, out_streets=o,
                                                                                   in_parcels=v)),
        "CheckStreetsWithGPSTracks": (POINT, lambda v, o: gps(osm, v, out_streets=o)),
        "SolveODCostMatrix": (POINT, lambda v, o: tb.SolveODCostMatrix(nd, v, points("Q"), o)),
    }
    files = {
        "MergeStreetsWithOSM": ("old.osm", lambda o: tb.MergeStreetsWithOSM(bad, lines(), o)),
        "CheckStreetsWithGPSTracks": ("old.osm", lambda o: gps(bad, points(), repair_streets=True, out_osm_file=o)),
        "CheckStreetsWithGPSTracks, no repair": ("old.osm", lambda o: gps(bad, points(), out_osm_file=o)),
        "ApplyGPSRepairs": ("old.osm", lambda o: tb.ApplyGPSRepairs(osm, lines(), o)),
        "DownloadOSMExtract": ("old.osm", lambda o: tb.DownloadOSMExtract("http://127.0.0.1:9/x.osm", o)),
        "CheckOSMDataQuality": ("old.md", lambda o: tb.CheckOSMDataQuality(bad, None, o)),
        "BuildOSMNetworkDataset": ("old.xml", lambda o: tb.BuildOSMNetworkDataset(roads, "OSM_ND", o)),
    }
    for overwrite in (True, False):
        arcpy.env.overwriteOutput = overwrite
        for label, run in old_results.items():
            old = make(gdb, "Old")
            attempt("old result: " + label, old, run, old)
            old = make(gdb, "OldSub", folder=os.path.join(gdb, "Sub"))
            attempt("old result in a dataset: " + label, old, run, os.path.join(gdb, "OldSub"))
            attempt("network: " + label, roads, run, os.path.join(net, "OSM_ND"))
        shape = os.path.join(work, "Old.shp")
        if not arcpy.Exists(shape):
            arcpy.management.CopyFeatures(make(gdb, "Old"), shape)
        attempt("shapefile", shape, old_results["ImportOSMStations"], shape)
        attempt("shapefile without its extension", shape, old_results["ImportOSMStations"], shape[:-4])
        for name in ("Part1.prj", "Part2.cpg", "Part3.shx", "Part4.shp.xml"):    # a file of the user, without its shapefile
            part = os.path.join(work, name)
            with open(part, "w") as f:
                f.write("mine")
            attempt("shapefile beside " + name, part, old_results["ImportOSMStations"],
                    os.path.join(work, name.split(".")[0] + ".shp"))
        for label, (kind, run) in own_inputs.items():
            mine = make(gdb, "Mine", kind)
            for how, target in (("..", dots(mine)), ("exact", mine), ("other case", os.path.join(gdb, "mINE")),
                                (".", os.path.join(gdb, ".", "Mine")), ("wrong dataset", os.path.join(gdb, "Sub", "Mine"))):
                attempt("input by %s: %s" % (how, label), mine, run, mine, target)
                if state(mine) is None:
                    make(gdb, "Mine", kind)
            layer = arcpy.management.MakeFeatureLayer(mine, "mine")[0]
            attempt("input as a layer: " + label, mine, run, layer, mine)
            arcpy.management.Delete(layer)
            mine = make(gdb, "MineSub", kind, os.path.join(gdb, "Sub"))
            attempt("input by its short path: " + label, mine, run, mine, os.path.join(gdb, "MineSub"))
        for label, (name, run) in files.items():
            old = os.path.join(work, name)
            with open(old, "w") as f:
                f.write("old result")
            attempt("file: " + label, old, run, old)
        mine = os.path.join(work, "Input.osm")
        shutil.copy(osm, mine)
        for how, target in (("other case", os.path.join(work, "INPUT.OSM")),
                            ("..", os.path.join(work, "Folder", "..", "Input.osm"))):
            attempt("input file by %s: MergeStreetsWithOSM" % how, mine, tb.MergeStreetsWithOSM, mine, lines(), target)
            attempt("input file by %s: ApplyGPSRepairs" % how, mine, tb.ApplyGPSRepairs, mine, lines(), target)
        for label, target in (("full path", roads), ("short path", os.path.join(net, "Roads"))):
            attempt("road source by its " + label, roads, tb.CheckOSMNetwork, nd, 2, 1, target)

        # two outputs with one name: the second would replace the first
        try:
            tb.MergeStreetsWithOSM(osm, lines(), merged, out_streets=new, out_review=dots(new).replace("New", "nEW"))
            said = "not refused"
        except arcpy.ExecuteError as e:
            said = str(e)
        ok = "used twice" in said and not arcpy.Exists(new) and not os.path.exists(merged)
        result["cases"]["two outputs with one name, overwrite %s" % overwrite] = {"pass": ok, "said": said[-300:]}
        if not ok:
            failed.append("two outputs with one name, overwrite %s" % overwrite)

    # Overwrite Existing Feature Dataset replaces the network and leaves the layers of the user where they are
    again = new_gdb(work, "again.gdb")
    inside = os.path.join(again, "OSM")

    def create(**options):
        tb.CreateOSMNetworkDataset(osm, again, "OSM", "OSM_ND", overwrite=True, **options)
        return tb.CheckOSMNetwork(os.path.join(inside, "OSM_ND"), 5, 1)

    def rebuild():
        tb.BuildOSMNetworkDataset(os.path.join(inside, "Roads"), "OSM_ND")
        return tb.CheckOSMNetwork(os.path.join(inside, "OSM_ND"), 5, 1)

    def check(label, ok, said=""):
        result["cases"][label] = {"pass": bool(ok), "said": said[-300:]}
        if not ok:
            failed.append(label)
            print("FAIL", label, said, flush=True)

    arcpy.management.CreateFeatureDataset(again, "OSM", WGS84)
    arcpy.management.CreateFeatureDataset(again, "Empty", WGS84)
    create()        # over an empty dataset, next to another one
    create()        # nothing else in the dataset
    def with_open_layers(note):
        for label, make_layer, name in (("network", arcpy.na.MakeNetworkDatasetLayer, "OSM_ND"),
                                        ("roads", arcpy.management.MakeFeatureLayer, "Roads")):
            for tool, run in (("Create", create), ("Build", rebuild)):
                make_layer(os.path.join(inside, name), "opened")
                try:
                    run()
                    said = ""
                except Exception as e:
                    said = str(e)
                check("%s while a layer of the %s is open, %s" % (tool, label, note), not said, said)
                arcpy.management.Delete("opened")

    with_open_layers("only our data")
    mine = make(again, "Mine", folder=inside)
    arcpy.management.CreateTopology(inside, "Rules")
    arcpy.management.AddFeatureClassToTopology(os.path.join(inside, "Rules"), mine, 1)
    before, marked = state(mine), os.path.join(inside, "Roads")
    arcpy.management.AddField(marked, "own", "SHORT")
    old = arcpy.Describe(marked).DSID       # a new layer gets a new id
    create()
    check("overwrite keeps a layer of the user", state(mine) == before and arcpy.Exists(os.path.join(inside, "Rules")))
    check("overwrite replaces the roads", arcpy.Describe(marked).DSID != old)
    check("overwrite keeps a field of the user in the roads", bool(arcpy.ListFields(marked, "own")))
    with_open_layers("with a layer of the user")
    check("the layer of the user is the same", state(mine) == before)
    arcpy.management.AddFeatureClassToTopology(os.path.join(inside, "Rules"), marked, 1)
    before = state(marked), state(mine)
    try:
        create()
        said = "not refused"
    except Exception as e:
        said = str(e)
    check("overwrite stops when a topology uses the roads", "Nothing was changed" in said and "Rules" in said
          and (state(marked), state(mine)) == before and arcpy.Exists(os.path.join(inside, "OSM_ND")), said)

    # a new name works, also with overwriting on
    arcpy.env.overwriteOutput = True
    tb.ImportParking(osm, new)
    tb.CheckOSMNetwork(nd, 5, 1, os.path.join(gdb, "Sub", "Routes"))
    ok = len(state(new)) == 2 and state(os.path.join(gdb, "Sub", "Routes"))
    result["cases"]["new outputs"] = {"pass": bool(ok)}
    if not ok:
        failed.append("new outputs")
    result.update(cases_run=len(result["cases"]), failed=failed)
    with open(os.path.join(work, "output_safety_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print("%d cases, %d failed" % (len(result["cases"]), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
