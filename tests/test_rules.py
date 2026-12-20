from osm2network import rules


def test_maxspeed_parsing():
    assert rules.parse_maxspeed("50") == 50
    assert rules.parse_maxspeed("50 km/h") == 50
    assert round(rules.parse_maxspeed("30 mph"), 1) == 48.3
    assert rules.parse_maxspeed("50km/h") == 50
    assert rules.parse_maxspeed("60;80") == 60
    assert rules.parse_maxspeed("SA:urban") == 50
    assert rules.parse_maxspeed("SA:rural") == 120
    assert rules.parse_maxspeed("DE:urban") == 50
    assert rules.parse_maxspeed("walk") == 6
    assert rules.parse_maxspeed("none") is None
    assert rules.parse_maxspeed("signals") is None
    assert rules.parse_maxspeed(None) is None


def test_oneway():
    assert rules.oneway({"highway": "residential"}) == "B"
    assert rules.oneway({"oneway": "yes"}) == "FT"
    assert rules.oneway({"oneway": "-1"}) == "TF"
    assert rules.oneway({"oneway": "alternating"}) == "B"
    assert rules.oneway({"junction": "roundabout"}) == "FT"
    assert rules.oneway({"highway": "motorway"}) == "FT"
    assert rules.oneway({"oneway": "yes", "oneway:bicycle": "no"}, for_bike=True) == "B"
    assert rules.oneway({"oneway": "yes", "cycleway": "opposite"}, for_bike=True) == "B"


def test_modes():
    assert rules.modes({"highway": "residential"}) == (True, True, 15.0)
    assert rules.modes({"highway": "motorway"}) == (True, False, None)
    assert rules.modes({"highway": "footway"}) == (False, True, 6.0)
    assert rules.modes({"highway": "cycleway"}) == (False, True, 15.0)
    assert rules.modes({"highway": "residential", "access": "private"}) == (True, True, 15.0)
    assert rules.access({"highway": "residential", "access": "private"})[1] == (True, True, True)
    assert rules.access({"highway": "residential", "access": "private", "foot": "yes"})[1] == (True, False, True)
    assert rules.access({"highway": "residential", "motor_vehicle": "destination"})[1] == (True, False, False)
    assert rules.modes({"highway": "residential", "access": "no", "motor_vehicle": "destination"})[0]
    assert rules.modes({"highway": "service", "access": "psv"}) == (False, True, None)
    assert rules.modes({"highway": "residential", "access": "emergency"}) == (False, False, None)
    assert rules.modes({"highway": "residential", "vehicle": "no"}) == (False, True, None)
    assert rules.modes({"highway": "residential", "access": "no", "vehicle": "yes"}) == (True, False, 15.0)
    assert rules.modes({"highway": "trunk", "motorroad": "yes"}) == (True, False, None)
    assert rules.modes({"highway": "residential", "oneway": "reversible"})[0] is False
    assert rules.modes({"highway": "residential", "bicycle": "dismount"})[2] == rules.BIKE_PUSH
    assert rules.modes({"highway": "residential", "access": "no", "foot": "yes"}) == (False, True, None)
    assert rules.modes({"highway": "primary", "bicycle": "no"})[2] is None


def test_car_speed():
    assert rules.car_speed({"highway": "primary"}) == 65
    # a tagged maxspeed gives 0.8 x maxspeed, up or down from the class default
    assert rules.car_speed({"highway": "primary", "maxspeed": "50"}) == 40
    assert rules.car_speed({"highway": "motorway", "maxspeed": "120"}) == 110.4  # 0.92 from 100 km/h
    # ... capped by the class ceiling (mistags such as maxspeed=90 on a residential street)
    assert rules.car_speed({"highway": "primary", "maxspeed": "140"}) == 90
    assert rules.car_speed({"highway": "trunk", "maxspeed": "100"}) == 92
    assert rules.car_speed({"highway": "residential", "maxspeed": "90"}, "Saudi Arabia") == 40
    assert rules.car_speed({"highway": "motorway", "maxspeed": "none"}) == 120
    assert rules.car_speed({"highway": "primary", "maxspeed:forward": "60", "maxspeed:backward": "50"}) == 40
    assert rules.car_speed({"highway": "service", "service": "parking_aisle"}) == 7.5
    assert rules.car_speed({"highway": "primary", "junction": "roundabout"}) == 25
    assert rules.car_speed({"highway": "footway"}) == 0


