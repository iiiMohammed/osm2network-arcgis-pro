"""Field and value mapping of user layers (osm2network/fieldmap.py)."""
from osm2network import fieldmap as F

ROWS = [
    {"OBJECTID": 1, "NAME_AR": "شارع الأمير", "ROAD_CLASS": "Arterial", "ONE_WAY": "FT", "SPEED": 60.0, "BRIDGE": 0},
    {"OBJECTID": 2, "NAME_AR": None, "ROAD_CLASS": "Local", "ONE_WAY": "TF", "SPEED": 0, "BRIDGE": 1},
    {"OBJECTID": 3, "NAME_AR": "x", "ROAD_CLASS": "Type 7", "ONE_WAY": "N", "SPEED": None, "BRIDGE": None},
]


def test_suggests_fields_and_values():
    m = F.suggest(ROWS)
    assert m["fields"] == {"name:ar": "NAME_AR", "highway": "ROAD_CLASS", "oneway": "ONE_WAY", "maxspeed": "SPEED",
                           "bridge": "BRIDGE"}
    assert m["values"]["highway"] == {"Arterial": "primary", "Local": "residential", "Type 7": None}
    assert m["values"]["oneway"] == {"FT": "yes", "N": None, "TF": "-1"}


def test_tags_of_a_feature():
    m = F.suggest(ROWS)
    assert F.tags(ROWS[0], m) == {"name:ar": "شارع الأمير", "name": "شارع الأمير", "highway": "primary",
                                  "oneway": "yes", "maxspeed": "60", "bridge": "no"}
    assert F.tags(ROWS[1], m) == {"highway": "residential", "oneway": "-1", "bridge": "yes"}


def test_values_without_a_mapping_are_reported():
    got = F.check(ROWS, F.suggest(ROWS))
    assert sorted(got) == [("highway", "ROAD_CLASS", "Type 7", 1), ("maxspeed", "SPEED", "0", 1),
                           ("oneway", "ONE_WAY", "N", 1)]


def test_arabic_field_names_and_crossings():
    rows = [{"اسم الشارع": "أ", "نوع الطريق": "خط مشاة", "السرعة": "50"}]
    m = F.suggest(rows)
    assert m["fields"] == {"name:ar": "اسم الشارع", "highway": "نوع الطريق", "maxspeed": "السرعة"}
    assert F.tags(rows[0], m) == {"name": "أ", "name:ar": "أ", "highway": "footway", "footway": "crossing",
                                  "maxspeed": "50"}


def test_a_layer_without_a_class_field():
    rows = [{"NAME": "A"}]
    m = F.suggest(rows)
    assert F.check(rows, m)[0][0] == "highway"
    assert F.tags(rows[0], m, "residential") == {"name": "A", "highway": "residential"}


def test_a_footbridge_class_is_a_bridge():
    rows = [{"CLASS": "Footbridge"}, {"CLASS": "جسر مشاة"}]
    m = F.suggest(rows)
    assert [F.tags(r, m) for r in rows] == [{"highway": "footway", "bridge": "yes"}] * 2


def test_fields_are_found_from_their_words_and_values():
    rows = [{"OBJECTID": k, "RoadNo": "R%06d" % k, "STR_NAME_A": "شارع الملك", "STR_NAME_E": "King St", "CITY_NAME": "X",
             "Street_Classification": ["Primary Road", "02 - Local street", "طريق رئيسي", "Other"][k % 4],
             "Traffic_Direction": "", "SpeedLimit": None} for k in range(120)]
    got = F.suggest(rows)
    assert got["fields"] == {"name:ar": "STR_NAME_A", "name:en": "STR_NAME_E", "highway": "Street_Classification"}
    assert got["values"]["highway"] == {"Primary Road": "primary", "02 - Local street": "residential",
                                         "طريق رئيسي": "primary", "Other": None}


