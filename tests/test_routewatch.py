"""Comparing the routes of fixed trips before and after an update, on made-up streets."""
import math

import pytest

from osm2network import routewatch as W

LON, LAT = 46.7, 24.7
DEG_Y = 1 / 110574.0
DEG_X = 1 / (111320.0 * 0.908508)       # cos(24.7 degrees)


def line(*points, start=0.0):
    """A route [(lon, lat, minutes)] from (x, y) in meters and the minutes that each part takes."""
    out, t = [], start
    for x, y, *minutes in points:
        t += minutes[0] if minutes else 0.0
        out.append((LON + x * DEG_X, LAT + y * DEG_Y, t))
    return out


def xy(p):
    return round((p[0] - LON) / DEG_X), round((p[1] - LAT) / DEG_Y)


STRAIGHT = line((0, 0), (500, 0, 1), (1000, 0, 1), (1500, 0, 1), (2000, 0, 1), (3000, 0, 2))
DETOUR = line((0, 0), (500, 0, 1), (1000, 0, 1), (1000, 900, 2), (1500, 900, 1), (1500, 0, 2), (2000, 0, 1), (3000, 0, 2))


def test_the_same_route_is_no_change():
    assert W.compare(STRAIGHT, list(STRAIGHT)) is None


def test_small_changes_are_not_reported():
    assert W.compare(STRAIGHT, [(x, y, t * 1.05) for x, y, t in STRAIGHT]) is None      # 5% and 0.3 minutes
    assert W.compare(line((0, 0), (300, 0, .5)), line((0, 0), (300, 0, 1.0))) is None   # 100% but half a minute


def test_a_detour_is_slower_where_it_leaves_and_comes_back():
    c = W.compare(STRAIGHT, DETOUR)
    assert c.kind == W.SLOWER and c.minutes == pytest.approx(4)
    assert [xy(p) for p in c.before] == [(1000, 0), (1500, 0)]
    assert [xy(p) for p in c.after] == [(1000, 0), (1000, 900), (1500, 900), (1500, 0)]


def test_a_new_road_is_faster_and_found_on_the_new_route():
    c = W.compare(DETOUR, STRAIGHT)
    assert c.kind == W.FASTER and c.minutes == pytest.approx(-4)
    assert [xy(p) for p in c.after] == [(1000, 0), (1500, 0)]


def test_one_slow_street_on_the_same_way_is_found():
    slow = line((0, 0), (500, 0, 1), (1000, 0, 1), (1500, 0, 4), (2000, 0, 1), (3000, 0, 2))
    c = W.compare(STRAIGHT, slow)
    assert c.kind == W.SLOWER and [xy(p) for p in c.before] == [(1000, 0), (1500, 0)]


def test_a_change_spread_over_the_route_has_a_long_stretch():
    c = W.compare(STRAIGHT, [(x, y, t * 1.5) for x, y, t in STRAIGHT])
    assert c.kind == W.SLOWER and len(c.before) >= 5


def test_a_shifted_drawing_is_the_same_way():
    assert W.compare(STRAIGHT, [(x, y + 6 * DEG_Y, t) for x, y, t in STRAIGHT]) is None


def test_the_same_time_over_another_road_is_another_way():
    other = line((0, 0), (500, 0, 1), (1000, 0, 1), (1000, 300, .3), (1500, 300, .4), (1500, 0, .3), (2000, 0, 1), (3000, 0, 2))
    c = W.compare(STRAIGHT, other)
    assert c.kind == W.OTHER and [xy(p) for p in c.before] == [(1000, 0), (1500, 0)]


def test_an_end_at_another_street_is_reported_before_the_time():
    c = W.compare(STRAIGHT, line((0, 0), (500, 0, 1), (1000, 0, 1), (1500, 0, 1), (2000, 0, 1)))
    assert c.kind == W.MOVED and c.minutes == pytest.approx(-2)
    assert [xy(p) for p in c.spot] == [(3000, 0)]


def test_no_route_is_broken():
    c = W.compare(STRAIGHT, None)
    assert c.kind == W.BROKEN and c.minutes is None and c.after == [] and len(c.before) == len(STRAIGHT)


def test_out_and_back_and_repeated_points():
    back = line((0, 0), (500, 0, 1), (500, 0, .2), (1000, 0, 1), (500, 0, 1), (500, 400, 1))
    assert W.compare(back, list(back)) is None
    slower = line((0, 0), (500, 0, 1), (500, 0, .2), (1000, 0, 1), (500, 0, 1), (500, 400, 9))
    c = W.compare(back, slower)
    assert c.kind == W.SLOWER and xy(c.before[-1]) == (500, 400)
    assert W.compare(line((0, 0)), line((0, 0))) is None