def test_saudi_profile():
    sa = "Saudi Arabia"
    assert rules.car_speed({"highway": "primary"}, sa) == 55
    assert rules.car_speed({"highway": "primary", "maxspeed": "80"}, sa) == 64
    assert rules.car_speed({"highway": "trunk", "maxspeed": "SA:rural"}, sa) == 100  # 0.92 x 120 = 110.4, ceiling 100
    assert rules.car_speed({"highway": "primary"}, "unknown profile") == 65
    for table in rules.SPEED_PROFILES.values():
        assert set(table) == set(rules.SPEED_PROFILES[rules.DEFAULT_PROFILE])
        assert all(0 < d <= c for d, c in table.values())


def test_tags_cover_rule_keys():
    # rules only see the tags in TAGS on the built edges
    for key in ("motorroad", "maxspeed:forward", "maxspeed:backward", "service", "junction", "vehicle"):
        assert key in rules.TAGS


def test_is_routable():
    assert rules.is_routable({"highway": "residential"})
    assert not rules.is_routable({"building": "yes"})
    assert rules.is_routable({"highway": "pedestrian", "area": "yes"})  # walked along its outline
    assert rules.modes({"highway": "pedestrian", "area": "yes"}) == (False, True, rules.BIKE_PUSH)
    assert not rules.is_routable({"highway": "service", "area": "yes"})
    assert not rules.is_routable({"highway": "proposed"})


def test_limited_access():
    from osm2network import rules as R
    assert R.is_limited_access({"highway": "motorway"})
    assert R.is_limited_access({"highway": "motorway_link"})
    assert R.is_limited_access({"highway": "trunk", "motorroad": "yes"})
    assert not R.is_limited_access({"highway": "trunk"})


def test_urban_factor_only_on_untagged_roads():
    # Valhalla urban speed over default speed per class (speed_assigner.h, graph.lua)
    assert rules.car_speed({"highway": "primary"}, urban=True) == round(65 * 57 / 75, 2)
    assert rules.car_speed({"highway": "primary", "maxspeed": "60"}, urban=True) == rules.car_speed(
        {"highway": "primary", "maxspeed": "60"})
    assert rules.car_speed({"highway": "motorway_link"}, urban=True) == round(45 * 0.8 / 0.85, 2)
    # links of lower classes, living streets and slow service roads keep their speed
    for t in ({"highway": "secondary_link"}, {"highway": "living_street"},
              {"highway": "service", "service": "parking_aisle"}):
        assert rules.car_speed(t, urban=True) == rules.car_speed(t)
    # the roundabout cap applies after the urban factor
    assert rules.car_speed({"highway": "primary", "junction": "roundabout"}, urban=True) == 25


def test_country_zone_codes():
    from osm2network import rules as R
    assert round(R.parse_maxspeed("GB:nsl_single"), 1) == 96.6   # 60 mph
    assert round(R.parse_maxspeed("GB:nsl_dual"), 1) == 112.7    # 70 mph
    assert R.parse_maxspeed("DE:rural") == 100 and R.parse_maxspeed("FR:rural") == 80
    # maxspeed=national with the zone in maxspeed:type (common in the United Kingdom)
    assert round(R.maxspeed({"maxspeed": "national", "maxspeed:type": "GB:nsl_single"}), 1) == 96.6
    assert R.maxspeed({"source:maxspeed": "DE:urban"}) == 50
