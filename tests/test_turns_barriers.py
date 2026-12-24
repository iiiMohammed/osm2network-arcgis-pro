"""Barriers and turn restrictions: rules, readers and turns on the built edges."""
import os

import pytest

from osm2network import edges as E
from osm2network import osmxml, pbf, rules

HERE = os.path.dirname(__file__)
TURNS = os.path.join(HERE, "data", "turns.osm")
AMS = os.path.join(HERE, "data", "amsterdam-centre-roads.osm.pbf")


@pytest.mark.parametrize("tags,expected", [
    ({"barrier": "bollard"}, (False, True, True)),
    ({"barrier": "gate"}, (True, True, True)),
    ({"barrier": "gate", "access": "private"}, (False, False, False)),
    ({"barrier": "gate", "access": "private", "foot": "yes"}, (False, True, False)),
    ({"barrier": "lift_gate", "locked": "yes"}, (False, False, False)),
    ({"barrier": "kerb"}, (False, True, True)),
    ({"barrier": "cycle_barrier"}, (False, True, True)),
    ({"barrier": "stile"}, (False, True, False)),
    ({"barrier": "fence"}, (False, False, False)),
    ({"barrier": "bollard", "motor_vehicle": "yes"}, (True, True, True)),
    ({"barrier": "toll_booth"}, (True, True, True)),
    ({"barrier": "kerb", "kerb": "lowered"}, (True, True, True)),
    ({"barrier": "bollard", "bollard": "rising"}, (True, True, True)),
    ({"barrier": "spikes"}, (False, True, True)),
    ({"barrier": "sump_buster"}, (False, True, True)),
])
def test_barrier_modes(tags, expected):
    assert rules.barrier_modes(tags) == expected


@pytest.mark.parametrize("tags,expected", [
    ({"barrier": "gate", "access": "private"}, ((True, True, True), (True, True, True))),
    ({"barrier": "gate", "access": "private", "locked": "yes"}, ((False, False, False), (False, False, False))),
    ({"barrier": "gate", "motor_vehicle": "destination"}, ((True, True, True), (True, False, False))),
    ({"barrier": "bollard", "access": "private"}, ((False, True, True), (False, True, True))),
    ({"barrier": "gate"}, ((True, True, True), (False, False, False))),
    ({"highway": "traffic_signals"}, ((True, True, True), (False, False, False))),
])
def test_private_gates_are_avoided_not_closed(tags, expected):
    assert rules.barrier_access(tags) == expected


@pytest.mark.parametrize("tags,expected", [
    ({"type": "restriction", "restriction": "no_left_turn"}, ("no", True, True)),
    ({"type": "restriction", "restriction": "only_straight_on", "except": "bicycle"}, ("only", True, False)),
    ({"type": "restriction", "restriction:bicycle": "no_right_turn"}, ("no", False, True)),
    ({"type": "restriction", "restriction:motorcar": "no_u_turn"}, ("no", True, False)),
    ({"type": "restriction", "restriction": "no_entry", "except": "vehicle"}, None),
    ({"type": "restriction", "restriction": "give_way"}, None),
    # the mode-specific key wins over the generic one
    ({"type": "restriction", "restriction": "no_left_turn", "restriction:motorcar": "only_straight_on"}, None),
    ({"type": "restriction", "restriction": "no_left_turn", "restriction:bicycle": "no_left_turn"},
     ("no", True, True)),
])
def test_restriction_rules(tags, expected):
    assert rules.restriction(tags) == expected


def test_xml_readers():
    barriers = {i: t["barrier"] for i, _, _, t in osmxml.read_tagged_nodes(TURNS, rules.is_barrier)}
    assert barriers == {7: "bollard", 9: "gate", 11: "lift_gate", 13: "bollard"}
    rels = {r: m for r, _, m in osmxml.read_relations(TURNS, rules.is_restriction)}
    assert rels[300] == [("way", 202, "from"), ("node", 1, "via"), ("way", 203, "to")]


@pytest.fixture(scope="module")
def built():
    ways, ids, lons, lats = E.read_osm(TURNS, log=lambda *_: None)
    barriers, restrictions = E.read_extras(TURNS, ways, log=lambda *_: None)
    edges = list(E.build_edges(ways, ids, lons, lats, split_at=[b.node for b in barriers]))
    return edges, barriers, restrictions, E.build_turns(edges, restrictions, log=lambda *_: None)


