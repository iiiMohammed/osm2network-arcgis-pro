import os

import pytest

from osm2network import quality as Q

HERE = os.path.dirname(__file__)
QOSM = os.path.join(HERE, "data", "quality.osm")
AMS = os.path.join(HERE, "data", "amsterdam-centre-roads.osm.pbf")


@pytest.fixture(scope="module")
def report():
    es, tags = Q.build(QOSM, log=lambda *_: None)
    return Q.analyze(es, tags)


def test_arabic_detection():
    assert Q.is_arabic("طريق الملك فهد")
    assert not Q.is_arabic("King Fahd Road")
    assert not Q.is_arabic(None)


def test_coverage_by_class(report):
    summary, _ = report
    by = {r["highway"]: r for r in summary["by_class"]}
    # primary: 201 and 202 (2 km) named in Arabic, 203 (1 km) not named; only 201 has name:en
    assert by["primary"]["ways"] == 3
    assert by["primary"]["name_ar_pct"] == pytest.approx(67, abs=2)
    assert by["primary"]["maxspeed_pct"] == pytest.approx(67, abs=2)
    assert by["primary"]["name_en_pct"] == pytest.approx(32, abs=2)
    assert by["secondary"]["name_en_pct"] == 100.0
    assert summary["coverage_pct"]["lanes"] > 0


def test_major_road_issues(report):
    _, issues = report
    kinds = {(i["issue"], i["osm_id"]) for i in issues}
    assert ("major_unnamed", 203) in kinds
    assert ("major_no_maxspeed", 203) in kinds
    assert ("major_no_maxspeed", 204) in kinds
    assert ("major_no_maxspeed", 201) not in kinds


def test_island_and_near_miss(report):
    summary, issues = report
    assert summary["connectivity"]["car"]["components"] == 2
    assert {i["osm_id"] for i in issues if i["issue"] == "car_island_or_trap"} == {207}
    near = {i["osm_id"] for i in issues if i["issue"] == "near_miss"}
    assert near == {205, 206}
    assert summary["dead_ends"] == 4
    assert summary["near_misses"] == 2


def test_markdown_and_real_data():
    es, tags = Q.build(AMS, log=lambda *_: None)
    summary, issues = Q.analyze(es, tags)
    assert summary["car_km"] > 250
    assert summary["coverage_pct"]["maxspeed"] > 90
    assert summary["connectivity"]["car"]["main_pct"] > 80
    md = Q.to_markdown(summary)
    assert "| residential |" in md and "Near misses" in md


CHECKS = os.path.join(HERE, "data", "quality-checks.osm")


@pytest.fixture(scope="module")
def checks():
    es, tags = Q.build(CHECKS, log=lambda *_: None)
    return Q.analyze(es, tags, restrictions=Q.read_restrictions(CHECKS), trip_pairs=60, trip_km=(0.1, 10.0))


def test_crossings_without_shared_node(checks):
    summary, issues = checks
    # 305 crosses the one-way 301 at grade; 306 passes over it on a bridge (layer 1); 307 is a footway
    assert summary["crossings"] == {"car": 1, "other": 1}
    found = {(i["issue"], frozenset((i["osm_id"], int(i["detail"].split()[2])))) for i in issues
             if i["issue"].startswith("crossing")}
    assert found == {("crossing_no_node", frozenset((301, 305))), ("crossing_no_node_other", frozenset((301, 307)))}
    x = next(i for i in issues if i["issue"] == "crossing_no_node")
    assert x["lon"] == pytest.approx(50.205, abs=1e-6) and x["lat"] == pytest.approx(26.3, abs=1e-6)


def test_turn_restrictions(checks):
    summary, issues = checks
    r = summary["restrictions"]
    assert (r["total"], r["via_node"], r["via_way"], r["outside"], r["valid"], r["invalid"]) == (7, 6, 1, 1, 2, 4)
    bad = {i["osm_id"]: i["detail"] for i in issues if i["issue"] == "restriction_invalid"}
    assert set(bad) == {402, 403, 404, 406}
    assert "does not reach the via node" in bad[402]
    assert "unknown restriction value 'no_left_turm'" in bad[403]
    assert "2 'from' ways" in bad[404]
    assert "not split at the via node" in bad[406]


def test_one_way_trips(checks):
    summary, issues = checks
    t = summary["trips"]
    assert t["pairs"] == 60 and t["flagged"] > 0
    # only the one-way south side makes a trip take more than twice as long one way
    assert {i["osm_id"] for i in issues if i["issue"] == "oneway_suspect"} == {301}


def test_oneway_coverage(checks):
    summary, _ = checks
    by = {r["highway"]: r for r in summary["by_class"]}
    assert 0 < by["residential"]["oneway_pct"] < 30
    assert "oneway tagged or implied" in Q.to_markdown(summary)
    assert "Turn restrictions: 7" in Q.to_markdown(summary)


def test_no_restrictions_given(report):
    summary, _ = report
    assert summary["restrictions"] is None
    assert "Turn restrictions" not in Q.to_markdown(summary)


def test_restriction_with_only_an_unknown_via_node():
    # a relation with no from/to/via ways and a via node that is not on any road:
    # it is invalid, but there is nowhere to place an issue point (nationwide extracts have these)
    es, _ = Q.build(CHECKS, log=lambda *_: None)
    found = []
    out = Q._restrictions(es, [(1, {"restriction": "no_left_turn"}, [("node", 999999999999, "via")])],
                          lambda *a: found.append(a))
    assert out["invalid"] == 1 and out["total"] == 1
    assert found == []


def test_ferry_class_and_no_false_crossing():
    es, tags = Q.build(os.path.join(HERE, "data", "amsterdam-car-ferry.osm"))
    summary, _ = Q.analyze(es, tags, trip_pairs=0)
    assert {r["highway"]: r["ways"] for r in summary["by_class"]} == {"ferry": 1, "secondary": 2}
    assert summary["connectivity"]["car"]["components"] == 1
    # A road crossing the waterway does not imply a missing road junction.
    crossing = next(edge for edge in es if edge.values[0] == 690687300)
    road = next(edge for edge in es if edge.values[0] == 799426461)
    road.coords = [(4.826, 52.42), (4.828, 52.42)]
    assert Q._crossings([crossing, road], tags, pytest.fail) == {"car": 0, "other": 0}
