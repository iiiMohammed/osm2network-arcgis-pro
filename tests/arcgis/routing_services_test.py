"""Routing services test in ArcGIS Pro: network ready for ArcGIS Enterprise, request and .sd.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst:

    propy tests/arcgis/routing_services_test.py <input.osm.pbf> <work_folder> [time zone]

It builds a network with the toolbox, checks that it supports directions and
has a hierarchy and a time zone, solves a route with directions, runs Publish
OSM Routing Services for both data modes and preview without contacting any server, and writes
<work_folder>/routing_result.json. Exit code 0 means pass.
"""
import json
import os
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)


def main(osm_file, work, time_zone="Arab Standard Time"):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    gdb = os.path.join(work, "routing.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "routing.gdb")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "time_zone": time_zone}

    t = time.time()
    arcpy.osm2network.CreateOSMNetworkDataset(osm_file, gdb, "OSM", "OSM_ND", None, True, True, time_zone)
    result["create_s"] = round(time.time() - t, 2)
    nd = os.path.join(gdb, "OSM", "OSM_ND")

    d = arcpy.Describe(nd)
    result["supports_directions"] = bool(d.supportsDirections)
    result["time_zone_attribute"] = d.timeZoneAttributeName
    result["time_zone_table"] = d.timeZoneTableName
    usage = {a.name: a.usageType for a in d.attributes}
    result["attributes"] = usage
    assert d.supportsDirections, "directions not supported"
    assert d.timeZoneAttributeName == "TimeZoneID", d.timeZoneAttributeName
    assert usage.get("Hierarchy") == "Hierarchy", usage
    assert usage.get("RoadClass") == "Descriptor", usage
    with arcpy.da.SearchCursor(os.path.join(gdb, "TimeZones"), ["MSTIMEZONE"]) as cur:
        assert [r[0] for r in cur] == [time_zone]

    from osm2network import arcgis_ops, routing_services
    problems = routing_services.readiness(arcgis_ops.describe_network(nd))
    result["readiness"] = problems
    assert not [p for p in problems if p[0] == "ERROR"], problems

    # Use interior points in the permitted direction. Endpoints can snap to crossing roads.
    roads = os.path.join(gdb, "OSM", "Roads")
    best = None
    fields = ["SHAPE@", "name", "length_m", "oneway"]
    with arcpy.da.SearchCursor(roads, fields, "car_ok = 1 AND name IS NOT NULL") as cur:
        for shape, name, length, direction in cur:
            if best is None or length > best[2]:
                best = (shape, name, length, direction)
    assert best, "no named car road"
    route = arcpy.nax.Route(nd)
    route.travelMode = "Driving"
    route.returnDirections = True
    route.timeOfDay = None
    cur = route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"])
    start, finish = (0.75, 0.25) if best[3] == "TF" else (0.25, 0.75)
    cur.insertRow(["A", best[0].positionAlongLine(start, True)])
    cur.insertRow(["B", best[0].positionAlongLine(finish, True)])
    del cur
    solved = route.solve()
    assert solved.solveSucceeded, solved.solverMessages(arcpy.nax.MessageSeverity.All)
    texts = [r[0] for r in solved.searchCursor(arcpy.nax.RouteOutputDataType.Directions, ["Text"])]
    result["directions"] = texts[:8]
    assert len(texts) >= 2, texts
    assert any(best[1] in (t or "") for t in texts), (best[1], texts)

    # Enterprise mode without a portal: only the request and the steps are written
    store = os.path.join(work, "datastore")
    if arcpy.Exists(os.path.join(store, "routing.gdb")):
        arcpy.management.Delete(os.path.join(store, "routing.gdb"))
    os.makedirs(store, exist_ok=True)
    out = os.path.join(work, "publish")
    os.makedirs(out, exist_ok=True)
    arcpy.osm2network.PublishOSMRoutingServices(
        nd, "ArcGIS Enterprise routing services", out, None, None, None, None, None, store, True, None,
        "Routing", None, None)
    print(arcpy.GetMessages())
    report = os.path.join(out, "routing_services_request.txt")
    with open(report, encoding="utf-8") as f:
        text = f.read()
    assert "/routing.gdb/OSM/OSM_ND" in text, text
    assert arcpy.Exists(os.path.join(store, "routing.gdb", "OSM", "OSM_ND"))
    result["request_written"] = True

    # Service definition mode
    t = time.time()
    arcpy.osm2network.PublishOSMRoutingServices(
        nd, "Service definition with network analysis (.sd)", out, None, None, None, None, None, None, False,
        None, None, None, "OSM_Routing_Khobar")
    print(arcpy.GetMessages())
    sd = os.path.join(out, "OSM_Routing_Khobar.sd")
    assert os.path.exists(sd)
    result["sd_mb"] = round(os.path.getsize(sd) / 1e6, 2)
    result["sd_s"] = round(time.time() - t, 2)

    # Preview must keep both the server and the local output folder untouched.
    preview = os.path.join(work, "preview")
    os.makedirs(preview, exist_ok=True)
    assert not os.listdir(preview)
    arcpy.osm2network.PublishOSMRoutingServices(
        nd, "Standalone routing service", preview, service_name="City", service_folder="Routing",
        data_mode="Reference Registered Data", overwrite_service=True, preview_publish=True,
        validate_services=True, validation_points="4.891,52.373 4.899,52.377")
    assert not os.listdir(preview)
    assert "Local preview only" in arcpy.GetMessages()
    result["preview"] = True

    arcpy.osm2network.PublishOSMRoutingServices(
        nd, "Service definition with network analysis (.sd)", out, service_name="RefCity",
        data_mode="Reference Registered Data")
    assert os.path.getsize(os.path.join(out, "RefCity.sd")) > 0
    result["reference_staged"] = True

    result["passed"] = True
    with open(os.path.join(work, "routing_result.json"), "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("FAIL:", e)
        sys.exit(1)
