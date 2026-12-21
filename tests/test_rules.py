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
    assert rules.parse_maxspeed("ZZ:motorway") == 130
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
    # Generic uses OSRM class defaults and 0.8 x maxspeed (speed_reduction), none 140
    assert rules.car_speed({"highway": "primary"}) == 65
    assert rules.car_speed({"highway": "primary", "maxspeed": "50"}) == 40
    assert rules.car_speed({"highway": "motorway", "maxspeed": "120"}) == 96
    assert rules.car_speed({"highway": "trunk", "maxspeed": "100"}) == 80
    assert rules.car_speed({"highway": "primary", "maxspeed": "140"}) == 112
    assert rules.car_speed({"highway": "motorway", "maxspeed": "none"}) == 112
    assert rules.car_speed({"highway": "primary", "maxspeed:forward": "60", "maxspeed:backward": "50"}) == 40
    assert rules.car_speed({"highway": "service", "service": "parking_aisle"}) == 7.5
    assert rules.car_speed({"highway": "living_street", "maxspeed": "5"}) == 4
    assert rules.car_speed({"highway": "service", "service": "driveway", "maxspeed": "5"}) == 2
    # OSRM has no roundabout rule
    assert rules.car_speed({"highway": "primary", "junction": "roundabout"}) == 65
    assert rules.car_speed({"highway": "footway"}) == 0


def test_saudi_profile():
    # OpenStreetMapSpeeds SA table, by area class, as Valhalla assigns it; maxspeed is not used
    sa = "Saudi Arabia"
    assert rules.car_speed({"highway": "primary"}, sa) == 66                       # rural
    assert rules.car_speed({"highway": "primary"}, sa, area="suburban") == 44
    assert rules.car_speed({"highway": "primary"}, sa, area="urban") == 30
    assert rules.car_speed({"highway": "primary", "maxspeed": "80"}, sa, area="urban") == 30
    assert rules.car_speed({"highway": "trunk", "maxspeed": "SA:rural"}, sa) == 85
    assert rules.car_speed({"highway": "residential", "maxspeed": "90"}, sa) == 17
    assert rules.car_speed({"highway": "motorway"}, sa) == 113
    assert rules.car_speed({"highway": "living_street"}, sa, area="urban") == 16   # a residential road
    assert rules.car_speed({"highway": "primary", "junction": "roundabout"}, sa, area="urban") == 25
    assert rules.car_speed({"highway": "motorway_link"}, sa, area="urban") == 56   # turning link
    assert rules.car_speed({"highway": "motorway_link", "destination": "Dammam"}, sa, area="urban") == 62
    assert rules.car_speed({"highway": "service", "service": "parking_aisle"}, sa, area="urban") == 16
    # a null in the SA table falls back to the world table
    assert rules.car_speed({"highway": "service", "service": "driveway"}, sa, area="urban") == 11
    assert rules.car_speed({"highway": "primary", "surface": "sand"}, sa) == 20
    assert rules.car_speed({"highway": "primary"}, "unknown profile") == 65
    assert rules.area(sa, 5) == "rural" and rules.area(sa, 6) == "suburban" and rules.area(sa, 11) == "urban"
    assert rules.area("Generic", 8) == "rural" and rules.area("Generic", 9) == "urban"
    for profile in rules.SPEED_PROFILES:
        for area in ("rural", "suburban", "urban"):
            assert all(rules.car_speed({"highway": h}, profile, area=area) > 0 for h in rules.OSRM_SPEEDS)
    for t in rules.MEASURED_SPEEDS.values():
        for div in ("rural", "suburban", "urban"):
            assert len(t[div]["way"]) == 8 and len(t[div]["roundabout"]) == 8
            assert len(t[div]["link_exiting"]) == 5 and len(t[div]["link_turning"]) == 5
    assert set(rules.VALHALLA_CLASS) == set(rules.OSRM_SPEEDS)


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
    assert rules.car_speed({"highway": "primary"}, area="urban") == round(65 * 57 / 75, 2)
    assert rules.car_speed({"highway": "primary", "maxspeed": "60"}, area="urban") == rules.car_speed(
        {"highway": "primary", "maxspeed": "60"})
    assert rules.car_speed({"highway": "motorway_link"}, area="urban") == round(45 * 0.8 / 0.85, 2)
    # links of lower classes, living streets and slow service roads keep their speed
    for t in ({"highway": "secondary_link"}, {"highway": "living_street"},
              {"highway": "service", "service": "parking_aisle"}):
        assert rules.car_speed(t, area="urban") == rules.car_speed(t)


def test_country_zone_codes():
    from osm2network import rules as R
    assert round(R.parse_maxspeed("GB:nsl_single"), 1) == 96.6   # 60 mph
    assert round(R.parse_maxspeed("GB:nsl_dual"), 1) == 112.7    # 70 mph
    assert R.parse_maxspeed("DE:rural") == 100 and R.parse_maxspeed("FR:rural") == 80
    # maxspeed=national with the zone in maxspeed:type (common in the United Kingdom)
    assert round(R.maxspeed({"maxspeed": "national", "maxspeed:type": "GB:nsl_single"}), 1) == 96.6
    assert R.maxspeed({"source:maxspeed": "DE:urban"}) == 50
