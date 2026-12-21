"""Every edge built from real, richly tagged data must follow the tags of its OSM way.

Uses tests/data/amsterdam-centre-roads.osm.pbf: one-way streets, contraflow cycling,
pedestrian-only and cycle-only streets, access restrictions and maxspeed on almost every street.
"""
import os

import pytest

from osm2network import edges as E
from osm2network import rules

AMS = os.path.join(os.path.dirname(__file__), "data", "amsterdam-centre-roads.osm.pbf")
IDX = {n: i for i, n in enumerate(E.FIELD_NAMES)}


@pytest.fixture(scope="module")
def built():
    ways, ids, lons, lats = E.read_osm(AMS, log=lambda *_: None)
    tags = {wid: t for wid, t, _ in ways}
    return tags, list(E.build_edges(ways, ids, lons, lats))


def v(e, name):
    return e.values[IDX[name]]


def test_edges_follow_their_way_tags(built):
    tags, es = built
    for e in es:
        t = tags[int(v(e, "osm_id"))]
        car, foot, bike = rules.modes(t)
        assert (v(e, "car_ok"), v(e, "foot_ok"), v(e, "bike_ok")) == (int(car), int(foot), int(bike is not None))
        if car:
            assert v(e, "oneway") == rules.oneway(t)
            assert v(e, "car_kph") in (rules.car_speed(t), rules.car_speed(t, area="urban"))
        if bike is not None:
            assert v(e, "bike_oneway") == rules.oneway(t, for_bike=True)


def test_cars_stay_off_footways_and_cycleways(built):
    tags, es = built
    for e in es:
        if v(e, "highway") in ("footway", "cycleway", "pedestrian", "steps", "path"):
            assert v(e, "car_ok") == 0, v(e, "osm_id")
        # steps are closed to bicycles unless tagged otherwise (for example a ramp: bicycle=yes)
        if v(e, "highway") == "steps" and tags[int(v(e, "osm_id"))].get("bicycle") not in rules.YES:
            assert v(e, "bike_ok") == 0, v(e, "osm_id")


def test_maxspeed_caps_car_speed(built):
    _, es = built
    capped = [e for e in es if v(e, "car_ok") and v(e, "maxspeed_kph")]
    assert len(capped) > 5000
    for e in capped:
        assert v(e, "car_kph") <= v(e, "maxspeed_kph")


def test_contraflow_cycling_is_kept(built):
    """Many one-way streets in Amsterdam let bicycles ride both ways."""
    _, es = built
    contraflow = [e for e in es if v(e, "car_ok") and v(e, "oneway") == "FT" and v(e, "bike_ok")
                  and v(e, "bike_oneway") == "B"]
    assert len(contraflow) > 500


def test_travel_times_match_length_and_speed(built):
    _, es = built
    for e in es:
        if v(e, "car_ok") and v(e, "car_kph"):
            assert v(e, "car_min") == pytest.approx(v(e, "length_m") / 1000 / v(e, "car_kph") * 60, abs=1e-5)
        if v(e, "foot_ok"):
            assert v(e, "walk_min") == pytest.approx(v(e, "length_m") / 1000 / rules.WALK_SPEED * 60, abs=1e-5)
