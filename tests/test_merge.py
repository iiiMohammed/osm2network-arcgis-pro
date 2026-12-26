"""Merge of user streets into OSM ways (osm2network/merge.py)."""
import math
import os
import random

import numpy as np
import pytest

from osm2network import confidence, gaps, obstacles, parcels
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
    assert kinds(rep) == ["near miss", "new streets not connected"]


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
        assert rep["new"] == 0 and [w[0] for w in ways] == [1] and rep["issues"] == []
        both = {"oneway": "no"}
        _, (ways, _, _, _, rep) = run(streets, [([(0, 1), (20, 1)], both), ([(20, 1), (40, 1)], both)], links=links)
        assert rep["new"] == 0 and [w[0] for w in ways] == [1]
        assert set(kinds(rep)) == {"one-way in OSM, two-way in your data"}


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


def test_footbridge_that_stops_short_joins_the_sidewalks_and_a_path_does_not():
    streets = [(1, {"highway": "trunk"}, [(0, 0), (200, 0)]),
               (2, {"highway": "footway"}, [(0, 30), (200, 30)]),
               (3, {"highway": "footway"}, [(0, -30), (200, -30)])]
    line = [(100, 20), (100, -20)]
    for tags, joined in (({"bridge": "yes"}, [2, 3]), ({}, [])):
        _, (ways, *_, rep) = run(streets, [(line, {"highway": "footway", **tags})])
        new, = [w for w in ways if w[0] < 0]
        assert [w[0] for w in ways if w[0] > 0 and set(w[2]) & set(new[2])] == joined
        assert kinds(rep) == ([] if joined else ["near miss", "near miss"])


def test_footbridge_far_from_every_walkable_way_is_reported():
    streets = [(1, {"highway": "primary"}, [(0, 0), (200, 0)])]
    _, (*_, rep) = run(streets, [([(100, 60), (100, -60)], {"highway": "footway", "bridge": "yes"})])
    assert kinds(rep) == ["end not connected", "end not connected"]


def test_footbridge_and_crossing_are_not_the_path_beside_them():
    """A path 3 m from the line is another way, a footbridge or crossing of OSM is the same one."""
    paths = [(1, {"highway": "footway"}, [(0, 0), (0, 40)]), (2, {"highway": "footway"}, [(0, 0), (-50, 0)]),
             (3, {"highway": "footway"}, [(0, 40), (-50, 40)])]
    for tags in ({"bridge": "yes"}, {"footway": "crossing"}):
        mine = ([(3, 0), (3, 40)], {"highway": "footway", **tags})
        rep = run(paths, [mine])[1][-1]
        assert (rep["new"], rep["same"]) == (1, 0)
        rep = run([(1, {"highway": "footway", **tags}, paths[0][2])] + paths[1:], [mine])[1][-1]
        assert (rep["new"], rep["same"]) == (0, 1)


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


ONE_WAY = {"highway": "primary", "oneway": "yes"}
U_TURN = {"highway": "primary_link", "oneway": "yes"}


def divided(gap, link=False):
    h = gap / 2
    out = [(1, ONE_WAY, [(0, -h), (200, -h), (400, -h)]), (2, ONE_WAY, [(400, h), (200, h), (0, h)])]
    return out + ([(3, U_TURN, [(200, -h), (200, h)])] if link else [])


def sides(gap, x=300):
    h = gap / 2
    return [([(0, -h), (x, -h)], ONE_WAY), ([(x, -h), (400, -h)], ONE_WAY),
            ([(400, h), (x, h)], ONE_WAY), ([(x, h), (0, h)], ONE_WAY)]


def test_centreline_keeps_the_u_turn_of_osm_and_names_both_sides():
    for gap in (7, 14, 30, 44, 66):
        data, (ways, _, _, _, rep) = run(divided(gap, link=True),
                                         [([(0, 0), (400, 0)], {"highway": "primary", "name": "New", "oneway": "no"})])
        assert [(w[0], w[2]) for w in ways] == [(w[0], w[2]) for w in data[0]]
        assert [w[1].get("name") for w in ways] == ["New", "New", None]
        assert set(kinds(rep)) <= {"read as the centreline of a divided road"}


def test_u_turn_only_in_the_users_data_joins_both_sides():
    for gap in (7, 14, 30):
        h = gap / 2
        link = ([(300, -h), (300, h)], U_TURN)
        short = ([(300, -h + 2), (300, h - 2)], U_TURN)        # drawn 2 m short of the road at both ends
        for user in (sides(gap) + [link], [short]):
            _, (ways, _, _, _, rep) = run(divided(gap), user)
            new, = [w for w in ways if w[0] < 0]
            assert rep["new_ways"] == [len(user) - 1] and new[1]["oneway"] == "yes"
            for wid, end in ((1, 0), (2, -1)):
                assert new[2][end] in next(w for w in ways if w[0] == wid)[2]
    _, (ways, _, _, _, rep) = run(divided(30), [([(300, -9), (300, 9)], U_TURN)])      # 6 m short
    assert kinds(rep) == ["loose end joined to the street ahead"] * 2
    _, (ways, _, _, _, rep) = run(divided(50), [([(300, -9), (300, 9)], U_TURN)])      # 16 m short
    assert kinds(rep) == ["near miss", "near miss", "new streets not connected"]


def test_u_turn_only_in_osm_stays_and_is_reported():
    data, (ways, _, _, _, rep) = run(divided(14, link=True), sides(14))
    assert [w[0] for w in ways] == [1, 2, 3]
    assert [i[:3] for i in rep["issues"]] == [("joins two sides in OSM, not in your data", None, 3)]
    _, (_, _, _, _, rep) = run(divided(14, link=True), sides(14, 200) + [([(200, -7), (200, 7)], U_TURN)])
    assert rep["issues"] == [] and rep["new"] == 0


def test_side_street_drawn_to_the_centreline_does_not_open_the_median():
    for gap in (7, 14, 20, 30, 44, 66):
        user = [([(0, 0), (300, 0)], {"highway": "primary"}), ([(300, 0), (400, 0)], {"highway": "primary"}),
                ([(300, 0), (300, 150)], {"highway": "residential"})]
        _, (ways, _, _, _, rep) = run(divided(gap), user)
        new, = [w for w in ways if w[0] < 0]
        assert set(new[2]) & set(next(w for w in ways if w[0] == 2)[2])
        assert not set(new[2]) & set(next(w for w in ways if w[0] == 1)[2])


def test_rough_drawing_is_not_added_again():
    rnd = random.Random(3)
    rough = [(x, rnd.gauss(0, 3)) for x in range(0, 401, 10)]
    _, (_, _, _, _, rep) = run(GRID, [(rough, {"highway": "residential"})], match_m=7.0)
    assert rep["new"] == 0
    # but the missing side of a divided road stays new when the user draws both sides
    streets = [(1, ONE_WAY, [(0, 0), (400, 0)])]
    user = [([(0, 0), (400, 0)], {"highway": "primary"}), ([(400, 6), (0, 6)], {"highway": "primary"})]
    _, (_, _, _, _, rep) = run(streets, user, match_m=5.0)
    assert rep["new_ways"] == [1]


def test_street_drawn_twice_is_added_once_and_its_side_street_stays_connected():
    user = [([(200, 0), (200, -200)], {"highway": "residential"}), ([(202, -5), (202, -195)], {"highway": "residential"}),
            ([(202, -195), (300, -195)], {"highway": "residential"})]
    _, (ways, _, _, _, rep) = run(GRID, user)
    assert rep["drawn_twice"] == 1 and rep["new_ways"] == [0, 2] and rep["not_connected"] == 0
    # two opposite one-way sides are not a duplicate
    pair = [([(200, 0), (200, -200)], ONE_WAY), ([(202, -200), (202, 0)], ONE_WAY)]
    assert run(GRID, pair)[1][4]["drawn_twice"] == 0


def test_streets_without_a_connection_are_reported_as_one_group():
    user = [([(900, 0), (1000, 0)], {"highway": "residential"}), ([(1000, 0), (1000, 90)], {"highway": "residential"})]
    _, (_, _, _, _, rep) = run(GRID, user)
    assert rep["not_connected"] == 2 and [i[:3] for i in rep["issues"]] == [("new streets not connected", None, 2)]


def test_unreliable_direction_values_are_ignored():
    streets = [(k + 1, ONE_WAY, [(0, 100 * k), (200, 100 * k)]) for k in range(40)]
    for wrong, ignored in ((20, True), (2, False)):
        user = [([(0, 100 * k), (200, 100 * k)][::-1 if k < wrong else 1], ONE_WAY) for k in range(40)]
        _, (_, _, _, _, rep) = run(streets, user)
        assert rep.get("direction_ignored", False) is ignored and rep["direction_agreement"] == 1 - wrong / 40
        # a few lines against the direction of OSM are no second carriageway: OSM's direction stays
        assert rep["new"] == 0 and kinds(rep).count("opposite direction in OSM") == (0 if ignored else wrong)


def test_user_can_keep_osm_names():
    user = [([(0, 0), (400, 0)], {"name": "New", "name:en": "New St"})]
    _, (ways, _, _, _, _) = run(GRID, user, names="osm")
    assert ways[0][1]["name"] == "A" and ways[0][1]["name:en"] == "New St"


def test_broken_shapes_are_left_out_and_numbers_still_refer_to_the_users_lines():
    data = osm(GRID)
    good = [ll(300, 0), ll(300, -150)]
    user = [([], {}), ([ll(5, 5)], {}), ([ll(5, 5), ll(5, 5)], {}), ([ll(0, 0), (float("nan"), 1.0)], {}),
            ([(500000.0, 2900000.0), (500100.0, 2900000.0)], {}), (good, {"highway": "residential"}),
            ([good[0], good[0], good[1]], {"highway": "footway"})]
    rep = M.merge(*data, user, M.Options(align=False), log=quiet)[4]
    assert rep["unusable"] == 5 and rep["user_lines"] == 7 and rep["new_ways"][0] == 5
    assert M.merge(*data, [], log=quiet)[4]["new"] == 0


def test_missing_side_without_a_direction_runs_against_the_side_in_osm():
    named = dict(ONE_WAY, name="King Road")
    streets = [(1, named, [(0, 0), (400, 0)])]
    user = [([(0, 0), (400, 0)], {"highway": "primary", "name": "King Road"})]
    for line, want in (([(0, 18), (400, 18)], "-1"), ([(400, 18), (0, 18)], "yes")):
        _, (ways, _, _, _, rep) = run(streets, user + [(line, {"highway": "primary", "name": "King Road"})])
        assert ways[-1][1]["oneway"] == want
        assert "direction taken from the other side of the road" in kinds(rep)
    # with both sides in OSM it is a third street and stays two-way
    both = streets + [(2, named, [(400, -15), (0, -15)])]
    _, (ways, _, _, _, rep) = run(both, user + [([(0, 18), (400, 18)], {"highway": "primary", "name": "King Road"})])
    assert ways[-1][0] < 0 and ways[-1][1]["oneway"] == "no"


def test_layer_without_directions_does_not_get_them_from_the_class():
    streets = [(1, {"highway": "motorway", "oneway": "yes"}, [(0, 0), (400, 0)])]
    _, (_, _, _, _, rep) = run(streets, [([(400, 1), (0, 1)], {"highway": "motorway"})])
    assert rep["new"] == 0


def test_dead_end_of_osm_where_two_new_streets_meet_is_joined():
    streets = GRID + [(3, {"highway": "service"}, [(100, 200), (100, 101)])]
    user = [([(0, 0), (0, 100), (100, 100)], {"highway": "residential"}), ([(100, 100), (150, 100)], {"highway": "residential"})]
    _, (ways, _, _, _, _) = run(streets, user)
    drive = next(w for w in ways if w[0] == 3)
    assert all(set(w[2]) & {drive[2][-1]} for w in ways if w[0] < 0)


def test_a_damaged_osm_way_stops_the_merge():
    ways = osm(GRID)[0]
    M._check_intact(ways, [(10, {}, [1, -1, 2]), (10, {"name": "x"}, [2, 3]), ways[1], (-1, {}, [-1, 9])])
    for damaged in ([ways[0]], [(10, {}, [1, 3]), ways[1]], [(10, {}, [1, 2]), ways[1]]):
        with pytest.raises(RuntimeError):
            M._check_intact(ways, damaged)


def test_a_layer_bent_by_some_metres_is_straightened():
    streets = [(k + 1, {"highway": "residential"}, [(x, 100 * k) for x in range(0, 1501, 100)]) for k in range(16)]
    streets += [(k + 101, {"highway": "residential"}, [(100 * k, y) for y in range(0, 1501, 100)]) for k in range(16)]
    user = [([(x + 5 * math.sin(y / 300), y + 5 * math.sin(x / 300)) for x, y in line[2]], {"highway": "residential"})
            for line in streets]
    data = osm(streets)
    rep = M.merge(*data, [([ll(*p) for p in pts], t) for pts, t in user], log=quiet)[4]
    assert rep["bent"] and rep["new"] == 0 and rep["match_m"] == 6.0


def new_district(user):
    """Added streets as lists of node ids, all well away from the only OSM street."""
    _, (ways, _, _, _, rep) = run([(1, {"highway": "residential"}, [(0, 0), (900, 0)])], user)
    return [w[2] for w in ways if w[0] < 0], rep


def test_new_streets_that_cross_without_a_common_vertex_are_joined():
    street = {"highway": "residential"}
    user = [([(100, 0), (100, 400)], street), ([(0, 200), (300, 200)], street), ([(200, 198), (200, 400)], street),
            ([(250, 202), (250, 400)], street)]
    new, rep = new_district(user)
    assert set(new[0]) & set(new[1]) and rep["crossings_joined"] == 2       # a crossing, and an end drawn too far
    assert set(new[1]) & set(new[2]) and new[3][0] in new[1]                # and an end drawn too short
    assert "new streets not connected" not in kinds(rep)
    new, rep = new_district(user[:1] + [(user[1][0], dict(street, bridge="yes"))])
    assert not set(new[0]) & set(new[1]) and "passes over or under" in kinds(rep)


def test_a_crossing_without_a_vertex_is_a_bridge_in_a_layer_that_marks_its_junctions():
    street = {"highway": "residential"}
    grid = [([(x, y) for y in range(0, 801, 100)], street) for x in range(100, 801, 100)]
    grid += [([(x, y) for x in range(100, 801, 100)], street) for y in range(100, 801, 100)]
    new, rep = new_district(grid + [([(150, 150), (150, 350)], street)])
    assert "crossings_joined" not in rep and kinds(rep).count("passes over or under") == 2


def test_a_street_that_strays_from_osm_in_one_part_is_not_added_there():
    streets = [(1, {"highway": "residential"}, [(0, 0), (600, 0)]), (2, {"highway": "residential"}, [(0, 100), (600, 100)])]
    user = [([(0, 0), (200, 0), (260, 13), (340, 13), (400, 0), (600, 0)], {"highway": "residential"}),
            ([(0, 100), (600, 100)], {"highway": "residential"})]
    _, (_, _, _, _, rep) = run(streets, user)
    assert rep["new"] == 0


