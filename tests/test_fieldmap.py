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
