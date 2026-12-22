"""Run propy tests/arcgis/turn_capacity.py work to test the ArcGIS turn slot limit."""
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET


def write_chain(path, size):
    """A straight, one-way chain with a longer bypass between its outer edges."""
    osm = ET.Element("osm", version="0.6")
    for i in range(size + 1):
        ET.SubElement(osm, "node", id=str(i + 1), lon=str(4.9 + i / 1000), lat="52.3")
    ET.SubElement(osm, "node", id="200", lon=str(4.9 + size / 2000), lat="52.31")
    segments = [(i + 100, i + 1, i + 2) for i in range(size)] + [(300, 2, 200), (301, 200, size)]
    for wid, a, b in segments:
        way = ET.SubElement(osm, "way", id=str(wid))
        for n in [a, b]:
            ET.SubElement(way, "nd", ref=str(n))
        ET.SubElement(way, "tag", k="highway", v="trunk")
        ET.SubElement(way, "tag", k="oneway", v="yes")
    relation = ET.SubElement(osm, "relation", id="400")
    for i in range(size):
        role = "from" if i == 0 else "to" if i == size - 1 else "via"
        ET.SubElement(relation, "member", type="way", ref=str(100 + i), role=role)
    ET.SubElement(relation, "tag", k="type", v="restriction")
    ET.SubElement(relation, "tag", k="restriction", v="no_straight_on")
    ET.ElementTree(osm).write(path, encoding="utf-8", xml_declaration=True)


def exercise(nd, size):
    import arcpy
    from via_way_test import linked, solve

    arcpy.CheckOutExtension("Network")
    try:
        ways, links = linked(nd, 400, size)
        direct = list(range(100, 100 + size))
        assert [link["ways"] for link in links] == [direct], links
        stops = ((4.9005, 52.3), (4.9 + (size - 0.5) / 1000, 52.3))
        mode = arcpy.nax.GetTravelModes(nd)["Driving Distance"]
        free = arcpy.nax.TravelMode(mode)
        free.name = "Without turn restrictions"
        free.restrictions = [r for r in free.restrictions if r != "Driving: Not Allowed"]
        reference = solve(nd, ways, free, *stops)
        actual = solve(nd, ways, mode, *stops)
        assert reference["ways"] == direct, reference
        assert actual["ways"] == [100, 300, 301, 99 + size], actual
        assert actual["metres"] > reference["metres"]
        return dict(linked=links, direct=reference, detour=actual)
    finally:
        arcpy.CheckInExtension("Network")


def main(work):
    import arcpy

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from osm2network import arcgis_ops as ops

    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    work.mkdir(parents=True)
    results = {}
    for size in (5, 50):
        source = work / f"chain{size}.osm"
        write_chain(source, size)
        nd = ops.complete(str(source), str(work / f"chain{size}.gdb"), keep_connected=False)
        results[str(size)] = exercise(nd, size)
    arcpy.management.ClearWorkspaceCache()
    oversized = work / "chain51.osm"
    write_chain(oversized, 51)
    try:
        ops.update_network(nd, str(oversized), keep_connected=False)
    except ValueError as exc:
        assert "needs 51 edges (maximum 50)" in str(exc), exc
        results["blocked"] = str(exc)
    else:
        raise AssertionError("Oversized replacement succeeded")
    assert exercise(nd, 50) == results["50"]
    results["passed"] = True
    (work / "capacity_result.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
