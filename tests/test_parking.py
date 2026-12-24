"""Parking places of OSM and of the user, and the point where routes end at them (osm2network/parking.py)."""
import pytest
from test_stations import LAT, LON, M, write

from osm2network import parking as P

LOT = {"amenity": "parking"}
MX = M / 0.9085     # about one metre in degrees of longitude at this latitude


def quiet(*_):
    pass


def ring(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]


def ll(points):
    return [(LON + x * MX, LAT + y * M) for x, y in points]


def town(tmp_path, areas=(), points=(), relation=None):
    """Two streets to the north, 100 m apart, a street between them in the south, and an aisle going east at y = 100.

    areas: [(x1, y1, x2, y2, tags)] as ways 10, 11, ...; points: [(x, y, tags)] as nodes 500, 501, ...
    """
    at = {1: (0, 0), 2: (0, 100), 3: (0, 300), 4: (60, 100), 5: (100, 0), 6: (100, 300)}
    ways = [(1, [1, 2, 3], {"highway": "residential"}), (2, [2, 4], {"highway": "service"}),
            (3, [5, 6], {"highway": "residential"}), (4, [1, 5], {"highway": "residential"})]
    for k, (*box, tags) in enumerate(areas):
        first = 100 + 10 * k
        at.update({first + n: p for n, p in enumerate(ring(*box)[:4])})
        ways.append((10 + k, [first, first + 1, first + 2, first + 3, first], tags))
    nodes = [(n, (y, x * MX / M), {}) for n, (x, y) in at.items()]
    nodes += [(500 + k, (y, x * MX / M), tags) for k, (x, y, tags) in enumerate(points)]
    return write(tmp_path, nodes, ways, [relation] if relation else ())


def places(path, mine=()):
    lots = P.combine([P.Lot("yours/%d" % k, "yours", ll(shape), dict(tags)) for k, (shape, tags) in enumerate(mine, 1)],
                     P.read_parking(path, quiet), quiet)
    return {lot.key: lot for lot in P.find_access(lots, P.read_roads(path, quiet), quiet)}


def spot(lot):
    return round((lot.lon - LON) / MX), round((lot.lat - LAT) / M)


def test_routes_end_on_the_road_inside_the_area(tmp_path):
    """The middle (70, 100) is nearer to the street behind (x = 100) than to most of the aisle."""
    lot, = places(town(tmp_path, [(42, 80, 98, 120, dict(LOT, name="A", capacity="40"))])).values()
    x, y = spot(lot)
    assert lot.key == "way/10" and (lot.reached, lot.gap_m, lot.usable) == ("inside", 0.0, True)
    assert 57 <= x <= 60 and y == 100
    assert dict(zip(P.FIELD_NAMES, lot.values))["capacity"] == 40


def test_a_service_road_inside_comes_before_a_street(tmp_path):
    lot, = places(town(tmp_path, [(-20, 0, 20, 110, LOT)])).values()
    assert spot(lot)[1] == 100 and spot(lot)[0] > 0


def test_an_area_without_a_road_is_reached_at_its_entrance_or_the_nearest_road(tmp_path):
    area = (60, 150, 95, 190, dict(LOT, parking="underground"))
    lot, = places(town(tmp_path, [area])).values()
    assert (spot(lot)[0], lot.reached, round(lot.gap_m)) == (100, "road", 5)
    entrance = (62, 151, {"amenity": "parking_entrance"})
    lot, = places(town(tmp_path, [(60, 135, 95, 190, LOT)], [(61, 135, entrance[2])])).values()
    assert (spot(lot), lot.reached) == ((60, 100), "entrance")


def test_entrance_without_an_area_is_a_place_and_a_node_in_an_area_is_not(tmp_path):
    got = places(town(tmp_path, [(42, 80, 98, 120, LOT)],
                      [(5, 200, {"amenity": "parking_entrance", "parking": "underground"}), (50, 90, LOT)]))
    assert sorted(got) == ["node/500", "way/10"]
    assert (spot(got["node/500"]), got["node/500"].reached) == ((0, 200), "entrance")


def test_private_and_unreachable_places_are_kept_but_not_used(tmp_path):
    got = places(town(tmp_path, [(42, 80, 98, 120, dict(LOT, access="private")), (-300, 100, -250, 150, LOT)],
                      [(50, 1, dict(LOT, access="customers"))]))
    assert {k: (v.usable, v.reached) for k, v in got.items()} == {
        "way/10": (False, "inside"), "way/11": (False, "nothing near"), "node/500": (True, "road")}
    assert P.best_places({}, {}) == {}


def test_multipolygon_is_an_area(tmp_path):
    path = town(tmp_path, [(42, 80, 98, 120, {})], relation=(7, [("way", 10, "outer")], dict(LOT, type="multipolygon", name="R")))
    lot, = places(path).values()
    assert (lot.tags["name"], lot.reached) == ("R", "inside")


def test_my_places_replace_the_same_places_of_osm(tmp_path):
    path = town(tmp_path, [(42, 80, 98, 120, dict(LOT, name="OSM", fee="yes"))], [(3, 200, LOT), (3, 250, LOT)])
    mine = [([(50, 90)], {"name": "Mine"}), ([(15, 200)], {}), (ring(5, 10, 30, 40), {"name": "New"})]
    got = places(path, mine)
    assert sorted(got) == ["node/501", "yours/1", "yours/2", "yours/3"]
    assert (got["yours/1"].tags["name"], got["yours/1"].tags["fee"], got["yours/1"].reached) == ("Mine", "yes", "inside")
    assert got["yours/3"].reached == "road"


def test_place_next_to_another_area_is_not_the_same(tmp_path):
    """My car park right beside one of OSM is a new one."""
    got = places(town(tmp_path, [(42, 80, 70, 120, LOT)]), [(ring(71, 80, 98, 120), {})])
    assert sorted(got) == ["way/10", "yours/1"]


def test_line_is_reached_at_the_nearest_road(tmp_path):
    lot, = places(town(tmp_path), [([(4, 200), (4, 220)], {})]).values()
    assert (spot(lot)[0], lot.reached, round(lot.gap_m)) == (0, "road", 4)


@pytest.mark.parametrize("v, expected", [("40", 40), (40.0, 40), ("yes", None), (None, None), ("0", None)])
def test_capacity_is_a_number(v, expected):
    assert P._count(v) == expected


def test_best_place_has_the_shortest_drive_and_walk_together():
    drive = {(1, "far"): 5.0, (1, "near"): 7.0, (2, "far"): 1.0}
    walk = {("far", 9): 6.0, ("near", 9): 1.0, ("near", 8): 2.0}
    assert P.best_places(drive, walk) == {
        (1, 8): [(9.0, "near", 7.0, 2.0)], (1, 9): [(8.0, "near", 7.0, 1.0)], (2, 9): [(7.0, "far", 1.0, 6.0)]}
    assert [r[1] for r in P.best_places(drive, walk, 2)[1, 9]] == ["near", "far"]


def test_only_places_within_walking_distance_are_compared():
    at = {k: (LON + metres * MX, LAT) for k, metres in (("near", 100), ("edge", 1300), ("far", 3000))}
    assert P.close_places(at, [(LON, LAT)], 10) == ["near", "edge"]
    assert P.close_places(at, [(LON, LAT), at["far"]], 10) == ["near", "edge", "far"]
    assert P.close_places(at, [], 10) == P.close_places({}, [(LON, LAT)], 10) == []
