"""Merge of user streets into OSM ways (osm2network/merge.py)."""
import math
import os
import random

import numpy as np

from osm2network import edges as E
from osm2network import merge as M

LAT, LON = 26.0, 50.0
KX, KY = 111320.0 * math.cos(math.radians(LAT)), 110574.0
HERE = os.path.dirname(__file__)


def quiet(*_):
    pass


def ll(x, y):
    return LON + x / KX, LAT + y / KY


def osm(streets):
    """streets: [(id, tags, [(x, y), ...])] in metres; equal points are one node."""
    nodes, ways = {}, []
    for wid, tags, pts in streets:
        ways.append((wid, tags, [nodes.setdefault(p, len(nodes) + 1) for p in pts]))
    lon, lat = zip(*(ll(*p) for p in nodes))
    return ways, np.array(list(nodes.values())), np.array(lon), np.array(lat)


def run(streets, user, **options):
    data = osm(streets)
    return data, M.merge(*data, [([ll(*p) for p in pts], tags) for pts, tags in user],
                         M.Options(align=False, **options), log=quiet)


def kinds(rep):
    return sorted(i[0] for i in rep["issues"])


GRID = [(10, {"highway": "residential", "name": "A"}, [(0, 0), (200, 0), (400, 0)]),
        (11, {"highway": "residential", "name": "B"}, [(200, 0), (200, 200)])]


def test_same_street_keeps_osm_geometry_and_takes_the_new_name():
    data, (ways, ids, _, _, rep) = run(GRID, [([(0, 3), (200, 3)], {"name": "New"}),
                                             ([(200, 3), (400, 3)], {"name": "New"})])
    assert rep["new"] == 0 and rep["renamed"] == 1
    assert [w[0] for w in ways] == [10, 11] and [w[2] for w in ways] == [w[2] for w in data[0]]
    assert ways[0][1]["name"] == "New" and ways[1][1]["name"] == "B"
    assert len(ids) == len(data[1])


def test_spelling_variants_are_the_same_name():
    assert M.norm_name("شارع الأمير") == M.norm_name("الامير")
    assert M.norm_name("King St.") == M.norm_name("king")
    assert M.norm_name("شارع مكة") != M.norm_name("شارع جدة")


def test_new_street_joins_existing_junction_and_splits_a_street():
    _, (ways, ids, lons, lats, rep) = run(GRID, [
        ([(201, 1), (201, -150)], {"highway": "residential", "name": "C"}),
        ([(300, 1), (300, -150)], {"highway": "residential", "name": "D"})])
    c, d = [w for w in ways if w[0] < 0]
    assert c[2][0] == 2                             # OSM node of the A/B junction
    a = next(w for w in ways if w[0] == 10)
    assert d[2][0] < 0 and d[2][0] in a[2]          # a new node in the middle of street A
    edges = list(E.build_edges(ways, ids, lons, lats))
    assert sum(e.values[0] == 10 for e in edges) == 3
    assert rep["new"] == 2


def test_no_junction_with_a_bridge_or_a_motorway():
    streets = [(1, {"highway": "primary", "bridge": "yes", "layer": "1"}, [(0, 0), (200, 0)]),
               (2, {"highway": "motorway"}, [(0, 50), (200, 50)]),
               (3, {"highway": "residential"}, [(0, 100), (200, 100)])]
    _, (ways, _, _, _, rep) = run(streets, [([(100, -100), (100, 200)], {"highway": "residential"})])
    new = next(w for w in ways if w[0] < 0)
    joined = [w[0] for w in ways if w[0] > 0 and set(w[2]) & set(new[2])]
    assert joined == [3]
    assert sorted(i[0] for i in rep["issues"]) == ["crosses a highway, not joined", "passes over or under"]


def test_loose_end_is_reported_and_not_joined():
    _, (ways, _, _, _, rep) = run(GRID, [([(100, 15), (100, 150)], {"highway": "residential"})])
    new = next(w for w in ways if w[0] < 0)
    assert not any(set(w[2]) & set(new[2]) for w in ways if w[0] > 0)
    assert [i[0] for i in rep["issues"]] == ["near miss"]


def test_single_centreline_matches_both_sides_of_a_divided_road():
    streets = [(1, {"highway": "primary", "oneway": "yes"}, [(0, -9), (400, -9)]),
               (2, {"highway": "primary", "oneway": "yes"}, [(400, 9), (0, 9)])]
    _, (ways, _, _, _, rep) = run(streets, [([(0, 0), (400, 0)], {"highway": "primary"})], match_m=6.0)
    assert rep["new"] == 0 and len(ways) == 2


