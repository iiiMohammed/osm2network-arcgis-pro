"""Test Save Test Routes and Compare Test Routes in ArcGIS Pro.

    propy tests/arcgis/route_watch_test.py <work_folder> <input.osm.pbf>

1. Two made-up districts joined by one bridge. Without the bridge every trip across is broken, and the place is the
   bridge; with a slow bridge the trips are slower at the bridge; with the first map again they are faster.
2. The extract, 200 random driving trips and 50 walking trips. The same network and an update with the same file must
   give no change. Then three busy main streets are deleted, one at a time: the trips along them must change, and the
   first place must be near the street.
3. The saved routes as trips of a new run keep names, travel modes and ends, and a line drawn into them is solved.
4. Trips in another datum keep their place. No output replaces anything, with and without overwriting, by any
   spelling of its path. The solver's message is shown when no trip has a route.

Writes <work_folder>/route_watch_result.json. Exit code 0 means pass.
"""
from collections import Counter
import json
import os
import sys
import time
from xml.sax.saxutils import quoteattr

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [HERE, REPO]
from stations_test import at, new_gdb  # noqa: E402
from osm2network import arcgis_ops, edges as E  # noqa: E402

WGS84 = arcpy.SpatialReference(4326)
CHECKS = []


def check(name, ok, got):
    CHECKS.append({"case": name, "pass": bool(ok), "got": got})
    print("%s: %s %s" % ("ok" if ok else "FAILED", name, got))


def write_osm(path, nodes, ways):
    """nodes: {id: (lon, lat)}, ways: [(id, tags, node ids)]."""
    with open(path, "w", encoding="utf-8") as f:
        f.write("<osm version='0.6'>\n")
        for nid, (lon, lat) in nodes.items():
            f.write("<node id='%d' lon='%.7f' lat='%.7f'/>\n" % (nid, lon, lat))
        for wid, tags, refs in ways:
            f.write("<way id='%d'>%s%s</way>\n" % (
                wid, "".join("<nd ref='%d'/>" % r for r in refs),
                "".join("<tag k=%s v=%s/>" % (quoteattr(k), quoteattr(v)) for k, v in tags.items())))
        f.write("</osm>\n")


def rows(fc):
    names = [f.name for f in arcpy.ListFields(fc) if f.type not in ("OID", "Geometry")]
    with arcpy.da.SearchCursor(fc, names + ["SHAPE@"]) as cur:
        return [dict(zip(names + ["shape"], r)) for r in cur]


def compare(nd, saved, gdb, label, **kw):
    out, places = os.path.join(gdb, "C_" + label), os.path.join(gdb, "P_" + label)
    t = time.time()
    result = arcpy.osm2network.CompareTestRoutes(nd, saved, out, places, **kw)
    print(arcpy.GetMessages())
    counts = int(result.getOutput("check_count")), int(result.getOutput("broken_count"))
    return counts, rows(out), rows(places), round(time.time() - t, 1)


def off(place, lines):
    """Meters from a place to the nearest of some lines."""
    return min(place["shape"].angleAndDistanceTo(
        s.projectAs(place["shape"].spatialReference).queryPointAndDistance(place["shape"])[0], "GEODESIC")[1] for s in lines)


def polyline(points):
    return arcpy.Polyline(arcpy.Array([arcpy.Point(*p) for p in points]), WGS84)


def contents(gdb):
    """{path: (row count, check sum of the rows)} of all feature classes and tables."""
    out = {}
    for folder, _, names in arcpy.da.Walk(gdb, datatype=["FeatureClass", "Table"]):
        for name in names:
            path = os.path.join(folder, name)
            with arcpy.da.SearchCursor(path, "*") as cur:
                found = sorted(repr(r) for r in cur)
            out[os.path.relpath(path, gdb)] = len(found), hash(tuple(found))
    return out