def test_field_names_written_as_one_word():
    rows = [{"STREETCLASSIFICATION": ["طريق ثانوي", "شوارع محلية", "7"][k % 3], "TRAFFICDIRECTIONTYPE": "FT TF B".split()[k % 3],
             "SURFACETYPE": "asphalt", "DIRECTIONDEGREES": str(k * 9)} for k in range(30)]
    got = F.suggest(rows)
    assert got["fields"] == {"highway": "STREETCLASSIFICATION", "oneway": "TRAFFICDIRECTIONTYPE"}
    assert got["values"]["highway"] == {"طريق ثانوي": "secondary", "شوارع محلية": "residential", "7": None}


def test_codes_are_read_from_their_descriptions():
    rows = [{"ROADCLASSTYPE": k % 3, "TRAFFICDIRECTION": 1 + k % 2} for k in range(12)]
    labels = {"ROADCLASSTYPE": {0: "طريق رئيسي", 1: "Local street", 2: "غير معروف"},
              "TRAFFICDIRECTION": {1: "اتجاه واحد", 2: "اتجاهين"}}
    got = F.suggest(rows, labels)
    assert got["values"] == {"highway": {"0": "primary", "1": "residential", "2": None}, "oneway": {"1": "yes", "2": "no"}}
    assert F.tags(rows[1], got) == {"highway": "residential", "oneway": "no"}
    text = [{"TRAFFICDIRECTION": v} for v in ("اتجاه واحد", "اتجاهين")]
    assert F.suggest(text)["values"]["oneway"] == {"اتجاه واحد": "yes", "اتجاهين": "no"}


def test_the_street_name_among_other_name_fields():
    """Field names of the Dutch national road file (NWB)."""
    rows = [{"gmeNaam": "Amsterdam", "sttNaam": "Straat %d" % (k % 30), "geobronNm": ["BGT", "BRT", "photo"][k % 3],
             "admrichtng": "H" if k % 9 == 0 else "", "rijrichtng": "HTB"[k % 3]} for k in range(90)]
    got = F.suggest(rows)
    assert got["fields"] == {"name": "sttNaam", "oneway": "rijrichtng"}
    assert got["values"]["oneway"] == {"H": "yes", "T": "-1", "B": "no"}


def test_a_driving_speed_is_not_a_speed_limit():
    rows = [{"SPEEDLIMIT": 60, "AVG_SPEED": 41.5, "NAME": "A"}, {"SPEEDLIMIT": 60, "AVG_SPEED": 0, "NAME": "B"}]
    m = F.suggest(rows)
    assert m["fields"] == {"name": "NAME", "maxspeed": "SPEEDLIMIT", "average_speed": "AVG_SPEED"}
    assert F.tags(rows[0], m) == {"name": "A", "maxspeed": "60", F.rules.SPEED_TAG: "41.5"}
    assert F.rules.SPEED_TAG not in F.tags(rows[1], m)
    assert ("average_speed", "AVG_SPEED", "0", 1) in F.check(rows, m)
    assert F.suggest([{"TrafficSpeedMeasured": 40}])["fields"] == {"average_speed": "TrafficSpeedMeasured"}
    assert F.suggest([{"SPEED": 40}])["fields"] == {"maxspeed": "SPEED"}


def test_plausible_driving_speeds():
    assert [F.rules.given_speed(v) for v in ("45", "45,5", "30 mph", "0", "999", "nan", "fast", None)] == [
        45, 45.5, 48.28, None, None, None, None, None]


def test_a_speed_field_with_codes_for_classes_is_not_proposed():
    rows = [{"SPEED": 1}, {"SPEED": 2}]
    assert "maxspeed" not in F.suggest(rows, {"SPEED": {1: "Slow", 2: "60 km/h"}})["fields"]
    rows = [{"SPEED": 60}, {"SPEED": 80}]
    assert F.suggest(rows, {"SPEED": {60: "60 km/h", 80: "80"}})["fields"] == {"maxspeed": "SPEED"}


def test_a_layer_of_footbridges_or_crossings_needs_no_class_field():
    mapping = {"fields": {}, "values": {}}
    assert F.tags({}, mapping, "footbridge") == {"highway": "footway", "bridge": "yes"}
    assert F.tags({}, mapping, "crossing") == {"highway": "footway", "footway": "crossing"}