def test_a_far_off_street_is_the_same_only_when_nothing_else_fits():
    streets = [(k + 1, {"highway": "residential"}, [(0, 100 * k), (600, 100 * k)]) for k in range(12)]
    streets.append((50, {"highway": "primary"}, [(0, 1300), (600, 1300)]))

    def row(y, off):
        return [(0, y + off), (600, y + off)], {"highway": "residential"}

    offs = [0, 8, 0, -7, 1, 7, 0, -8, 0, 5, 1]      # most are right, some far off
    user = [row(100 * k, off) for k, off in enumerate(offs)] + [row(1100, 0), row(1109, 0), row(1309, 0)]
    _, (_, _, _, _, rep) = run(streets, user, match_m=6.0)
    assert rep["offset_m"][1] > 4.0
    # a second line beside a street that has its own line, and a local street beside a main road, are new
    assert sorted(rep["new_ways"]) == [12, 13]
    assert kinds(rep).count("far from the OSM street, taken as the same") >= 1


def test_every_issue_has_advice():
    import inspect
    import re
    text = inspect.getsource(M)
    known = set(M.PRIORITY) | set(re.findall(r'(?:append|setdefault)\(\("([^"]+)", ', text))
    assert known <= set(M.ADVICE)
    assert all(text.count('"%s"' % kind) >= 2 for kind in M.ADVICE)


WALK = {"highway": "pedestrian", "name": "Square"}


def test_a_street_that_osm_closes_to_cars_is_not_added():
    streets = GRID + [(12, WALK, [(400, 0), (400, 100), (400, 200)]), (13, {"highway": "residential"}, [(400, 200), (600, 200)])]
    line = [(400, 0), (400, 200)]
    data, (ways, _, _, _, rep) = run(streets, [(line, {"highway": "residential", "name": "Square"})])
    assert rep["new"] == 0 and kinds(rep) == ["closed to cars in OSM"] and rep["closed_km"] == pytest.approx(0.2, abs=0.01)
    assert [w[2] for w in ways] == [w[2] for w in data[0]]
    # a new street with a pavement or a cycle path 4 m beside it is still new
    for tags in ({"highway": "footway", "footway": "sidewalk"}, {"highway": "cycleway"}):
        _, (_, _, _, _, rep) = run(GRID + [(12, tags, [(404, 0), (404, 200)])], [(line, {"highway": "residential"})])
        assert rep["new"] == 1 and "closed to cars in OSM" not in kinds(rep)


def test_a_new_street_ends_where_osm_closes_it_to_cars():
    """It is not joined to a street further on across the pedestrian part."""
    streets = GRID + [(12, WALK, [(300, 100), (380, 100)]), (13, {"highway": "residential"}, [(380, 0), (380, 200)])]
    _, (ways, _, _, _, rep) = run(streets, [([(200, 100), (300, 100), (380, 100)], {"highway": "residential"})])
    new = [w for w in ways if w[0] < 0]
    assert len(new) == 1 and "closed to cars in OSM" in kinds(rep)
    assert sum(r > 0 for r in new[0][2]) == 0 and rep["new_km"] == pytest.approx(0.1, abs=0.01)


def test_the_other_side_of_a_road_close_by_is_added():
    """Two one-way lines of the user, OSM has one of them: the second is a carriageway, not a contradiction."""
    streets = [(1, ONE_WAY, [(0, 0), (200, 0)])]
    user = [([(0, 0), (200, 0)], ONE_WAY), ([(200, 2), (0, 2)], ONE_WAY)]
    _, (_, _, _, _, rep) = run(streets, user)
    assert rep["new"] == 1 and "opposite direction in OSM" not in kinds(rep)


def test_a_new_street_that_only_touches_a_footpath_stays_whole():
    streets = GRID + [(12, WALK, [(290, 101), (310, 101)])]
    _, (_, _, _, _, rep) = run(streets, [([(200, 100), (400, 100)], {"highway": "residential"})])
    assert rep["new"] == 1 and rep["closed_km"] == 0 and rep["new_km"] == pytest.approx(0.2, abs=0.01)


@pytest.mark.parametrize("profile", ["Generic", "Saudi Arabia"])
def test_a_driving_speed_of_the_user_sets_the_time_with_every_profile(profile):
    speed = {M.rules.SPEED_TAG: "36"}
    user = [([(0, 0), (200, 0)], dict(speed, highway="residential")),       # half of way 10
            ([(200, 0), (400, 0)], {M.rules.SPEED_TAG: "50", "highway": "residential"}),
            ([(400, 0), (400, 200)], dict(speed, highway="residential"))]    # new
    _, (ways, ids, lon, lat, rep) = run(GRID, user)
    assert rep["driving_speeds"] == 2 and rep["new"] == 1
    times = {}
    for e in E.build_edges(ways, ids, lon, lat, profile=profile):
        v = dict(zip(E.FIELD_NAMES, e.values))
        times.setdefault((v["osm_id"], v["car_kph"]), []).append(v["car_min"] / v["length_m"] * 1000)
    mine = [k for k in times if k[1] == 36]
    assert sorted(k[0] for k in mine) == [-1, 10] and {k[1] for k in times if k[0] == 10} == {36, 50}
    assert all(t == pytest.approx(60 / 36, abs=1e-3) for k in mine for t in times[k])


def test_nearest_segment_equals_a_plain_search(monkeypatch):
    rng = np.random.default_rng(5)
    a = rng.uniform(0, 300, (150, 2))
    segs = np.hstack([a, a + rng.uniform(-60, 60, (150, 2))])
    segs[7] = segs[3]       # of two equal segments the first one counts
    pts, turn, ok = rng.uniform(-20, 320, (400, 2)), rng.uniform(0, 7, 400), rng.random(150) < 0.8
    dirs, index = np.column_stack([np.cos(turn), np.sin(turn)]), M._Index(segs)
    for pairs in (1, 500, M.PAIRS):     # the parts it works in do not matter
        monkeypatch.setattr(M, "PAIRS", pairs)
        for heading in (None, dirs):
            seg, dist, pos = index.nearest(pts, 25.0, heading, ok=ok)
            for k, p in enumerate(pts):
                along = ((p - segs[:, :2]) * index.dir).sum(1)
                t = np.clip(along, 0, index.len)
                d = np.where(ok, np.hypot(*(p - segs[:, :2] - index.dir * t[:, None]).T), np.inf)
                if heading is not None:
                    d[(np.abs(index.dir @ dirs[k]) < np.cos(np.radians(30))) | (np.abs(along - t) > M.OVERHANG)] = np.inf
                g = int(d.argmin())
                assert seg[k] == (g if d[g] <= 25 else -1)
                if d[g] <= 25:
                    assert abs(dist[k] - d[g]) < 1e-9 and abs(pos[k] - t[g] / index.len[g]) < 1e-9
    assert (seg >= 0).sum() > 50 and [len(x) for x in index.nearest(np.empty((0, 2)), 25.0)] == [0, 0, 0]


def joined(ways, rep):
    """OSM ways that share a node with a street that was added."""
    new = {r for w in ways if w[0] < 0 for r in w[2]}
    return {w[0] for w in ways if w[0] > 0 and set(w[2]) & new}


STREET = {"highway": "residential"}
AHEAD = [(10, STREET, [(0, 0), (400, 0)])]


def test_a_street_that_stops_short_is_joined_only_when_nothing_else_reaches_it():
    _, (ways, ids, lons, lats, rep) = run(AHEAD, [([(100, 8), (100, 150)], STREET)])
    assert joined(ways, rep) == {10} and rep["not_connected"] == 0
    (line, gap, made, why, _, place), = rep["links"]
    assert (line, round(gap), made, why) == (0, 8, True, "not connected otherwise")
    assert np.allclose(place, ll(100, 0), atol=1e-7)
    # the same end on a street that has a connection may be a real dead end
    user = [([(100, 8), (100, 150)], STREET), ([(100, 150), (300, 150)], STREET), ([(300, 150), (300, 0)], STREET)]
    _, (ways, _, _, _, rep) = run(AHEAD, user)
    assert [link[2:4] for link in rep["links"]] == [(False, "may be a dead end")]
    assert kinds(rep) == ["near miss"]
    _, (ways, _, _, _, rep) = run(AHEAD, user, join="all")
    assert [link[2] for link in rep["links"]] == [True] and kinds(rep) == ["loose end joined to the street ahead"]
    _, (ways, _, _, _, rep) = run(AHEAD, [([(100, 8), (100, 150)], STREET)], join="none")
    assert not joined(ways, rep) and rep["not_connected"] == 1


def test_a_one_way_street_cannot_be_a_dead_end():
    user = [([(100, 8), (100, 150)], {"highway": "residential", "oneway": "yes"}), ([(100, 150), (300, 150)], STREET),
            ([(300, 150), (300, 0)], STREET)]
    _, (_, _, _, _, rep) = run(AHEAD, user)
    assert [link[2:4] for link in rep["links"]] == [(True, "one-way street")]


def test_a_loose_end_joins_the_first_street_ahead_and_never_crosses_it():
    sides = [(1, {"highway": "primary", "oneway": "yes"}, [(0, 0), (400, 0)]),
             (2, {"highway": "primary", "oneway": "yes"}, [(400, -9), (0, -9)])]
    _, (ways, _, _, _, rep) = run(sides, [([(100, 7), (100, 150)], STREET)])
    assert joined(ways, rep) == {1}         # the median stays closed


@pytest.mark.parametrize("tags", [{"highway": "primary", "bridge": "yes"}, {"highway": "primary", "tunnel": "yes"},
                                  {"highway": "motorway"}, {"highway": "trunk"}])
def test_a_loose_end_is_not_joined_to_or_across_a_bridge_or_a_motorway(tags):
    streets = [(1, tags, [(0, 0), (400, 0)]), (2, STREET, [(0, -2), (400, -2)])]
    _, (ways, _, _, _, rep) = run(streets, [([(100, 6), (100, 150)], STREET)])
    assert not joined(ways, rep) and "near miss" in kinds(rep)


@pytest.mark.parametrize("slope,why", [(0.3, "beside"), (0.8, None)])
def test_a_street_beside_the_end_is_not_ahead_of_it(slope, why):
    at = {1: (0, 0), 2: (400, 0), 3: (100, 3 + 60 * slope), 4: (160, 3)}
    ways = [(1, STREET, [1, 2]), (2, STREET, [3, 4])]
    gap, = gaps.find(ways, at.get, [(1, -1)], 25.0, lambda tags: True, lambda tags: False)
    assert gap.why == why and gap.kind == "street" and round(gap.angle) == round(math.degrees(math.atan(slope)))


def test_two_ends_that_point_at_each_other_become_one_street():
    streets = [(1, STREET, [(0, 0), (100, 0)]), (2, STREET, [(0, 0), (0, 300)])]
    _, (ways, _, _, _, rep) = run(streets, [([(108, 1), (300, 1)], STREET)])
    assert joined(ways, rep) == {1} and [link[2] for link in rep["links"]] == [True]
    new = next(w for w in ways if w[0] < 0)
    assert new[2][0] == ways[0][2][-1]      # the node where the OSM street stopped, no extra node


def test_a_loop_that_ends_near_its_own_start_stays_as_it_is():
    loop = [(100, 0), (100, 60), (130, 60), (130, 8)]
    assert run(AHEAD, [(loop, STREET)])[1][4]["links"] == []        # cars get to that street anyway, 130 m further back
    assert [link[2] for link in run(AHEAD, [(loop, STREET)], join="all")[1][4]["links"]] == [True]


def test_a_street_that_osm_closes_to_cars_further_on_is_not_joined_there():
    streets = AHEAD + [(11, {"highway": "pedestrian"}, [(100, 0), (100, 8), (100, 60)])]
    _, (ways, _, _, _, rep) = run(streets, [([(100, 0), (100, 60), (100, 150)], STREET)], join="all")
    assert 10 not in joined(ways, rep) and not any(link[2] for link in rep["links"])


def test_a_line_follows_one_street_and_not_the_nearest_point_of_two():
    # the drawing swings towards the service road beside its street for 25 m
    streets = [(1, {"highway": "tertiary", "name": "A"}, [(0, 0), (400, 0)]),
               (2, {"highway": "service"}, [(0, 9), (400, 9)])]
    line = [(0, 1), (180, 1), (190, 5), (205, 5), (215, 1), (400, 1)]
    _, (ways, _, _, _, rep) = run(streets, [(line, {"name": "B"})], match_m=10.0, whole=True)
    assert [w[1].get("name") for w in ways] == ["B", None]


def test_the_confidence_model_learns_which_signs_say_something():
    rnd = np.random.default_rng(1)
    k = len(confidence.SIGNS)
    match = rnd.random(3000) < 0.8
    levels = np.where(match[:, None], rnd.random((3000, k)) < 0.05, rnd.random((3000, k)) < 0.7).astype(int) * 2
    levels[:, 4] = rnd.integers(0, 3, 3000)         # the classes of this layer are random
    levels[rnd.random(3000) < 0.2, 3] = -1          # one street in five has no name
    model = confidence.learn(levels)
    m, u = model[1][4]
    assert abs(model[0] - 0.8) < 0.05 and np.all(np.abs(np.log(m / u)) < 0.35)
    assert ((confidence.score(levels, model) > 0.5) == match).mean() > 0.97
    assert confidence.learn(levels[:0])[0] == confidence.PRIOR


def test_a_long_line_on_a_street_is_surer_than_a_short_one_as_far_off():
    streets = [(k, {"highway": "residential"}, [(0, 100 * k), (400, 100 * k)]) for k in range(1, 42)]
    user = [([(0, 100 * k + 1), (400, 100 * k + 1)], {"highway": "residential"}) for k in range(1, 40)]
    user += [([(0, 4007), (400, 4007)], {"highway": "residential"}), ([(200, 4107), (220, 4107)], {"highway": "residential"})]
    sure = run(streets, user, match_m=10.0)[1][4]["confidence"]
    assert sure[39] > sure[40]


def test_a_street_beside_a_known_one_is_unsure_and_changes_no_name():
    # many lines teach the model what a match looks like; the last one is a new street drawn 9 m beside A
    streets = [(k, {"highway": "residential", "name": "S%d" % k}, [(0, 100 * k), (400, 100 * k)]) for k in range(1, 40)]
    user = [([(0, 100 * k + 1), (400, 100 * k + 1)], {"highway": "residential", "name": "S%d" % k}) for k in range(1, 40)]
    new = ([(100, 109), (300, 109)], {"highway": "residential", "name": "S2"})
    _, (ways, _, _, _, rep) = run(streets, user + [new], match_m=10.0)
    assert rep["confidence"][len(user)] < 0.5 and min(rep["confidence"][k] for k in range(len(user))) > 0.9
    assert ("unsure match with an OSM street", len(user)) in [i[:2] for i in rep["issues"]]
    assert all(w[1]["name"] == "S%d" % w[0] for w in ways if w[0] > 0) and rep["renamed"] == 0


@pytest.mark.parametrize("y,made,why", [(4, False, "wall in between"), (9, True, "not connected otherwise")])
def test_a_wall_between_the_end_and_the_street_keeps_them_apart(y, made, why):
    asked = []

    def walls(places):
        asked.extend(places)
        return [ll(90, y) + ll(110, y) + ("wall",)]

    rep = M.merge(*osm(AHEAD), [([ll(100, 8), ll(100, 150)], STREET)], M.Options(align=False), quiet, walls)[4]
    assert [link[2:4] for link in rep["links"]] == [(made, why)]
    assert np.allclose(asked, [ll(100, 8)]) and ("near miss" in kinds(rep)) is not made