def safety(gdb, nd, osm, trips, saved):
    """The tools never replace anything. With overwriteOutput, ArcGIS Pro deletes an existing output before a tool runs,
    so the refusal has to come in the validation."""
    tb = arcpy.osm2network
    network = os.path.dirname(nd)
    arcpy.env.workspace = network
    road = arcpy.ListFeatureClasses(feature_type="Polyline")[0]
    arcpy.env.workspace = None
    arcpy.management.CreateFeatureDataset(gdb, "Tests", arcpy.Describe(nd).spatialReference)
    inside = os.path.join(gdb, "Tests", "Kept")
    tb.SaveTestRoutes(nd, inside, trips, "label")
    kept = os.path.join(gdb, "KeptChanges"), os.path.join(gdb, "KeptPlaces")
    tb.CompareTestRoutes(nd, inside, *kept)
    mobile = os.path.join(os.path.dirname(gdb), "town.geodatabase")
    if os.path.exists(mobile):
        os.remove(mobile)
    arcpy.management.CreateMobileGDB(*os.path.split(mobile))
    arcpy.management.CopyFeatures(trips, os.path.join(mobile, "Trips"))
    folder, name = os.path.split(gdb)
    odd = os.path.join(folder, name, "..", name)
    empty = arcpy.management.CreateFeatureclass(gdb, "NoTrips", "POLYLINE", spatial_reference=WGS84)[0]
    shape = os.path.join(folder, "routes.shp")
    if not arcpy.Exists(shape):
        arcpy.management.CopyFeatures(trips, shape)

    targets = {
        "trips": trips, "trips in other case": os.path.join(gdb, "tRIPS"), "trips by ..": os.path.join(odd, "Trips"),
        "trips by .": os.path.join(gdb, ".", "Trips"), "trips with a slash": trips + "\\", "saved": saved,
        "saved by ..": os.path.join(odd, "Saved"), "saved by its short path": os.path.join(gdb, "Kept"),
        "trips in a dataset": os.path.join(gdb, "Tests", "Trips"), "old changes": kept[0], "old places": kept[1],
        "road": os.path.join(network, road),
        "road by its short path": os.path.join(gdb, road), "network": nd, "network's dataset": network,
        "name of the network": os.path.join(gdb, os.path.basename(nd)),
        "new in the network's dataset": os.path.join(network, "New"), "dataset": os.path.join(gdb, "Tests"),
        "shapefile": shape, "no geodatabase": os.path.join(folder, "none.gdb", "New")}
    before = contents(gdb), contents(mobile), os.path.getsize(shape)
    bad = {}
    for overwrite in (True, False):
        arcpy.env.overwriteOutput = overwrite
        new = os.path.join(gdb, "New")
        for label, target in targets.items():
            for tool, run, args in (("save", tb.SaveTestRoutes, (nd, target, trips, "label")),
                                    ("changes", tb.CompareTestRoutes, (nd, saved, target, new)),
                                    ("places", tb.CompareTestRoutes, (nd, saved, new, target)),
                                    ("save function", arcgis_ops.save_test_routes, (nd, target, trips, "label"))):
                try:
                    run(*args)
                    bad[label, tool, overwrite] = "not refused"
                except arcpy.ExecuteError as e:
                    if "Traceback" in str(e) and "ExecuteError" not in str(e):
                        bad[label, tool, overwrite] = str(e)[-300:]
                except Exception as e:
                    bad[label, tool, overwrite] = repr(e)[-300:]
                if contents(gdb) != before[0]:
                    bad[label, tool, overwrite, "data"] = sorted(set(before[0].items()) ^ set(contents(gdb).items()))
        # runs that fail over old results
        for label, run, args in (("no trips", tb.SaveTestRoutes, (nd, inside, empty)),
                                 ("not saved routes", tb.CompareTestRoutes, (nd, trips, *kept)),
                                 ("mobile geodatabase", tb.SaveTestRoutes, (
                                     nd, os.path.join(mobile, "Trips"), os.path.join(mobile, "main.Trips"), "label"))):
            try:
                run(*args)
                bad[label, overwrite] = "not refused"
            except arcpy.ExecuteError:
                pass
    arcpy.env.overwriteOutput = True
    after = contents(gdb), contents(mobile), os.path.getsize(shape)
    check("safety: nothing is replaced", not bad and before == after,
          {" / ".join(map(str, k)): v for k, v in bad.items()} or "%d outputs refused" % (8 * len(targets) + 6))

    local = arcpy.SpatialReference(20438)       # Ain el Abd UTM zone 38N
    change = arcpy.ListTransformations(WGS84, local, arcpy.Describe(trips).extent)
    shifted = os.path.join(gdb, "TripsLocal")
    arcpy.management.Project(trips, shifted, local, change[0])
    out = os.path.join(gdb, "SavedLocal")
    tb.SaveTestRoutes(nd, out, shifted, "label")
    ends = {r["trip"]: (r["from_lon"], r["from_lat"]) for r in rows(saved) if r["travel_mode"] == "Driving"}
    gaps = {r["trip"]: round(E.haversine(r["from_lon"], r["from_lat"], *ends[r["trip"]]), 2) for r in rows(out)}
    check("safety: trips in another datum", len(gaps) == len(ends) and max(gaps.values()) < 2, (change[0], gaps))

    # a network in the local datum: trips drawn on its own roads start and end on them
    other = new_gdb(os.path.dirname(gdb), "local.gdb")
    tb.CreateOSMNetworkDataset(osm, other, "OSM", "OSM_ND", local, keep_connected=False)
    network = os.path.join(other, "OSM")
    arcpy.env.workspace = network
    road = os.path.join(network, arcpy.ListFeatureClasses(feature_type="Polyline")[0])
    arcpy.env.workspace = None
    with arcpy.da.SearchCursor(road, ["SHAPE@"]) as cur:
        ends = sorted((p.X, p.Y) for (s,) in cur for p in (s.firstPoint, s.lastPoint))
    a, b = arcpy.Point(*ends[0]), arcpy.Point(*ends[-1])
    onroad = os.path.join(other, "OnRoad")
    arcpy.management.CreateFeatureclass(other, "OnRoad", "POLYLINE", spatial_reference=local)
    with arcpy.da.InsertCursor(onroad, ["SHAPE@"]) as cur:
        cur.insertRow([arcpy.Polyline(arcpy.Array([a, b]), local)])
    out = os.path.join(other, "SavedOnRoad")
    tb.SaveTestRoutes(os.path.join(network, "OSM_ND"), out, onroad)
    route = rows(out)[0]["shape"]
    gaps = [round(((p.X - q.X) ** 2 + (p.Y - q.Y) ** 2) ** 0.5, 2)
            for p, q in ((route.firstPoint, a), (route.lastPoint, b))]
    check("safety: a network in another datum", max(gaps) < 2, gaps)

    drawn = os.path.join(gdb, "Drawn")
    arcpy.management.CopyFeatures(saved, drawn)
    with arcpy.da.InsertCursor(drawn, ["SHAPE@"]) as cur:
        cur.insertRow([polyline([at(200, 0), at(800, 400)])])
    counts = compare(nd, drawn, gdb, "drawn")[0]
    text = arcpy.GetMessages()
    again = os.path.join(gdb, "SavedDrawn")
    tb.SaveTestRoutes(nd, again, drawn)
    got = Counter(r["travel_mode"] for r in rows(again))
    check("safety: a line drawn into the saved routes", counts == (0, 0) and "1 lines are not complete" in text
          and got == {"Driving": 4, "Walking": 3}, (counts, dict(got)))

    # both ends of the only trip on different sides of a missing bridge: the whole solve fails
    only = os.path.join(gdb, "Only")
    arcpy.management.CopyFeatures(arcpy.management.MakeFeatureLayer(
        saved, "only", "trip = 'over' AND travel_mode = 'Driving'"), only)
    return only


