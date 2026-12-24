"""Template builder against a template exported by ArcGIS Pro 3.7.

tests/data/base_template_pro37.xml was written by
arcpy.na.CreateTemplateFromNetworkDataset for a plain network (Length only)
on the Monaco roads. To refresh it for a new Pro version, run Import OSM Roads,
then arcpy.na.CreateNetworkDataset(<feature dataset>, "Plain_ND", ["Roads"],
"NO_ELEVATION") and arcpy.na.CreateTemplateFromNetworkDataset on it.
"""
import json
import os
import xml.etree.ElementTree as ET

import pytest

from osm2network import template as T

BASE = os.path.join(os.path.dirname(__file__), "data", "base_template_pro37.xml")


@pytest.fixture(scope="module")
def built():
    with open(BASE, encoding="utf-8-sig") as f:
        base = f.read()
    return ET.fromstring(T.build(base, "Roads"))


def names(root, tag):
    return [e.findtext("Name") for e in root.iter(tag)]


def test_output_is_well_formed_and_keeps_length(built):
    attrs = names(built, "EvaluatedNetworkAttribute")
    assert attrs[0] == "Length"


def test_costs_and_restrictions(built):
    attrs = {e.findtext("Name"): e for e in built.iter("EvaluatedNetworkAttribute")}
    for cost in ("DriveTime", "WalkTime", "BikeTime"):
        assert attrs[cost].findtext("UsageType") == "esriNAUTCost"
        assert attrs[cost].findtext("Units") == "Minutes"
    for r in T.RESTR:
        assert attrs[r[0]].findtext("UsageType") == "esriNAUTRestriction"
    # Pro: a time-based impedance must be the travel mode's time attribute (ERROR 030168)
    driving = json.loads(T.MODES[0])
    assert driving["impedanceAttributeName"] == driving["timeAttributeName"] == "DriveTime"
    assert [json.loads(m)["useHierarchy"] for m in T.MODES] == [False, False, False, False, False, True]
    for mode in map(json.loads, T.MODES):
        imp, time = mode["impedanceAttributeName"], mode["timeAttributeName"]
        assert imp == time or attrs[imp].findtext("Units") not in ("Seconds", "Minutes", "Hours", "Days")
    ids = [int(e.findtext("ID")) for e in attrs.values()]
    assert len(ids) == len(set(ids))


def test_every_attribute_has_source_assignments(built):
    assigned = {}
    for a in built.iter("NetworkAssignment"):
        if a.findtext("IsDefault") == "false":
            assert a.findtext("NetworkSourceName") == "Roads"
            assigned.setdefault(a.findtext("NetworkAttributeName"), set()).add(a.findtext("NetworkEdgeDirection"))
    both = {"esriNEDAlongDigitized", "esriNEDAgainstDigitized"}
    for name in ["Length", "DriveTime", "WalkTime", "BikeTime"] + [r[0] for r in T.RESTR]:
        assert assigned[name] == both, name


def test_travel_modes(built):
    props = {}
    for p in built.find("Properties").iter("PropertySetProperty"):
        props[p.findtext("Key")] = p.find("Value")
    assert props["TravelModeCount"].text == "6"
    assert props["DefaultTravelModeName"].text == "Driving"
    modes = [json.loads(props["TravelMode%d" % k].text) for k in range(6)]
    assert [m["name"] for m in modes] == ["Driving", "Walking", "Cycling", "Driving Distance",
                                          "Driving Avoiding Highways", "Driving With Hierarchy"]
    attrs = set(names(built, "EvaluatedNetworkAttribute"))
    for m in modes:
        assert m["impedanceAttributeName"] in attrs
        assert m["timeAttributeName"] in attrs
        assert set(m["restrictionAttributeNames"]) <= attrs
        usage = {p["attributeName"]: p["value"] for p in m["attributeParameterValues"]}
        for r in m["restrictionAttributeNames"]:
            want = 2 if r == "Driving: Avoid Limited Access Roads" else 5
            assert usage[r] == (want if "Avoid" in r else -1), r
    assert modes[3]["impedanceAttributeName"] == "Length"
    # alternatives: same time cost as Driving, one avoids motorways, one uses the hierarchy
    assert "Driving: Avoid Limited Access Roads" in modes[4]["restrictionAttributeNames"]
    assert "Driving: Avoid Limited Access Roads" not in modes[0]["restrictionAttributeNames"]
    assert modes[4]["impedanceAttributeName"] == modes[5]["impedanceAttributeName"] == "DriveTime"
    assert (modes[4]["useHierarchy"], modes[5]["useHierarchy"]) == (False, True)
    assert modes[3]["timeAttributeName"] == "DriveTime"