def test_obstacles_are_read_from_the_file_near_the_places_only(tmp_path):
    near, far = [ll(0, 0), ll(0, 10), ll(10, 10)], [ll(5000, 0), ll(5000, 10)]
    nodes = "".join('<node id="%d" lat="%.7f" lon="%.7f"/>' % (k + 1, y, x) for k, (x, y) in enumerate(near + far))
    ways = (("wall", (1, 2)), ("kerb", (2, 3)), ("wall", (4, 5)))
    text = "".join('<way id="%d">%s<tag k="barrier" v="%s"/></way>' % (
        k + 1, "".join('<nd ref="%d"/>' % r for r in refs), v) for k, (v, refs) in enumerate(ways))
    path = tmp_path / "walls.osm"
    path.write_text("<osm version='0.6'>%s%s</osm>" % (nodes, text))
    found = obstacles.read(str(path), [ll(5, 5)])
    assert len(found) == 1 and found[0][4] == "wall" and np.allclose(found[0][:4], near[0] + near[1], atol=1e-6)
    assert obstacles.read(str(path), []) == []


@pytest.mark.parametrize("tags,kind", [({"building": "yes"}, "building"), ({"building": "roof"}, None),
                                       ({"railway": "tram"}, None),
                                       ({"railway": "rail"}, "railway"), ({"railway": "subway", "tunnel": "yes"}, None),
                                       ({"waterway": "canal"}, "water"), ({"waterway": "stream", "tunnel": "culvert"}, None),
                                       ({"natural": "water"}, "water"), ({"highway": "residential"}, None)])
def test_what_a_car_cannot_drive_through(tags, kind):
    assert obstacles.kind(tags) == kind


def test_new_streets_that_meet_on_an_osm_street_are_joined_to_it():
    # the driveway is not in the user's layer, and its node lies 0.4 m from where the two new streets meet
    streets = AHEAD + [(3, {"highway": "service"}, [(100, 0), (100, 100), (160, 100)])]
    user = [([(100.4, 100), (100.4, 200)], STREET), ([(100.4, 200), (300, 200)], STREET), ([(100.4, 100), (0, 100)], STREET)]
    _, (ways, _, _, _, rep) = run(streets, user)
    assert joined(ways, rep) == {3} and rep["not_connected"] == 0


@pytest.mark.parametrize("tags", [{"highway": "secondary", "bridge": "yes"}, {"highway": "motorway_link"}])
def test_a_new_street_goes_on_from_the_loose_end_of_a_bridge_or_a_ramp(tags):
    # and not from the junction at the other end of it
    streets = AHEAD + [(3, tags, [(100, 0), (100, 20)])]
    _, (ways, _, _, _, rep) = run(streets, [([(100, 20.5), (100, 200)], {"highway": "secondary"})])
    new = next(w for w in ways if w[0] < 0)
    assert joined(ways, rep) == {3} and new[2][0] == ways[1][2][-1]


def test_a_new_street_below_the_loose_end_of_a_bridge_is_not_joined_to_it():
    streets = AHEAD + [(3, {"highway": "secondary", "bridge": "yes"}, [(100, 0), (100, 50)])]
    _, (ways, _, _, _, rep) = run(streets, [([(0, 50), (300, 50)], STREET)])
    assert 3 not in joined(ways, rep)


def box(x1, y1, x2, y2):
    return [[ll(x1, y1), ll(x2, y1), ll(x2, y2), ll(x1, y2)]]


def with_parcels(streets, user, *land):
    return M.merge(*osm(streets), [([ll(*p) for p in pts], tags) for pts, tags in user], M.Options(align=False), quiet,
                   parcels=parcels.Parcels(land))


@pytest.mark.parametrize("use,drive,walk", [("plot", "building plot", True), ("park", "park", False),
                                            ("passage", "passage for walking", False), ("street", None, False),
                                            (None, "parcel of unknown use", True)])
def test_what_a_parcel_stops_depends_on_its_use_and_on_who_travels(use, drive, walk):
    land = box(80, 0.5, 120, 3.5), use
    rep = with_parcels(AHEAD, [([(100, 4), (100, 150)], STREET)], land)[4]
    assert [link[2:4] for link in rep["links"]] == [
        (False, drive + " in between") if drive else (True, "not connected otherwise")]
    ways, _, _, _, rep = with_parcels(AHEAD, [([(100, 4), (100, 150)], {"highway": "footway"})], land)
    assert joined(ways, rep) == (set() if walk else {10})
    assert ("near miss" in kinds(rep)) is walk


def test_a_parcel_that_only_touches_the_way_stops_nothing():
    rep = with_parcels(AHEAD, [([(100, 8), (100, 150)], STREET)], (box(80, 7.5, 120, 40), "plot"),
                       (box(0, -30, 400, 0.5), "plot"), (box(101, 0, 120, 8), "plot"))[4]
    assert [link[2] for link in rep["links"]] == [True]


def test_a_passage_without_a_path_is_listed_and_one_with_a_path_is_not():
    streets = AHEAD + [(11, STREET, [(0, 100), (400, 100)]), (12, {"highway": "footway"}, [(100, 0), (100, 100)])]
    land = [(box(98, 5, 102, 95), "passage"), (box(198, 5, 202, 95), "passage"), (box(298, 5, 302, 95), "plot"),
            (box(248, 5, 252, 95), "passage"), (box(350, 2, 354, 8), "passage")]
    user = [([(250, 0), (250, 100)], {"highway": "footway"})]
    ways, _, _, _, rep = with_parcels(streets, user, *land)
    found = [i for i in rep["issues"] if i[0] == "passage without a path"]
    assert [i[2] for i in found] == ["90 m"] and np.allclose(found[0][3], ll(200, 50), atol=3e-5)
    assert rep["passages"] == 4 and all(k in M.ADVICE for k in ("passage without a path",))


def test_the_part_of_a_way_in_a_parcel_does_not_count_its_holes():
    rings = [[(0, 0), (10, 0), (10, 10), (0, 10)], [(4, 4), (6, 4), (6, 6), (4, 6)]]
    assert abs(parcels.covered((-5, 5), (15, 5), rings) - 8) < 1e-9
    assert parcels.covered((-5, 12), (15, 12), rings) == 0 and abs(parcels.covered((1, 1), (3, 1), rings) - 2) < 1e-9


@pytest.mark.parametrize("value,use", [("سكني", "Building plot"), ("حديقة", "Park"), ("ممر مشاة", "Passage for walking"),
                                       ("الشارع", "Street"), ("Residential", "Building plot"), ("Car park", "Unknown"),
                                       ("سكني تجاري", "Building plot"), ("شارع سكني", "Unknown"), ("X7", "Unknown"),
                                       ("Row houses", "Unknown")])
def test_the_use_of_a_parcel_is_proposed_from_its_words(value, use):
    assert parcels.guess(value) == use


@pytest.mark.parametrize("tags", [STREET, {"highway": "residential", "oneway": "yes"}])
@pytest.mark.parametrize("join", ["needed", "all"])
def test_a_street_that_stops_in_the_median_is_not_joined_to_the_far_side(tags, join):
    side = {"highway": "primary", "oneway": "yes"}
    streets = [(1, side, [(0, -10), (600, -10)]), (2, side, [(600, 10), (0, 10)])]
    _, (ways, _, _, _, rep) = run(streets, [([(100, 150), (100, 0)], tags)], join=join)
    assert joined(ways, rep) == {2} and [link[2:4] for link in rep["links"]] == [(False, "median in between")]
    # two sides of a road in the same direction, or an ordinary street further back, are no median
    streets[0] = (1, side, [(600, -10), (0, -10)])
    _, (ways, _, _, _, rep) = run(streets, [([(100, 150), (100, 0)], tags)], join="all")
    assert joined(ways, rep) == {1, 2}


@pytest.mark.parametrize("outside", [10, 100])
def test_a_street_drawn_to_the_centreline_of_a_divided_road_stops_at_its_first_side(outside):
    side = {"highway": "primary", "oneway": "yes"}
    streets = [(1, side, [(0, -10), (600, -10)]), (2, side, [(600, 10), (0, 10)])]
    user = [([(100, 10 + outside), (100, 0)], STREET), ([(0, 0), (100, 0), (600, 0)], {"highway": "primary"})]
    _, (ways, _, _, _, rep) = run(streets, user)
    assert joined(ways, rep) == {2}


CROSS = [(10, {"highway": "residential", "name": "A"}, [(-200, 0), (0, 0), (200, 0)]),
         (11, {"highway": "residential", "name": "B"}, [(0, -200), (0, 0), (0, 200)])]


def corner_link(d, middle):
    """Two crossing streets and a short link between them, d metres from the junction."""
    return run(CROSS, [([(-200, 0), (0, 0), (d, 0), (200, 0)], {"name": "A"}),
                       ([(0, -200), (0, 0), (0, d), (0, 200)], {"name": "B"}),
                       ([(d, 0)] + [middle] * (middle is not None) + [(0, d)], {})])[1]


@pytest.mark.parametrize("d", [4, 6])
@pytest.mark.parametrize("middle", [None, "round"])
def test_a_corner_link_that_falls_into_the_junction_is_not_a_loop(d, middle):
    ways = corner_link(d, middle and (0.7 * d, 0.7 * d))[0]
    assert [w[0] for w in ways if w[0] < 0] == []


def test_a_corner_link_away_from_the_junction_stays():
    ways, *_ = corner_link(12, (9, 9))
    link, = [w[2] for w in ways if w[0] < 0]
    assert len(link) == 3 and link[0] != link[-1]


def test_a_corner_link_longer_than_its_move_joins_both_streets_where_it_ends():
    ways, *_ = corner_link(5, (8, 8))
    link, = [w[2] for w in ways if w[0] < 0]
    assert len(link) == 3 and link[0] != link[-1]
    assert all(any(end in w[2] for w in ways if w[0] == way) for end, way in ((link[0], 10), (link[-1], 11)))


def test_a_long_way_round_from_one_junction_joins_both_streets_where_it_ends():
    ways, ids, lon, lat, _ = run(CROSS, [
        ([(-200, 0), (0, 0), (5, 0), (200, 0)], {"name": "A"}), ([(0, -200), (0, 0), (0, 5), (0, 200)], {"name": "B"}),
        ([(5, 0), (60, 20), (60, 60), (20, 60), (0, 5)], {})])[1]
    ring, = [w[2] for w in ways if w[0] < 0]
    assert ring[0] != ring[-1] and len(ring) == 5
    assert ring[0] in ways[0][2] and ring[-1] in [w for w in ways if w[0] == 11][0][2]


def points(*rows):
    return [(pos, np.array(p, float), node, v) for pos, p, node, v in rows]


def test_a_shape_point_that_the_junction_passed_is_left_out():
    row = points((0, (6, 0), 1, None), (3, (6, 3), None, 7), (100, (6, 100), 2, None))
    places = {1: (6.0, 9.0), 2: (6.0, 100.0)}       # the end moved 9 m along the street, past the next point
    assert [r[2] for r in M._untangle(row, places.get)] == [1, 2]
    row[1] = (*row[1][:2], 5, 7)                    # another street needs that point
    assert len(M._untangle(row, {**places, 5: (6.0, 3.0)}.get)) == 3


def test_a_hairpin_of_the_user_stays():
    row = points((0, (0, 0), 1, None), (50, (50, 0), None, 7), (100, (0, 8), 2, None))
    assert len(M._untangle(row, {1: (0.0, 1.0), 2: (0.0, 8.0)}.get)) == 3


def test_a_street_without_a_direction_after_a_one_way_street_is_listed():
    kind = "goes on from a one-way street, no direction given"
    first = (1, ONE_WAY, [(0, 0), (200, 0)])
    line = [(200, 0), (300, 0), (400, 10)]
    for tags, expected in (({}, 1), ({"oneway": "no"}, 0), ({"oneway": "yes"}, 0)):
        ways, _, _, _, rep = run([first], [([(0, 0), (200, 0)], ONE_WAY), (line, tags)])[1]
        assert kinds(rep).count(kind) == expected and rep["new"] == 1
        assert ways[-1][1].get("oneway", "no") == tags.get("oneway", "no")      # the direction is not guessed
    # a side street, a street after a two-way one, and one beside an OSM street that goes on
    for streets, user in (([first], [(200, 0), (200, 150)]),
                          ([(1, {"highway": "primary"}, [(0, 0), (200, 0)])], line),
                          ([first, (2, ONE_WAY, [(200, 0), (400, 0)])], [(200, 0), (380, 90)])):
        assert kind not in kinds(run(streets, [(user, {})])[1][4])


ROAD = {"highway": "residential"}


@pytest.mark.parametrize("back", [140, 40])
def test_a_one_way_street_that_stops_short_is_joined_also_when_there_is_a_way_round(back):
    line = [(50, 0), (50, back), (90, back), (90, 6)]
    for tags, expected in ((ONE_WAY, [(True, "one-way street")]), (dict(ONE_WAY, oneway="-1"), [(True, "one-way street")])):
        rep = run([(10, ROAD, [(0, 0), (400, 0)])], [(line, dict(tags, highway="residential"))])[1][4]
        assert [link[2:4] for link in rep["links"]] == expected
    rep = run([(10, ROAD, [(0, 0), (400, 0)])], [(line, ROAD)])[1][4]
    assert not any(link[2] for link in rep["links"])


@pytest.mark.parametrize("cls,made", [("motorway", False), ("trunk", False), ("motorway_link", True), ("primary", True)])
def test_a_new_motorway_is_not_joined_to_the_street_ahead(cls, made):
    user = [([(100, 300), (100, 8)], {"highway": cls, "oneway": "yes"})]
    ways, _, _, _, rep = run([(10, {"highway": "service"}, [(0, 0), (400, 0)])], user)[1]
    assert [link[2] for link in rep["links"]] == [made] and (len(ways[0][2]) == 3) is made


def test_two_streets_that_point_at_one_loose_end_are_both_joined():
    def at(r, degrees):
        return r * math.cos(math.radians(degrees)), r * math.sin(math.radians(degrees))

    streets = [(10, ROAD, [(-200, 0), (-100, 0), (0, 0)]), (11, ROAD, [(-200, 0), (-200, -200)])]
    user = [([at(5, 18), at(150, 18)], ROAD), ([at(7, -18), at(150, -18)], ROAD)]
    ways, _, _, _, rep = run(streets, user)[1]
    assert [link[2] for link in rep["links"]] == [True, True] and rep["not_connected"] == 0
    end = next(w[2][-1] for w in ways if w[0] == 10)
    assert all(end in w[2] for w in ways if w[0] < 0)


def test_a_street_that_ends_at_the_shape_point_of_another_new_street_stays_joined():
    streets = [(10, ROAD, [(-200, 0), (0, 0)]), (11, ROAD, [(0, 0), (-250, -300)]), (12, ROAD, [(-200, 0), (-200, 300)])]
    user = [([(-200, -6.9), (3.9, -6.9)], ROAD), ([(3.9, -6.9), (3.0, -4.4), (-25.2, 150)], ROAD),
            ([(5.3, -4.4), (85.3, 71.6)], ROAD)]
    ways, _, _, _, rep = run(streets, user, match_m=10.0)[1]
    first, second = [set(w[2]) for w in ways if w[0] < 0]
    assert first & second and rep["not_connected"] == 0


def test_a_loose_end_that_another_street_joins_still_looks_for_its_own_street():
    streets = [(10, ROAD, [(0, 0), (400, 0)]), (11, ROAD, [(0, 0), (0, -300)]), (12, ROAD, [(400, 0), (400, -300)])]
    user = [([(100, 9), (100, 150)], ROAD), ([(104.24, 15.24), (240, 151)], ROAD)]
    ways, _, _, _, rep = run(streets, user)[1]
    assert sorted(link[0] for link in rep["links"] if link[2]) == [0, 1] and rep["not_connected"] == 0
    osm_way, first, second = [set(w[2]) for w in ways if w[0] == 10 or w[0] < 0]
    assert osm_way & first and first & second