def test_a_way_out_and_back_is_not_another_way():
    back = line((0, 0), (500, 0, 10), (1000, 0, 10), (500, 0, 10), (500, 400, 8))
    assert W.compare(back, [(x, y, t * 1.02) for x, y, t in back]) is None
    # the same with a point that the new drawing does not have on the way out
    assert W.compare(back, [(x, y, t * 1.02) for k, (x, y, t) in enumerate(back) if k != 1]) is None


def test_broken_trips_that_only_cross_get_their_own_places():
    # each trip lost its last kilometer; they cross at (1000, 0), where nothing is wrong
    a = line((0, 0), (1000, 0, 1), (2000, 0, 1), (3000, 0, 1))
    b = line((1000, -1000), (1000, 0, 1), (1000, 1000, 1), (1000, 2000, 1))
    twin = a[1:]        # one more trip over the first closed road
    changes = [W.compare(r, None) for r in (a, b, twin)]
    asked = []

    def solve(pairs):
        asked.append(len(pairs))
        return [None if max(xy(q)[0] for q in pair) > 2001 or max(xy(q)[1] for q in pair) > 1001 else 0.0
                for pair in pairs]

    W.locate_broken(changes, solve, batch=2)
    assert len(asked) == 2          # the twin passes the part that was found
    places = W.group(changes)
    W.locate(places, solve)
    assert [len(p.members) for p in places] == [2, 1] and changes[0].place == changes[2].place == 1
    (x1, y1), (x2, y2) = (xy(p.point) for p in places)
    assert x1 >= 1990 and y1 == 0 and x2 == 1000 and y2 >= 990


def test_trips_with_one_cause_share_a_place():
    other = [(x, y + 3000 * DEG_Y, t) for x, y, t in STRAIGHT]
    changes = [W.compare(STRAIGHT, DETOUR), W.compare(STRAIGHT[1:], DETOUR[1:]), W.compare(other, None)]
    places = W.group(changes)
    assert [len(p.members) for p in places] == [2, 1]
    assert [c.place for c in changes] == [1, 1, 2]
    assert xy(places[0].point) == (1250, 0) and round(places[0].meters) == 500


def test_faster_and_slower_are_not_one_place():
    assert len(W.group([W.compare(STRAIGHT, DETOUR), W.compare(DETOUR, STRAIGHT)])) == 2


def test_locate_finds_the_lost_part_of_a_broken_route():
    place, = W.group([W.compare(STRAIGHT, None)])

    def solve(pairs):           # the road is cut at 2,200 m; half a minute per 250 m elsewhere
        out = []
        for a, b in pairs:
            (x1, _), (x2, _) = xy(a), xy(b)
            out.append(None if x1 < 2200 < x2 else (x2 - x1) / 500.0)
        return out

    W.locate([place], solve)
    assert place.meters < 80 and abs(xy(place.point)[0] - 2200) < 40


def test_locate_keeps_the_stretch_when_nothing_stands_out():
    place, = W.group([W.compare(STRAIGHT, DETOUR)])
    W.locate([place], lambda pairs: [0.0] * len(pairs))
    assert round(place.meters) == 500


def test_random_trips_cover_short_and_long_distances():
    points = [(LON + k * 300 * DEG_X, LAT) for k in range(200)]        # 60 km
    trips = W.pick_trips(points, 40, seed=3)
    km = sorted(abs(a - b) * 0.3 for a, b in trips)
    assert len(set(trips)) == 40 and trips == W.pick_trips(points, 40, seed=3)
    assert sum(k < 3 for k in km) >= 10 and sum(k >= 30 for k in km) >= 10
    near = W.pick_trips(points[:8], 20, seed=3)         # too small for the long bands
    assert len(near) == 20 and W.pick_trips(points[:1], 5) == []


def test_a_route_that_shrinks_to_one_place_has_a_moved_end():
    c = W.compare(STRAIGHT, line((0, 0), (0, 0)))
    assert c.kind == W.MOVED and [xy(p) for p in c.spot] == [(3000, 0)]
    assert W.group([c])[0].members == [c]


def test_a_loop_that_shrinks_to_one_place_is_faster():
    loop = line((0, 0), (0, 500, 5), (40, 0, 5))
    c = W.compare(loop, line((0, 0), (0, 0)))
    assert c.kind == W.FASTER and c.minutes == pytest.approx(-10) and W.group([c])[0].members == [c]


def test_broken_trips_that_were_not_searched_are_named():
    rows = [W.compare([(x, y + k * 3000 * DEG_Y, t) for x, y, t in STRAIGHT], None) for k in range(3)]
    found = [0.0, None] * 10
    left = W.locate_broken(rows, lambda pairs: (found * len(pairs))[:len(pairs)], batch=1, most=2)
    assert left == rows[2:]
    assert W.locate_broken(rows[:1], lambda pairs: [None] * len(pairs)) == rows[:1]


