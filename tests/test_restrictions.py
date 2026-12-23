"""Exercise the same relation in the import and the quality report."""
from xml.etree import ElementTree as ET

import pytest

from osm2network import edges as E
from osm2network import quality as Q
from osm2network import restrictions as R


def _file(tmp_path, relations, way_tags=None, binary=False):
    # Roads 11, 12 approach from west, south; 13, 14 leave east, north.
    root = ET.Element("osm", version="0.6")
    for i, (x, y) in enumerate([(0, 0), (-1, 0), (0, -1), (1, 0), (0, 1)], 1):
        ET.SubElement(root, "node", id=str(i), lon=str(46 + x / 100), lat=str(24 + y / 100))
    for wid, ends in enumerate([(2, 1), (3, 1), (1, 4), (1, 5)], 11):
        way = ET.SubElement(root, "way", id=str(wid))
        for n in ends:
            ET.SubElement(way, "nd", ref=str(n))
        ET.SubElement(way, "tag", k="highway", v="residential")
        for k, v in (way_tags or {}).get(wid, {}).items():
            ET.SubElement(way, "tag", k=k, v=v)
    for rid, (tags, frm, to) in enumerate(relations, 100):
        relation = ET.SubElement(root, "relation", id=str(rid))
        for w in frm:
            ET.SubElement(relation, "member", type="way", ref=str(w), role="from")
        ET.SubElement(relation, "member", type="node", ref="1", role="via")
        for w in to:
            ET.SubElement(relation, "member", type="way", ref=str(w), role="to")
        ET.SubElement(relation, "tag", k="type", v="restriction")
        for k, v in tags.items():
            ET.SubElement(relation, "tag", k=k, v=v)
    xml = str(tmp_path / "junction.osm")
    ET.ElementTree(root).write(xml)
    if not binary:
        return xml
    osmium = pytest.importorskip("osmium")
    pbf = xml + ".pbf"
    with osmium.SimpleWriter(pbf) as writer:
        for obj in osmium.FileProcessor(xml):
            writer.add(obj)
    return pbf


def _check(path):
    ways, *nodes = E.read_osm(path)
    audit = []
    _, pairs = E.read_extras(path, ways, audit=audit)
    turns = E.build_turns(E.build_edges(ways, *nodes), pairs, strict=True, audit=audit)
    edges, tags = Q.build(path)
    report, issues = Q.analyze(edges, tags, restrictions=Q.read_restrictions(path), trip_pairs=0, snapshot="fixture")
    out = report["restrictions"]
    assert out["audit"] == [dict(row, snapshot="fixture") for row in audit]
    assert all(row["proof"] == "prebuild" for row in audit)
    assert out["generated_turns"] == len(turns)
    return turns, out, issues


@pytest.mark.parametrize("binary", [False, True], ids=["XML", "PBF"])
@pytest.mark.parametrize("value,frm,to,movements", [
    ("no_entry", [11, 12], [13], {"2/11/1/13/4", "3/12/1/13/4"}),
    ("no_exit", [11], [13, 14], {"2/11/1/13/4", "2/11/1/14/5"}),
])
def test_multiple_ways(tmp_path, binary, value, frm, to, movements):
    path = _file(tmp_path, [({"restriction": value, "except": "psv; bicycle"}, frm, to)], binary=binary)
    turns, out, _ = _check(path)
    assert out["total"] == out["via_node"] == out["valid"] == 1
    assert out["status_counts"] == {"generated": 2, "not_applicable": 2}
    assert len(turns) == 2 and all(t.values == (100, value, 1, 0) for t in turns)
    assert {r["movement_id"] for r in out["audit"] if r["mode"] == "car"} == movements
    assert {r["reason"] for r in out["audit"] if r["mode"] == "bike"} == {"except"}


@pytest.mark.parametrize("value,frm,to,movement", [
    ("no_entry", [11, 99], [13], "2/11/1/13/4"),
    ("no_exit", [11], [99, 14], "2/11/1/14/5"),
])
def test_missing_approach_or_exit_leaves_the_others(tmp_path, value, frm, to, movement):
    turns, out, issues = _check(_file(tmp_path, [({"restriction": value}, frm, to)]))
    assert len(turns) == 1
    assert (out["valid"], out["outside"], out["invalid"]) == (1, 0, 0)
    assert out["status_counts"] == {"generated": 2, "outside": 2}
    assert {r["movement_id"] for r in out["audit"] if r["status"] == "generated"} == {movement}
    assert [i["osm_id"] for i in issues if i["issue"] == "restriction_outside"] == [100]


def test_unknown_value_for_another_vehicle_keeps_the_rule(tmp_path):
    turns, out, _ = _check(_file(tmp_path, [
        ({"restriction": "no_straight_on", "restriction:hgv": "none"}, [11], [13]),
        ({"restriction": "no_straight_on", "restriction:bicycle": "none"}, [12], [14]),
        ({"restriction:hgv": "none"}, [11], [14]),
    ]))
    assert [t.values for t in turns] == [(100, "no_straight_on", 1, 1), (101, "no_straight_on", 1, 0)]
    assert (out["valid"], out["invalid"]) == (2, 1)
    assert {r["reason"] for r in out["audit"] if r["relation_id"] == 101 and r["mode"] == "bike"} == {
        "unknown restriction value 'none'"}