@pytest.mark.parametrize("closed", [{"motor_vehicle": "no"}, {"access": "no"}])
def test_a_street_closed_to_cars_connects_nothing(closed):
    streets = [(10, dict(ROAD, **closed), [(0, 0), (400, 0)]), (11, ROAD, [(0, 0), (0, -300)])]
    rep = run(streets, [([(100, 8), (100, 150)], ROAD)])[1][4]
    assert rep["links"] == [] and rep["not_connected"] == 1 and "near miss" in kinds(rep)


def test_a_footbridge_takes_the_next_path_when_a_wall_hides_the_nearest():
    path = {"highway": "footway"}
    data = osm([(10, path, [(0, 0), (400, 0)]), (11, path, [(110, -50), (110, 50)])])
    user = [([ll(104, 4), ll(104, 100)], dict(path, bridge="yes"))]
    for walls, expected in (([], {10}), ([ll(50, 2) + ll(108, 2) + ("wall",)], {11})):
        ways, _, _, _, rep = M.merge(*data, user, M.Options(align=False), quiet, lambda places, walls=walls: walls)
        assert joined(ways, rep) == expected


def osm_file(path, streets, relations=""):
    nodes, text = {}, ""
    for wid, tags, pts in streets:
        text += '<way id="%d">%s%s</way>' % (
            wid, "".join('<nd ref="%d"/>' % nodes.setdefault(p, len(nodes) + 1) for p in pts),
            "".join('<tag k="%s" v="%s"/>' % kv for kv in tags.items()))
    places = "".join('<node id="%d" lon="%.8f" lat="%.8f"/>' % ((k,) + ll(*p)) for p, k in nodes.items())
    path.write_text("<osm version='0.6'>%s%s%s</osm>" % (places, text, relations))
    return str(path)


@pytest.mark.parametrize("half", [100, 450, 3000])
def test_a_long_obstacle_is_seen_between_its_nodes(tmp_path, half):
    rail = (50, {"railway": "rail"}, [(100 - half, 4), (100 + half, 4)])
    far = (51, {"railway": "rail"}, [(-3000, 1500), (3000, 1500)])
    path = osm_file(tmp_path / "rail.osm", [rail, far])
    found = obstacles.read(path, [ll(100, 8)])
    assert len(found) == 1 and obstacles.between(ll(100, 8), ll(100, 0), found) == "railway"


@pytest.mark.parametrize("tags,kind", [({"building": "yes"}, "building"), ({"natural": "water"}, "water"),
                                       ({"landuse": "grass"}, None)])
def test_a_building_or_lake_that_is_a_relation_is_seen(tmp_path, tags, kind):
    ring = (50, {}, [(80, 2), (120, 2), (120, 6), (80, 6), (80, 2)])
    area = '<relation id="1"><member type="way" ref="50" role="outer"/><tag k="type" v="multipolygon"/>%s</relation>' % (
        "".join('<tag k="%s" v="%s"/>' % kv for kv in tags.items()))
    found = obstacles.read(osm_file(tmp_path / "area.osm", [ring], area), [ll(100, 8)])
    assert obstacles.between(ll(100, 8), ll(100, 0), found) == kind


def test_a_footbridge_lands_also_when_a_wall_hides_every_way():
    path = {"highway": "footway"}
    data = osm([(10, path, [(0, 0), (400, 0)]), (11, path, [(0, 60), (400, 60)])])
    walls = [ll(-100, 2) + ll(500, 2) + ("water",)]
    for tags, expected in ((dict(path, bridge="yes"), {10, 11}), (path, {11})):
        ways, _, _, _, rep = M.merge(*data, [([ll(100, 4), ll(100, 56)], tags)], M.Options(align=False), quiet, lambda _: walls)
        assert joined(ways, rep) == expected
        assert ("joined although something is in between" in kinds(rep)) == (10 in expected)


def test_a_road_along_a_lake_is_not_its_shore(tmp_path):
    ways = [(10, ROAD, [(0, 0), (400, 0)]), (12, {}, [(400, 0), (400, 300), (0, 300), (0, 0)])]
    lake = ('<relation id="1"><member type="way" ref="10" role="outer"/><member type="way" ref="12" role="outer"/>'
            '<tag k="type" v="multipolygon"/><tag k="natural" v="water"/></relation>')
    path = osm_file(tmp_path / "lake.osm", ways, lake)
    assert obstacles.between(ll(100, 6), ll(100, -6), obstacles.read(path, [ll(100, 6)])) is None
    assert obstacles.between(ll(100, 306), ll(100, 294), obstacles.read(path, [ll(100, 306)])) == "water"


def test_a_one_way_loop_is_not_joined_to_itself():
    loop = [(100, 0), (100, 100), (200, 100), (200, 200), (60, 200), (60, 60), (92, 60)]
    rep = run(GRID[:1], [(loop, dict(ROAD, oneway="yes"))])[1][4]
    assert [link[2] for link in rep["links"]] == [False]


@pytest.mark.parametrize("tags", [{"highway": "primary", "bridge": "yes"}, {"highway": "motorway"}])
def test_a_street_from_the_side_does_not_meet_the_open_end_of_a_bridge(tags):
    streets = [(10, tags, [(-200, 0), (100, 0)]), (11, ROAD, [(-200, 0), (-200, -200)])]
    for line, on in (([(300, 0), (102, 0)], True), ([(100, -150), (100, -2)], False)):
        ways, rep = [run(streets, [(line, ROAD)])[1][k] for k in (0, 4)]
        assert joined(ways, rep) == ({10} if on else set())
    # unless the user has that bridge as well, with the street at its end
    ways, _, _, _, rep = run(streets, [([(-200, 0), (100, 0)], tags), ([(100, -150), (100, 0)], ROAD)])[1]
    assert joined(ways, rep) == {10} and rep["new"] == 1


@pytest.mark.parametrize("known", [150, 450, 520, 560])
def test_the_part_drawn_against_a_one_way_street_is_known_and_the_rest_is_new(known):
    one = dict(ROAD, oneway="yes")
    streets = [(10, one, [(0, 0), (known, 0), (known, -200)])]
    ways, _, _, _, rep = run(streets, [([(600, 0), (0, 0)], one)])[1]
    assert "opposite direction in OSM" in kinds(rep)
    assert rep["new_km"] == pytest.approx((600 - known) / 1000, abs=0.012)
    assert joined(ways, rep) == {10}


def halves(length, y, tip=0.0, tags=None):
    """A divided road, one line of the user for it at y, and a street from the other side that ends tip m off that line."""
    big = {"highway": "primary", "name": "K"}
    one = dict(big, oneway="yes")
    streets = [(1, one, [(-400, -10), (0, -10), (400, -10)]), (2, one, [(400, 10), (50, 10), (0, 10), (-400, 10)]),
               (3, ROAD, [(-400, -10), (-400, -200)]), (4, ROAD, [(400, 10), (400, 200)])]
    if tags:
        streets.append((5, tags, [(50, 10), (50, 10 + length)]))
    ways, _, _, _, rep = run(streets, [([(-400, y), (400, y)], big), ([(50, y + tip), (50, 10 + length)], ROAD)])[1]
    return joined(ways, rep), rep


@pytest.mark.parametrize("y", [0, -7, -10])
@pytest.mark.parametrize("length", [40, 200])
@pytest.mark.parametrize("tip", [0.0, 1.5])
def test_one_line_for_a_divided_road_opens_no_median(y, length, tip):
    on, rep = halves(length, y, tip)
    assert on == {2} and "ends in the median, joined to one side" in kinds(rep)


@pytest.mark.parametrize("y", [-7, -10])
def test_the_way_from_a_known_street_to_the_one_line_is_not_new(y):
    on, rep = halves(200, y, tags=ROAD)
    assert rep["new"] == 0 and "ends in the median, joined to one side" in kinds(rep)


@pytest.mark.parametrize("stop", [14, 16, 20])
def test_the_last_metres_to_a_divided_road_are_added_when_osm_stops_short(stop):
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -8), (200, -8), (400, -8)]), (2, one, [(400, 8), (200, 8), (0, 8)]),
               (5, ROAD, [(200, 300), (200, stop)])]
    user = [([(0, 0), (200, 0)], {"highway": "primary"}), ([(200, 0), (400, 0)], {"highway": "primary"}),
            ([(200, 300), (200, 0)], ROAD)]
    ways, _, _, _, rep = run(streets, user)[1]
    assert joined(ways, rep) == {2, 5} and rep["new"] == 1


def test_a_dead_end_that_cars_reach_is_not_joined_to_a_street_that_is_cut_off():
    streets = [(10, ROAD, [(0, 0), (200, 0), (400, 0), (600, 0)]), (11, ROAD, [(0, 0), (0, 300), (600, 300), (600, 0)]),
               (12, {"highway": "service"}, [(170, 108), (230, 108)])]
    links = run(streets, [([(200, 0), (200, 100)], ROAD)])[1][4]["links"]
    assert [link[2:4] for link in links] == [(False, "may be a dead end")]
    # a new street that nothing else reaches is worth the join
    links = run(streets[:2], [([(200, 0), (200, 100)], ROAD), ([(170, 108), (230, 108)], ROAD)])[1][4]["links"]
    assert [link[2] for link in links] == [True]


@pytest.mark.parametrize("tags,what", [
    ({"waterway": "canal", "layer": "-1"}, "water"), ({"natural": "water", "layer": "-1"}, "water"),
    ({"railway": "rail", "layer": "-1"}, "railway"), ({"railway": "subway", "layer": "-1"}, None),
    ({"waterway": "canal", "layer": "-1", "tunnel": "culvert"}, None), ({"building": "yes", "layer": "1"}, None)])
def test_open_water_and_railways_stop_a_car_whatever_their_layer(tags, what):
    assert obstacles.kind(tags) == what


def test_a_joined_street_leaves_no_second_review_point():
    streets = GRID + [(12, ROAD, [(300, 200), (300, 100)]), (13, ROAD, [(300, 200), (200, 200)])]
    rep = run(streets, [([(300, 60), (300, 92)], ROAD)])[1][4]
    assert any(link[2] for link in rep["links"])
    assert "OSM street ends near your street" not in kinds(rep)


def short_side(street, cls="primary", extra=(), tags=ROAD, back=False):
    """A divided road with one line of the user in its middle, and an OSM side street that stops short of it."""
    one = {"highway": cls, "oneway": "yes"}
    streets = [(1, one, [(0, -8), (200, -8), (400, -8)]), (2, one, [(400, 8), (203, 8), (0, 8)]), (5, tags, street), *extra]
    line = [(200, 0), (200, 300)] if back else [(200, 300), (200, 0)]
    user = [([(0, 0), (200, 0)], {"highway": cls}), ([(200, 0), (400, 0)], {"highway": cls}), (line, tags)]
    data, (ways, ids, _, lats, rep) = run(streets, user)
    return ways, rep, {int(i): round((y - LAT) * KY) for i, y in zip(ids, lats)}


@pytest.mark.parametrize("back", [False, True])
def test_the_last_metres_keep_the_direction_of_the_street(back):
    street = [(200, 16), (200, 300)] if back else [(200, 300), (200, 16)]
    ways, _, y = short_side(street, tags=dict(ROAD, oneway="yes"), back=back)
    assert [[y[r] for r in w[2]] for w in ways if w[0] < 0] == [[8, 16] if back else [16, 8]]


@pytest.mark.parametrize("street,extra", [
    ([(200, 300), (200, 18)], [(6, {"highway": "footway"}, [(200, 18), (200, 9)])]),
    ([(200, 300), (200, 20)], [(6, ROAD, [(0, 20), (200, 20), (400, 20)]), (7, ROAD, [(0, 20), (0, 8)])]),
    ([(200, 300), (200, 18), (300, 60)], [])])
def test_the_last_metres_are_added_also_where_something_else_meets_the_street(street, extra):
    ways, rep, _ = short_side(street, extra=extra)
    assert joined(ways, rep) >= {2, 5} and 1 not in joined(ways, rep)


@pytest.mark.parametrize("access,new", [("no", 1), ("yes", 0)])
def test_a_way_closed_to_cars_does_not_count_as_the_last_metres(access, new):
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -8), (200, -8), (400, -8)]), (2, one, [(400, 8), (216, 8), (0, 8)]),
               (5, ROAD, [(200, 300), (200, 16)]),
               (6, {"highway": "service", "access": access}, [(200, 16), (216, 16), (216, 8)])]
    user = [([(0, 0), (200, 0)], {"highway": "primary"}), ([(200, 0), (400, 0)], {"highway": "primary"}),
            ([(200, 300), (200, 0)], ROAD)]
    ways, _, _, _, rep = run(streets, user)[1]
    assert rep["new"] == new and 1 not in joined(ways, rep)


def test_a_new_street_that_joins_in_the_last_metres_keeps_its_junction():
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -8), (200, -8), (400, -8)]), (2, one, [(400, 8), (203, 8), (0, 8)]),
               (5, ROAD, [(200, 300), (200, 20)])]
    user = [([(0, 0), (200, 0)], {"highway": "primary"}), ([(200, 0), (400, 0)], {"highway": "primary"}),
            ([(200, 300), (200, 12), (200, 0)], ROAD), ([(200, 12), (330, 60), (330, 200)], ROAD)]
    ways = run(streets, user)[1][0]
    new = [set(w[2]) for w in ways if w[0] < 0]
    assert len(new) == 2 and new[0] & new[1]


@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("w", [8, 14])
@pytest.mark.parametrize("line", [[(200, 300), (200, 0), (200, -300)], [(200, 300), (200, -300)]])
def test_one_line_across_a_divided_road_crosses_it_also_where_osm_knows_one_side(whole, w, line):
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -w), (200, -w), (400, -w)]), (2, one, [(400, w), (200, w), (0, w)]),
               (5, ROAD, [(200, 300), (200, w)])]
    road = [[(0, 0), (200, 0), (400, 0)]] if whole else [[(0, 0), (200, 0)], [(200, 0), (400, 0)]]
    ways, _, _, _, rep = run(streets, [(r, {"highway": "primary"}) for r in road] + [(line, ROAD)])[1]
    assert joined(ways, rep) >= {1, 2}


@pytest.mark.parametrize("y,found", [(-20, 1), (100, 1), (-400, 0)])
def test_passages_at_the_edge_of_the_map_and_among_new_streets_are_looked_at(y, found):
    # the map is one straight street, so its extent has no height; the new street goes 150 m north
    class Near(parcels.Parcels):
        def passages(self, box):
            w, s, e, n = box
            return [r for r in super().passages(box) if any(w <= a <= e and s <= b <= n for a, b in r[0])]

    strip = [[ll(600, y), ll(600, y - 60), ll(604, y - 60), ll(604, y)]]
    rep = M.merge(*osm([(1, ROAD, [(0, 0), (1200, 0)])]), [([ll(300, 0), ll(300, 150)], ROAD)], M.Options(align=False),
                  quiet, parcels=Near([(strip, "passage")]))[4]
    assert kinds(rep).count("passage without a path") == found