def town(work):
    """Two ladders of streets, 0-1000 m and 2000-3000 m, and a bridge between them."""
    nodes, ways = {}, []
    for side, x0 in ((0, 0), (100, 2000)):
        for k in range(5):
            nodes[side + k + 1], nodes[side + k + 11] = at(x0 + 250 * k, 0), at(x0 + 250 * k, 400)
        ways += [(side + 1, {"highway": "residential"}, [side + k for k in range(1, 6)]),
                 (side + 2, {"highway": "residential"}, [side + k for k in range(11, 16)])]
        ways += [(side + 10 + k, {"highway": "residential"}, [side + k, side + k + 10]) for k in range(1, 6)]
    bridge = (500, {"highway": "primary", "bridge": "yes", "maxspeed": "60"}, [5, 101])
    slow = (500, dict(bridge[1], maxspeed="5"), bridge[2])
    files = {}
    for name, extra in (("whole", [bridge]), ("slow", [slow]), ("cut", [])):
        files[name] = os.path.join(work, name + ".osm")
        write_osm(files[name], nodes, ways + extra)
    gdb = new_gdb(work, "town.gdb")
    tb = arcpy.osm2network
    tb.CreateOSMNetworkDataset(files["whole"], gdb, "OSM", "OSM_ND", keep_connected=False)
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    trips = os.path.join(gdb, "Trips")
    arcpy.management.CreateFeatureclass(gdb, "Trips", "POLYLINE", spatial_reference=WGS84)
    arcpy.management.AddField(trips, "label", "TEXT")
    with arcpy.da.InsertCursor(trips, ["label", "SHAPE@"]) as cur:
        for label, a, b in (("over", (100, 0), (2900, 0)), ("back", (2600, 400), (300, 400)), ("west", (100, 0), (900, 400))):
            cur.insertRow((label, polyline([at(*a), at(*b)])))
    saved = os.path.join(gdb, "Saved")
    tb.SaveTestRoutes(nd, saved, trips, "label", ["Driving", "Walking"])
    print(arcpy.GetMessages())
    got = {(r["trip"], r["travel_mode"]): r for r in rows(saved)}
    check("town: saved", len(got) == 6 and abs(got["over", "Driving"]["meters"] - 2800) < 5,
          {"/".join(k): (round(r["minutes"], 3), round(r["meters"], 1)) for k, r in got.items()})
    last = got["over", "Driving"]
    check("town: the measures end at the travel time", abs(last["shape"].lastPoint.M - last["minutes"]) < 0.01,
          (last["shape"].lastPoint.M, last["minutes"]))
    inner = [polyline([at(1000, 0), at(2000, 0)])]
    check("town: same network", compare(nd, saved, gdb, "same")[:3] == ((0, 0), [], []), "no change")

    only = safety(gdb, nd, files["whole"], trips, saved)

    tb.UpdateOSMNetworkDataset(nd, files["slow"], keep_connected=False)
    counts, lines, places, _ = compare(nd, saved, gdb, "slow")
    drive = {(r["trip"], r["change"]) for r in lines if r["travel_mode"] == "Driving"}
    check("town: slow bridge", counts == (2, 0) and drive == {("over", "Slower"), ("back", "Slower")} and len(places) == 1
          and places[0]["trips"] == 2 and off(places[0], inner) < 5 and places[0]["stretch_m"] < 1100,
          (counts, sorted(drive), [(p["trips"], round(off(p, inner)), round(p["stretch_m"])) for p in places]))

    tb.UpdateOSMNetworkDataset(nd, files["cut"], keep_connected=False)
    counts, lines, places, _ = compare(nd, saved, gdb, "cut")
    kinds = {(r["trip"], r["travel_mode"], r["change"]) for r in lines}
    wanted = {(t, m, "Broken") for t in ("over", "back") for m in ("Driving", "Walking")}
    check("town: no bridge", counts == (4, 4) and kinds == wanted and len(places) == 2
          and all(off(p, inner) < 5 and 500 < p["stretch_m"] < 1300 for p in places),
          (counts, sorted(kinds), [(p["trips"], round(off(p, inner)), round(p["stretch_m"])) for p in places]))

    counts, _, places, _ = compare(nd, only, gdb, "only")
    check("town: the solver's message is shown", counts == (1, 1) and "cause is in its message" in arcpy.GetMessages(),
          arcpy.GetMessages(1))
    check("town: the bridge is found when the only trip is broken", len(places) == 1 and off(places[0], inner) < 5
          and 500 < places[0]["stretch_m"] < 1300, [(round(off(p, inner)), round(p["stretch_m"])) for p in places])

    # one end of the trip is on the lost bridge, so the solver puts both ends on the corner beside it
    arcpy.CheckOutExtension("Network")
    solved = arcgis_ops._solve_trips(nd, arcpy.nax.GetTravelModes(nd)["Driving"], {
        0: (at(1100, 0), at(1000, 0)), 1: (at(1000, 0), at(1100, 0))})
    arcpy.CheckInExtension("Network")
    apart = [round(E.haversine(*arcgis_ops._lonlat(shape), *at(1000, 0)), 1) for _, _, shape in solved.values()]
    check("town: the place of a route without a line", len(apart) == 2 and max(apart) < 1, apart)

    again = os.path.join(gdb, "SavedCut")
    tb.SaveTestRoutes(nd, again, saved)
    print(arcpy.GetMessages())
    got = sorted((r["trip"], r["travel_mode"]) for r in rows(again))
    check("town: saved again without the broken trips", got == [("west", "Driving"), ("west", "Walking")], got)

    slow_saved = os.path.join(gdb, "SavedSlow")
    tb.UpdateOSMNetworkDataset(nd, files["slow"], keep_connected=False)
    tb.SaveTestRoutes(nd, slow_saved, saved)
    tb.UpdateOSMNetworkDataset(nd, files["whole"], keep_connected=False)
    counts, lines, places, _ = compare(nd, slow_saved, gdb, "fast")
    kinds = {(r["trip"], r["change"]) for r in lines}
    check("town: bridge fast again", counts == (2, 0) and kinds == {("over", "Faster"), ("back", "Faster")}
          and len(places) == 1 and off(places[0], inner) < 5, (counts, sorted(kinds)))
    check("town: whole again", compare(nd, saved, gdb, "whole")[0] == (0, 0), "no change")