def test_a_long_lost_road_is_one_place_for_both_directions():
    east = line((0, 0), *[(x, 0, 0.05) for x in range(50, 10001, 50)])
    west = line((10000, 0), *[(x, 0, 0.05) for x in range(9950, -1, -50)])
    changes = [W.compare(r, None) for r in (east, west)]

    def solve(pairs):           # the bridge from 4,000 to 5,000 m is gone
        return [None if min(xy(a)[0], xy(b)[0]) < 5000 and max(xy(a)[0], xy(b)[0]) > 4000 else 0.0 for a, b in pairs]
    assert W.locate_broken(changes, solve) == []
    place, = W.group(changes)
    W.locate([place], solve)
    assert len(place.members) == 2 and 1000 <= place.meters < 1200 and abs(xy(place.point)[0] - 4500) < 50


@pytest.mark.parametrize("broken", [False, True])
@pytest.mark.parametrize("start, end", [(1000, 2000), (980, 1660), (1340, 2020)])
def test_a_closed_road_with_a_detour_is_reported_whole(broken, start, end):
    # the street is gone: a trip on it starts and ends at the nearer end of it. The other streets became 10% slower
    route = line((0, 0), (start, 0, start / 500), (end, 0, (end - start) / 500), (3000, 0, (3000 - end) / 500))
    detour = line((0, 0), (start, 0, start / 500), (start, 900, 2), (end, 900, 2), (end, 0, 2), (3000, 0, (3000 - end) / 500))
    c = W.compare(route, None if broken else detour)
    middle = (start + end) / 2

    def solve(pairs):
        out = []
        for ends in pairs:
            a, b = (x if x <= start or x >= end else start if x < middle else end for x in (xy(p)[0] for p in ends))
            over = a <= start and b >= end
            out.append(math.nan if a == b else None if over and broken else 1.1 * (b - a) / 500.0 + (4.0 if over else 0.0))
        return out
    assert W.locate_broken([c], solve) == []
    place, = W.group([c])
    W.locate([place], solve)
    assert 0.9 * (end - start) <= place.meters <= 1.3 * (end - start) and abs(xy(place.point)[0] - middle) <= 100


def test_a_broken_trip_is_not_blamed_on_a_closed_street_with_a_detour():
    # the street from 500 to 1,000 m has a detour, the bridge from 2,000 to 2,500 m has none
    route = line((0, 0), *[(x, 0, 0.5) for x in range(500, 3001, 500)])
    c = W.compare(route, None)

    def move(x, start, end):
        return x if x <= start or x >= end else start if x < (start + end) / 2 else end

    def solve(pairs):
        out = []
        for ends in pairs:
            a, b = (move(move(xy(p)[0], 500, 1000), 2000, 2500) for p in ends)
            out.append(math.nan if a == b else None if a <= 2000 and b >= 2500 else
                       (b - a) / 1000.0 + (3.0 if a <= 500 and b >= 1000 else 0.0))
        return out
    W.locate_broken([c], solve)
    place, = W.group([c])
    W.locate([place], solve)
    assert 450 <= place.meters <= 700 and abs(xy(place.point)[0] - 2250) <= 60


def test_a_moved_end_does_not_hide_a_detour_further_on():
    moved = [(LON, LAT + 60 * DEG_Y, 0.0)] + DETOUR[1:]
    c = W.compare(STRAIGHT, moved)
    assert c.kind == W.SLOWER and [xy(p) for p in c.before] == [(1000, 0), (1500, 0)]
    assert W.compare(STRAIGHT, [(LON, LAT + 60 * DEG_Y, 0.0)] + STRAIGHT[1:]).kind == W.MOVED


def test_a_parallel_road_beside_a_straight_one_is_another_way():
    old = line((0, 0), (100, 0, 0.1), (1100, 0, 1), (1200, 0, 0.1))
    new = line((0, 0), (100, 0, 0.1), (200, 25, 0.1), (1000, 25, 0.8), (1100, 0, 0.1), (1200, 0, 0.1))
    c = W.compare(old, new)
    assert c.kind == W.OTHER and [xy(p) for p in c.before] == [(100, 0), (1100, 0)] and len(c.after) == 4
    near = line((0, 0), (100, 0, 0.1), (200, 5, 0.1), (1000, 5, 0.8), (1100, 0, 0.1), (1200, 0, 0.1))
    assert W.compare(old, near) is None     # the same road, drawn a little better


