"""Trial in ArcGIS Pro: OSM streets + a GTFS timetable -> public transit network -> checked rides.

Run with ArcGIS Pro's Python (propy.bat) on a machine with Network Analyst and a Standard
or Advanced licence:

    propy tests/arcgis/transit_trial.py <input.osm.pbf> <gtfs_folder> <template.xml> <work_folder> <YYYY-MM-DD> [rides]

``gtfs_folder`` is a feed clipped to the area of the OSM file with ``osm2network.gtfs.clip``.
``template.xml`` is TransitNetworkTemplate.xml from Esri's Network Analyst tutorial data; it is
not part of this repository. The steps follow Esri's tutorial "Create and use a network
dataset with public transit data".

The transit network is built in its own geodatabase. The road network is only read, because
Connect Public Transit Data Model To Streets adds vertices to the streets it is given.

Each test ride runs without a change in the timetable. Leaving at its departure time, the
network must arrive no later than the timetable does, and no earlier than gtfs.fastest says
is possible. The template is changed first so that walking inside a station takes time
(gtfs.charge_connectors). Warning 001059 is expected from the connect tool when stations
have entrances (Esri's tool page). Results go to
<work_folder>/transit_result.json. Exit code 0 means pass.
"""
import datetime
import json
import os
import sys
import time

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from osm2network import arcgis_ops, gtfs  # noqa: E402

MODE = "Public transit time"    # travel mode in Esri's template
TOLERANCE_MIN = 0.1             # rounding of times in the network, not a routing allowance


def copy_streets(roads, streets):
    """Copy the roads with the two fields Esri's transit template reads."""
    arcpy.management.CopyFeatures(roads, streets)
    arcpy.management.AddField(streets, "RestrictPedestrians", "TEXT", field_length=1)
    arcpy.management.AddField(streets, "ROAD_CLASS", "SHORT")   # may stay null
    with arcpy.da.UpdateCursor(streets, ["foot_ok", "RestrictPedestrians"]) as rows:
        for foot_ok, _ in rows:
            rows.updateRow([foot_ok, "N" if foot_ok == 1 else "Y"])


def solve(nd, mode, ride, when):
    """Travel time in minutes between the two stops of a ride, or None without a route."""
    wgs84 = arcpy.SpatialReference(4326)
    route = arcpy.nax.Route(nd)
    route.travelMode = mode
    route.timeOfDay = when
    with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["RouteName", "Sequence", "SHAPE@"]) as rows:
        for i, stop in enumerate(ride[:2], 1):
            point = arcpy.Point(float(stop["stop_lon"]), float(stop["stop_lat"]))
            rows.insertRow(["ride", i, arcpy.PointGeometry(point, wgs84)])
    result = route.solve()
    if not result.solveSucceeded:
        return None
    with result.searchCursor(arcpy.nax.RouteOutputDataType.Routes, ["Total_Minutes"]) as rows:
        return next((minutes for (minutes,) in rows), None)


