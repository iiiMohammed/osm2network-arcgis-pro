"""Test Check Streets With GPS Tracks and Apply GPS Repairs in ArcGIS Pro.

    propy tests/arcgis/gps_test.py <work_folder> [input.osm.pbf]

1. A made-up town with a one-way street of the wrong direction, a street that is missing and a street that ends 25 m
   short of another. Made-up drives show all three. The repaired file must give the expected routes.
2. With an extract: two made-up drives along its own routes. The tool must run and propose nothing against them.

Writes <work_folder>/gps_result.json. Exit code 0 means pass. Needs Network Analyst.
"""
import datetime as dt
import json
import math
import os
import sys
import time

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fresh import fresh  # noqa: E402
from stations_test import REPO, WGS84, at, new_gdb  # noqa: E402
from osm2network import gps  # noqa: E402

TODAY = dt.datetime.now(dt.timezone.utc).replace(hour=8, minute=0, second=0, microsecond=0)


def write_town(path):
    """Two streets of 1 km, 300 m apart and joined in the west and east. The northern one is one-way to the east."""
    nodes = {n: (100 * n, 0) for n in range(1, 12)}
    nodes.update({20 + n: (100 * n, 300) for n in range(1, 12)})
    nodes.update({40: (800, 25), 41: (800, 250)})
    ways = [(list(range(1, 12)), {"highway": "secondary"}),
            (list(range(21, 32)), {"highway": "tertiary", "oneway": "yes", "name": "North"}),
            ([1, 21], {"highway": "tertiary"}), ([11, 31], {"highway": "tertiary"}), ([40, 41], {"highway": "residential"})]
    with open(path, "w", encoding="utf-8") as f:
        f.write("<osm version='0.6'>\n")
        for n, p in nodes.items():
            f.write("<node id='%d' lon='%.7f' lat='%.7f'/>\n" % ((n,) + at(*p)))
        for w, (refs, tags) in enumerate(ways, 101):
            f.write("<way id='%d'>%s%s</way>\n" % (w, "".join("<nd ref='%d'/>" % r for r in refs), "".join(
                "<tag k='%s' v='%s'/>" % kv for kv in tags.items())))
        f.write("</osm>\n")


def write_gpx(path, corners, day, ms=12.5, place=at):
    t, points = TODAY - dt.timedelta(days=day), []
    for a, b in zip(corners, corners[1:]):
        n = max(1, int(math.dist(a, b) / ms))
        for i in range(n):
            t += dt.timedelta(seconds=1)
            points.append((t,) + tuple(place(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)))
    with open(path, "w", encoding="utf-8") as f:
        f.write("<gpx version='1.1' xmlns='http://www.topografix.com/GPX/1/1'><trk><trkseg>%s</trkseg></trk></gpx>" % "".join(
            "<trkpt lon='%.7f' lat='%.7f'><time>%s</time></trkpt>" % (x, y, t.strftime("%Y-%m-%dT%H:%M:%SZ"))
            for t, x, y in points))
    return path


def rows(fc, fields):
    with arcpy.da.SearchCursor(fc, fields) as cur:
        return sorted(cur, key=str)


def meters(work, name, osm, trips):
    """Driving distance of each trip on a network made from the file, or None without a route."""
    gdb = new_gdb(work, name + ".gdb")
    arcpy.osm2network.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND", keep_connected=False)
    nd, out = os.path.join(gdb, "OSM", "OSM_ND"), []
    for trip in trips:
        route = arcpy.nax.Route(nd)
        route.travelMode = arcpy.nax.GetTravelModes(nd)["Driving"]
        with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cur:
            for k, p in enumerate(trip):
                cur.insertRow([str(k), arcpy.PointGeometry(arcpy.Point(*at(*p)), WGS84)])
        res = route.solve()
        if not res.solveSucceeded:
            out.append(None)
            continue
        with res.searchCursor(arcpy.nax.RouteOutputDataType.Routes, ["Total_Kilometers"]) as cur:
            out.append(round(1000 * next(iter(cur))[0]))
    return out


