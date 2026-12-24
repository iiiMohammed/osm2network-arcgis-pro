"""Run propy tests/arcgis/signposts_test.py <new work folder> [city.osm.pbf] with Network Analyst.

Creates, refreshes, copies and upgrades a network with one signed exit, and checks that
the driving directions show the exit number, route number and destinations each time.
With a city extract it also creates that network and counts its signs in directions.
"""
import json
from pathlib import Path
import sys

import arcpy

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from osm2network import arcgis_ops as ops  # noqa: E402
from osm2network import template as T  # noqa: E402

FIXTURE = REPO / "tests" / "data" / "exit-signs.osm"
EXIT = ((5.305, 52.5), (5.3115, 52.4995))
STAY = ((5.305, 52.5), (5.315, 52.5))


def directions(nd, stops, language="en"):
    route = arcpy.nax.Route(nd)
    route.travelMode = arcpy.nax.GetTravelModes(nd)["Driving"]
    route.returnDirections = True
    route.directionsLanguage = language
    sr = arcpy.SpatialReference(4326)
    with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cur:
        for name, xy in zip("AB", stops):
            cur.insertRow([name, arcpy.PointGeometry(arcpy.Point(*xy), sr)])
    res = route.solve()
    assert res.solveSucceeded, res.solverMessages(arcpy.nax.MessageSeverity.All)
    return [t for (t,) in res.searchCursor(arcpy.nax.RouteOutputDataType.Directions, ["Text"]) if t]


def check(nd, label, result):
    leave, stay = directions(nd, EXIT), directions(nd, STAY)
    arabic = directions(nd, EXIT, "ar")
    result[label] = dict(exit=leave, stay=stay, arabic=arabic)
    text = " ".join(leave)
    missing = [w for w in ("12", "N 7", "Port", "Airport") if w not in text]
    assert not missing, (label, missing, leave)
    assert "Port" not in " ".join(stay), (label, stay)
    fc, table = ops.signpost_names(ops._line_source(nd))
    assert (int(arcpy.management.GetCount(fc)[0]), int(arcpy.management.GetCount(table)[0])) == (2, 4), label
    fcid = ops._edge_fcid(ops._line_source(nd))
    with arcpy.da.SearchCursor(ops._line_source(nd), ["OID@"]) as cur:
        oids = {o for (o,) in cur}
    with arcpy.da.SearchCursor(table, ["EdgeFCID", "EdgeFID"]) as cur:
        assert all(f == fcid and e in oids for f, e in cur), label


def main(folder, city=None):
    work = Path(folder)
    work.mkdir(parents=True)
    result = {}
    osm = str(FIXTURE)
    gdb = str(work / "signs.gdb")
    nd = ops.complete(osm, gdb, keep_connected=False)
    check(nd, "create", result)
    exported = work / "exported.xml"
    ops._export_template(nd, str(exported))
    xml = exported.read_text(encoding="utf-8-sig")
    start = xml.index("<NetworkDirections")
    result["exported_directions"] = xml[start:xml.index("</NetworkDirections>") + 20]
    ops.update_network(nd, osm, keep_connected=False)
    check(nd, "refresh", result)
    backups = work / "backups"
    backups.mkdir()
    ops.update_network(nd, osm, keep_connected=False, action=ops.ACTION_UPGRADE, backup_folder=str(backups))
    check(nd, "upgrade", result)
    [recovery] = backups.glob("*/recovery.gdb")
    check(str(recovery / "OSM" / "OSM_ND"), "recovery", result)

    target = str(work / "copy.gdb")
    arcpy.management.CreateFileGDB(str(work), "copy.gdb")
    copied = ops.update_network(nd, osm, keep_connected=False, action=ops.ACTION_COPY, target_gdb=target)
    check(copied, "copy", result)

    # a network made before exit signs: the refresh leaves it alone and an upgrade adds them
    old = str(work / "old.gdb")
    roads = ops.import_osm(osm, old, keep_connected=False)
    for path in ops.signpost_names(roads):
        arcpy.management.Delete(path)
    legacy = ops.create_network(roads)
    assert "Port" not in " ".join(directions(legacy, EXIT))
    ops.update_network(legacy, osm, keep_connected=False)
    assert not ops._existing_signposts(ops._line_source(legacy))
    more = work / "more"
    more.mkdir()
    ops.update_network(legacy, osm, keep_connected=False, action=ops.ACTION_UPGRADE, backup_folder=str(more))
    check(legacy, "upgrade_adds", result)

    if city:
        big = ops.complete(city, str(work / "city.gdb"))
        fc, table = ops.signpost_names(ops._line_source(big))
        found = []
        fields = ["SHAPE@", "ExitName", "Branch0", "Toward0", "Toward1"]
        with arcpy.da.SearchCursor(fc, fields) as cur:
            rows = [r for k, r in enumerate(cur) if k % 40 == 0][:25]
        wgs84 = arcpy.SpatialReference(4326)
        for shape, *texts in rows:
            a, b = (shape.positionAlongLine(p, True).projectAs(wgs84).firstPoint for p in (0.05, 0.95))
            try:
                text = " ".join(directions(big, ((a.X, a.Y), (b.X, b.Y))))
            except AssertionError:
                text = ""
            found.append((any(t and t in text for t in texts), texts, text))
        result["city"] = dict(signs=int(arcpy.management.GetCount(fc)[0]), shown=sum(f[0] for f in found),
                              tried=len(found), samples=found[:8])
    result["signpost_sources"] = T.signpost_sources(xml)
    result["pass"] = True
    return result


if __name__ == "__main__":
    out = main(*sys.argv[1:])
    Path(sys.argv[1], "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("PASS")