def test_private_roads_are_avoided(built):
    attrs = {a.findtext("Name"): a for a in built.iter("EvaluatedNetworkAttribute")}
    for mode in ("Driving", "Walking", "Cycling"):
        a = attrs[mode + ": Avoid Private Roads"]
        assert a.findtext("UsageType") == "esriNAUTRestriction"
        assert a.find(".//NetworkAttributeParameter/DefaultValue").text == "5"


def test_unexpected_layout_is_reported():
    with pytest.raises(ValueError):
        T.build("<DENetworkDataset><Name>x</Name></DENetworkDataset>")


def build_xml(time_zone):
    with open(BASE, encoding="utf-8-sig") as f:
        return ET.fromstring(T.build(f.read(), "Roads", time_zone=time_zone))


def test_directions_are_configured(built):
    nd = built.find("NetworkDirections")
    assert nd is not None
    assert nd.findtext("LengthAttributeName") == "Length"
    assert nd.findtext("TimeAttributeName") == "DriveTime"
    assert nd.findtext("RoadClassAttributeName") == "RoadClass"
    fields = built.find("EdgeFeatureSources/EdgeFeatureSource/NetworkSourceDirections/StreetNameFields")
    assert [f.findtext("FullNameFieldName") for f in fields] == ["name_ar", "name_en", "ref"]
    assert [f.findtext("Priority") for f in fields] == ["1", "2", "3"]
    assert [f.findtext("LanguageFieldName") for f in fields] == ["lang_ar", "lang_en", ""]


def test_road_class_and_hierarchy(built):
    attrs = {e.findtext("Name"): e for e in built.iter("EvaluatedNetworkAttribute")}
    assert attrs["RoadClass"].findtext("UsageType") == "esriNAUTDescriptor"
    assert attrs["Hierarchy"].findtext("UsageType") == "esriNAUTHierarchy"
    assert built.findtext("HierarchyAttributeName") == "Hierarchy"
    assert [int(v.text) for v in built.find("HierarchyMaxValues")] == list(T.HIERARCHY_MAX_VALUES)
    assert "TimeZoneID" not in attrs
    assert built.find("TimeZoneAttributeName") is None


def _run_prelogic(prelogic, func, *values):
    scope = {}
    exec(prelogic, scope)
    return scope[func](*values)


@pytest.mark.parametrize("highway,road_class,level", [
    ("motorway", 2, 1), ("trunk_link", 3, 1), ("primary", 6, 2), ("secondary_link", 3, 2),
    ("residential", 1, 3), ("footway", 1, 3), ("ferry", 4, 3), (None, 1, 3)])
def test_road_class_and_level_expressions(highway, road_class, level):
    assert _run_prelogic(T.ROAD_CLASS_PRELOGIC, "road_class", highway, 0) == road_class
    assert _run_prelogic(T.ROAD_CLASS_PRELOGIC, "road_class", highway, 1) == 5  # roundabout
    assert _run_prelogic(T.HIERARCHY_PRELOGIC, "level", highway) == level


def test_time_zone_attribute():
    root = build_xml(True)
    attrs = {e.findtext("Name"): e for e in root.iter("EvaluatedNetworkAttribute")}
    assert attrs["TimeZoneID"].findtext("UsageType") == "esriNAUTDescriptor"
    assert root.findtext("TimeZoneAttributeName") == "TimeZoneID"
    assert root.findtext("TimeZoneTableName") == "TimeZones"
    values = [a.find(".//PropertySetProperty[Key='ConstantValue']/Value").text
              for a in root.iter("NetworkAssignment")
              if a.findtext("NetworkAttributeName") == "TimeZoneID" and a.findtext("IsDefault") == "false"]
    assert values == ["1", "1"]
    ids = [int(e.findtext("ID")) for e in attrs.values()]
    assert len(ids) == len(set(ids))