def test_the_same_road_with_another_end_or_drawing_is_no_other_way():
    old = line((0, 0), (1000, 0, 1), (2000, 0, 1))
    assert W.compare(old, line((0, 20), (1000, 0, 1), (2000, 0, 1))) is None        # the start snaps to the side
    assert W.compare(old, line((0, 20), (20, 0, 0.02), (1000, 0, 0.98), (2000, 0, 1))) is None
    short = line((0, 0), (300, 0, 0.5))
    assert W.compare(short, line((0, 0), (335, 0, 0.55))) is None and W.compare(short, line((26, 0), (326, 0, 0.5))) is None
    assert W.compare(short, line((-26, 0), (326, 0, 0.55))) is None
    long = line((0, 0), (5000, 0, 5), (10000, 0, 5))
    assert W.compare(long, line((0, 0), (2500, 12, 2.5), (5000, 0, 2.5), (10000, 0, 5))) is None   # one point corrected
    assert W.compare(line((0, 0), (2500, 12, 2.5), (5000, 0, 2.5), (10000, 0, 5)), long) is None


def test_a_trip_that_is_slower_everywhere_is_slower_when_an_end_moved_too():
    old = line((0, 0), *((1000 * k, 0, 2) for k in range(1, 11)))
    new = line((0, 60), (1000, 0, 3), *((1000 * k, 0, 3) for k in range(2, 11)))
    assert W.compare(old, new).kind == W.SLOWER


def test_the_moved_end_that_explains_the_time_is_reported():
    # the start moved further, but the time is lost where the trip now stops 60 m before its old end
    old = line((0, 0), (1000, 0, 1), (2000, 0, 1), (2060, 0, 4))
    new = [(LON, LAT + 80 * DEG_Y, 0.0)] + old[1:3]
    c = W.compare(old, new)
    assert c.kind == W.MOVED and [xy(p) for p in c.spot] == [(2060, 0)]


def test_a_road_that_is_a_bit_slower_is_reported_whole():
    # 5 minutes on the middle road became 7; another trip leaves it and loses only half a minute
    route = line((0, 0), (1000, 0, 1), (3000, 0, 5), (4000, 0, 1))
    slower = W.compare(route, line((0, 0), (1000, 0, 1), (3000, 0, 7), (4000, 0, 1)))
    other = W.compare(route, line((0, 0), (1000, 0, 1), (1000, 300, 1), (3000, 300, 3.5), (3000, 0, 1), (4000, 0, 1)))
    assert (slower.kind, other.kind) == (W.SLOWER, W.OTHER)
    place, = W.group([slower, other])

    def solve(pairs):
        return [(xy(b)[0] - xy(a)[0]) * 7 / 2000.0 for a, b in pairs]
    W.locate([place], solve)
    assert place.meters > 1900


def test_a_slower_part_does_not_explain_a_broken_trip():
    # every part has a route, one of them a bit slower: the cause is something else
    c = W.compare(STRAIGHT, None)

    def solve(pairs):
        return [9.0 if xy(a)[0] < 700 < xy(b)[0] else 0.0 for a, b in pairs]
    assert W.locate_broken([c], solve) == [c] and len(c.spot) == len(STRAIGHT)


def test_locate_does_not_guess_when_nothing_has_a_route():
    c = W.compare(STRAIGHT, None)
    W.locate_broken([c], lambda pairs: [None] * len(pairs))
    place, = W.group([c])
    W.locate([place], lambda pairs: [None] * len(pairs))
    assert round(place.meters) == 3000


def test_a_place_does_not_jump_between_two_shared_roads():
    # both trips share the first and the last kilometer and take different roads between them
    a = line((0, 0), (1000, 0, 1), (2000, 2000, 3), (5000, 2000, 3), (6000, 0, 3), (7000, 0, 1))
    b = line((0, 0), (1000, 0, 1), (2000, -2000, 3), (5000, -2000, 3), (6000, 0, 3), (7000, 0, 1))
    place, = W.group([W.compare(a, None), W.compare(b, None)])
    assert len(place.members) == 2 and round(place.meters) == 1000


def test_locate_follows_the_road_not_a_straight_line():
    # a half circle of 1 km radius; the road is cut near its top
    arc = [(1000 * math.cos(k * math.pi / 60), 1000 * math.sin(k * math.pi / 60)) for k in range(61)]
    bend = line(arc[0], *[(x, y, 0.1) for x, y in arc[1:]])
    place, = W.group([W.compare(bend, None)])
    asked = []

    def solve(pairs):
        asked.extend(p for pair in pairs for p in pair)
        return [None if xy(a)[0] > 0 > xy(b)[0] else 0.0 for a, b in pairs]

    W.locate([place], solve)
    assert all(abs(math.hypot(*xy(p)) - 1000) < 4 for p in asked)
    assert abs(xy(place.point)[0]) < 40 and abs(xy(place.point)[1] - 1000) < 5