@pytest.mark.parametrize("kind", ["residential", "footway"])
@pytest.mark.parametrize("w,stop,turn", [(5, 13, 6), (5, 13, 8), (8, 18, 10), (14, 26, 17)])
def test_another_line_in_the_last_metres_opens_no_median(w, stop, turn, kind):
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -w), (400, -w)]), (2, one, [(400, w), (0, w)]), (5, ROAD, [(200, 300), (200, stop)])]
    user = [([(0, 0), (200, 0), (400, 0)], {"highway": "primary"}), ([(200, 300), (200, turn), (200, 0)], ROAD),
            ([(200, turn), (330, turn + 50), (330, 250)], {"highway": kind})]
    ways, _, _, _, rep = run(streets, user)[1]
    assert 1 not in joined(ways, rep) and "ends in the median, joined to one side" in kinds(rep)


@pytest.mark.parametrize("w", [5, 6.5, 8, 10, 14])
@pytest.mark.parametrize("short", [0.5, 1, 2, 4, 6])
@pytest.mark.parametrize("back", [False, True])
def test_one_line_across_a_divided_road_meets_the_near_side_where_osm_stops_just_short(w, short, back):
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -w), (400, -w)]), (2, one, [(400, w), (0, w)]), (5, ROAD, [(200, 300), (200, w + short)])]
    line = [(200, 300), (200, 0), (200, -300)]
    user = [([(0, 0), (200, 0)], {"highway": "primary"}), ([(200, 0), (400, 0)], {"highway": "primary"}),
            (line[::-1] if back else line, ROAD)]
    ways, ids, _, lats, _ = run(streets, user)[1]
    y = {int(i): round((v - LAT) * KY, 1) for i, v in zip(ids, lats)}
    ways = [[y[r] for r in w_[2]] for w_ in ways if w_[0] < 0]
    assert len(ways) == 1
    way = ways[0] if back else ways[0][::-1]
    assert way == sorted(way) and {-w, w} <= set(way) and way[-1] in (w, w + short)


@pytest.mark.parametrize("off", [0, 14, 18, 22])
@pytest.mark.parametrize("y", [11, 13, 16])
def test_the_last_metres_go_to_the_road_and_not_along_it(off, y):
    # the OSM street ends beside the place where the user's street meets the road
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(0, -8), (400, -8)]), (2, one, [(400, 8), (0, 8)]),
               (5, ROAD, [(200, 300), (200, 60), (200 - off, y)])]
    user = [([(0, 0), (200, 0)], {"highway": "primary"}), ([(200, 0), (400, 0)], {"highway": "primary"}),
            ([(200, 300), (200, 60), (200, 0)], ROAD)]
    ways, ids, lons, lats, rep = run(streets, user)[1]
    at = {int(i): ((x - LON) * KX, (y - LAT) * KY) for i, x, y in zip(ids, lons, lats)}
    assert joined(ways, rep) == {2, 5}
    for w in ways:
        if w[0] < 0:
            (x1, y1), (x2, y2) = at[w[2][0]], at[w[2][-1]]
            assert abs(x2 - x1) <= 1.8 * abs(y2 - y1)       # at least 30 degrees off the road


@pytest.mark.parametrize("degrees", [35, 40, 45, 55, 70])
@pytest.mark.parametrize("w,y", [(10, 1), (8, 0), (12, -9)])
@pytest.mark.parametrize("short", [0.3, 1, 3, 12])
def test_a_slanting_street_to_one_line_opens_no_median_and_has_no_link_along_the_road(degrees, w, y, short):
    one, slope = {"highway": "primary", "oneway": "yes"}, 1 / math.tan(math.radians(degrees))
    streets = [(1, one, [(-300, -w), (300, -w)]), (2, one, [(300, w), (-300, w)]),
               (5, ROAD, [((150 - y) * slope, 150), ((w + short - y) * slope, w + short)])]
    user = [([(-300, y), (300, y)], {"highway": "primary"}), ([((150 - y) * slope, 150), (0, y)], ROAD)]
    ways, _, _, _, rep = run(streets, user)[1]
    sides = [{r for w_ in ways if w_[0] == k for r in w_[2]} for k in (1, 2)]
    for w_ in ways:
        if w_[0] < 0:
            assert not set(w_[2]) & sides[0] and len(set(w_[2]) & sides[1]) == 1
    # a rest of the user's street that is too short to be told from the known part adds nothing
    assert joined(ways, rep) == {2, 5} or not rep["new"] and (short <= 3 or y == 0)


def test_a_crossing_where_two_lines_of_the_road_meet_leaves_no_loop():
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(-300, -8), (300, -8)]), (2, one, [(300, 8), (-300, 8)])]
    user = [([(-300, -6), (0, -6)], {"highway": "primary"}), ([(0, -6), (300, -6)], {"highway": "primary"}),
            ([(0, 260), (0, -260)], ROAD)]
    ways = run(streets, user)[1][0]
    assert all(len(set(w[2])) == len(w[2]) for w in ways if w[0] < 0)


@pytest.mark.parametrize("off", [0, 1, 3])
def test_a_street_across_known_streets_has_one_node_at_each_place(off):
    # the layer draws the streets of OpenStreetMap a little off, and a new street with vertices on them
    streets = [(k, ROAD, [(0, 100 * k), (200, 100 * k), (400, 100 * k)]) for k in (1, 2, 3)]
    user = [([(0, 100 * k + off), (200, 100 * k + off)], ROAD) for k in (1, 2, 3)]
    user += [([(200, 100 * k + off), (400, 100 * k + off)], ROAD) for k in (1, 2, 3)]
    user.append(([(200, 20)] + [(200, 100 * k + off) for k in (1, 2, 3)] + [(200, 380)], ROAD))
    ways, ids, lons, lats, rep = run(streets, user)[1]
    at = {int(i): ((x - LON) * KX, (y - LAT) * KY) for i, x, y in zip(ids, lons, lats)}
    new = [w[2] for w in ways if w[0] < 0]
    assert len(new) == 1 and joined(ways, rep) == {1, 2, 3} and len(set(new[0])) == len(new[0])
    assert min(math.dist(at[a], at[b]) for a, b in zip(new[0], new[0][1:])) > 50


@pytest.mark.parametrize("slant", [0, .25])
def test_loose_ends_on_both_sides_of_a_street_share_one_node(slant):
    # two nodes at one place would cut that street in two
    ways, ids, lons, lats, rep = run([(1, ROAD, [(-300, 0), (300, 0)])],
                                     [([(slant * y, y), (slant * 30 * y, 30 * y)], ROAD) for y in (5, -7)])[1]
    assert [z[2] for z in rep["links"]] == [True, True]
    assert joined(ways, rep) == {1}
    way = next(w[2] for w in ways if w[0] == 1)
    assert len(way) == 3 and all(way[1] in w[2] for w in ways if w[0] < 0)


def test_a_loose_end_is_not_joined_across_a_street_to_an_end_just_behind_it():
    ways, ids, lons, lats, rep = run([(1, ROAD, [(-300, 0), (300, 0)]), (2, ROAD, [(0, -.8), (0, -200)])],
                                     [([(0, 5), (0, 200)], ROAD)])[1]
    assert joined(ways, rep) == {1}


@pytest.mark.parametrize("deg,dx,h", [(31, 6, 60), (31, 9, 80), (32, 9, 60), (32, 9, 35)])
def test_a_long_street_that_meets_the_one_line_at_a_slant_is_kept(deg, dx, h):
    s, one = h / math.tan(math.radians(deg)), {"highway": "primary", "oneway": "yes"}
    _, (ways, _, _, _, rep) = run(
        [(1, one, [(-900, -8), (900, -8)]), (2, one, [(900, 8), (-900, 8)]),
         (5, ROAD, [(s + dx, h + 200), (s + dx, h)])],
        [([(-900, 0), (0, 0)], {"highway": "primary"}), ([(0, 0), (900, 0)], {"highway": "primary"}),
         ([(s, h + 200), (s, h), (0, 0)], ROAD)])
    assert rep["new"] == 1 and joined(ways, rep) == {2, 5}


@pytest.mark.parametrize("off", [0, 2])
def test_a_street_that_comes_back_to_a_junction_goes_through_it_twice(off):
    j = (0, off)
    known = [(1, ROAD, [(-400, 0), (0, 0), (400, 0)]), (6, ROAD, [(-400, 300), (400, 300)])]
    loop = [j, (100, 60), (180, 100), (100, 140), j, (-60, 150), (-60, 300 + off)]
    ways, ids, lons, lats, rep = run(known, [([(-400, off), j, (400, off)], ROAD),
                                             ([(-400, 300 + off), (400, 300 + off)], ROAD), (loop, ROAD)])[1]
    new = [w[2] for w in ways if w[0] < 0]
    assert len(new) == 1 and new[0].count(new[0][0]) == 2 and joined(ways, rep) == {1, 6}


@pytest.mark.parametrize("short", [.5, 2, 5])
@pytest.mark.parametrize("vertex", [False, True])
def test_a_street_across_a_divided_road_to_a_known_street_joins_both_sides(short, vertex):
    one = {"highway": "primary", "oneway": "yes"}
    ways, ids, lons, lats, rep = run(
        [(1, one, [(-400, -5), (400, -5)]), (2, one, [(400, 5), (-400, 5)]),
         (5, ROAD, [(0, -300), (0, -5 - short)]), (6, ROAD, [(-400, 120), (400, 120)])],
        [([(-400, 0), (0, 0), (400, 0)], {"highway": "primary"}), ([(-400, 120), (0, 120), (400, 120)], ROAD),
         ([(0, -300)] + [(0, 0)] * vertex + [(0, 120)], ROAD)])[1]
    assert joined(ways, rep) == {1, 2, 5, 6}


@pytest.mark.parametrize("off", [0, 1.5])
@pytest.mark.parametrize("stop", [25, None])
def test_a_street_over_a_service_road_reaches_the_side_of_the_divided_road(stop, off):
    one, top = {"highway": "primary", "oneway": "yes"}, 150 if stop else 28     # known down to there, or all new
    streets = [(1, one, [(-900, -7), (900, -7)]), (2, one, [(900, 7), (-900, 7)]),
               (4, {"highway": "service"}, [(-900, 14), (900, 14)]), (6, ROAD, [(-900, top), (0, top), (900, top)])]
    streets += [(5, ROAD, [(0, top), (0, stop)])] if stop else []
    ways, ids, lons, lats, rep = run(streets, [([(-900, off), (0, off), (900, off)], {"highway": "primary"}),
                                               ([(-900, top), (0, top), (900, top)], ROAD),
                                               ([(0, top), (0, off)], ROAD)])[1]
    assert joined(ways, rep) == {2, 4, 5 if stop else 6}
    assert "ends in the median, joined to one side" in kinds(rep)


@pytest.mark.parametrize("off", [0, 1.5])
@pytest.mark.parametrize("beside,stop", [(14, 26), (14, 14), (18, 28), (24, 36), (14, None), (24, None)])
@pytest.mark.parametrize("way", [1, -1])
def test_a_one_way_service_road_is_not_the_side_of_the_divided_road(way, beside, stop, off):
    one, top = {"highway": "primary", "oneway": "yes"}, 150 if stop else beside + 20
    streets = [(1, one, [(-900, -7), (900, -7)]), (2, one, [(900, 7), (-900, 7)]),
               (4, {"highway": "service", "oneway": "yes"}, [(-900, beside), (900, beside)][::way]),
               (6, ROAD, [(-900, top), (0, top), (900, top)])]
    streets += [(5, ROAD, [(0, top), (0, stop)])] if stop else []
    ways, ids, lons, lats, rep = run(streets, [([(-900, off), (0, off), (900, off)], {"highway": "primary"}),
                                               ([(-900, top), (0, top), (900, top)], ROAD),
                                               ([(0, top), (0, off)], ROAD)])[1]
    assert joined(ways, rep) - {5, 6} == ({2} if stop == beside else {2, 4})      # or it starts on the service road


@pytest.mark.parametrize("off", [-9, -7.5])
def test_a_line_beyond_the_far_side_of_a_divided_road_opens_no_median(off):
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(-900, -7), (900, -7)]), (2, one, [(900, 7), (-900, 7)]),
               (6, ROAD, [(-900, 60), (0, 60), (900, 60)])]
    ways, ids, lons, lats, rep = run(streets, [([(-900, off), (0, off), (900, off)], {"highway": "primary"}),
                                               ([(-900, 60), (0, 60), (900, 60)], ROAD), ([(0, 60), (0, off)], ROAD)])[1]
    assert joined(ways, rep) == {2, 6}


DIVIDED = {"highway": "primary", "oneway": "yes"}


@pytest.mark.parametrize("name", [None, "Alpha"])
@pytest.mark.parametrize("apart", [35, 60])
@pytest.mark.parametrize("off", [0, 1.5])
def test_a_one_way_street_between_two_divided_roads_keeps_its_direction_and_junctions(off, apart, name):
    tags = {"name": name} if name else {}
    streets = [(1, dict(DIVIDED, **tags), [(-900, -7), (900, -7)]), (2, dict(DIVIDED, **tags), [(900, 7), (-900, 7)]),
               (3, dict(DIVIDED, **tags), [(-900, apart - 7), (900, apart - 7)]),
               (4, dict(DIVIDED, **tags), [(900, apart + 7), (-900, apart + 7)]),
               (5, ROAD, [(-900, 14), (900, 14)])]
    line = dict(tags, highway="primary")
    ways, ids, lons, lats, rep = run(streets, [([(-900, off), (0, off), (900, off)], line),
                                               ([(-900, apart), (0, apart), (900, apart)], line),
                                               ([(0, off), (0, apart)], dict(ROAD, oneway="yes"))])[1]
    at = {int(i): (y - LAT) * KY for i, y in zip(ids, lats)}
    new = [w[2] for w in ways if w[0] < 0]
    assert len(new) == 1 and joined(ways, rep) == {2, 3, 5} and at[new[0][0]] < at[new[0][-1]]


@pytest.mark.parametrize("way", [1, -1])
@pytest.mark.parametrize("beside", [20, 30, 45])
@pytest.mark.parametrize("off,known", [(0, True), (0, False), (2, True), (2, False)])
def test_a_side_of_the_next_road_is_not_the_side_of_this_one(off, known, beside, way):
    streets = [(1, DIVIDED, [(-900, -7), (900, -7)]), (2, DIVIDED, [(900, 7), (-900, 7)]),
               (4, DIVIDED, [(-900, beside), (900, beside)][::way]), (6, ROAD, [(-900, 140), (0, 140), (900, 140)])]
    streets += [(5, ROAD, [(0, 140), (0, beside + 12)])] if known else []
    ways, ids, lons, lats, rep = run(streets, [([(-900, off), (0, off), (900, off)], {"highway": "primary"}),
                                               ([(-900, 140), (0, 140), (900, 140)], ROAD),
                                               ([(0, 140), (0, off)], ROAD)])[1]
    assert joined(ways, rep) - {5, 6} == {2, 4}


@pytest.mark.parametrize("directed", [True, False])
@pytest.mark.parametrize("top", [34, 150])
@pytest.mark.parametrize("beside", [15, 28])
@pytest.mark.parametrize("piece", [900, 225, 60])
def test_a_one_way_street_beside_a_divided_road_is_no_half_of_it(piece, beside, top, directed):
    streets = [(1, DIVIDED, [(900, 0), (-900, 0)]), (2, DIVIDED, [(-900, beside), (900, beside)]),
               (3, DIVIDED, [(900, beside + 12), (-900, beside + 12)]), (6, ROAD, [(-900, 150), (0, 150), (900, 150)])]
    way = [(0, 0), (0, beside + 6)] + ([(0, 150)] if top == 150 else [])
    ways, ids, lons, lats, rep = run(streets, [
        ([(900, 0), (0, 0), (-900, 0)], DIVIDED if directed else {"highway": "primary"}),
        ([(-900, 150), (0, 150), (900, 150)], ROAD), (way, ROAD)] + [
        ([(x, beside + 6), (x + piece, beside + 6)], {"highway": "primary"}) for x in range(-900, 900, piece)])[1]
    assert joined(ways, rep) == ({1, 2, 3, 6} if top == 150 else {1, 2})


