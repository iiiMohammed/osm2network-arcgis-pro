"""Test the land parcels in Merge Streets With OSM in ArcGIS Pro.

    propy tests/arcgis/merge_parcels_test.py <work_folder>

Draws one OSM street and, in a projected coordinate system, new streets and footpaths that stop 6 m short of it.
Each has a parcel with another use in the way. Runs the tool with its own proposal for the land use, then without a
land use field, and compares the joins with the rules. The definition query and the selection of the layer must be
left as they are: the same rows can be read from it afterwards. Writes <work_folder>/merge_parcels_result.json. Exit
code 0 means pass.
"""
import json
import os
import sys

import arcpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fresh import fresh  # noqa: E402
from merge_test import REPO, WGS84, write_osm  # noqa: E402

UTM = arcpy.SpatialReference(32639)
X, Y = 410000.0, 2910000.0
USES = {1: "Residential", 2: "Park", 3: "Passage", 4: "Street", 5: "Other"}
REASONS = {1: "building plot in between", 2: "park in between", 3: "passage for walking in between",
           4: "not connected otherwise", 5: "parcel of unknown use in between"}


def lonlat(x, y):
    change = arcpy.ListTransformations(UTM, WGS84)      # projectAs changes the datum only when it is named
    p = arcpy.PointGeometry(arcpy.Point(X + x, Y + y), UTM).projectAs(WGS84, *change[:1]).firstPoint
    return p.X, p.Y


def main(work):
    os.makedirs(work, exist_ok=True)
    arcpy.env.overwriteOutput = True
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    osm, gdb = os.path.join(work, "street.osm"), os.path.join(work, "parcels.gdb")
    write_osm(osm, [(1, {"highway": "residential", "name": "Main"}, [1, 2])], {1: lonlat(0, 0), 2: lonlat(1200, 0)})
    if arcpy.Exists(gdb):
        arcpy.management.Delete(gdb)
    arcpy.management.CreateFileGDB(work, "parcels.gdb")
    lines = arcpy.management.CreateFeatureclass(gdb, "Lines", "POLYLINE", spatial_reference=UTM)[0]
    arcpy.management.AddField(lines, "CLASS", "TEXT", field_length=20)
    land = arcpy.management.CreateFeatureclass(gdb, "Parcels", "POLYGON", spatial_reference=UTM)[0]
    arcpy.management.CreateDomain(gdb, "Uses", "", "SHORT", "CODED")
    for code, text in USES.items():
        arcpy.management.AddCodedValueToDomain(gdb, "Uses", code, text)
    arcpy.management.AddField(land, "LANDUSE", "SHORT", field_domain="Uses")
    oids = {}
    with arcpy.da.InsertCursor(lines, ["SHAPE@", "CLASS"]) as cur:
        for code in USES:
            for x, kind in ((200 * code - 100, "residential"), (200 * code, "footway")):
                top = 6.0 if kind == "residential" else 4.0
                shape = arcpy.Polyline(arcpy.Array([arcpy.Point(X + x, Y + top), arcpy.Point(X + x, Y + 150)]), UTM)
                oids[code, kind] = cur.insertRow((shape, kind))
    with arcpy.da.InsertCursor(land, ["SHAPE@", "LANDUSE"]) as cur:
        for code in USES:
            x1, x2 = X + 200 * code - 130, X + 200 * code + 30
            cur.insertRow((arcpy.Polygon(arcpy.Array([arcpy.Point(*p) for p in (
                (x1, Y + .5), (x1, Y + 3.5), (x2, Y + 3.5), (x2, Y + .5))]), UTM), code))
        # a passage of 60 m without a path, and a plot in the definition query's shadow
        cur.insertRow((arcpy.Polygon(arcpy.Array([arcpy.Point(X + a, Y - b) for a, b in (
            (600, 20), (604, 20), (604, 80), (600, 80))]), UTM), 3))
    layer = arcpy.management.MakeFeatureLayer(land, "test_parcels", "LANDUSE < 9")[0]
    result = {"cases": {}}
    ok = True
    for case, extra in (("uses", {"parcel_use_field": "LANDUSE"}), ("no use", {})):
        links, review = os.path.join(gdb, "Links_" + case.replace(" ", "")), os.path.join(gdb, "Review_" + case.replace(" ", ""))
        ran = arcpy.osm2network.MergeStreetsWithOSM(osm, lines, fresh(work, "merged.osm"), out_review=review,
                                                    out_links=links, in_parcels=layer, **extra)
        with arcpy.da.SearchCursor(links, ["line_oid", "status", "reason"]) as cur:
            got = {oid: (status, reason) for oid, status, reason in cur}
        with arcpy.da.SearchCursor(review, ["line_oid", "issue", "detail"]) as cur:
            issues = list(cur)
        cars = {USES[c]: got.get(oids[c, "residential"]) for c in USES}
        want = {USES[c]: ("joined" if REASONS[c].startswith("not") else "suggested", REASONS[c]) if extra
                else ("suggested", REASONS[5]) for c in USES}
        stopped = sorted(USES[c] for c in USES if any(o == oids[c, "footway"] and i == "near miss" for o, i, _ in issues))
        want_stopped = ["Other", "Residential"] if extra else sorted(USES.values())
        passages = [d for _, i, d in issues if i == "passage without a path"]
        good = cars == want and stopped == want_stopped and passages == (["60 m"] if extra else [])
        ok = ok and good
        result["cases"][case] = {"cars": cars, "footpaths_stopped": stopped, "passages": passages, "pass": good,
                                 "messages": ran.getMessages().splitlines()}
    def rows():
        with arcpy.da.SearchCursor(layer, ["OID@"]) as cur:
            return [oid for oid, in cur]

    every = rows()
    arcpy.management.SelectLayerByAttribute(layer, "NEW_SELECTION", "LANDUSE = 2")
    chosen = rows()
    arcpy.osm2network.MergeStreetsWithOSM(osm, lines, fresh(work, "merged.osm"), in_parcels=layer,
                                          parcel_use_field="LANDUSE")
    result["query_kept"] = (arcpy.Describe(layer).whereClause == "LANDUSE < 9" and len(every) == len(USES) + 1
                            and len(chosen) == 1 and rows() == chosen)
    result["pass"] = bool(ok and result["query_kept"])
    with open(os.path.join(work, "merge_parcels_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
