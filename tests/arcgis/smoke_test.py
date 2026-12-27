"""End-to-end test in ArcGIS Pro: OSM file -> network dataset -> routes.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/smoke_test.py <input.osm.pbf> <work_folder> [speed profile]

It runs the toolbox itself (not only the library), checks the outputs and
writes <work_folder>/smoke_result.json. Exit code 0 means pass.
"""
from collections import Counter
import json
import os
import sys
import time

import arcpy

from xml.sax.saxutils import quoteattr

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from fresh import fresh  # noqa: E402
from osm2network import edges as E  # noqa: E402


def write_subset(osm_file, out_osm):
    """Write the routable ways in the western half of the data to an .osm XML file.

    The cut is the median longitude of the nodes the routable ways use, so it works on any
    extract. The result stands in for an "older", smaller extract of the same area.
    """
    ways, ids, lons, lats = E.read_osm(osm_file, log=lambda *_: None)
    pos = {int(i): k for k, i in enumerate(ids)}
    way_lons = sorted(lons[pos[r]] for w in ways for r in w[2] if r in pos)
    max_lon = way_lons[len(way_lons) // 2]
    keep = [w for w in ways if all(r in pos and lons[pos[r]] < max_lon for r in w[2])]
    used = sorted({r for w in keep for r in w[2]})
    with open(out_osm, "w", encoding="utf-8") as f:
        f.write("<?xml version='1.0' encoding='UTF-8'?>\n<osm version='0.6'>\n")
        for r in used:
            k = pos[r]
            f.write("<node id='%d' lat='%.7f' lon='%.7f'/>\n" % (r, lats[k], lons[k]))
        for wid, tags, refs in keep:
            f.write("<way id='%d'>" % wid)
            f.write("".join("<nd ref='%d'/>" % r for r in refs))
            f.write("".join("<tag k=%s v=%s/>" % (quoteattr(k), quoteattr(v)) for k, v in tags.items()))
            f.write("</way>\n")
        f.write("</osm>\n")
    return len(keep)


CHECKED_MODES = ("Cycling", "Driving", "Walking")  # the modes Check OSM Network solves


def car_speeds(roads):
    """Compare speeds by OSM way, including ways split across density classes."""
    with arcpy.da.SearchCursor(roads, ["osm_id", "car_kph"], "car_ok = 1") as rows:
        return Counter((way, speed) for way, speed in rows)


def main(osm_file, work, profile="Generic"):
    os.makedirs(work, exist_ok=True)
    gdb = os.path.join(work, "smoke.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "smoke.gdb")
    arcpy.env.overwriteOutput = True

    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"]}

    t = time.time()
    arcpy.osm2network.CreateOSMNetworkDataset(osm_file, gdb, "OSM", "OSM_ND", None, True, True,
                                              speed_profile=profile)
    result["speed_profile"] = profile
    result["complete_s"] = round(time.time() - t, 2)
    print(arcpy.GetMessages())

    nd = os.path.join(gdb, "OSM", "OSM_ND")
    roads = os.path.join(gdb, "OSM", "Roads")
    assert arcpy.Exists(nd), "network dataset missing"
    result["edges"] = int(arcpy.management.GetCount(roads)[0])
    expected = car_speeds(roads)
    assert expected, "no car edges"
    result["car_edges"] = sum(expected.values())
    modes = sorted(arcpy.nax.GetTravelModes(nd).keys())
    result["travel_modes"] = modes
    assert modes == sorted(["Driving", "Walking", "Cycling", "Driving Distance", "Driving Avoiding Highways",
                            "Driving With Hierarchy", "Driving Strict", "Walking Strict", "Cycling Strict"]), modes

    routes = os.path.join(gdb, "CheckRoutes")
    arcpy.osm2network.CheckOSMNetwork(nd, 50, 42, routes)
    print(arcpy.GetMessages())
    counts = {}
    with arcpy.da.SearchCursor(routes, ["TravelMode"]) as cur:
        for (m,) in cur:
            counts[m] = counts.get(m, 0) + 1
    result["routes_solved_of_50"] = counts
    for m in CHECKED_MODES:
        assert counts.get(m, 0) >= 48, "too few %s routes: %s" % (m, counts)

    # second run with explicit steps, to cover the step-by-step tools.
    # Feature class names are unique per geodatabase, so it uses its own.
    gdb2 = os.path.join(work, "smoke_steps.gdb")
    if arcpy.Exists(gdb2):
        arcpy.management.Delete(gdb2)
    arcpy.management.CreateFileGDB(work, "smoke_steps.gdb")
    arcpy.osm2network.ImportOSMRoads(osm_file, gdb2, "OSM", None, True, True, speed_profile=profile)
    roads2 = os.path.join(gdb2, "OSM", "Roads")
    assert car_speeds(roads2) == expected, "Import and Create disagree on car speeds"
    arcpy.osm2network.AddOSMAttributeIndexes(roads2)
    tmpl = fresh(work, "osm_network_template.xml")
    arcpy.osm2network.BuildOSMNetworkDataset(roads2, "OSM_ND", tmpl)
    assert os.path.exists(tmpl)
    result["step_by_step"] = "ok"

    # update: build from an older, smaller extract, then update with the full one
    gdb3 = os.path.join(work, "smoke_update.gdb")
    if arcpy.Exists(gdb3):
        arcpy.management.Delete(gdb3)
    arcpy.management.CreateFileGDB(work, "smoke_update.gdb")
    older = os.path.join(work, "older_extract.osm")
    write_subset(osm_file, older)
    arcpy.osm2network.CreateOSMNetworkDataset(older, gdb3, "OSM", "OSM_ND", None, True, True,
                                              speed_profile=profile)
    nd3 = os.path.join(gdb3, "OSM", "OSM_ND")
    roads3 = os.path.join(gdb3, "OSM", "Roads")
    n_old = int(arcpy.management.GetCount(roads3)[0])
    t = time.time()
    arcpy.osm2network.UpdateOSMNetworkDataset(nd3, osm_file, True, speed_profile=profile)
    result["update_s"] = round(time.time() - t, 2)
    print(arcpy.GetMessages())
    n_new = int(arcpy.management.GetCount(roads3)[0])
    result["update_edges"] = [n_old, n_new]
    assert n_new == result["edges"] and n_new > n_old, (n_old, n_new)
    assert car_speeds(roads3) == expected, "Update and Create disagree on car speeds"
    result["speeds_match"] = True
    assert sorted(arcpy.nax.GetTravelModes(nd3).keys()) == modes
    routes3 = os.path.join(gdb3, "CheckRoutes")
    arcpy.osm2network.CheckOSMNetwork(nd3, 20, 7, routes3)
    counts3 = {}
    with arcpy.da.SearchCursor(routes3, ["TravelMode"]) as cur:
        for (m,) in cur:
            counts3[m] = counts3.get(m, 0) + 1
    result["update_routes_solved_of_20"] = counts3
    for m in CHECKED_MODES:
        assert counts3.get(m, 0) >= 19, "too few %s routes after update: %s" % (m, counts3)

    with open(os.path.join(work, "smoke_result.json"), "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))
    print("PASS")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
