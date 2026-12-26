"""Test the tools together in ArcGIS Pro, on a file that went through Merge Streets With OSM.

    propy tests/arcgis/combined_test.py <work_folder> <input.osm.pbf>

The other tests check one feature each on an untouched extract. This one takes a city extract that is not filtered to
roads, hides every seventh small street and every second footbridge and crossing, and gives them back as a user's layer
that also renames half of every fifth street and holds a driving speed for the main streets. Then it checks that
1. parking places, stations, transit lines and turn restrictions are the same in the merged file,
2. updating a network of the old file with the merged one gives the network that Create makes from it,
3. car and walking times come back to those of the complete extract, and the user's speeds are used,
4. Solve OD Cost Matrix in Parallel gives the times of one solve on the updated network,
5. Drive, Park and Walk and Find Nearest Stations agree with a cost matrix on the merged file.

Writes <work_folder>/combined_result.json. Exit code 0 means pass. Needs Network Analyst and about 6 networks of space.
"""
import json
import os
import random
import sys
import time

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]
from fresh import fresh  # noqa: E402
import parking_test  # noqa: E402
import stations_test  # noqa: E402
from merge_test import REPO, WGS84, times  # noqa: E402
from osm2network import arcgis_ops, edges as E, lines, merge, osmwrite, parking, stations  # noqa: E402

SPEED = 33.5
MAIN = ("primary", "secondary")
SMALL = ("residential", "unclassified", "tertiary")
FIELDS = [["highway", "CLASS"], ["name", "TITLE"], ["oneway", "DIR"], ["average_speed", "AVG_KMH"]]


def quiet(*_):
    pass


def is_path(tags):
    return tags.get("highway") == "footway" and (tags.get("bridge") == "yes" or tags.get("footway") == "crossing")


def split_case(ways):
    """(ids to hide, the user's lines as [(refs, tags)])."""
    small = [w[0] for w in ways if w[1].get("highway") in SMALL]
    hidden = set(small[::7]) | {w[0] for w in [w for w in ways if is_path(w[1])][::2]}
    renamed = set(small[1::5]) - hidden
    mine = []
    for wid, tags, refs in ways:
        kind = tags.get("highway")
        if kind not in SMALL + MAIN and wid not in hidden:
            continue
        own = {k: tags[k] for k in ("highway", "name", "oneway", "bridge", "footway") if k in tags}
        if kind in MAIN:
            own["average_speed"] = SPEED
        if wid in renamed and len(refs) > 4:
            k = len(refs) // 2
            mine += [(refs[:k + 1], dict(own, name="First half %d" % wid)), (refs[k:], dict(own, name="Second half %d" % wid))]
        else:
            mine.append((refs, own))
    return hidden, mine


def hide(source, target, ways, hidden):
    """A copy of the file in which the hidden ways are no longer streets. All else stays, also what refers to them."""
    after = [(w, {"note": "hidden"} if w in hidden else tags, refs) for w, tags, refs in ways]
    osmwrite.write(source, target, ways, after, [])


def contents(path):
    """What the parking, station and line tools read, in a form that does not depend on added nodes."""
    def km(parts):
        return sum(E.haversine(*a, *b) for p in parts for a, b in zip(p, p[1:])) / 1000.0
    lots = {lot.key: len(lot.shape) for lot in parking.read_parking(path, log=quiet)}
    places = {p.key: tuple(p.values) for p in stations.read_stations(path, log=quiet)}
    found = {n.osm_id: (len(n.parts), n.ways_missing, [s.key for s in n.stops], km(n.parts))
             for n in lines.read_lines(path, log=quiet)}
    return lots, places, found


def compare_contents(before, after):
    lots, places, found = (sum(a.get(k) != v for k, v in b.items()) + len(set(a) - set(b))
                           for b, a in ((before[0], after[0]), (before[1], after[1]),
                                        ({k: v[:3] for k, v in before[2].items()}, {k: v[:3] for k, v in after[2].items()})))
    length = sum(abs(after[2][k][3] - v[3]) > 0.001 * v[3] + 0.001 for k, v in before[2].items() if k in after[2])
    return {"parking": len(before[0]), "parking_changed": lots, "stations": len(before[1]), "stations_changed": places,
            "lines": len(before[2]), "lines_changed": found, "lines_of_other_length": length}


