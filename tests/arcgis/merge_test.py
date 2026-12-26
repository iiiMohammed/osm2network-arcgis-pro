"""Test Merge Streets With OSM in ArcGIS Pro.

    propy tests/arcgis/merge_test.py <work_folder> [input.osm.pbf]

Hides every seventh residential, unclassified or tertiary street of an extract, and gives all streets back as a
layer in a projected coordinate system, with a coded class field, a direction field and a name field.
Runs the tool with its own proposal for the mapping, builds three networks (complete, with the hidden streets
missing, merged) and compares car times between random junctions of the complete one.

Writes <work_folder>/merge_result.json. Exit code 0 means pass. Needs Network Analyst.
"""
import json
import os
import random
import sys
import time
from xml.sax.saxutils import quoteattr

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from fresh import fresh  # noqa: E402
from osm2network import edges as E  # noqa: E402

WGS84 = arcpy.SpatialReference(4326)
CLASSES = {"motorway": "Motorway", "trunk": "Trunk road", "primary": "Primary road", "secondary": "Secondary road",
           "tertiary": "Tertiary road", "unclassified": "Unclassified", "residential": "Residential street",
           "living_street": "living_street", "service": "Service road", "motorway_link": "motorway_link",
           "trunk_link": "trunk_link", "primary_link": "primary_link", "secondary_link": "secondary_link",
           "tertiary_link": "tertiary_link"}


def write_osm(path, ways, nodes):
    with open(path, "w", encoding="utf-8") as f:
        f.write("<osm version='0.6'>\n")
        for r in sorted({r for w in ways for r in w[2]} & set(nodes)):
            f.write("<node id='%d' lon='%.7f' lat='%.7f'/>\n" % ((r,) + nodes[r]))
        for wid, tags, refs in ways:
            f.write("<way id='%d'>%s%s</way>\n" % (wid, "".join("<nd ref='%d'/>" % r for r in refs if r in nodes), "".join(
                "<tag k=%s v=%s/>" % (quoteattr(k), quoteattr(v)) for k, v in tags.items())))
        f.write("</osm>\n")