def test_missing_opposite_side_of_a_divided_road_is_new():
    streets = [(1, {"highway": "primary", "oneway": "yes"}, [(0, 0), (400, 0)])]
    _, (_, _, _, _, rep) = run(streets, [([(400, 5), (0, 5)], {"highway": "primary", "oneway": "yes"})])
    assert rep["new"] == 1


def test_short_gap_in_osm_is_closed():
    streets = [(1, {"highway": "residential"}, [(0, 0), (100, 0)]),
               (2, {"highway": "residential"}, [(112, 0), (200, 0)])]
    user = [([(0, 0), (100, 0)], {}), ([(100, 0), (112, 0)], {}), ([(112, 0), (200, 0)], {})]
    _, (ways, _, _, _, rep) = run(streets, user, match_m=6.0, links=True)
    assert rep["new"] == 1 and set(ways[-1][2]) == {2, 3}
    _, (ways, _, _, _, rep) = run(streets, user, match_m=6.0)       # only suggested by default
    assert rep["new"] == 0 and kinds(rep) == ["joined in your data, not in OSM"]


def test_line_without_a_direction_never_opens_a_one_way_street():
    streets = [(1, {"highway": "residential", "oneway": "yes"}, [(0, 0), (20, 0), (40, 0)])]
    for links in (False, True):
        _, (ways, _, _, _, rep) = run(streets, [([(0, 1), (20, 1)], {}), ([(20, 1), (40, 1)], {})], links=links)
        assert rep["new"] == 0 and [w[0] for w in ways] == [1]
        assert kinds(rep) == ["one-way in OSM, two-way in your data"] * 2


def test_new_street_does_not_join_the_middle_of_a_bridge_or_a_motorway():
    for tags in ({"highway": "primary", "bridge": "yes"}, {"highway": "motorway"}):
        streets = [(1, tags, [(0, 0), (100, 0), (200, 0)]), (2, {"highway": "residential"}, [(0, 80), (200, 80)])]
        _, (ways, _, _, _, rep) = run(streets, [([(100, 1), (100, -150)], {"highway": "residential"})])
        new = next(w for w in ways if w[0] < 0)
        assert not set(new[2]) & set(ways[0][2]) and "end not connected" in kinds(rep)


def test_values_of_a_known_street_are_taken_or_reported():
    street = [(1, {"highway": "residential", "name": "A", "name:en": "A", "oneway": "yes"}, [(0, 0), (200, 0)])]
    mine = {"highway": "primary", "name": "B", "name:ar": "ب", "maxspeed": "60", "oneway": "no"}
    _, (ways, _, _, _, rep) = run(street, [([(0, 1), (200, 1)], mine)])
    assert ways[0][1] == {"highway": "residential", "name": "B", "name:ar": "ب", "maxspeed": "60", "oneway": "yes"}
    assert rep["speeds"] == 1
    assert {"class differs", "one-way in OSM, two-way in your data"} <= set(kinds(rep))


def test_street_between_two_sides_the_user_also_draws_is_new():
    sides = [([(0, -9), (400, -9)], {"oneway": "yes"}), ([(400, 9), (0, 9)], {"oneway": "yes"})]
    streets = [(n + 1, dict(t, highway="primary"), p) for n, (p, t) in enumerate(sides)]
    middle = ([(0, 0), (400, 0)], {"highway": "service"})
    _, (_, _, _, _, rep) = run(streets, [middle], match_m=6.0)
    assert rep["new"] == 0 and "read as the centreline of a divided road" in kinds(rep)
    _, (_, _, _, _, rep) = run(streets, sides + [middle], match_m=6.0)
    assert rep["new_ways"] == [2]


def test_ferry_lines_are_never_joined():
    streets = GRID + [(3, {"route": "ferry"}, [(0, -50), (400, -50)])]
    user = [([(100, 0), (100, -150)], {"highway": "residential"}), ([(300, -51), (300, -150)], {"highway": "footway"})]
    _, (ways, _, _, _, _) = run(streets, user)
    ferry = next(w for w in ways if w[0] == 3)
    assert len(ferry[2]) == 2
    assert not any(set(w[2]) & set(ferry[2]) for w in ways if w[0] < 0)


def test_osm_dead_end_joins_a_new_street_or_is_reported():
    streets = GRID + [(3, {"highway": "residential"}, [(100, 200), (100, 102)]),
                      (4, {"highway": "residential"}, [(300, 200), (300, 110)])]
    _, (ways, _, _, _, rep) = run(streets, [([(0, 0), (0, 100), (400, 100)], {"highway": "residential"})])
    new = next(w for w in ways if w[0] < 0)
    joined = {w[0] for w in ways if w[0] > 0 and set(w[2]) & set(new[2])}
    assert 3 in joined and 4 not in joined
    assert "OSM street ends near your street" in kinds(rep)