def test_pieces_of_a_road_go_straight_on_and_cross_streets_do_not_link_two_roads():
    lines = [np.array(p, float) for p in ([(0, 0), (100, 0)], [(200, 5), (100, 0)], [(100, 0), (100, 50)], [(100, -50), (100, 0)],
                                          [(200, 5), (300, 5)])]
    vid = [[0, 1], [2, 1], [1, 3], [4, 1], [2, 5]]
    road = M._roads(lines, vid, [(None, {})] * 5)
    assert road[0] == road[1] == road[4] and road[2] == road[3] != road[0]
    assert len(set(M._roads(lines, vid, [(None, {"name": str(n)}) for n in range(5)]))) == 5


def test_a_diagonal_between_two_divided_roads_does_not_take_their_sides():
    main, link = {"highway": "primary"}, {"highway": "primary_link"}
    one = dict(main, oneway="yes")
    streets = [(1, one, [(-600, -5), (600, -5)]), (2, one, [(600, 5), (20, 5), (-600, 5)]),
               (3, one, [(-600, 35), (80, 35), (600, 35)]), (4, one, [(600, 45), (-600, 45)]),
               (7, dict(link, oneway="yes"), [(20, 5), (80, 35)])]
    lines = [([(-600, 0), (0, 0), (600, 0)], main), ([(-600, 40), (0, 40), (80, 40), (600, 40)], main),
             ([(0, 0), (80, 40)], link), ([(0, 0), (0, 40)], ROAD)]
    ways = run(streets, lines)[1][0]
    new = {r for w in ways if w[0] < 0 for r in w[2]}
    assert {w[0] for w in ways if w[0] > 0 and new & set(w[2])} == {2, 3}


def test_a_short_diagonal_does_not_give_a_junction_the_sides_of_the_next_road():
    main = {"highway": "primary"}
    one = dict(main, oneway="yes")
    streets = [(1, one, [(-600, -6), (600, -6)]), (2, one, [(600, 6), (12.9, 6), (-600, 6)]),
               (3, one, [(-600, 24), (51.5, 24), (600, 24)]), (4, one, [(600, 36), (-600, 36)]),
               (7, one, [(12.9, 6), (51.5, 24)])]
    lines = [([(-600, 0), (0, 0), (600, 0)], main), ([(-600, 30), (0, 30), (64.3, 30), (600, 30)], main),
             ([(0, 0), (64.3, 30)], main), ([(0, 0), (0, 30)], ROAD)]
    ways = run(streets, lines)[1][0]
    new = {r for w in ways if w[0] < 0 for r in w[2]}
    assert {w[0] for w in ways if w[0] > 0 and new & set(w[2])} == {2, 3}


@pytest.mark.parametrize("name", ["Main", None, "Other"])
def test_a_divided_road_in_pieces_with_other_names_keeps_its_median_closed(name):
    main, one = {"highway": "primary"}, {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(-600, -10), (600, -10)]), (2, one, [(600, 10), (-600, 10)]), (3, ROAD, [(100, 100), (400, 100)])]
    named = [dict(main, name="Main")] * 3 + [dict(main, name=name) if name else main] * 2 + [dict(main, name="Main")]
    at = [-600, -400, -200, 0, 100, 200, 600]
    lines = [([(a, 0), (b, 0)], t) for a, b, t in zip(at, at[1:], named)] + [([(100, 0), (242.8, 100)], ROAD)]
    ways, _, _, _, rep = run(streets, lines)[1]
    new = {r for w in ways if w[0] < 0 for r in w[2]}
    assert {w[0] for w in ways if w[0] > 0 and new & set(w[2])} == {2, 3}
    assert "ends in the median, joined to one side" in {i[0] for i in rep["issues"]}


def test_a_street_that_ends_beside_a_known_bridge_is_not_joined_to_the_ground():
    streets = [(1, {"highway": "primary", "bridge": "yes", "layer": "1"}, [(-300, 0), (300, 0)]),
               (2, ROAD, [(-300, -3), (300, -3)])]
    ways, _, _, _, rep = run(streets, [([(-300, 0), (300, 0)], {"highway": "primary"}), ([(0, 150), (0, 2)], ROAD)])[1]
    assert not joined(ways, rep)


def test_a_result_without_streets_for_cars_still_counts_the_unconnected_ones():
    streets = [(1, {"highway": "residential", "motor_vehicle": "no"}, [(-300, 0), (300, 0)])]
    assert run(streets, [([(0, 0), (0, 200)], {"highway": "footway"})])[1][4]["not_connected"] == 0


def test_a_layer_without_a_line_of_even_number_does_not_stop_the_merge():
    # only the second line lies near a street, 2 m off, and is long enough to ask for a local shift
    rep = M.merge(*osm([(10, ROAD, [(0, 0), (3000, 0)])]),
                  [([ll(0, 5000), ll(3, 5000)], {"highway": "footway"}), ([ll(0, 2), ll(3000, 2)], ROAD)],
                  M.Options(), quiet)[4]
    assert rep["renamed"] == 0


def test_the_last_metres_open_no_junction_on_a_trunk_road():
    ways, rep, _ = short_side([(200, 300), (200, 18)], "trunk")
    assert rep["new"] == 0 and "end not connected" in kinds(rep)


def test_a_street_that_leaves_the_extract_does_not_stop_the_merge():
    one = {"highway": "primary", "oneway": "yes"}
    ways, ids, lon, lat = osm([(1, one, [(0, -8), (400, -8)]), (2, one, [(400, 8), (0, 8)]), (5, ROAD, [(200, 300), (200, 16)])])
    ways[2][2].append(999)          # a node that is not in the file
    user = [([ll(0, 0), ll(200, 0)], {"highway": "primary"}), ([ll(200, 0), ll(400, 0)], {"highway": "primary"}),
            ([ll(200, 300), ll(200, 0)], ROAD)]
    rep = M.merge(ways, ids, lon, lat, user, M.Options(align=False), quiet)[4]
    assert rep["new"] == 1


def test_a_new_district_larger_than_the_map_is_joined_at_its_only_access():
    grid = [([(200, 6), (200, 150)], ROAD)]
    for k in range(4):
        grid += [([(200 + 100 * j, 150 + 100 * k) for j in range(4)], ROAD),
                 ([(200 + 100 * k, 150 + 100 * j) for j in range(4)], ROAD)]
    rep = run([(10, ROAD, [(0, 0), (200, 0), (400, 0)]), (11, ROAD, [(200, 0), (200, -200)])], grid)[1][4]
    assert [link[2:4] for link in rep["links"]] == [(True, "not connected otherwise")]


@pytest.mark.parametrize("side", [True, False])
@pytest.mark.parametrize("tags", [ROAD, {"highway": "residential", "oneway": "yes"}, {"highway": "residential", "oneway": "-1"}])
def test_a_new_street_does_not_open_a_one_way_street_against_its_direction(side, tags):
    """It meets the one-way street 8 m beside the junction. The step between the two would lie on the one-way street."""
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(-300, 0), (0, 0), (300, 0)])] + [(2, ROAD, [(0, 0), (0, -200)])] * side
    lines = [([(-300, 0), (300, 0)], {"highway": "primary"}), ([(0, -200), (0, 0), (8, 0), (8, 150)], tags)]
    ways, ids, lons, lats, rep = run(streets, lines)[1]
    at = {int(n): ((x - LON) * KX, (y - LAT) * KY) for n, x, y in zip(ids, lons, lats)}
    new = [w for w in ways if w[0] < 0]
    steps = [(at[a], at[b]) for w in new for a, b in zip(w[2], w[2][1:])]
    on_road = [s for s in steps if max(abs(s[0][1]), abs(s[1][1])) < 1 and math.dist(*s) > 1]
    if tags.get("oneway") == "yes":     # the same direction: nothing is opened
        assert len(new) == 1
    else:
        assert not on_road and len(new) == rep["new"] == len(rep["new_ways"]) == 1      # nothing is cut
    assert len({w[0] for w in new}) == len(new) and rep["not_connected"] == 0
    assert rep["new_km"] == pytest.approx(0.15 if side else 0.35, abs=0.01)


@pytest.mark.parametrize("gap", [3.5, 5, 9])
def test_the_other_side_of_a_road_goes_through_between_two_close_cross_streets(gap):
    """OSM has one side of the road. The other side joins the same junctions, but the user drew it beside the first."""
    one, xs = {"highway": "primary", "oneway": "yes"}, (-200, 0, 20, 200)
    streets = [(1, one, [(x, 0) for x in xs])] + [(2 + k, ROAD, [(x, -120), (x, 0), (x, 120)]) for k, x in enumerate(xs)]
    lines = [([(x, 0) for x in xs], one), ([(x, gap) for x in xs[::-1]], dict(one, name="West"))]
    lines += [([(x, -120), (x, 0), (x, gap), (x, 120)], ROAD) for x in xs]
    ways, ids, lons, lats, rep = run(streets, lines)[1]
    west = [w for w in ways if w[0] < 0 and w[1].get("name") == "West"]
    assert len(west) == 1 and rep["new_km"] == pytest.approx(0.4, abs=0.02)


@pytest.mark.parametrize("off", [(1.2, 1.0), (-1.4, -1.0), (1.4, 0.6), (0.0, 0.0)])
def test_a_street_that_crosses_a_one_way_street_at_a_slant_stays_whole(off):
    """Its vertex joins the junction, and the line itself crosses a metre or two beside it: that is one place."""
    one = {"highway": "primary", "oneway": "yes"}
    lines = [([(-300, 0), off, (300, 0)], one), ([(-50, -50), off, (50, 50)], ROAD)]
    ways = run([(1, one, [(-300, 0), (0, 0), (300, 0)])], lines)[1][0]
    new, = (w for w in ways if w[0] < 0)
    on_road = {r for w in ways if w[0] == 1 for r in w[2]}
    assert sum(r in on_road for r in new[2]) == 1


def test_a_one_way_street_with_a_node_that_the_file_leaves_out():
    ways, ids, lons, lats = osm([(1, {"highway": "primary", "oneway": "yes"}, [(-300, 0), (0, 0), (300, 0)])])
    ways = [(w, t, [*r, 10 ** 9]) for w, t, r in ways]
    user = [([ll(0, 0), ll(8, 0), ll(8, 150)], ROAD)]
    assert M.merge(ways, ids, lons, lats, user, log=lambda *a: None)[4]["new"] == 1


def test_the_other_side_of_a_road_begins_at_the_junction_where_the_road_divides():
    """OSM has the side that arrives. The new side leaves the same junction, for a few metres close beside it."""
    one = {"highway": "primary", "oneway": "yes"}
    streets = [(1, one, [(-300, 0), (0, 0)]), (2, {"highway": "primary"}, [(0, 0), (300, 0)]), (3, ROAD, [(0, -100), (0, 0)])]
    lines = [([(-300, 0), (0, 0)], one), ([(0, 0), (300, 0)], {"highway": "primary"}), ([(0, -100), (0, 0)], ROAD),
             ([(0, 0), (-4, 0.4), (-20, 6), (-300, 12)], dict(one, name="West"))]
    ways = run(streets, lines)[1][0]
    west, = (w for w in ways if w[0] < 0)
    junction, = {r for w in ways if w[0] == 1 for r in w[2]} & {r for w in ways if w[0] == 2 for r in w[2]}
    assert west[2][0] == junction


def test_a_street_that_ends_up_whole_on_a_one_way_street_is_left_out_and_reported():
    """A link between the two sides of a road, whose far end moves back to a junction of the side where it begins."""
    one, other = ({"highway": "residential", "oneway": way} for way in ("yes", "-1"))
    streets = [(1, one, [(-200, 0), (0, 0), (200, 0)]), (2, ROAD, [(0, 0), (0, -90)]),
               (4, other, [(-200, 8), (9, 8), (200, 8)]), (5, ROAD, [(9, 8), (9, 90)])]
    lines = [([(-200.1, -0.3), (199.8, -0.5)], one), ([(9.2, -0.1), (0.5, 7.8)], dict(ROAD, name="Link")),
             ([(0, 0), (0, -90)], ROAD), ([(-200, 8), (9, 8), (200, 8)], other), ([(9, 8), (9, 90)], ROAD)]
    ways, _, _, _, rep = run(streets, lines)[1]
    assert rep["new"] == 0 and all(w[0] > 0 for w in ways)
    assert "opposite direction in OSM" in kinds(rep)


@pytest.mark.parametrize("end", [-1.8, -0.8, -0.4, 0, 0.8])
@pytest.mark.parametrize("gap", [6, 10, 14])
def test_a_street_that_ends_just_before_a_road_crosses_the_street_before_it(gap, end):
    main = {"highway": "primary"}
    streets = [(1, main, [(-200, 0), (200, 0)]), (2, ROAD, [(-200, -gap), (200, -gap)])]
    lines = [([(-200, 0), (200, 0)], main), ([(-200, -gap), (200, -gap)], ROAD), ([(5, -130), (0, end)], dict(ROAD, name="N"))]
    ways = run(streets, lines)[1][0]
    new = {r for w in ways if w[0] < 0 for r in w[2]}
    assert all(new & set(r) for w, _, r in ways if w > 0)       # it meets both


@pytest.mark.parametrize("gap", [6, 10, 14])
def test_a_street_reaches_the_far_side_of_a_road_that_the_user_drew_on_both_sides(gap):
    one = {"highway": "primary", "oneway": "yes"}
    sides = [[(-200, 0), (200, 0)], [(200, gap), (-200, gap)]]
    lines = [(sides[0], one), (sides[1], one), ([(10, 1.0), (10, 110)], ROAD)]
    ways = run([(1, one, sides[0]), (2, one, sides[1])], lines)[1][0]
    new = {r for w in ways if w[0] < 0 for r in w[2]}
    assert all(new & set(r) for w, _, r in ways if w > 0)


def test_a_street_that_crosses_a_one_way_street_keeps_a_longer_first_step_between_two_junctions():
    """Its end moved to a junction 12 m past the place where the user's line crosses. Without the step it goes nowhere."""
    one = {"highway": "primary", "oneway": "yes"}
    at = {1: (-200, 0), 2: (0, 0), 3: (12, 0), 4: (200, 0), 5: (12, -80), 6: (0, 80), 7: (0, -80)}
    ways = [(1, one, [1, 2, 3, 4]), (2, ROAD, [3, 5]), (3, ROAD, [2, 7])]
    for refs in ([3, 2, 6], [6, 2, 3]):
        rep = {"new_ways": [0], "new": 1, "new_km": 0.092, "issues": []}
        kept, _ = M._off_one_ways([(-1, ROAD, refs)], {}, ways, [np.array([(1.0, 80.0), (0, 0), (-1, -9)])],
                                      np.array(sorted(at)), lambda n: np.array(at[n], float), M.Options(), rep)
        assert [w[2] for w in kept] == [refs] and rep["new"] == 1 and not rep["issues"]


def plots_beside(x1, x2, wide=12.0):
    """Building plots on both sides of a street along y = 100 (metres)."""
    from osm2network.parcels import Parcels
    half = wide / 2
    return Parcels([([[ll(x, y) for x, y in ((x1, a), (x2, a), (x2, b), (x1, b))]], "plot")
                    for a, b in ((100 + half, 150), (50, 100 - half))])