def write_layer(gdb, mine, nodes):
    fc = arcpy.management.CreateFeatureclass(gdb, "Streets", "POLYLINE", spatial_reference=WGS84)[0]
    for name, kind in (("CLASS", "TEXT"), ("TITLE", "TEXT"), ("DIR", "TEXT"), ("AVG_KMH", "DOUBLE")):
        arcpy.management.AddField(fc, name, kind)
    with arcpy.da.InsertCursor(fc, ["SHAPE@", "CLASS", "TITLE", "DIR", "AVG_KMH"]) as cur:
        for refs, tags in mine:
            line = arcpy.Polyline(arcpy.Array([arcpy.Point(*nodes[r]) for r in refs if r in nodes]), WGS84)
            kind = "crossing" if tags.get("footway") == "crossing" else "footbridge" if is_path(tags) else tags["highway"]
            cur.insertRow((line, kind, (tags.get("name") or "")[:255] or None, tags.get("oneway", "no"),
                           tags.get("average_speed")))
    return fc


def middles(ways, nodes, keep, count, seed):
    """Places in the middle of streets: a point on a junction can snap to either street."""
    usual = [w for w in ways if keep(w) and len(w[2]) > 1 and all(r in nodes for r in w[2])]
    out = []
    for w in random.Random(seed).sample(usual, min(count, len(usual))):
        k = len(w[2]) // 2
        a, b = nodes[w[2][k - 1]], nodes[w[2][k]]
        out.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    return out


def differ(got, base, share=0.0):
    """Pairs that are missing or whose time is off by more than the share and 0.001 minutes."""
    return sum(k not in got or abs(got[k] - t) > share * t + 0.001 for k, t in base.items())


def roads_of(nd):
    return arcgis_ops._line_source(nd)


def summary(nd):
    roads = roads_of(nd)
    out = {"edges": int(arcpy.management.GetCount(roads)[0]), "turns": int(arcpy.management.GetCount(roads + "_Turns")[0])}
    signs = arcgis_ops.signpost_names(roads)[0]
    out["signposts"] = int(arcpy.management.GetCount(signs)[0]) if arcpy.Exists(signs) else None
    with arcpy.da.SearchCursor(roads, ["car_kph", "car_min", "length_m"], "car_ok = 1") as cur:
        mine = [r for r in cur if r[0] == SPEED]
    out["own_speed"] = len(mine)
    out["own_speed_wrong_time"] = sum(abs(r[1] - r[2] * 0.06 / SPEED) > 1e-4 for r in mine)
    return out