def test_only_barriers_on_roads(built):
    _, barriers, _, _ = built
    assert sorted(b.node for b in barriers) == [7, 9, 11]  # node 13 is on no road
    gate = next(b for b in barriers if b.node == 9)
    assert gate.values[3:6] == (0, 0, 0)  # locked


def test_edges_end_at_barriers(built):
    edges = built[0]
    ends = {n for e in edges for n in e.ends}
    assert {7, 9, 11} <= ends
    assert len(edges) == 7  # four arms, three of them split at a barrier


def test_restrictions_read(built):
    restrictions = built[2]
    assert sorted(r[0] for r in restrictions) == [300, 301, 302, 304]  # 303 has an unknown way
    assert next(r[3] for r in restrictions if r[0] == 302) == (201,)
    # 302 starts and ends on the same end of 201: no traversal of the via way.
    assert all(t.values[0] != 302 for t in built[3])


def _mid(a, b):
    return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)


N1, N2, N3, N4, N5 = (4.9, 52.37), (4.9, 52.371), (4.9015, 52.37), (4.9, 52.369), (4.8985, 52.37)


def test_turns(built):
    edges, _, _, turns = built
    by_rel = {}
    for t in turns:
        by_rel.setdefault(int(t.values[0]), []).append(t)
    # no_left_turn: one turn, cars and bicycles
    (left,) = by_rel[300]
    assert left.values[1:] == ("no_left_turn", 1, 1)
    assert left.coords[1] == N1
    assert left.coords[0] == pytest.approx(E.turn_point(N1, N4))  # on South Street, next to the junction
    assert left.coords[2] == pytest.approx(E.turn_point(N1, N5))  # on West Street
    # only_straight_on from West Street: North, South and the U-turn back onto West are restricted, cars only
    only = by_rel[301]
    ends = [c for p in sorted(t.coords[2] for t in only) for c in p]
    expected = [c for p in sorted([E.turn_point(N1, N2), E.turn_point(N1, N4), E.turn_point(N1, N5)]) for c in p]
    assert ends == pytest.approx(expected)
    assert all(t.values[2:] == (1, 0) for t in only)
    # no_u_turn with the same from and to way: a U-turn on North Street
    (u,) = by_rel[304]
    assert u.values[1] == "no_u_turn"
    assert u.coords[0] == u.coords[2] == pytest.approx(E.turn_point(N1, N2))


def test_turn_points_are_on_the_segments_next_to_the_junction(built):
    edges, _, _, turns = built
    mids = set()
    for e in edges:
        mids.add(E.turn_point(e.coords[0], e.coords[1]))
        mids.add(E.turn_point(e.coords[-1], e.coords[-2]))
    for t in turns:
        assert t.coords[1] == N1
        for c in (t.coords[0], t.coords[2]):
            assert any(abs(c[0] - m[0]) < 1e-12 and abs(c[1] - m[1]) < 1e-12 for m in mids)


def test_turn_points_stay_on_long_projected_segments():
    # a 350 m segment (Saudi Arabia, relation 15426848): its lon/lat midpoint is off the
    # projected straight edge; the point 1 m from the junction is on it within 0.001 m
    pyproj = pytest.importorskip("pyproj")
    a, b = (46.7500986, 24.6631989), (46.7528381, 24.6652555)
    to_utm = pyproj.Transformer.from_crs(4326, 32638, always_xy=True).transform
    (ax, ay), (bx, by) = to_utm(*a), to_utm(*b)

    def off_line(p):
        px, py = to_utm(*p)
        return abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5

    p = E.turn_point(a, b)
    assert off_line(p) < 1e-4
    assert E.haversine(a[0], a[1], p[0], p[1]) == pytest.approx(E.TURN_POINT_M, rel=1e-3)
    assert E.turn_point(a, a) == a  # zero-length segment: no division by zero


def test_closed_barrier_cuts_the_mode(built):
    edges, barriers, _, _ = built
    out = E.keep_largest_components([E.Edge(list(e.coords), e.values, e.ends) for e in edges],
                                    log=lambda *_: None, barriers=barriers)
    car = {e.ends: e.values[E.FIELD_NAMES.index("car_ok")] for e in out}
    foot = {e.ends: e.values[E.FIELD_NAMES.index("foot_ok")] for e in out}
    # behind the locked gate (node 9) nothing is reachable, for any mode
    assert car[(9, 10)] == 0 and foot[(9, 10)] == 0
    # behind the bollard (node 7) cars are cut off, walking is not
    assert car[(7, 8)] == 0 and foot[(7, 8)] == 1
    # in front of them everything stays open
    assert car[(1, 7)] == 1 and car[(1, 9)] == 1