def test_barrier_and_turn_sources_get_restrictions():
    with open(BASE, encoding="utf-8-sig") as f:
        root = ET.fromstring(T.build(f.read(), "Roads", junction_source="Roads_Barriers", turn_source="Roads_Turns"))
    got = {}
    for a in root.iter("NetworkAssignment"):
        src = a.findtext("NetworkSourceName")
        if src in ("Roads_Barriers", "Roads_Turns"):
            assert a.findtext("NetworkEdgeDirection") == "esriNEDNone"
            expr = a.find(".//PropertySetProperty[Key='Expression']/Value").text
            got[(src, a.findtext("NetworkAttributeName"))] = expr
    assert got == {
        ("Roads_Barriers", "Driving: Not Allowed"): "!car_ok! != 1",
        ("Roads_Barriers", "Walking: Not Allowed"): "!foot_ok! != 1",
        ("Roads_Barriers", "Cycling: Not Allowed"): "!bike_ok! != 1",
        ("Roads_Barriers", "Driving: Avoid Private Roads"): "v(!car_prv!) == 1",
        ("Roads_Barriers", "Walking: Avoid Private Roads"): "v(!foot_prv!) == 1",
        ("Roads_Barriers", "Cycling: Avoid Private Roads"): "v(!bike_prv!) == 1",
        ("Roads_Barriers", "DriveTime"): "v(!delay_s!) / 60.0",
        ("Roads_Turns", "Driving: Not Allowed"): "!car_r! == 1",
        ("Roads_Turns", "Cycling: Not Allowed"): "!bike_r! == 1",
    }


def test_turn_delays_on_drive_time(built):
    turns = [a for a in built.iter("NetworkAssignment")
             if a.findtext("NetworkElementType") == "esriNETTurn" and a.findtext("IsDefault") == "true"]
    by_attr = {a.findtext("NetworkAttributeName"): a for a in turns}
    tc = by_attr["DriveTime"]
    assert tc.findtext("NetworkEvaluatorCLSID") == T.TURN_CATEGORY
    cats = list(tc.iter("NetworkGlobalTurnDelayCategory"))
    assert len(cats) == 20
    expected = {"esriNTACRight": 2, "esriNTACLeft": 7, "esriNTACReverse": 20, "esriNTACStraight": 0}
    assert {c.findtext("AngleCategory") for c in cats} == set(expected)
    for angle in expected:
        pairs = {(cat.findtext("FromRoadCategory"), cat.findtext("ToRoadCategory"))
                 for cat in cats if cat.findtext("AngleCategory") == angle}
        classes = ("esriNRCLocal", "esriNRCSecondary")
        assert pairs == {(a, b) for a in classes for b in classes}
    for cat in cats:
        assert float(cat.findtext("Seconds")) == expected[cat.findtext("AngleCategory")]
    # walking, cycling and distance keep free turns
    for name in ("WalkTime", "BikeTime"):
        assert by_attr[name].findtext("NetworkEvaluatorCLSID") == T.CONST


def test_turn_delays_can_be_turned_off():
    with open(BASE, encoding="utf-8-sig") as f:
        xml = T.build(f.read(), "Roads", turn_delays=False)
    assert T.TURN_CATEGORY not in xml


def test_traffic_off_by_default(built):
    assert built.find("TrafficData") is None
    assert "TravelTime" not in names(built, "EvaluatedNetworkAttribute")


def test_traffic():
    with open(BASE, encoding="utf-8-sig") as f:
        root = ET.fromstring(T.build(f.read(), "Roads", time_zone=True, traffic=True))
    attrs = {e.findtext("Name"): e for e in root.iter("EvaluatedNetworkAttribute")}
    assert attrs["TravelTime"].findtext("TimeAware") == "true"
    assert attrs["DriveTime"].findtext("TimeAware") == "false"
    for name in T.TRAFFIC_FALLBACKS:
        assert attrs[name].findtext("Units") == "Minutes"
    ids = [int(e.findtext("ID")) for e in attrs.values()]
    assert len(ids) == len(set(ids))
    td = root.find("TrafficData")
    assert td.findtext("ProfilesTableName") == T.TRAFFIC_PROFILES_TABLE
    assert td.findtext("JoinTableName") == T.TRAFFIC_JOIN_TABLE
    assert td.findtext("TimeSliceDurationInMinutes") == "60"
    assert (td.findtext("FirstTimeSliceFieldName"), td.findtext("LastTimeSliceFieldName")) == (
        "SpeedFactor_0000", "SpeedFactor_2300")
    assert td.findtext("JoinTableBaseSpeedFieldName") == T.TRAFFIC_BASE_FIELD
    assert td.findtext("JoinTableBaseSpeedUnits") == "KilometersPerHour"
    assert not td.findtext("JoinTableBaseTravelTimeFieldName")
    assert td.findtext("TrafficLengthAttributeName") == "Length"
    assert [s.text for s in td.find("JoinTableProfileIDFieldNames")] == list(T.TRAFFIC_PROFILE_FIELDS)
    # Pro's own order: TrafficData before the time zone elements
    tags = [c.tag for c in root]
    assert tags.index("TrafficData") < tags.index("TimeZoneAttributeName")
    edge = [a for a in root.iter("NetworkAssignment")
            if a.findtext("NetworkAttributeName") == "TravelTime" and a.findtext("IsDefault") == "false"]
    assert {a.findtext("NetworkEdgeDirection") for a in edge} == {"esriNEDAlongDigitized", "esriNEDAgainstDigitized"}
    for a in edge:
        assert a.findtext("NetworkEvaluatorCLSID") == T.TRAFFIC
        props = {p.findtext("Key"): p.findtext("Value") for p in a.iter("PropertySetProperty")}
        assert props["TimeNeutralAttributeName"] == "DriveTime"
        assert props["WeekdayFallbackAttributeName"] == T.TRAFFIC_FALLBACKS[0]
    turn = [a for a in root.iter("NetworkAssignment") if a.findtext("NetworkAttributeName") == "TravelTime"
            and a.findtext("NetworkElementType") == "esriNETTurn"]
    assert turn[0].findtext("NetworkEvaluatorCLSID") == T.TURN_CATEGORY
    modes = {}
    for p in root.iter("PropertySetProperty"):
        if (p.findtext("Key") or "").startswith("TravelMode") and p.findtext("Key") != "TravelModeCount":
            m = json.loads(p.findtext("Value"))
            modes[m["name"]] = m
    assert modes["Driving"]["impedanceAttributeName"] == "TravelTime"
    assert modes["Driving Distance"]["timeAttributeName"] == "TravelTime"
    assert modes["Walking"]["impedanceAttributeName"] == "WalkTime"