def town(work):
    osm, tb, checks = os.path.join(work, "gpstown.osm"), arcpy.osm2network, []
    write_town(osm)
    gdb = new_gdb(work, "gps.gdb")
    driven, repairs = os.path.join(gdb, "Driven"), os.path.join(gdb, "Repairs")
    gpx = []
    for day in (1, 2):
        for name, corners in (("west", [(1090, 300), (110, 300)]), ("cross", [(110, 0), (500, 0), (500, 300), (110, 300)]),
                              ("link", [(800, 240), (800, 0), (1090, 0)])):
            gpx.append(write_gpx(os.path.join(work, "%s%d.gpx" % (name, day)), corners, day))

    def check(label, got, expected):
        checks.append({"case": label, "pass": got == expected, "got": got, "expected": expected})

    tb.CheckStreetsWithGPSTracks(osm, ";".join(gpx), out_streets=driven, out_repairs=repairs)
    print(arcpy.GetMessages())
    kinds = rows(repairs, ["kind", "source", "sure", "drives", "back"])
    check("proposals", sorted(set(map(list_of, kinds))), sorted([
        "missing link|own|1|2|0", "missing street|own|1|2|0", "wrong direction|own|1|2|0"]))
    states = {r[0] for r in rows(driven, ["status"])}
    check("driven streets", sorted(states), ["confirmed", "driven against its direction"])

    # the same drives as a point layer: two vehicles on one day
    layer = os.path.join(gdb, "TrackPoints")
    arcpy.management.CreateFeatureclass(gdb, "TrackPoints", "POINT", spatial_reference=arcpy.SpatialReference(3857))
    for name, kind in (("seen", "DATE"), ("trip", "TEXT"), ("car", "LONG")):
        arcpy.management.AddField(layer, name, kind)
    with arcpy.da.InsertCursor(layer, ["SHAPE@", "seen", "trip", "car"]) as cur:
        for path in gpx:
            day, trip = int(path[-5]), os.path.basename(path)
            for p in gps.read_gpx([path])[0].points:
                when = dt.datetime.fromtimestamp(p[0], dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(days=day)
                cur.insertRow([arcpy.PointGeometry(arcpy.Point(*p[1:]), WGS84).projectAs(arcpy.SpatialReference(3857)),
                               when, trip, day])
    for least in (2, 3):
        found = os.path.join(gdb, "Repairs%d" % least)
        tb.CheckStreetsWithGPSTracks(osm, in_points=layer, time_field="seen", trip_field="trip", vehicle_field="car",
                                     min_drives=least, out_repairs=found)
        print(arcpy.GetMessages())
        got = sorted(set(map(list_of, rows(found, ["kind", "source", "sure", "drives", "back"]))))
        check("proposals from a point layer, %d drives" % least, got, [] if least == 3 else [
            "missing link|own|1|2|0", "missing street|own|1|2|0", "wrong direction|own|1|2|0"])

    trips = [[(1000, 300), (200, 300)], [(450, 0), (450, 300)], [(800, 200), (800, 0)]]
    fixed = fresh(work, "gpstown-fixed.osm")
    tb.CheckStreetsWithGPSTracks(osm, ";".join(gpx), repair_streets=True, out_osm_file=fixed)
    print(arcpy.GetMessages())
    before, after = meters(work, "gpsbefore", osm, trips), meters(work, "gpsafter", fixed, trips)
    near = [abs((a or 0) - b) <= 10 for a, b in zip(after, (800, 400, 200))]
    checks.append({"case": "routes on the repaired streets", "pass": all(near) and before[2] is None and min(before[:2]) > 900,
                   "got": {"before": before, "after": after}, "expected": "after: 800, 400, 200"})

    layer = arcpy.management.MakeFeatureLayer(repairs, "accepted", "kind = 'wrong direction'")[0]
    some = fresh(work, "gpstown-some.osm")
    tb.ApplyGPSRepairs(osm, layer, some)
    print(arcpy.GetMessages())
    with open(some, encoding="utf-8") as f:
        text = f.read()
    check("only the selected proposals", [text.count('v="-1"'), text.count("<way ")], [1, 5])

    try:
        tb.CheckStreetsWithGPSTracks(osm)
        failed = False
    except arcpy.ExecuteError:
        failed = True
    check("an error without tracks", failed, True)
    return checks


def list_of(row):
    return "|".join(map(str, row))


def city(work, osm):
    """Drives made from routes of the network itself, so no proposal is right."""
    gdb, tb = new_gdb(work, "gpscity.gdb"), arcpy.osm2network
    tb.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND")
    nd, roads = os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "OSM", "Roads")
    with arcpy.da.SearchCursor(roads, ["SHAPE@XY"], "highway = 'secondary'", spatial_reference=WGS84) as cur:
        spots = [r[0] for r in cur]
    route = arcpy.nax.Route(nd)
    route.travelMode = arcpy.nax.GetTravelModes(nd)["Driving"]
    with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cur:
        for k in (0, len(spots) // 3, 2 * len(spots) // 3, len(spots) - 1):
            cur.insertRow([str(k), arcpy.PointGeometry(arcpy.Point(*spots[k]), WGS84)])
    res = route.solve()
    if not res.solveSucceeded:
        return {"pass": False, "messages": [str(m) for m in res.solverMessages(arcpy.nax.MessageSeverity.All)]}
    with res.searchCursor(arcpy.nax.RouteOutputDataType.Routes, ["SHAPE@"]) as cur:
        shape = next(iter(cur))[0].projectAs(WGS84)
    base = shape.firstPoint
    kx, ky = 111320.0 * math.cos(math.radians(base.Y)), 110574.0
    line = [((p.X - base.X) * kx, (p.Y - base.Y) * ky) for part in shape for p in part if p]
    gpx = [write_gpx(os.path.join(work, "city%d.gpx" % d), line, d, 12.0, lambda x, y: (base.X + x / kx, base.Y + y / ky))
           for d in (1, 2)]
    out, driven = os.path.join(gdb, "Repairs"), os.path.join(gdb, "Driven")
    start = time.time()
    tb.CheckStreetsWithGPSTracks(osm, ";".join(gpx), out_streets=driven, out_repairs=out)
    result = {"seconds": round(time.time() - start, 1), "messages": arcpy.GetMessages().splitlines(),
              "repairs": int(arcpy.management.GetCount(out)[0]), "driven": int(arcpy.management.GetCount(driven)[0])}
    result["pass"] = result["repairs"] == 0 and result["driven"] > 50
    return result


def main(work, osm=None):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "town": town(work)}
    print(json.dumps(result, indent=1))
    if osm:
        result["city"] = city(work, osm)
    result["pass"] = all(c["pass"] for c in result["town"]) and result.get("city", {"pass": True})["pass"]
    with open(os.path.join(work, "gps_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
