"""The PBF reader must agree with the XML reader and, when installed, with osmium."""
import os

import pytest

from osm2network import edges as E
from osm2network import osmxml, pbf, rules

HERE = os.path.dirname(__file__)
# Roads of central Amsterdam: among the cities compared, the most complete road tags
# (maxspeed on 99.9% of streets, oneway, access and cycling tags). See tests/data/README.md.
AMS = os.path.join(HERE, "data", "amsterdam-centre-roads.osm.pbf")
# Optional: any other extract, checked against osmium the same way.
EXTRA = os.environ.get("OSM2NETWORK_TEST_PBF")

needs_extra = pytest.mark.skipif(not (EXTRA and os.path.exists(EXTRA)), reason="OSM2NETWORK_TEST_PBF not set")


def test_zigzag():
    assert [pbf._zz(x) for x in (0, 1, 2, 3, 4)] == [0, -1, 1, -2, 2]


def test_varint():
    assert pbf._varint(b"\x96\x01", 0) == (150, 2)
    assert pbf._packed_uint(b"\x03\x8e\x02\x9e\xa7\x05") == [3, 270, 86942]
    assert pbf._packed_sint_delta(bytes([2, 2, 1])) == [1, 2, 1]


def test_xml_reader():
    ways = list(osmxml.read_ways(os.path.join(HERE, "data", "tiny.osm"), rules.is_routable))
    assert len(ways) == 6
    nodes = {i: (x, y) for ids, xs, ys in osmxml.read_nodes(os.path.join(HERE, "data", "tiny.osm"))
             for i, x, y in zip(ids, xs, ys)}
    assert nodes[1] == (7.42, 43.73)


def _check_against_osmium(path):
    osmium = pytest.importorskip("osmium")
    ours = {wid: (tags, refs) for wid, tags, refs in pbf.read_ways(path, lambda t: "highway" in t)}
    theirs = {}

    class H(osmium.SimpleHandler):
        def way(self, w):
            if "highway" in w.tags:
                theirs[w.id] = (dict(w.tags), [n.ref for n in w.nodes])

    H().apply_file(path)
    assert ours == theirs

    need = {r for _, refs in ours.values() for r in refs}
    mine = {i: (x, y) for ids, xs, ys in pbf.read_nodes(path, need) for i, x, y in zip(ids, xs, ys)}
    ref = {}

    class N(osmium.SimpleHandler):
        def node(self, n):
            if n.id in need:
                ref[n.id] = (n.location.lon, n.location.lat)

    N().apply_file(path)
    assert mine.keys() == ref.keys()
    for k, (x, y) in ref.items():
        assert mine[k] == pytest.approx((x, y), abs=1e-7)


def test_amsterdam_against_osmium():
    _check_against_osmium(AMS)


@needs_extra
def test_extra_extract_against_osmium():
    _check_against_osmium(EXTRA)


def test_amsterdam_edges():
    ways, ids, lons, lats = E.read_osm(AMS, log=lambda *_: None)
    es = list(E.build_edges(ways, ids, lons, lats))
    assert len(ways) == 11151
    assert len(es) == 21982
    assert E.utm_epsg(float(lons.mean()), float(lats.mean())) == 32631


def test_amsterdam_largest_connected_network():
    ways, ids, lons, lats = E.read_osm(AMS, log=lambda *_: None)
    lines = []
    E.keep_largest_components(E.build_edges(ways, ids, lons, lats), log=lines.append)
    assert lines == [
        "car: kept 6837 edges in the largest connected network, closed 902 outside it",
        "foot: kept 19952 edges in the largest connected network, closed 1285 outside it",
        # way 616339759 is one-way for bicycles only (oneway:bicycle=yes)
        "bike: kept 17117 edges in the largest connected network, closed 1836 outside it",
    ]


def test_ways_can_be_asked_for_by_id():
    for reader, path in ((pbf, os.path.join(HERE, "data", "amsterdam-centre-roads.osm.pbf")),
                         (osmxml, os.path.join(HERE, "data", "tiny.osm"))):
        first = next(iter(reader.read_ways(path, bool)))
        assert list(reader.read_ways(path, lambda t: False, {first[0]})) == [first]
