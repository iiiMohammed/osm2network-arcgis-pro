"""The XML upgrade is limited to the two known RoadClass scripts."""
from xml.sax.saxutils import escape

import pytest

from osm2network import template as T


def definition(script):
    assignments = [T.source_assign("RoadClass", "esriNED" + direction, "road_class(!highway!, !roundabout!)", script)
                   for direction in ("AlongDigitized", "AgainstDigitized")]
    custom = T.source_assign("Custom", "esriNEDAlongDigitized", "custom()", "def custom(): return 1")
    return "<NetworkAssignments>" + "".join(assignments) + custom + "</NetworkAssignments>"


def test_legacy_evaluator_is_upgraded_in_both_directions_only():
    legacy = T.ROAD_CLASS_PRELOGIC.replace("    if h == 'ferry':\n        return 4\n", "")
    original = definition(legacy)
    # Pro entity-escapes apostrophes and may export Windows line endings.
    original = original.replace(escape(legacy), escape(legacy, {"'": "&apos;"}).replace("\n", "&#xD;\n"))
    upgraded = T.upgrade_road_class(original, "roads")
    assert upgraded == definition(T.ROAD_CLASS_PRELOGIC)
    assert T.upgrade_road_class(upgraded, "roads") == upgraded


@pytest.mark.parametrize("script", ["", "def road_class(h, r): return 6"])
def test_custom_road_class_never_overwritten(script):
    with pytest.raises(ValueError, match="Custom RoadClass"):
        T.upgrade_road_class(definition(script), "roads")


def test_missing_direction_fails_closed():
    with pytest.raises(ValueError, match="Both"):
        T.upgrade_road_class(definition(T.ROAD_CLASS_PRELOGIC).replace("AgainstDigitized", "AlongDigitized"), "roads")


def sources(extra=""):
    return ("<Data xmlns:xsi='http://www.w3.org/2001/XMLSchema-instance'>"
            "<EdgeFeatureSources><EdgeFeatureSource><Name>Roads</Name></EdgeFeatureSource></EdgeFeatureSources>"
            "<JunctionFeatureSources><JunctionFeatureSource><Name>Roads_Barriers</Name></JunctionFeatureSource>"
            "</JunctionFeatureSources><TurnFeatureSources><TurnFeatureSource><Name>Roads_Turns</Name>"
            "</TurnFeatureSource></TurnFeatureSources>" + extra + "</Data>")


def test_unrelated_classes_or_traffic_tables_are_not_upgrade_targets():
    names = ["Roads", "Roads_Barriers", "Roads_Turns"]
    xml = sources("<TimeZoneTableName>TimeZones</TimeZoneTableName>" + T.traffic_data())
    assert T.upgrade_sources(xml, names) == (True, True)
    assert T.upgrade_sources(sources(), names) == (False, False)
    for old in names + [T.TIME_ZONE_TABLE, T.TRAFFIC_JOIN_TABLE, T.TRAFFIC_PROFILES_TABLE]:
        with pytest.raises(ValueError):
            T.upgrade_sources(xml.replace(old, "Unrelated"), names)


def test_duplicate_or_unrelated_road_class_sources_are_rejected():
    xml = definition(T.ROAD_CLASS_PRELOGIC)
    with pytest.raises(ValueError, match="Both"):
        T.upgrade_road_class(xml + xml, "roads")
    with pytest.raises(ValueError, match="Custom"):
        T.upgrade_road_class(xml, "another")