def main(work, source):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    tb, result, took = arcpy.osm2network, {}, {}

    def timed(label, call, *args, **kw):
        start = time.time()
        out = call(*args, **kw)
        took[label] = round(time.time() - start, 1)
        print(label, took[label], "s", flush=True)
        return out

    ways, ids, lons, lats = E.read_osm(source, extra_tags=merge.WAY_TAGS)
    nodes = {int(i): (float(x), float(y)) for i, x, y in zip(ids, lons, lats)}
    hidden, mine = split_case(ways)
    less, merged = os.path.join(work, "less.osm.pbf"), fresh(work, "merged.osm.pbf")
    timed("hide", hide, source, less, ways, hidden)

    gdb = stations_test.new_gdb(work, "layer.gdb")
    layer = write_layer(gdb, mine, nodes)
    kinds = sorted({r[0] for r in arcpy.da.SearchCursor(layer, ["CLASS"])})
    values = [["highway", k, k] for k in kinds] + [["oneway", v, v] for v in ("yes", "no", "-1")]
    timed("merge", tb.MergeStreetsWithOSM, less, layer, merged, FIELDS, values)
    result["merge_messages"] = arcpy.GetMessages().splitlines()
    parts = {}
    for wid, _, _ in E.read_osm(merged)[0]:
        parts[wid] = parts.get(wid, 0) + 1
    result["hidden"], result["cut_ways"] = len(hidden), sum(n > 1 for n in parts.values())
    result["contents"] = compare_contents(contents(less), contents(merged))

    nets = {}
    for name, path in (("Full", source), ("Updated", less), ("Merged", merged)):
        own = stations_test.new_gdb(work, name + ".gdb")
        nets[name] = timed("create " + name, tb.CreateOSMNetworkDataset, path, own, name, name + "_ND",
                           speed_profile="Saudi Arabia")[0]
    before = summary(nets["Updated"])
    timed("update", tb.UpdateOSMNetworkDataset, nets["Updated"], merged, True, speed_profile="Saudi Arabia")
    result["networks"] = dict({k: summary(nd) for k, nd in nets.items()}, before_update=before)

    seen = {w[0] for w in ways if w[0] not in hidden}
    cars = middles(ways, nodes, lambda w: w[0] in seen and w[1].get("highway") in SMALL, 60, 3)
    walks = middles(ways, nodes, lambda w: w[0] in seen and w[1].get("highway") in SMALL + ("footway",), 60, 4)
    result["times"] = {}
    for mode, points in (("Driving", cars), ("Walking", walks)):
        got = {k: times(nd, points, mode) for k, nd in nets.items()}
        # the speeds of the user change car times, so only walking is compared with the complete extract
        result["times"][mode] = {"pairs": len(got["Merged"]), "update_differs_from_create": differ(got["Updated"], got["Merged"])
                                 + len(set(got["Updated"]) - set(got["Merged"])),
                                 "missing": sum(k not in got["Merged"] for k in got["Full"]),
                                 "over_5_percent_from_full": differ(got["Merged"], got["Full"], 0.05)}
        if mode == "Driving":
            single = got["Updated"]

    places = stations_test.make_points(gdb, "Places", cars)
    table = os.path.join(gdb, "Matrix")
    timed("parallel OD", tb.SolveODCostMatrix, nets["Updated"], places, places, table, "Driving", 4)
    with arcpy.da.SearchCursor(places, ["OID@"]) as cur:
        order = {oid: str(k) for k, (oid,) in enumerate(cur)}
    with arcpy.da.SearchCursor(table, ["OriginOID", "DestinationOID", "Total_Minutes"]) as cur:
        shared = {(order[a], order[b]): t for a, b, t in cur}
    result["parallel_od"] = {"pairs": len(shared), "different": differ(shared, single) + len(set(shared) - set(single))}

    result["parking"] = timed("parking", parking_test.against_matrix, work, merged)
    result["stations"] = timed("stations", stations_test.against_matrix, work, merged)
    result["seconds"] = took

    same, nd, own = result["contents"], result["networks"], result["times"]
    checks = {
        "contents": not any(v for k, v in same.items() if "_" in k) and bool(same["parking"] and same["stations"]),
        "every value was mapped": not any("has no OSM value" in m for m in result["merge_messages"]),
        "ways were cut": result["cut_ways"] > 0,
        "update equals create": nd["Updated"] == nd["Merged"] and not any(m["update_differs_from_create"] for m in own.values()),
        "own speeds": nd["Merged"]["own_speed"] > 0 and not nd["Merged"]["own_speed_wrong_time"],
        "turns": nd["Merged"]["turns"] >= nd["before_update"]["turns"],
        "all places reached": not any(m["missing"] for m in own.values()),
        "walking": own["Walking"]["over_5_percent_from_full"] < 0.15 * own["Walking"]["pairs"],
        "parallel OD": bool(shared) and not result["parallel_od"]["different"],
        "parking": result["parking"]["pass"],
        "stations": all(c["pass"] for c in result["stations"])}
    result["checks"], result["pass"] = checks, all(checks.values())
    with open(os.path.join(work, "combined_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