def test_pbf_reader_matches_osmium_for_tagged_nodes():
    osmium = pytest.importorskip("osmium")
    theirs = {}
    for n in osmium.FileProcessor(AMS).with_filter(osmium.filter.KeyFilter("barrier")):
        if n.is_node():
            theirs[n.id] = dict(n.tags)
    ours = {i: t for i, _, _, t in pbf.read_tagged_nodes(AMS, rules.is_barrier) if "barrier" in t}
    assert ours == theirs and len(ours) > 500


def test_pbf_relations_match_xml(tmp_path):
    osmium = pytest.importorskip("osmium")
    out = str(tmp_path / "turns.osm.pbf")
    with osmium.SimpleWriter(out) as w:
        for o in osmium.FileProcessor(TURNS):
            w.add(o)
    ours = list(pbf.read_relations(out, rules.is_restriction))
    xml = list(osmxml.read_relations(TURNS, rules.is_restriction))
    assert ours == xml
    tagged = [(i, round(x, 7), round(y, 7), t) for i, x, y, t in pbf.read_tagged_nodes(out, rules.is_barrier)]
    assert tagged == list(osmxml.read_tagged_nodes(TURNS, rules.is_barrier))


def test_amsterdam_barriers_split_edges():
    ways, ids, lons, lats = E.read_osm(AMS, log=lambda *_: None)
    barriers, _ = E.read_extras(AMS, ways, log=lambda *_: None)
    assert len(barriers) > 500
    edges = list(E.build_edges(ways, ids, lons, lats, split_at=[b.node for b in barriers]))
    ends = {n for e in edges for n in e.ends}
    missing = [b.node for b in barriers if b.node not in ends]
    assert len(missing) <= len(barriers) * 0.02, missing[:10]


def test_same_movement_gives_one_turn(built):
    edges, _, restrictions, _ = built
    left = next(r for r in restrictions if r[0] == 300)
    bike_only = (900, {"type": "restriction", "restriction:bicycle": "no_left_turn"}) + left[2:]
    car_only = (901, {"type": "restriction", "restriction:motorcar": "no_left_turn"}) + left[2:]
    turns = E.build_turns(edges, [bike_only, car_only], log=lambda *_: None)
    assert len(turns) == 1
    assert turns[0].values[2:] == (1, 1)


def test_points_no_road_of_a_mode_reaches_are_closed_to_it(tmp_path):
    # a gate on the road (2), a crossing on the footpath (4), one where both meet (3)
    path = tmp_path / "points.osm"
    nodes = "".join('<node id="%d" lon="%.3f" lat="0">%s</node>' % (n, n / 1000, tag) for n, tag in (
        (1, ""), (2, '<tag k="barrier" v="gate"/>'), (3, '<tag k="highway" v="crossing"/>'),
        (4, '<tag k="highway" v="crossing"/>'), (5, "")))
    path.write_text('<osm>%s<way id="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><tag k="highway" v="primary"/></way>'
                    '<way id="2"><nd ref="3"/><nd ref="4"/><nd ref="5"/><tag k="highway" v="footway"/></way></osm>'
                    % nodes, encoding="utf-8")
    ways, ids, lons, lats = E.read_osm(str(path), log=lambda *_: None)
    barriers, _ = E.read_extras(str(path), ways, log=lambda *_: None)
    edges = list(E.build_edges(ways, ids, lons, lats, barriers=barriers))
    car, foot = (([f[0] for f in E.BARRIER_FIELDS].index(f)) for f in ("car_ok", "foot_ok"))
    assert E.close_unreached_points(edges, barriers)["car"] == 1
    assert {b.node: b.values[car] for b in barriers} == {2: 1, 3: 1, 4: 0}
    assert all(b.values[foot] for b in barriers)
    # a road closed for being outside the largest network closes its points too
    edges = [e for e in edges if e.values[0] != 1]
    assert E.close_unreached_points(edges, barriers)["car"] == 2