def city(work, osm):
    ways, ids, lons, lats = E.read_osm(osm, log=lambda *_: None)
    pos = dict(zip(ids.tolist(), zip(lons.tolist(), lats.tolist())))
    ways = [(w[0], w[1], [r for r in w[2] if r in pos]) for w in ways]
    used = {r for w in ways for r in w[2]}
    nodes = {r: pos[r] for r in sorted(used)}
    whole = os.path.join(work, "city.osm")
    write_osm(whole, nodes, ways)
    gdb = new_gdb(work, "city.gdb")
    tb = arcpy.osm2network
    tb.CreateOSMNetworkDataset(whole, gdb, "OSM", "OSM_ND")
    nd, saved, walks = os.path.join(gdb, "OSM", "OSM_ND"), os.path.join(gdb, "Saved"), os.path.join(gdb, "Walks")
    t = time.time()
    tb.SaveTestRoutes(nd, saved)
    print(arcpy.GetMessages())
    save_s = round(time.time() - t, 1)
    routes = rows(saved)
    check("city: random trips saved", len(routes) >= 190, (len(routes), save_s))
    tb.SaveTestRoutes(nd, walks, None, None, ["Walking"], 50, 7)
    counts, lines, places, secs = compare(nd, saved, gdb, "same")
    check("city: same network", not lines and not places, (counts, len(lines), secs))
    tb.UpdateOSMNetworkDataset(nd, whole)
    counts, lines, places, secs = compare(nd, saved, gdb, "updated")
    check("city: update with the same file", not lines and not places, (counts, len(lines), secs))
    counts, lines, places, secs = compare(nd, walks, gdb, "walks")
    check("city: update with the same file, walking", not lines and not places, (counts, len(lines), secs))

    def leg(a, b):
        return frozenset((round(p[0], 5), round(p[1], 5)) for p in (a, b))

    passed = Counter()          # how many saved routes drive over each leg; a route over a corner only crosses the street
    for r in routes:
        path = json.loads(r["shape"].projectAs(WGS84).JSON)["paths"]
        passed.update({leg(a, b) for part in path for a, b in zip(part, part[1:])})
    busy = {}
    for wid, tags, refs in ways:
        if tags.get("highway") in ("primary", "secondary", "tertiary", "residential") and len(refs) > 2:
            busy[wid] = max(passed[leg(nodes[a], nodes[b])] for a, b in zip(refs, refs[1:]))
    cut = sorted(busy, key=lambda w: (-busy[w], w))[:30:10]
    for wid in cut:
        name = "cut_%d" % wid
        path = os.path.join(work, name + ".osm")
        write_osm(path, nodes, [w for w in ways if w[0] != wid])
        tb.UpdateOSMNetworkDataset(nd, path)
        counts, lines, places, secs = compare(nd, saved, gdb, name, min_percent=0.01, min_minutes=0.001)     # also a short detour
        street = [polyline([nodes[r] for r in next(w[2] for w in ways if w[0] == wid)])]
        gaps = [round(off(p, street)) for p in places[:5]]
        # Where two roads run less than 10 m apart, the first place can be a block away (documented limit of the method).
        found = any(gap <= max(100, p["stretch_m"]) for gap, p in zip(gaps, places))
        check("city: way %d deleted" % wid, lines and found,
              {"trips over it": busy[wid], "changed": dict(Counter(r["change"] for r in lines if r["part"] == "Before")),
               "places": [p["trips"] for p in places[:5]], "m from the street": gaps,
               "stretch_m": [round(p["stretch_m"]) for p in places[:5]], "seconds": secs})


def main(work, osm):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    seen = []                   # solver warnings, to see that only expected ones are hidden
    warn, arcgis_ops.arcpy.AddWarning = arcpy.AddWarning, lambda text: (seen.append(text), warn(text))
    town(work)
    city(work, osm)
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "checks": CHECKS, "warnings": seen,
              "pass": all(c["pass"] for c in CHECKS)}
    with open(os.path.join(work, "route_watch_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, default=str)
    print("PASS" if result["pass"] else "FAIL")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
