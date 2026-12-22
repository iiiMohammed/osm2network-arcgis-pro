"""Run with propy tests/arcgis/via_way_test.py via. Writes via/via_result.json.

Compare Driving Distance with and without Amsterdam restriction 11067270.
A second network checks both exits of an only_straight_on with except=bicycle.
"""
import json
import os
import sys
import tempfile
from xml.etree import ElementTree as ET

import arcpy

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIRECT = [25028728, 8895167, 799778706, 546831253]
DETOUR = [25028728, 7051302, 201847149, 7051512, 7051509, 45785050, 7051507, 7051304, 201847114, 546831253]


def build(folder, name, osm):
    arcpy.management.CreateFileGDB(folder, name + ".gdb")
    gdb = os.path.join(folder, name + ".gdb")
    # Keep one-way branches even when there is no return path in the extract.
    arcpy.osm2network.CreateOSMNetworkDataset(osm, gdb, "OSM", "OSM_ND", None, False, False)
    return os.path.join(gdb, "OSM", "OSM_ND")


def linked(nd, relation, size):
    """Map ordered EdgeN FIDs to OSM ways anew after every build."""
    fds = os.path.dirname(nd)
    with arcpy.da.SearchCursor(os.path.join(fds, "Roads"), ["OID@", "osm_id"]) as cur:
        ways = {oid: int(wid) for oid, wid in cur}
    fields = ["osm_id", "edge_count", "car_r", "bike_r"] + ["Edge%dFID" % i for i in range(1, size + 1)]
    links = []
    with arcpy.da.SearchCursor(os.path.join(fds, "Roads_Turns"), fields) as cur:
        for rid, count, car, bike, *fids in cur:
            assert rid == relation and 2 <= count <= size and car == 1, (rid, count, car, fids)
            fids = fids[:count]
            assert all(fid in ways for fid in fids), (rid, fids)
            links.append({"fids": fids, "ways": [ways[fid] for fid in fids], "bike_r": bike})
    return ways, links


def solve(nd, ways, mode, start, end):
    route = arcpy.nax.Route(nd)
    route.travelMode = mode
    route.returnRouteEdges = True
    sr = arcpy.SpatialReference(4326)
    with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ["Name", "SHAPE@"]) as cur:
        for name, xy in (("A", start), ("B", end)):
            cur.insertRow([name, arcpy.PointGeometry(arcpy.Point(*xy), sr)])
    result = route.solve()
    assert result.solveSucceeded, result.solverMessages(arcpy.nax.MessageSeverity.All)
    output = arcpy.nax.RouteOutputDataType
    edges = sorted(result.searchCursor(output.RouteEdges, ["ObjectID", "SourceOID"]))
    [(km,)] = list(result.searchCursor(output.Routes, ["Total_Kilometers"]))
    return {"ways": [ways[oid] for _, oid in edges], "metres": round(km * 1000, 2)}


def amsterdam(nd):
    ways, links = linked(nd, 11067270, 4)
    assert [link["ways"] for link in links] == [DIRECT], links
    # Interior stops on the approach and departure. Keep one-way restrictions in both solves.
    stops = ((4.94015385, 52.30819075), (4.94012120, 52.30835835))
    mode = arcpy.nax.GetTravelModes(nd)["Driving Distance"]
    free = arcpy.nax.TravelMode(mode)
    free.name = "Distance without turn restrictions"
    free.restrictions = [r for r in free.restrictions if r != "Driving: Not Allowed"]
    direct = solve(nd, ways, free, *stops)
    detour = solve(nd, ways, mode, *stops)
    assert direct["ways"] == DIRECT and 35 < direct["metres"] < 45, direct
    assert detour["ways"] == DETOUR and 435 < detour["metres"] < 455, detour
    return {"linked": links, "unrestricted": direct, "restricted": detour}


def write_only(path, two_way=False):
    """After ways 10 and 11, cars must continue on 12 before taking either branch."""
    root = ET.Element("osm", version="0.6", generator="via_way_test")
    points = [(0, 0), (1, 0), (2, 0), (3, 0), (2, 1), (2, -1), (2, 2), (2, -2)]
    for i, (x, y) in enumerate(points, 1):
        ET.SubElement(root, "node", id=str(i), lon=str(4.9 + x / 1000), lat=str(52.3 + y / 1000))
    for wid, (a, b) in enumerate([(1, 2), (2, 3), (3, 4), (3, 5), (3, 6), (4, 5), (4, 6), (5, 7), (6, 8)], 10):
        way = ET.SubElement(root, "way", id=str(wid))
        for node in (a, b):
            ET.SubElement(way, "nd", ref=str(node))
        ET.SubElement(way, "tag", k="highway", v="trunk" if wid == 12 else "residential")
        if wid != 10 or not two_way:
            ET.SubElement(way, "tag", k="oneway", v="yes")
    rel = ET.SubElement(root, "relation", id="100")
    for wid, role in enumerate(("from", "via", "to"), 10):
        ET.SubElement(rel, "member", type="way", ref=str(wid), role=role)
    for key, value in (("type", "restriction"), ("restriction", "only_straight_on"), ("except", "bicycle")):
        ET.SubElement(rel, "tag", k=key, v=value)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def only(nd, two_way=False):
    ways, links = linked(nd, 100, 3)
    # The reverse of edge 10 is a possible exit only on the two-way approach.
    expected = [[10, 11, 13], [10, 11, 14]]
    if two_way:
        expected.insert(0, [10, 10])
    assert sorted(link["ways"] for link in links) == expected, links
    assert all(link["bike_r"] == 0 for link in links), links
    modes = arcpy.nax.GetTravelModes(nd)
    out = {"linked": links}
    for i, (branch, lat) in enumerate((("north", 52.3015), ("south", 52.2985))):
        stops = ((4.9005, 52.3), (4.902, lat))
        car = solve(nd, ways, modes["Driving Distance"], *stops)
        bike = solve(nd, ways, modes["Cycling"], *stops)
        assert car["ways"] == [10, 11, 12, 15 + i, 17 + i], car
        assert bike["ways"] == [10, 11, 13 + i, 17 + i], bike
        out[branch] = {"car": car, "bike": bike}
    return out


def main(work):
    work = os.path.abspath(work)
    os.makedirs(work, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="via_", dir=work)
    arcpy.ImportToolbox(os.path.join(REPO, "OSM2Network.pyt"))
    osm = os.path.join(REPO, "tests", "data", "amsterdam-two-via-ways.osm")
    nd = build(folder, "amsterdam", osm)
    result = {"arcgis_pro": arcpy.GetInstallInfo()["Version"], "create": amsterdam(nd)}
    arcpy.osm2network.UpdateOSMNetworkDataset(nd, osm, False)
    result["update"] = amsterdam(nd)
    sample = os.path.join(folder, "only.osm")
    write_only(sample)
    result["only"] = only(build(folder, "only", sample))
    other = os.path.join(folder, "two_way.osm")
    write_only(other, two_way=True)
    result["two_way"] = only(build(folder, "two_way", other), two_way=True)
    result["passed"] = True
    with open(os.path.join(work, "via_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))
    print("PASS")


if __name__ == "__main__":
    main(*sys.argv[1:])
