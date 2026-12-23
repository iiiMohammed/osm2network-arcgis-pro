import os

import numpy as np
import pytest

from osm2network import edges as E

HERE = os.path.dirname(__file__)
TINY = os.path.join(HERE, "data", "tiny.osm")
IDX = {n: i for i, n in enumerate(E.FIELD_NAMES)}


@pytest.fixture(scope="module")
def tiny():
    ways, ids, lons, lats = E.read_osm(TINY, log=lambda *_: None)
    return ways, list(E.build_edges(ways, ids, lons, lats))


def v(edge, name):
    return edge.values[IDX[name]]


def test_reads_only_routable_ways(tiny):
    ways, _ = tiny
    # 105 is a building; 104 is private: kept, and avoided by every mode
    assert sorted(w[0] for w in ways) == [100, 101, 102, 103, 104, 106]


def test_private_is_avoided_not_closed(tiny):
    _, es = tiny
    prv = [e for e in es if v(e, "osm_id") == 104]
    assert prv and all(v(e, "car_ok") == 1 and v(e, "car_prv") == 1 for e in prv)
    assert all(v(e, "car_prv") == 0 for e in es if v(e, "osm_id") != 104)


def test_split_at_shared_nodes(tiny):
    _, es = tiny
    main = [e for e in es if v(e, "osm_id") == 100]
    # node 2 is shared with way 101, so way 100 becomes two edges
    assert len(main) == 2
    assert all(len(e.coords) == 2 for e in main)


def test_missing_node_drops_piece(tiny):
    _, es = tiny
    assert not [e for e in es if v(e, "osm_id") == 106]


def test_fields(tiny):
    _, es = tiny
    one = [e for e in es if v(e, "osm_id") == 101][0]
    assert v(one, "oneway") == "FT"
    assert v(one, "car_kph") == 24  # maxspeed=30 x 0.8
    assert v(one, "car_ok") == 1
    foot = [e for e in es if v(e, "osm_id") == 102][0]
    assert (v(foot, "car_ok"), v(foot, "foot_ok"), v(foot, "bike_ok")) == (0, 1, 1)
    assert v(foot, "car_min") is None
    mw = [e for e in es if v(e, "osm_id") == 103][0]
    assert (v(mw, "car_ok"), v(mw, "foot_ok"), v(mw, "bike_ok")) == (1, 0, 0)


def test_times_match_length(tiny):
    _, es = tiny
    for e in es:
        length = v(e, "length_m")
        assert length > 0
        if v(e, "walk_min") is not None:
            assert v(e, "walk_min") == pytest.approx(length / 1000 / 5.0 * 60, rel=1e-4)
        if v(e, "car_min") is not None:
            assert v(e, "car_min") == pytest.approx(length / 1000 / v(e, "car_kph") * 60, rel=1e-4)


def test_haversine():
    # one degree of latitude is about 111.2 km
    assert E.haversine(0, 0, 0, 1) == pytest.approx(111195, rel=1e-3)


def test_utm():
    assert E.utm_epsg(7.42, 43.73) == 32632
    assert E.utm_epsg(46.7, 24.7) == 32638
    assert E.utm_epsg(-70, -33) == 32719


def _crossing(tags, refs=(1, 2, 3), split_at=(), **kwargs):
    ids = np.array([1, 2, 3])
    lons = np.array([0.0, 0.01, 0.04])
    return list(E.build_edges([(1, tags, refs)], ids, lons, np.zeros(3), split_at=split_at, **kwargs))


@pytest.mark.parametrize("profile", ["Generic", "Saudi Arabia"])
def test_ferry_duration_is_shared_across_unequal_parts_and_modes(profile):
    tags = {"route": "ferry", "duration": "00:01", "name": "Canal", "toll": "yes", "motorcar": "private",
            "oneway": "-1", "oneway:bicycle": "no", "highway": "primary", "maxspeed": "10",
            "surface": "gravel", "junction": "roundabout", "motorroad": "yes"}
    original = tags.copy()
    parts = _crossing(tags, split_at=[2], profile=profile, urban_density=True)
    assert tags == original
    assert not E.density.is_density_road(tags)
    assert [e.ends for e in parts] == [(1, 2), (2, 3)]
    for field in ("car_min", "walk_min", "bike_min"):
        assert [v(e, field) for e in parts] == pytest.approx([0.25, 0.75])
    for e in parts:
        assert v(e, "car_kph") == pytest.approx(E.haversine(0, 0, 0.04, 0) * 0.06)
        assert v(e, "highway") == "ferry" and v(e, "name") == "Canal"
        assert v(e, "toll") == v(e, "car_prv") == 1
        assert v(e, "oneway") == "TF" and v(e, "bike_oneway") == "B"
        assert v(e, "maxspeed_kph") is None
        assert v(e, "roundabout") == v(e, "unpaved") == v(e, "limited") == 0


def test_foot_only_ferry_uses_crossing_time():
    e, = _crossing({"route": "ferry", "duration": "00:07", "foot": "yes", "motorcar": "no", "bicycle": "no"})
    assert v(e, "walk_min") == pytest.approx(7)
    assert v(e, "car_kph") is v(e, "car_min") is v(e, "bike_min") is None
    assert [v(e, key) for key in ("car_ok", "foot_ok", "bike_ok")] == [0, 1, 0]


@pytest.mark.parametrize("duration", [None, "invalid", "00:00"])
def test_ferry_without_valid_duration_uses_constant_speed(duration):
    tags = {"route": "ferry", "maxspeed": "120"}
    if duration is not None:
        tags["duration"] = duration
    e, = _crossing(tags, profile="Saudi Arabia")
    assert v(e, "car_kph") == 5
    assert v(e, "car_min") == v(e, "walk_min") == v(e, "bike_min")
    assert v(e, "car_min") == pytest.approx(E.haversine(0, 0, 0.04, 0) * 0.06 / 5)


def test_incomplete_ferry_drops_entire_crossing():
    assert not _crossing({"route": "ferry", "duration": "10"}, refs=[1, 2, 99, 3])
    assert not _crossing({"route": "ferry"}, refs=[99, 1, 2, 3])
    road, = _crossing({"highway": "residential"}, refs=[1, 2, 99, 3])
    assert road.ends == (1, 2)


def test_tiny_ferry_part_at_shared_node_stays_positive():
    ways = [(1, {"route": "ferry", "duration": "00:00:01"}, [1, 2, 3]), (2, {"highway": "residential"}, [4, 2])]
    parts = [e for e in E.build_edges(ways, np.arange(1, 5), np.array([0, 0.0000001, 1, 0]), np.zeros(4))
             if v(e, "osm_id") == 1]
    assert [e.ends for e in parts] == [(1, 2), (2, 3)]
    assert 0 < v(parts[0], "car_min") < 1e-6
    assert sum(v(e, "car_min") for e in parts) == pytest.approx(1 / 60)


def test_nodes_one_coordinate_step_apart_stay_connected():
    # 1e-7 degrees of longitude at 51.5 N is 7 mm
    ids = np.array([1, 2, 3, 4], dtype=np.int64)
    lons = np.array([0.0, 0.001, 0.0010001, 0.002])
    lats = np.full(4, 51.5)
    ways = [(1, {"highway": "residential"}, [1, 2, 3, 4])]
    pieces = [e.ends for e in E.build_edges(ways, ids, lons, lats, split_at=[2, 3])]
    assert pieces == [(1, 2), (2, 3), (3, 4)]