def test_streets_drawn_over_plots_move_off_them_only_when_asked():
    user = [([ll(210, 108), ll(400, 108)], {"highway": "residential"}), ([ll(0, 1), ll(400, 1)], {"highway": "residential"})]
    data = osm(GRID)
    ys = {}
    for on in (False, True):
        ways, ids, _, lats, rep = M.merge(*data, user, M.Options(align=False, shift=on), log=quiet,
                                          parcels=plots_beside(210, 410))
        where = dict(zip(ids, lats))
        ys[on] = [(where[r] - ll(0, 0)[1]) / (ll(0, 1)[1] - ll(0, 0)[1]) for w in ways if w[0] < 0 for r in w[2]]
        found = [i for i in rep["issues"] if i[0] == "moved off plots or sidewalks"]
        assert [i[1] for i in found] == ([0] if on else []) and rep.get("shifted") == (1 if on else None)
        assert not on or 7 < found[0][2] < 9
    assert max(ys[False]) == pytest.approx(108, abs=0.5) and max(ys[True]) == pytest.approx(100, abs=1)


def test_a_street_that_osm_has_and_a_bridge_do_not_move():
    data = osm(GRID + [(12, {"highway": "residential"}, [(210, 108), (400, 108)])])
    line = [ll(210, 108), ll(400, 108)]
    for ways, tags in ((data, {"highway": "residential"}), (osm(GRID), {"highway": "residential", "bridge": "yes"}),
                       (osm(GRID), {"highway": "footway"})):
        rep = M.merge(*ways, [(line, tags)], M.Options(align=False, shift=True), log=quiet, parcels=plots_beside(210, 410))[4]
        assert rep["shifted"] == 0 and "moved off plots or sidewalks" not in kinds(rep)


def test_shift_without_parcels_changes_nothing():
    user = [([(210, 108), (400, 108)], {"highway": "residential"})]
    assert run(GRID, user, shift=True)[1][0] == run(GRID, user)[1][0]


HOME = {"highway": "residential"}


def moved(osm_streets, user, *plots, obstacles=None, **options):
    """The merge without and with the shift: [(ways of the user as points in metres, touching OSM or not, report)]."""
    from osm2network.parcels import Parcels
    land = Parcels([([[ll(*p) for p in ((a, b), (c, b), (c, d), (a, d))]], "plot") for a, b, c, d in plots])
    out = []
    for on in (False, True):
        ways, ids, lons, lats, rep = M.merge(*osm([(n + 1, HOME, s) if type(s) is list else (n + 1, *s)
                                                   for n, s in enumerate(osm_streets)]),
                                             [([ll(*p) for p in u], HOME) if type(u) is list else ([ll(*p) for p in u[1]], u[0])
                                              for u in user], M.Options(shift=on, **{"align": False, **options}),
                                             log=quiet, obstacles=obstacles, parcels=land)
        (x0, y0), (x1, y1) = ll(0, 0), ll(1, 1)
        at = {r: (round((x - x0) / (x1 - x0), 1), round((y - y0) / (y1 - y0), 1)) for r, x, y in zip(ids, lons, lats)}
        old = {r for w in ways if w[0] > 0 for r in w[2]}
        out.append(([([at[r] for r in w[2]], sum(r in old for r in w[2])) for w in ways if w[0] < 0], rep))
    return out


NORTH = (10, 6, 400, 60), (10, -60, 400, -6)        # plots on both sides of y = 0


@pytest.mark.parametrize("side", [8, -8])
@pytest.mark.parametrize("tags", [HOME, {"highway": "footway"}])
@pytest.mark.parametrize("points", [2, 13])
def test_a_side_street_of_a_moved_street_stays_on_the_street_it_ends_on(side, tags, points):
    up = [(200, side + (200 - side) * k / (points - 1)) for k in range(points)]
    (_, off), (new, rep) = moved(
        [[(0, -300), (0, 0), (0, 300)], [(0, 200), (400, 200)], [(0, -200), (400, -200)]],
        [[(0, side), (200, side), (390, side)], (tags, up)],
        (10, 6, 190, 190), (210, 6, 390, 190), (10, -190, 190, -6), (210, -190, 390, -6))
    assert kinds(rep).count("near miss") == 0 and rep["not_connected"] == 0
    assert any(p[-1] == (200, 200) or p[0] == (200, 200) for p, _ in new)
    assert all(abs(y) < 0.7 for p, _ in new for x, y in p if x not in (0, 200)) and max(y for p, _ in new for _, y in p) == 200


@pytest.mark.parametrize("degrees", [30, 45, 60, 90])
@pytest.mark.parametrize("side", [8, -8])
def test_a_moved_street_that_meets_osm_at_an_angle_stays_on_it(degrees, side):
    from osm2network.parcels import Parcels
    a = np.radians(degrees)
    u, n = np.array([np.sin(a), -np.cos(a)]), np.array([np.cos(a), np.sin(a)])
    wide = 280 * np.sin(a)
    data = osm([(1, HOME, [(0, -500), (0, 500)]), (2, HOME, [(wide, -500), (wide, 500)]), (3, HOME, [(0, 500), (wide, 500)])])
    shift = side / n[1] if degrees != 90 else side
    line = [(0, shift), (wide, shift - 280 * np.cos(a))]
    land = Parcels([([[ll(*(u * s + n * t)) for s, t in ((20, 6 * z), (260, 6 * z), (260, 60 * z), (20, 60 * z))]], "plot")
                    for z in (-1, 1)])
    for on in (False, True):
        ways, ids, lons, lats, rep = M.merge(*data, [([ll(*p) for p in line], HOME)], M.Options(align=False, shift=on), log=quiet,
                                             parcels=land)
        old = {r for w in ways if w[0] > 0 for r in w[2]}
        new = [w for w in ways if w[0] < 0]
        assert len(new) == 1 and new[0][2][0] in old and new[0][2][-1] in old and len(new[0][2]) == 2
        assert rep["not_connected"] == 0 and "near miss" not in kinds(rep)
    assert rep["shifted"] == 1


def test_a_street_that_stops_just_beside_a_moved_street_or_goes_on_from_osm_stays_joined():
    main = [(0, -300), (0, 0), (0, 300)]
    (_, off), (new, rep) = moved([main], [[(0, 8), (390, 8)], [(200, 8.8), (200, 200)]], *NORTH)
    assert off["not_connected"] == rep["not_connected"] == 0 and rep["shifted"] == 1
    (_, off), (new, rep) = moved([main, [(0, 7), (150, 7)]], [[(151, 8), (400, 8)]], *NORTH)
    assert off["not_connected"] == rep["not_connected"] == 0


def test_a_street_does_not_move_onto_an_osm_street_in_the_same_strip():
    ends = [(0, -300), (0, 0), (0, 300)], [(400, -300), (400, 0), (400, 300)]
    plots = (10, 12, 390, 60), (10, -60, 390, -12)
    for y, own, m in ((0, 14, 6.0), (-6, 13, 6.0), (-4, 13.5, None)):
        (off, _), (on, rep) = moved([*ends, [(0, y), (400, y)]], [[(0, own), (400, own)]], *plots, match_m=m)
        assert off == on and rep["shifted"] == 0
    (off, _), (on, rep) = moved([*ends, ({"highway": "primary", "oneway": "yes"}, [(0, -5), (400, -5)])],
                                [({"highway": "primary", "oneway": "yes"}, [(400, 14), (0, 14)])], *plots)
    assert off == on and rep["shifted"] == 0


def test_a_bridge_stays_and_every_street_that_moved_aside_is_listed():
    road = [[(0, -300), (0, 0), (0, 300)]]
    bridge = dict(HOME, bridge="yes", layer="1")
    _, (new, rep) = moved(road, [[(0, 8), (200, 8)], (bridge, [(200, 8), (260, 8)]), [(260, 8), (400, 8)]], *NORTH)
    assert {p for ps, _ in new for p in ps} >= {(200, 8), (260, 8)}
    assert 1 not in [n for k, n, _, _ in rep["issues"] if k.startswith("moved")]
    _, (new, rep) = moved(road, [[(0, 8), (200, 8)], [(200, 8), (240, 8)], [(240, 8), (240, 100)]],
                          (10, 6, 200, 60), (10, -60, 200, -6))
    assert [n for k, n, _, _ in rep["issues"] if k.startswith("moved")] == [0, 1] and rep["shifted"] == 2


def test_lines_drawn_twice_count_once_and_odd_input_does_not_stop_the_shift():
    from osm2network.parcels import Parcels
    road = [[(0, -300), (0, 0), (0, 300)]]
    assert moved(road, [[(0, 8), (390, 8)], [(0, 9), (390, 9)]], *NORTH)[1][1]["shifted"] == 1
    assert Parcels([([], "plot"), ([[]], "plot"), ([[(0, 0), (1, 0), (1, 1)]], "plot")]).areas((0, 0, 2, 2), "plot")
    assert moved(road, [], *NORTH)[1][1]["shifted"] == 0