def test_traffic_slice_fields():
    assert len(T.traffic_slice_fields()) == 24
    assert T.traffic_slice_fields()[-1] == "SpeedFactor_2300"
    assert T.traffic_slice_fields(5)[-1] == "SpeedFactor_2355"


def test_traffic_times_include_junction_delays():
    with open(BASE, encoding="utf-8-sig") as f:
        root = ET.fromstring(T.build(f.read(), "Roads", traffic=True, junction_source="Roads_Barriers"))
    got = {a.findtext("NetworkAttributeName") for a in root.iter("NetworkAssignment")
           if a.findtext("NetworkSourceName") == "Roads_Barriers"
           and a.findtext("NetworkEvaluatorCLSID") == T.FS}
    assert {"DriveTime", "TravelTime", *T.TRAFFIC_FALLBACKS} <= got
    modes = [json.loads(p.findtext("Value")) for p in root.iter("PropertySetProperty")
             if (p.findtext("Key") or "").startswith("TravelMode") and p.findtext("Key") != "TravelModeCount"]
    assert {m["name"]: m["useHierarchy"] for m in modes}["Driving"] is False


def test_left_hand_traffic_mirrors_turn_delays():
    right = {(d[0], d[1], d[2], d[3]): d[4] for d in T.turn_delays_for("Right")}
    left = {(d[0], d[1], d[2], d[3]): d[4] for d in T.turn_delays_for("Left")}
    for (angle, frm, to, cross), sec in right.items():
        mirrored = {"Right": "Left", "Left": "Right"}.get(angle, angle)
        assert left[(mirrored, frm, to, cross)] == sec
    # the turn across oncoming traffic costs more: left where traffic keeps right, right where it keeps left
    assert right[("Left", "Local", "Local", "Any")] > right[("Right", "Local", "Local", "Any")]
    assert left[("Right", "Local", "Local", "Any")] > left[("Left", "Local", "Local", "Any")]
    with pytest.raises(ValueError):
        T.turn_delays_for("Middle")


@pytest.mark.parametrize("traffic", [False, True])
def test_driving_side_in_generated_turn_evaluators(traffic):
    with open(BASE, encoding="utf-8-sig") as f:
        base = f.read()
    options = {"time_zone": True, "traffic": traffic}
    assert T.build(base, "Roads", **options) == T.build(base, "Roads", driving_side="Right", **options)
    for side in ("Right", "Left"):
        root = ET.fromstring(T.build(base, "Roads", driving_side=side, **options))
        costs = {a.findtext("NetworkAttributeName"): a for a in root.iter("NetworkAssignment")
                 if a.findtext("NetworkEvaluatorCLSID") == T.TURN_CATEGORY}
        assert set(costs) == ({"DriveTime", "TravelTime"} if traffic else {"DriveTime"})
        for cost in costs.values():
            rows = list(cost.iter("NetworkGlobalTurnDelayCategory"))
            actual = {(r.findtext("AngleCategory"), r.findtext("FromRoadCategory"),
                       r.findtext("ToRoadCategory"), r.findtext("CrossRoadCategory")):
                      float(r.findtext("Seconds")) for r in rows}
            assert len(actual) == len(rows) == 20
            for angle, frm, to, cross, seconds in T.TURN_DELAYS:
                if side == "Left":
                    angle = {"Left": "Right", "Right": "Left"}.get(angle, angle)
                key = ("esriNTAC" + angle, "esriNRC" + frm, "esriNRC" + to, "esriNRC" + cross)
                assert actual[key] == seconds


