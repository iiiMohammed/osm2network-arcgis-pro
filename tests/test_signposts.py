"""Exit signs built from OSM destination tags."""
import os

import pytest

from osm2network import edges as E
from osm2network import rules
from osm2network import signposts as G

SIGNS = os.path.join(os.path.dirname(__file__), "data", "exit-signs.osm")
PORT, AIRPORT = "\u0627\u0644\u0645\u064a\u0646\u0627\u0621", "\u0627\u0644\u0645\u0637\u0627\u0631"
NAMES = [f[0] for f in G.FIELDS]


@pytest.fixture(scope="module")
def network():
    quiet = lambda *_: None  # noqa: E731
    ways, ids, lons, lats = E.read_osm(SIGNS, log=quiet)
    exits = {}
    barriers, _ = E.read_extras(SIGNS, ways, log=quiet, exits=exits)
    edges = list(E.build_edges(ways, ids, lons, lats, barriers=barriers))
    E.assign_levels(edges, barriers=barriers)
    return edges, ways, exits, G.build(edges, ways, exits, log=quiet)


def _by_ways(edges, signs):
    return {tuple(int(edges[i].values[0]) for i, _ in s.maneuver): s for s in signs}


def test_exit_from_a_motorway(network):
    edges, _, exits, signs = network
    assert exits == {81002: "12"}
    sign = _by_ways(edges, signs)[81101, 81103]
    values = {k: v for k, v in zip(NAMES, sign.values) if v is not None}
    assert values == {
        "ExitName": "12",
        "Branch0": "N 7", "Branch0Class": 1, "Branch1": "Harbour Road", "Branch1Class": 0,
        "Toward0": PORT, "Toward0Lng": "ar", "Toward0Class": 0, "Toward1": "Port", "Toward1Lng": "en", "Toward1Class": 0,
        "Toward2": AIRPORT, "Toward2Lng": "ar", "Toward2Class": 0,
        "Toward3": "Airport", "Toward3Lng": "en", "Toward3Class": 0}
    assert [along for _, along in sign.maneuver] == [True, True]
    assert sign.coords == [(5.3, 52.5), (5.31, 52.5), (5.313, 52.499)]


def test_only_the_signed_direction_and_real_choices(network):
    edges, _, _, signs = network
    by_ways = _by_ways(edges, signs)
    # 81104 is signed forward from node 81004. Mill Road ends there too, but its only other way out is a U-turn.
    assert set(by_ways) == {(81101, 81103), (81103, 81104)}
    assert by_ways[81103, 81104].values[0] is None


def test_no_sign_where_the_road_has_no_alternative():
    ways = [(1, {"highway": "primary", "oneway": "yes"}, [1, 2]),
            (2, {"highway": "primary", "oneway": "yes", "destination": "A"}, [2, 3])]
    edges = list(E.build_edges(ways, *_nodes(3)))
    assert G.build(edges, ways, {}, log=lambda *_: None) == []


def _nodes(n):
    import numpy as np
    return np.arange(1, n + 1), np.linspace(5, 5.01, n), np.linspace(52, 52.01, n) ** 1.0001


def test_closed_roads_get_no_sign(network):
    edges, ways, exits, _ = network
    col = E.FIELD_NAMES.index("car_ok")
    closed = [E.Edge(e.coords, e.values[:col] + (0,) + e.values[col + 1:], e.ends)
              if e.values[0] == 81103 else e for e in edges]
    assert all(81103 not in k for k in _by_ways(closed, G.build(closed, ways, exits, log=lambda *_: None)))


def test_exit_number_of_the_way_wins_and_links_do_not_inherit_it():
    ways = [(1, {"highway": "motorway", "oneway": "yes"}, [1, 2]),
            (2, {"highway": "motorway", "oneway": "yes"}, [2, 3]),
            (3, {"highway": "motorway_link", "oneway": "yes", "junction:ref": "5A"}, [2, 4]),
            (4, {"highway": "motorway_link", "oneway": "yes"}, [2, 5])]
    edges = list(E.build_edges(ways, *_nodes(5)))
    signs = _by_ways(edges, G.build(edges, ways, {2: "5"}, log=lambda *_: None))
    assert {k: s.values[0] for k, s in signs.items()} == {(1, 3): "5A", (1, 4): "5"}


@pytest.mark.parametrize("tags,forward,towards", [
    ({"oneway": "yes", "destination": "A; B"}, True, [("A", None, 0), ("B", None, 0)]),
    ({"oneway": "yes", "destination": "A"}, False, None),
    ({"oneway": "-1", "destination": "A"}, False, [("A", None, 0)]),
    ({"destination": "A"}, True, None),   # the wiki limits the plain key to one-way roads
    ({"destination:backward": "A"}, False, [("A", None, 0)]),
    ({"destination:backward": "A"}, True, None),
    # a missing language keeps the plain text, which may be in it
    ({"oneway": "yes", "destination": PORT, "destination:en": "Port"}, True, [(PORT, None, 0), ("Port", "en", 0)]),
    ({"oneway": "yes", "destination": "Port", "destination:en": "Port"}, True, [("Port", "en", 0)]),
])
def test_sign_text(tags, forward, towards):
    found = G.sign(dict(tags, highway="primary"), forward)
    assert (found and found[2]) == towards


def test_more_names_than_esri_allows_are_cut():
    row = G._values("1", [], [(str(k), None, 0) for k in range(14)])
    assert len(row) == len(G.FIELDS) and row[NAMES.index("Toward9")] == "9"


def test_sign_tags_are_read():
    assert set(rules.EXIT_SIGN_TAGS) <= set(rules.TAGS) and len(set(rules.TAGS)) == len(rules.TAGS)