def test_a_grid_keeps_its_connections_when_its_streets_move():
    n, s = 4, 112
    streets = [[(k * s, 2 * j * s) for k in range(n + 1)] for j in range(n // 2 + 1)] + [[(0, j * s) for j in range(n + 1)]]
    user = []
    for j in range(1, n, 2):
        y = j * s + (8 if j % 4 == 1 else -8)
        user += [[(k * s, y), ((k + 1) * s, y)] for k in range(n)]
        user += [[(k * s, y), (k * s, i * s)] for k in range(1, n + 1) for i in (j - 1, j + 1)]
    plots = [(i * s + 6, j * s + 6, i * s + 106, j * s + 106) for i in range(n) for j in range(n)]
    (off, _), (on, rep) = moved(streets, user, *plots)
    assert sum(t for _, t in off) == sum(t for _, t in on) and rep["shifted"] == 2 * n
    assert kinds(rep).count("near miss") == 0 and rep["not_connected"] == 0
    assert all(min(abs(y - j * s) for j in range(n + 1)) < 1 for p, _ in on for _, y in p)


def turned(degrees, lines):
    """The lines [(tags, points)] turned around (0, 0)."""
    c, z = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return [(t, [(x * c - y * z, x * z + y * c) for x, y in ps]) for t, ps in lines]


def turned_merge(degrees, roads, user, plots, **options):
    from osm2network.parcels import Parcels
    boxes = turned(degrees, [("plot", [(a, b), (c, b), (c, d), (a, d)]) for a, b, c, d in plots])
    land = Parcels([([[ll(*p) for p in ps]], use) for use, ps in boxes])
    data = osm([(n + 1, t, ps) for n, (t, ps) in enumerate(turned(degrees, [(HOME, r) for r in roads]))])
    return [M.merge(*data, [([ll(*p) for p in ps], t) for t, ps in turned(degrees, user)],
                    M.Options(shift=on, **{"align": False, **options}), log=quiet, parcels=land) for on in (False, True)]


ENDS = [[(0, -300), (0, 0), (0, 300)], [(400, -300), (400, 0), (400, 300)]]


@pytest.mark.parametrize("lean", [6, 0, -1])
@pytest.mark.parametrize("degrees", [0, 17, 33, 71])
@pytest.mark.parametrize("both", [True, False])
def test_a_frontage_road_does_not_move_onto_the_street_it_leaves(lean, degrees, both):
    front = [(50, 0), (50 + lean, 11), (200, 11)] + ([(350 - lean, 11), (350, 0)] if both else [(400, 11)])
    user = [(dict(HOME, highway="primary"), [(0, 0), (50, 0), (350, 0), (400, 0)]), (HOME, front),
            (HOME, [(200, 11), (200, 200)])]
    plots = (10, 10, 190, 60), (210, 10, 390, 60), (10, -60, 390, -10)
    for options in ({}, {"align": True}):
        off, on = turned_merge(degrees, ENDS, user, plots, **options)
        assert off[0] == on[0] and (off[2] == on[2]).all() and (off[3] == on[3]).all() and on[4]["shifted"] == 0


@pytest.mark.parametrize("lean", [12, 0, -1])
@pytest.mark.parametrize("wide", [16, 24])
@pytest.mark.parametrize("degrees", [0, 33])
def test_two_sides_of_a_road_stay_apart(lean, wide, degrees):
    one, h = {"highway": "primary", "oneway": "yes"}, wide / 2
    split = [(one, [(20, 2), (20 + lean, h + 1), (380 - lean, h + 1), (380, 2)]),
             (one, [(380, 2), (380 - lean, 3 - h), (20 + lean, 3 - h), (20, 2)]),
             (HOME, [(0, 2), (20, 2)]), (HOME, [(380, 2), (400, 2)])]
    off, on = turned_merge(degrees, ENDS, split, ((30, h, 370, 60), (30, -60, 370, -h)))
    assert off[0] == on[0] and (off[3] == on[3]).all() and on[4]["shifted"] == 0


@pytest.mark.parametrize("wide,deep", [(12, 1), (16, 3), (20, 1), (24, 3), (26, 2), (28, 1), (29, 0.5)])
def test_two_streets_on_the_plots_of_both_sides_do_not_meet_in_the_middle(wide, deep):
    one, y = {"highway": "primary", "oneway": "yes"}, wide / 2 + deep
    plots = (10, wide / 2, 390, 60), (10, -60, 390, -wide / 2)
    off, on = turned_merge(0, ENDS, [(one, [(0, y), (400, y)]), (one, [(400, -y), (0, -y)])], plots)
    assert off[0] == on[0] and (off[3] == on[3]).all() and on[4]["shifted"] == 0


@pytest.mark.parametrize("in_osm", [True, False])
def test_a_long_street_does_not_move_onto_a_short_one(in_osm):
    short, long = (HOME, [(150, 0), (250, 0)]), (HOME, [(0, 11), (400, 11)])
    roads, user = (ENDS + [short[1]], [long]) if in_osm else (ENDS, [long, short])
    assert turned_merge(0, roads, user, ((10, 10, 390, 60), (10, -60, 390, -10)))[1][4]["shifted"] == 0


def test_the_parts_of_one_curved_street_still_move_together():
    angle = np.linspace(0, np.pi / 2, 25)
    ring = [[(r * np.cos(a), r * np.sin(a)) for a in angle] for r in (94, 106, 40, 160)]
    from osm2network.parcels import Parcels
    land = Parcels([([[ll(*p) for p in ring[a] + ring[b][::-1]]], "plot") for a, b in ((0, 2), (1, 3))])
    line = [(108 * np.cos(a), 108 * np.sin(a)) for a in angle]
    data = osm([(1, HOME, [(0, 0), (300, 0)]), (2, HOME, [(0, 0), (0, 300)])])
    ways, ids, lons, lats, rep = M.merge(*data, [([ll(*p) for p in ps], HOME) for ps in (line[:9], line[8:17][::-1], line[16:])],
                                         M.Options(align=False, shift=True), log=quiet, parcels=land)
    k = np.array(ll(1, 1)) - ll(0, 0)
    at = dict(zip(ids, (np.column_stack([lons, lats]) - ll(0, 0)) / k))
    far = [np.hypot(*at[r]) for w in ways if w[0] < 0 for r in w[2]]
    assert rep["shifted"] == 3 and np.median(np.abs(np.array(far) - 100)) < 1


def meet(new):
    """Do two of the user's streets share a point?"""
    return any(set(p) & set(q) for i, (p, _) in enumerate(new) for q, _ in new[i + 1:])


@pytest.mark.parametrize("past", [0, 3, 3.5, 4, 4.5, 6, 9])
def test_a_street_drawn_a_little_past_the_street_it_crosses_stays_joined(past):
    roads = [(0, -100), (0, 0), (0, 80)], [(0, 80), (200, 80)]
    plots = (10, 6, 92, 74), (108, 6, 200, 74), (10, -60, 200, -6)
    (off, _), (on, rep) = moved(roads, [[(0, 8), (200, 8)], [(100, 80), (100, 8 - past)]], *plots)
    assert meet(off) and meet(on) and "near miss" not in kinds(rep)


@pytest.mark.parametrize("short", [0, 2, 3.5, 6, 9])
def test_a_street_joined_across_a_gap_stays_joined_when_the_other_moves(short):
    plots = (10, 6, 92, 190), (108, 6, 200, 190), (10, -60, 200, -6)
    (off, a), (on, b) = moved([[(0, -100), (0, 0), (0, 80)]],
                              [[(0, 8), (200, 8)], [(100, 150), (100, 8 + short)]], *plots)
    assert meet(off) and meet(on) and a["not_connected"] == b["not_connected"] == 0


@pytest.mark.parametrize("beside", [0, 0.4, 2, 2.9])
def test_one_line_that_cannot_move_does_not_stop_the_streets_elsewhere(beside):
    roads, user, plots = [], [], []
    for k in range(4):
        y = 1000 * k
        roads += [[(x, y - 300), (x, y), (x, y + 300)] for x in (0, 400)]
        user.append([(0, y + 8), (200, y + 8), (400, y + 8)])
        plots += [(10, y + 6, 190, y + 60), (210, y + 6, 390, y + 60), (10, y - 60, 390, y - 6)]
    path = {"highway": "footway"}
    user += [(path, [(200, 8 + beside), (200, 110)]), (path, [(100, 119), (300, 119)])]
    (_, _), (_, rep) = moved(roads, user, *plots)
    assert {n for k, n, _, _ in rep["issues"] if k.startswith("moved")} >= {1, 2, 3}


@pytest.mark.parametrize("error", [5, 7, 8, -7])
@pytest.mark.parametrize("gap", [3.5, 5, 8])
@pytest.mark.parametrize("join", ["needed", "all"])
def test_two_halves_in_line_stay_joined_when_only_one_has_plots(error, gap, join):
    roads = [[(0, -300), (0, 0), (0, 300)], [(400, -300), (400, 0), (400, 300)], [(0, 300), (400, 300)]]
    user = [[(0, error), (145, error)], [(145 + gap, error), (400, error)]]
    (off, a), (on, b) = moved(roads, user, (160, 4, 390, 60), (160, -60, 390, -4), join=join)
    assert meet(off) == meet(on) and a["not_connected"] == b["not_connected"]


@pytest.mark.parametrize("long", [12, 15, 20, 25, 30, 60])
@pytest.mark.parametrize("away", [11, 13, 14, 17])
def test_a_street_does_not_move_onto_a_short_stretch(long, away):
    x, h = 9 - away, long / 2
    roads = ([(-60, 100), (100, 100)], [(-60, -100), (100, -100)], [(-60, 100), (-60, h), (-60, -h), (-60, -100)],
             [(-60, h), (x, h), (x, -h), (-60, -h)])
    (off, _), (on, _) = moved(roads, [[(9, 100), (9, -100)]], (7, -92, 27, 92), (-27, -92, -7, 92), match_m=6)
    assert len(off) == 1 and len(on) == 1
    assert not any(p[0] == x for q, _ in on for p in q)


@pytest.mark.parametrize("side", [300, -300])
@pytest.mark.parametrize("error", [7, -7])
@pytest.mark.parametrize("gap", [3.5, 5, 8])
def test_two_halves_in_line_stay_joined_beside_a_side_street(side, error, gap):
    roads = [[(0, -300), (0, 0), (0, 300)], [(400, -300), (400, 0), (400, 300)], [(0, side), (200, side), (400, side)]]
    user = [[(0, error), (100, error), (200, error)], [(200 + gap, error), (400, error)], [(200, error), (200, side)]]
    plots = (8, 6, 190, 50), (8, -50, 190, -6), (210, 6, 392, 50), (210, -50, 392, -6)
    (off, a), (on, b) = moved(roads, user, *plots, join="all")
    assert meet(off) == meet(on) and a["not_connected"] == b["not_connected"]


@pytest.mark.parametrize("kind", ["building", "water", "wall"])
@pytest.mark.parametrize("at", ["in the strip", "beside it", "crossed before"])
def test_a_street_does_not_move_into_a_building_or_water(kind, at):
    low, high = {"in the strip": (-4, 4), "beside it": (20, 30), "crossed before": (-20, 20)}[at]
    ring = [(150, low), (170, low), (170, high), (150, high), (150, low)]
    walls = [ll(*p) + ll(*q) + (kind,) for p, q in zip(ring, ring[1:])]
    roads = [[(0, -300), (0, 300)], [(400, -300), (400, 300)]]
    (_, _), (_, rep) = moved(roads, [[(0, 8), (400, 8)]], (10, 7, 390, 27), (10, -27, 390, -7), obstacles=lambda _: walls)
    assert rep["shifted"] == (0 if at == "in the strip" else 1)


def test_a_street_stays_when_it_would_leave_one_building_for_another():
    walls = [ll(*p) + ll(*q) + ("building",) for x, y in ((100, 9), (300, 0))
             for p, q in (((x, y - 2), (x, y + 2)), ((x + 20, y - 2), (x + 20, y + 2)))]
    roads = [[(0, -300), (0, 300)], [(400, -300), (400, 300)]]
    (_, _), (_, rep) = moved(roads, [[(0, 8), (400, 8)]], (10, 7, 390, 27), (10, -27, 390, -7), obstacles=lambda _: walls)
    assert rep["shifted"] == 0


SIDES = [[(0, -300), (0, 300)], [(400, -300), (400, 300)]]


def test_a_street_does_not_move_onto_a_pedestrian_street_that_swallows_it():
    walk = {"highway": "pedestrian"}, [(20, 0), (380, 0)]
    (off, _), (on, _) = moved([*SIDES, walk], [[(0, 8), (400, 8)]], (10, 7, 390, 60), (10, -60, 390, -7), match_m=6)
    assert meet(off) == meet(on) and len(on) == 1


def test_a_move_joins_no_street_that_was_not_joined_before():
    roads = [*SIDES, [(0, -30), (30, -30)]]
    user = [[(0, 9), (400, 9)], [(30, -30), (30, -4)]]
    (off, _), (on, _) = moved(roads, user, (40, 7, 390, 27), (40, -27, 390, -7))
    assert meet(off) == meet(on)


def test_no_end_slides_farther_than_a_street_may_move():
    a = np.radians(20)
    far = [(round(k * np.cos(a), 3), round(k * np.sin(a), 3)) for k in (-300, 0, 300)]
    (_, _), (_, rep) = moved([far], [[(24.7, 9), (600, 9)]], (84.7, 7, 590, 60), (84.7, -60, 590, -7))
    assert all(v <= 25 for k, _, v, _ in rep["issues"] if k.startswith("moved"))


def test_networks_are_compared_by_where_streets_meet():
    from osm2network import meets
    lon, lat = zip(*[ll(*p) for p in [(0, 0), (100, 0), (100, 20), (0, 100), (200, 0)]])

    def network(*new, lines=None, **tags):
        old = [(1, dict(HOME, **tags), [1, 2, 3]), (2, HOME, [1, 4])]
        ways = old + [(-1 - k, HOME, refs) for k, refs in enumerate(new)]
        return meets.Network(ways, np.arange(1, 6), lon, lat, lines or range(len(new)), lambda t: t["highway"] in M.CAR, lat[0])

    at_corner, beside = network([2, 5]), network([3, 5])
    assert meets.changed(at_corner, at_corner) == []
    assert meets.changed(at_corner, beside) == []                   # the same street, 20 m farther
    lost = meets.changed(at_corner, network([4, 5]))
    assert {s for s, _ in lost} >= {(-1, 1), (-1, 2)}
    assert [s for s, _ in meets.changed(network([3, 5], [2, 4]), network([2, 5], [2, 4]))] == []    # 20 m round
    one_way = network([3, 5], [2, 4], oneway="yes"), network([2, 5], [2, 4], oneway="yes")
    assert [s for s, _ in meets.changed(*one_way)] == [(-2, -1)]        # 20 m, but against the one-way


def test_a_gap_in_the_middle_of_a_street_is_a_change():
    from osm2network import meets
    lon, lat = zip(*[ll(*p) for p in [(0, 0), (100, 0), (130, 0), (300, 0)]])

    def network(*new):
        ways = [(-1 - k, HOME, refs) for k, refs in enumerate(new)]
        return meets.Network(ways, np.arange(1, 5), lon, lat, [7] * len(new), lambda t: True, lat[0])

    whole, cut = network([1, 2, 3], [3, 4]), network([1, 2], [3, 4])
    assert [s for s, _ in meets.changed(whole, cut)] == [(-8,)]
    assert meets.changed(cut, whole) == [] == meets.changed(whole, network([1, 2, 3, 4]))


# --- the fast ways to look things up give what the plain ones give

def _random_segments(rng, n):
    p = rng.uniform(-900, 900, (n, 2))
    return np.hstack([p, p + rng.normal(0, 1, (n, 2)) * rng.choice([1, 40, 300], (n, 1))])      # some cross many squares


def test_nearest_finds_what_a_plain_search_finds():
    rng = np.random.default_rng(5)
    segs, pts = _random_segments(rng, 300), rng.uniform(-1000, 1000, (400, 2))
    dirs = rng.normal(0, 1, (400, 2))
    dirs /= np.hypot(*dirs.T)[:, None]
    ok = rng.random(300) < 0.6
    index = M._Index(segs)
    along = ((pts[:, None] - segs[:, :2]) * index.dir).sum(2)
    t = np.clip(along, 0, index.len)
    d = np.hypot(*np.moveaxis(pts[:, None] - segs[:, :2] - index.dir * t[..., None], 2, 0))
    turned = (np.abs(dirs @ index.dir.T) >= math.cos(math.radians(40))) & (np.abs(along - t) <= M.OVERHANG)
    for reach in (4.0, 25.0, 70.0):
        for use, kw in ((ok[None], {"ok": ok}), (turned, {"dirs": dirs, "angle": 40.0}),
                        (ok & turned, {"ok": ok, "dirs": dirs, "angle": 40.0})):
            far = np.where(use, d, np.inf)
            want = np.where(far.min(1) <= reach, far.argmin(1), -1)
            seg, dist, _ = index.nearest(pts, reach, **kw)
            assert (want >= 0).sum() > 5
            np.testing.assert_array_equal(seg, want)
            np.testing.assert_allclose(dist[seg >= 0], far.min(1)[seg >= 0], atol=1e-9)


def test_squares_looked_up_together_equal_single_ones():
    rng = np.random.default_rng(6)
    segs = _random_segments(rng, 200)
    one, many = M._Index(segs), M._Index(segs)
    squares = [(i, j) for i in range(-60, 60, 3) for j in range(-60, 60, 3)]        # also outside the data
    for r in (1, 2):
        for c, got in zip(squares, many._around_all(squares, r)):
            np.testing.assert_array_equal(got, one._around(*c, r))
    empty = M._Index(np.zeros((0, 4)))
    assert not any(len(v) for v in empty._around_all(squares, 1))
    assert (empty.nearest(rng.uniform(0, 1000, (50, 2)), 20.0)[0] == -1).all()


def test_samples_of_many_lines_equal_those_of_each_line():
    rng = np.random.default_rng(7)
    lines = [np.cumsum(rng.normal(0, rng.choice([0.01, 1, 50]), (rng.integers(2, 9), 2)), 0) + rng.uniform(-4e4, 4e4, 2)
             for _ in range(500)]
    lines += [np.repeat(q, 2, 0) for q in lines[:20]] + [np.zeros((3, 2)), np.array([[0.0, 0], [7.5, 0], [15, 0], [15, 0]])]
    for got, q in zip(M._samples(lines, 5.0), lines):
        for a, b in zip(got, M._sample(q, 5.0)):
            np.testing.assert_array_equal(a, b)
    assert M._samples([], 5.0) == []


def test_loose_ends_need_only_the_ways_near_them():
    rng = np.random.default_rng(8)
    node_xy, ids = rng.uniform(0, 6000, (2500, 2)), np.arange(1, 2501)
    ways = []
    for k, a in enumerate(rng.integers(1, 2501, 2000).tolist(), 1):
        near = np.hypot(*(node_xy - node_xy[a - 1]).T).argsort()
        ways.append((k, {"highway": "residential"}, [a, int(near[rng.integers(1, 9)]) + 1]))
    ends = [(w, 0) for w in range(0, 2000, 80)]

    def at(r):
        return node_xy[r - 1]

    def find(look):
        found = gaps.find(ways, at, ends, 60.0, lambda t: True, lambda t: False, None, look)
        return [(g.node, g.kind, g.target, g.gap, g.around, g.why) for g in found]

    look = M._ways_near(ways, ids, node_xy, [], [at(ways[w][2][end]) for w, end in ends], 240.0)
    assert len(look) < 1000 and look == sorted(look)
    assert find(look) == find(None) and len(find(look)) > 3
    assert M._ways_near(ways, ids, node_xy, [], [], 150.0) == []


def test_a_layer_of_far_apart_towns_does_not_pay_for_the_land_between():
    import tracemalloc

    def town(x, y):
        rows = [(x, y + 100.0 * k, x + 2000.0, y + 100.0 * k) for k in range(20)]
        return np.array(rows + [(x + 100.0 * k, y, x + 100.0 * k, y + 2000.0) for k in range(20)])

    def fit(towns):
        index = M._Index(np.vstack([town(*t) for t in towns]))
        s, u = (np.vstack(v) for v in zip(*[M._sample(q.reshape(2, 2) + (3.0, -2.0), 5.0)[1:3] for q in index.s]))
        tracemalloc.start()
        at = M._fit_bend(s, u, index, np.ones(len(index.s), bool))
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        return at(s), peak

    near, small = fit([(0, 0), (4000, 0)])
    far, large = fit([(0, 0), (160000, 160000)])
    np.testing.assert_allclose(near[:len(near) // 2], far[:len(far) // 2], atol=0.2)
    assert np.abs(np.median(near, 0) - (-3.0, 2.0)).max() < 0.5
    grid = (160000 / 80 + 30) ** 2 * 8          # one number per grid point: the field needs a few, not dozens
    assert large < small + 6 * grid


def test_a_layer_whose_first_half_matches_nothing_is_merged():
    """The offset is first fitted on every other line: here those are all new streets."""
    osm = [[(0, 200.0 * k), (900, 200.0 * k)] for k in range(8)]
    lons, lats = (np.array(v) for v in zip(*(ll(*p) for line in osm for p in line)))
    ways = [(k + 1, {"highway": "residential"}, [2 * k + 1, 2 * k + 2]) for k in range(8)]
    user = [([ll(x, y + off) for x, y in line], {"highway": "residential"}) for line in osm for off in (100.0, 5.0)]
    rep = M.merge(ways, np.arange(1, 17), lons, lats, user, M.Options(), log=quiet)[4]
    assert rep["new"] == 8


def test_no_offset_is_fitted_where_nothing_matches():
    index = M._Index(np.array([[0.0, 0, 900, 0]]))
    s, u = M._sample(np.array([[0.0, 400], [900, 400]]), 5.0)[1:3]
    assert not M._fit_bend(s, u, index, np.ones(1, bool))(s).any()