def write_layer(gdb, ways, nodes):
    lon = sum(p[0] for p in nodes.values()) / len(nodes)
    lat = sum(p[1] for p in nodes.values()) / len(nodes)
    utm = arcpy.SpatialReference((32600 if lat >= 0 else 32700) + int((lon + 180) // 6) + 1)
    fc = arcpy.management.CreateFeatureclass(gdb, "Streets", "POLYLINE", spatial_reference=utm)[0]
    arcpy.management.CreateDomain(gdb, "StreetClass", "", "SHORT", "CODED")
    codes = {c: k for k, c in enumerate(CLASSES, 1)}
    for c, k in codes.items():
        arcpy.management.AddCodedValueToDomain(gdb, "StreetClass", k, CLASSES[c])
    arcpy.management.AddField(fc, "STREETCLASS", "SHORT", field_domain="StreetClass")
    arcpy.management.AddField(fc, "STREETNAME", "TEXT", field_length=200)
    arcpy.management.AddField(fc, "ONEWAY", "TEXT", field_length=5)
    direction = {"yes": "FT", "true": "FT", "1": "FT", "-1": "TF"}
    with arcpy.da.InsertCursor(fc, ["SHAPE@", "STREETCLASS", "STREETNAME", "ONEWAY"]) as cur:
        for _, tags, refs in ways:
            if tags.get("highway") in codes:
                line = arcpy.Polyline(arcpy.Array([arcpy.Point(*nodes[r]) for r in refs if r in nodes]), WGS84)
                implied = "FT" if tags.get("junction") == "roundabout" or tags["highway"] == "motorway" else "B"
                cur.insertRow((line.projectAs(utm), codes[tags["highway"]], tags.get("name"),
                               direction.get(tags.get("oneway"), implied)))
    return fc


def times(nd, points, mode="Driving"):
    od = arcpy.nax.OriginDestinationCostMatrix(nd)
    od.travelMode = arcpy.nax.GetTravelModes(nd)[mode]
    od.searchTolerance = 20
    for kind in (arcpy.nax.OriginDestinationCostMatrixInputDataType.Origins,
                 arcpy.nax.OriginDestinationCostMatrixInputDataType.Destinations):
        with od.insertCursor(kind, ["NAME", "SHAPE@"]) as cur:
            for k, p in enumerate(points):
                cur.insertRow([str(k), arcpy.PointGeometry(arcpy.Point(*p), WGS84)])
    result = od.solve()
    out = {}
    with result.searchCursor(arcpy.nax.OriginDestinationCostMatrixOutputDataType.Lines,
                             ["OriginName", "DestinationName", "Total_Time"]) as cur:
        for a, b, t in cur:
            out[a, b] = t
    return out


def main(work, source):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.CheckOutExtension("Network")
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    ways, ids, lons, lats = E.read_osm(source, extra_tags=("bridge", "tunnel", "layer"))
    nodes = {int(i): (float(x), float(y)) for i, x, y in zip(ids, lons, lats)}
    small = [w[0] for w in ways if w[1].get("highway") in ("residential", "unclassified", "tertiary")]
    hidden = set(small[::7])
    full, less, merged = (fresh(work, n) for n in ("full.osm", "less.osm", "merged.osm"))
    write_osm(full, ways, nodes)
    write_osm(less, [w for w in ways if w[0] not in hidden], nodes)
    gdb = os.path.join(work, "merge.gdb")
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "merge.gdb")
    layer = write_layer(gdb, ways, nodes)
    start = time.time()
    new, review = os.path.join(gdb, "NewStreets"), os.path.join(gdb, "Review")
    ran = arcpy.osm2network.MergeStreetsWithOSM(less, layer, merged, out_streets=new, out_review=review)
    result = {"hidden_ways": len(hidden), "merge_s": round(time.time() - start, 1), "warnings": ran.getMessages(1),
              "new_streets": int(arcpy.management.GetCount(new)[0]), "review_points": int(arcpy.management.GetCount(review)[0])}
    networks = {}
    for name, path in (("Full", full), ("Less", less), ("Merged", merged)):
        own = os.path.join(work, name + ".gdb")     # feature class names are unique in a geodatabase
        if arcpy.Exists(own):
            arcpy.management.Delete(own)
        arcpy.management.CreateFileGDB(work, name + ".gdb")
        networks[name] = arcpy.osm2network.CreateOSMNetworkDataset(path, own, name, name + "_ND")[0]
    # Full, Less and Merged share no junction ids: compare the times between the same places
    rnd = random.Random(3)
    kept = sorted({r for w in ways if w[0] not in hidden and w[1].get("highway") in ("residential", "tertiary", "secondary")
                   for r in (w[2][0], w[2][-1])} & set(nodes))
    points = [nodes[r] for r in rnd.sample(kept, min(60, len(kept)))]
    base = times(networks["Full"], points)
    for name in ("Less", "Merged"):
        got = times(networks[name], points)
        close = [abs(got[k] - t) <= 0.05 * t for k, t in base.items() if t > 0.1 and k in got]
        result[name.lower() + "_within_5_percent"] = round(100.0 * sum(close) / max(1, sum(t > 0.1 for t in base.values())), 1)
        result[name.lower() + "_missing"] = sum(k not in got for k in base)
    # hidden streets that are islands in the extract itself stay islands: that warning is right
    result["other_warnings"] = [w for w in result["warnings"].splitlines() if w and "not connected to the network" not in w]
    try:        # a field the layer does not have must stop the tool
        arcpy.osm2network.MergeStreetsWithOSM(less, layer, os.path.join(work, "wrong.osm"), [["name", "NO_SUCH_FIELD"]])
        result["wrong_field_refused"] = False
    except arcpy.ExecuteError:
        result["wrong_field_refused"] = True
    result["pass"] = bool(not result["other_warnings"] and result["wrong_field_refused"] and not result["merged_missing"]
                          and result["new_streets"] and result["merged_within_5_percent"] >= 90
                          and result["merged_within_5_percent"] > result["less_within_5_percent"])
    with open(os.path.join(work, "merge_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        REPO, "tests", "data", "amsterdam-centre-roads.osm.pbf")))