def test_turn_restrictions_survive_new_names_and_new_junctions():
    path = os.path.join(HERE, "data", "turns.osm")
    ways, ids, lons, lats = E.read_osm(path, log=quiet, extra_tags=("bridge", "tunnel", "layer"))
    barriers, restrictions = E.read_extras(path, ways, log=quiet, nodes=(ids, lons, lats))

    def turns(data):
        edges = list(E.build_edges(*data, split_at=[b.node for b in barriers]))
        return sorted(t.values for t in E.build_turns(edges, restrictions, log=quiet, strict=True))

    at = {int(i): (x, y) for i, x, y in zip(ids, lons, lats)}
    user = []
    for _, tags, refs in ways:
        c = [at[r] for r in refs if r in at]
        user.append((c, dict(tags, name="New name")))
        (x1, y1), (x2, y2) = c[0], c[1]
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2       # a new side street in the middle of every street
        user.append(([(mx, my), (mx - (y2 - y1) * 2, my + (x2 - x1) * 2)], {"highway": "residential"}))
    before = turns((ways, ids, lons, lats))
    out = M.merge(ways, ids, lons, lats, user, M.Options(align=False), log=quiet)
    assert before and turns(out[:4]) == before
    assert out[4]["renamed"] and out[4]["new"]


def test_footbridge_joins_the_sidewalks_and_not_the_road_below():
    streets = [(1, {"highway": "primary"}, [(0, 0), (200, 0)]),
               (2, {"highway": "footway"}, [(0, 20), (200, 20)]),
               (3, {"highway": "footway"}, [(0, -20), (200, -20)])]
    bridge = ([(100, 20), (100, -20)], {"highway": "footway", "bridge": "yes"})
    crossing = ([(50, 20), (50, -20)], {"highway": "footway", "footway": "crossing"})
    _, (ways, ids, lons, lats, _) = run(streets, [bridge, crossing])
    over, level = [w for w in ways if w[0] < 0]
    touch = [[w[0] for w in ways if w[0] > 0 and set(w[2]) & set(n[2])] for n in (over, level)]
    assert touch == [[2, 3], [1, 2, 3]]
    edges = [e for e in E.build_edges(ways, ids, lons, lats) if e.values[0] < 0]
    ok = [E.FIELD_NAMES.index(k) for k in ("car_ok", "foot_ok")]
    assert all([e.values[k] for k in ok] == [0, 1] for e in edges)


def test_hidden_streets_come_back_from_a_shifted_layer():
    """Hide 15% of real streets and give all streets back shifted by 5 m with 1 m noise."""
    path = os.path.join(HERE, "data", "amsterdam-centre-roads.osm.pbf")
    ways, ids, lons, lats = E.read_osm(path, log=quiet, extra_tags=("bridge", "tunnel", "layer"))
    rnd = random.Random(1)
    at = {int(i): (x, y) for i, x, y in zip(ids, lons, lats)}
    kx = 111320.0 * math.cos(math.radians(52.37))
    moved = {r: (x + (3 + rnd.gauss(0, 1)) / kx, y + (-4 + rnd.gauss(0, 1)) / KY) for r, (x, y) in at.items()}
    streets = {"residential", "unclassified", "tertiary", "living_street", "secondary"}
    hidden = {w[0] for w in ways if w[1]["highway"] in streets and rnd.random() < 0.15}
    full = [w for w in ways if w[1]["highway"] in M.CAR and w[1]["highway"] != "service"]
    user = [([moved[r] for r in refs], tags) for _, tags, refs in full]
    base = [w for w in ways if w[0] not in hidden]
    out, ids2, lons2, lats2, rep = M.merge(base, ids, lons, lats, user, log=quiet)

    def km(n):
        c = user[n][0]
        return sum(E.haversine(*a, *b) for a, b in zip(c, c[1:])) / 1000

    lost = [n for n, w in enumerate(full) if w[0] in hidden]
    new = set(rep["new_ways"])
    assert sum(km(n) for n in lost if n in new) > 0.95 * sum(km(n) for n in lost)
    assert np.allclose(rep["shift_m"], (-3, 4), atol=0.2)
    # nothing of OSM is lost: same ways, same nodes in the same order
    refs = {}
    for wid, _, r in out:
        if wid > 0:
            r = [x for x in r if x > 0]
            old = refs.setdefault(wid, [])
            old += r[1:] if old and r and old[-1] == r[0] else r
    assert refs == {w[0]: list(w[2]) for w in base}
    assert (np.diff(ids2) > 0).all() and len(ids2) == len(lons2) == len(lats2)