@pytest.mark.parametrize("traffic", (False, True))
def test_upgrade_routing_assigns_only_stock_costs_and_modes(traffic):
    with open(BASE, encoding="utf-8-sig") as f:
        base = f.read()
    xml = T.build(base, "Roads", junction_source="Controls", traffic=traffic)
    # The single-source sample exports only a system junction. Add one point source.
    xml = xml.replace("</DENetworkDataset>", "<JunctionFeatureSource><ElevationFieldName></ElevationFieldName>"
                      "</JunctionFeatureSource></DENetworkDataset>")
    result = T.upgrade_routing(xml, "Roads", "Controls", traffic)
    assert T.upgrade_routing(result, "Roads", "Controls", traffic) == result
    assert "<NetworkElevationModel>1</NetworkElevationModel>" in result
    assert "<FromElevationFieldName>f_elev</FromElevationFieldName>" in result
    assert "<ToElevationFieldName>t_elev</ToElevationFieldName>" in result
    assert result.count("<ElevationFieldName>elevation</ElevationFieldName>") == 1
    assert result.count("<ElevationFieldName></ElevationFieldName>") == 1
    assert all(result.count(f"v(!{d}_delay!) / 60.0") == (3 if traffic else 1) for d in ("ft", "tf"))
    assert result.count("v(!junction_s!) / 60.0") == (4 if traffic else 1)
    assert "!delay_s!" not in result
    modes = [json.loads(p.findtext("Value")) for p in ET.fromstring(result).find("Properties").iter("PropertySetProperty")
             if p.findtext("Key").startswith("TravelMode") and p.findtext("Key") != "TravelModeCount"]
    assert len(modes) == 9
    for strict in T.strict_modes(traffic):
        assert strict in modes
        normal = strict["name"].removesuffix(" Strict")
        prior = next(m for m in modes if m["name"] == normal)
        assert prior["restrictionAttributeNames"] == strict["restrictionAttributeNames"]
        changes = [(a["attributeName"], b["value"]) for a, b in
                   zip(prior["attributeParameterValues"], strict["attributeParameterValues"]) if a != b]
        assert changes == [(normal + ": Avoid Private Roads", -1)]
    horizontal = T.upgrade_routing(xml, "Roads", "Controls", traffic, False)
    assert "<NetworkElevationModel>0</NetworkElevationModel>" in horizontal and "Driving Strict" in horizontal
    for custom in (xml.replace("v(!car_prv!) == 1", "False", 1),
                   xml.replace("!car_ok! != 1", "False", 1),
                   xml.replace("!car_prv! == 1", "False", 1),
                   xml.replace("v(!car_min!)", "v(!custom!)", 1),
                   xml.replace("<NetworkElevationModel>0", "<NetworkElevationModel>2"),
                   result.replace('Driving Strict', 'Walking Strict')):
        with pytest.raises(ValueError):
            T.upgrade_routing(custom, "Roads", "Controls", traffic)


def test_signposts_are_optional_and_can_be_changed(built):
    with open(BASE, encoding="utf-8-sig") as f:
        base = f.read()
    plain = T.build(base, "Roads")
    assert "Signpost" not in plain and T.signpost_sources(plain) is None
    names = ("Roads_Signposts", "Roads_Signposts_Streets")
    signed = T.build(base, "Roads", signposts=names)
    root = ET.fromstring(signed).find("NetworkDirections")
    assert (root.findtext("SignpostFeatureClassName"), root.findtext("SignpostStreetsTableName")) == names
    assert T.signpost_sources(signed) == names
    assert T.set_signposts(plain, names) == T.set_signposts(signed, names) == signed
    assert T.set_signposts(signed, None) == plain
    # an export can hold empty elements
    empty = plain.replace("<AttributeMappings", "<SignpostFeatureClassName></SignpostFeatureClassName>"
                          "<SignpostStreetsTableName/><AttributeMappings", 1)
    assert T.signpost_sources(empty) is None and T.set_signposts(empty, names) == signed