def main(osm_file, feed, template, work, day, count=60):
    os.makedirs(work, exist_ok=True)
    day = datetime.date.fromisoformat(day)
    for name in ("roads.gdb", "transit.gdb"):
        if arcpy.Exists(os.path.join(work, name)):
            arcpy.management.Delete(os.path.join(work, name))
        arcpy.management.CreateFileGDB(work, name)
    out = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "day": str(day), "seconds": {}, "warnings": []}
    summary, out["feed_problems"] = gtfs.check(feed)
    out["feed"] = {k: str(v) if isinstance(v, datetime.date) else v for k, v in summary.items()}

    def step(name, function, *args):
        t = time.time()
        value = function(*args)
        out["seconds"][name] = round(time.time() - t, 1)
        print(name, out["seconds"][name], "s", flush=True)
        return value

    def tool(name, function, *args):
        step(name, function, *args)
        out["warnings"] += [name + ": " + w for w in arcpy.GetMessages(1).splitlines() if w]

    roads = step("import_osm", arcgis_ops.import_osm, osm_file, os.path.join(work, "roads.gdb"))
    fds = os.path.join(work, "transit.gdb", "Transit")
    arcpy.management.CreateFeatureDataset(os.path.dirname(fds), "Transit", arcpy.Describe(roads).spatialReference)
    tool("gtfs_to_model", arcpy.transit.GTFSToPublicTransitDataModel, [feed], fds)
    streets = os.path.join(fds, "Streets")
    step("copy_streets", copy_streets, roads, streets)
    tool("connect_to_streets", arcpy.transit.ConnectPublicTransitDataModelToStreets,
         fds, streets, "100 Meters", "RestrictPedestrians <> 'Y'")

    arcpy.CheckOutExtension("Network")
    try:
        arcpy.env.workspace = fds
        before = set(arcpy.ListDatasets(feature_type="Network") or [])
        with open(template, encoding="utf-8") as f:
            xml = gtfs.charge_connectors(f.read())
        charged = os.path.join(work, "transit_template.xml")
        with open(charged, "w", encoding="utf-8") as f:
            f.write(xml)
        tool("create_network", arcpy.na.CreateNetworkDatasetFromTemplate, charged, fds)
        nd = os.path.join(fds, (set(arcpy.ListDatasets(feature_type="Network")) - before).pop())
        tool("build", arcpy.na.BuildNetwork, nd)
        # Pro's own export of the result is the base for a tool that needs no Esri file
        arcpy.na.CreateTemplateFromNetworkDataset(nd, os.path.join(work, "transit_export.xml"))
        out["counts"] = {n: int(arcpy.management.GetCount(os.path.join(fds, n))[0]) for n in
                         ("Stops", "StopsOnStreets", "StopConnectors", "LineVariantElements", "Streets")}
        out["travel_modes"] = sorted(arcpy.nax.GetTravelModes(nd))
        mode = arcpy.nax.GetTravelModes(nd)[MODE]

        rides = gtfs.direct_rides(feed, day, count, 8 * 3600, 9 * 3600)
        midnight = datetime.datetime.combine(day, datetime.time())
        out["rides"] = []
        t = time.time()
        for ride, least in zip(rides, gtfs.fastest(feed, day, rides)):
            leave, arrive = ride[2:]
            minutes = solve(nd, mode, ride, midnight + datetime.timedelta(seconds=leave))
            walk = solve(nd, mode, ride, None)    # without a time of day the lines are closed
            planned = (arrive - leave) / 60.0
            out["rides"].append({"from": ride[0]["stop_name"], "to": ride[1]["stop_name"],
                                 "leave": str(datetime.timedelta(seconds=leave)), "timetable_min": round(planned, 2),
                                 "network_min": None if minutes is None else round(minutes, 2),
                                 "walk_min": None if walk is None else round(walk, 2),
                                 "least_min": round(least, 2),
                                 "too_fast": minutes is not None and minutes < least - TOLERANCE_MIN,
                                 "ok": minutes is not None and minutes <= planned + TOLERANCE_MIN})
        out["seconds"]["solve"] = round(time.time() - t, 1)
    finally:
        arcpy.CheckInExtension("Network")
    passed = sum(r["ok"] for r in out["rides"])
    faster = sum(r["ok"] and (r["walk_min"] is None or r["network_min"] < r["walk_min"]) for r in out["rides"])
    too_fast = sum(r["too_fast"] for r in out["rides"])
    out.update(passed=passed, tried=len(out["rides"]), faster_than_walking=faster, too_fast=too_fast)
    # walking everywhere would also be "no later" on short rides, so lines must win most of them
    out["ok"] = bool(rides) and passed == len(rides) and not too_fast and faster > len(rides) / 2
    with open(os.path.join(work, "transit_result.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print("%d of %d rides arrive on time, %d faster than walking, %d too fast" % (passed, len(rides), faster, too_fast))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    if len(sys.argv) not in (6, 7):
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:6], *map(int, sys.argv[6:7])))