def test_bad_members_are_never_partially_expanded(tmp_path):
    turns, out, issues = _check(_file(tmp_path, [
        ({"restriction": "no_entry"}, [99], [13]),
        ({"restriction": "no_exit"}, [11], [13, 13]),
        ({"restriction": "no_entry"}, [11, 12], [13, 14]),
        ({"restriction": "no_exit"}, [11, 12], [13, 14]),
        ({"restriction": "no_left_turn"}, [], [14]),
    ]))
    assert turns == []
    assert (out["total"], out["invalid"], out["outside"]) == (5, 4, 1)
    assert out["status_counts"] == {"outside": 2, "invalid": 8}
    assert {i["osm_id"] for i in issues if i["issue"] == "restriction_invalid"} == {101, 102, 103, 104}
    assert all(r["reason"] and r["movement_id"] is None for r in out["audit"])


@pytest.mark.parametrize("extra", [[("way", 12, "via")], [("node", 2, "via")], [("node", 3, "from")]])
def test_mixed_via_or_nonway_approach(extra):
    members = [("way", 11, "from"), ("way", 13, "to"), ("node", 1, "via"), *extra]
    audit = []
    pairs, counts = R.normalize([(100, {"restriction": "no_entry"}, members)], {11, 12, 13}, audit)
    assert not pairs and counts["invalid"] == 1
    assert audit[0]["via"] == [ref for _, ref, role in members if role == "via"]


@pytest.mark.parametrize("binary", [False, True], ids=["XML", "PBF"])
def test_conditional_only_and_static_duplicates(tmp_path, binary):
    cond = "no_straight_on @ (Mo-Fr 09:00-12:00)"
    turns, out, _ = _check(_file(tmp_path, [
        ({"restriction:conditional": cond}, [12], [14]),
        ({"restriction:motorcar": "no_straight_on", "restriction:bicycle:conditional": cond}, [11], [13]),
        ({"restriction:bicycle": "no_straight_on"}, [11], [13]),
    ], binary=binary))
    assert out["total"] == out["valid"] == 3
    assert out["conditional"] == 2
    assert out["status_counts"] == {"generated": 2, "unsupported": 2, "not_applicable": 4}
    assert [t.values for t in turns] == [(101, "no_straight_on", 1, 1)]
    assert {(r["relation_id"], r["mode"], r["movement_id"]) for r in out["audit"] if r["status"] == "generated"} == {
        (101, "car", "2/11/1/13/4"), (102, "bike", "2/11/1/13/4")
    }


def test_specific_only_and_generic_no_are_distinct(tmp_path):
    tags = {"restriction": "no_straight_on", "restriction:motorcar": "only_straight_on"}
    turns, out, _ = _check(_file(tmp_path, [(tags, [11], [13])]))
    assert len(turns) == 4
    assert {(r["mode"], r["movement_id"]) for r in out["audit"]} == {
        ("car", "2/11/1/11/2"), ("car", "2/11/1/12/3"), ("car", "2/11/1/14/5"), ("bike", "2/11/1/13/4")
    }


@pytest.mark.parametrize("reversed_way", [11, 13])
def test_impossible_only_does_not_close_other_exits(tmp_path, reversed_way):
    # Cars cannot follow the designated path. Bikes can, but cannot exit via 14.
    tags = {reversed_way: {"oneway": "-1", "oneway:bicycle": "no"}, 14: {"bicycle": "no"}}
    turns, out, _ = _check(_file(tmp_path, [({"restriction": "only_straight_on"}, [11], [13])], tags))
    assert out["status_counts"] == {"generated": 2, "untraversable": 1}
    assert all(t.values[2:] == (0, 1) for t in turns)
    assert {r["movement_id"] for r in out["audit"] if r["mode"] == "bike"} == {"2/11/1/11/2", "2/11/1/12/3"}
    assert out["audit"][0]["reason"] == "wrong direction on way %d" % reversed_way


def test_do_not_apply_missing_or_time_limited_rules_as_static(tmp_path):
    turns, out, _ = _check(_file(tmp_path, [
        ({}, [11], [14]),
        ({"restriction": "no_right_turn_on_red"}, [11], [12]),
        ({"restriction:hgv": "no_right_turn"}, [11], [12]),
        ({"restriction": "no_straight_on", "except": "vehicle"}, [11], [13]),
    ]))
    assert turns == []
    assert (out["total"], out["invalid"], out["inapplicable"]) == (4, 2, 2)
    assert {r["reason"] for r in out["audit"] if r["status"] == "not_applicable"} == {
        "except", "no static rule for this mode"
    }


@pytest.mark.parametrize("value,target", [("only_left_turn", 14), ("no_straight_on", 13)])
def test_conflicting_mandatory_movement_does_not_close_the_remaining_exit(tmp_path, value, target):
    turns, out, _ = _check(_file(tmp_path, [
        ({"restriction:motorcar": "only_straight_on"}, [11], [13]),
        ({"restriction": value}, [11], [target]),
    ]))
    assert sum(t.values[2] for t in turns) == 3
    assert {r["movement_id"] for r in out["audit"] if r["mode"] == "car" and r["status"] == "generated"} == {
        "2/11/1/11/2", "2/11/1/12/3", "2/11/1/14/5"
    }
    assert out["status_counts"]["conflict"] == 1
    assert any(r["mode"] == "bike" and r["status"] == "generated" for r in out["audit"])
