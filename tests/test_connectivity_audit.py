"""A closed gate splits a way. A nearby road must not stand in for an entrance."""
import json

import pytest

from osm2network import edges as E
from osm2network import quality as Q
from tools import od_benchmark


def street(tmp_path, tags="", control=""):
    path = tmp_path / "audit.osm"
    path.write_text(f"""<osm version="0.6">
      <node id="1" lat="1" lon="1"/>
      <node id="2" lat="1" lon="1.001"/>
      <node id="3" lat="1" lon="1.002">{control}</node>
      <node id="4" lat="1" lon="1.003"/>
      <node id="5" lat="1.00001" lon="1.003"/>
      <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/>{tags}</way>
      <way id="11"><nd ref="2"/><nd ref="3"/><nd ref="4"/><tag k="highway" v="residential"/>{tags}</way>
      <way id="12"><nd ref="1"/><nd ref="5"/><tag k="highway" v="residential"/>{tags}</way>
    </osm>""", encoding="utf-8")
    return str(path)


def test_report_matches_import_and_never_moves_an_entrance(tmp_path):
    path = street(tmp_path, control='<tag k="barrier" v="bollard"/>')
    data = tmp_path / "entries.csv"
    report = tmp_path / "report.json"
    data.write_text("id,mode,way,node\nA,car,11,4\nA,foot,11,4\nB,car,11,3\nC,car,12,4\n"
                    "D,car,12,5\n", encoding="ascii")
    assert od_benchmark.main(["quality", "--osm", path, "--json", str(report), "--entrances", str(data)]) == 0
    stats = json.loads(report.read_text(encoding="utf-8"))["connectivity"]
    car = stats["car"]
    assert (car["components"], car["closed_barrier_nodes"], car["edges"], car["retained_edges"]) == (2, 1, 4, 3)
    assert [a["status"] for a in car["entrances"]] == [
        "outside_main", "closed_barrier", "missing_endpoint", "retained"]
    assert stats["foot"]["entrances"][0]["status"] == "retained"
    edges, _, barriers = Q.build_inputs(path)
    E.keep_largest_components(edges, barriers=barriers)
    for mode, (ok, _, _) in E._MODE_COLUMNS.items():
        assert stats[mode]["retained_edges"] == sum(e.values[E.FIELD_NAMES.index(ok)] for e in edges)


def test_no_reversible_component_preserves_access_without_claiming_reachability(tmp_path):
    es, tags, barriers = Q.build_inputs(street(tmp_path, tags='<tag k="oneway" v="yes"/>'))
    before = [e.values for e in es]
    entries = [dict(id="A", mode="car", way=10, node=1)]
    report, _ = Q.analyze(es, tags, barriers=barriers, entrances=entries, trip_pairs=0)
    assert [e.values for e in es] == before
    car = report["connectivity"]["car"]
    assert car["main_pct"] == 0 and car["retained_edges"] == 3 and car["retained_components"] == 0
    assert car["entrances"][0]["status"] == "no_round_trip_component"


@pytest.mark.parametrize("bad", ["", "A,walk,10,2", "A,car,10,2\nA,car,11,3", "A,car,foo,2", "A,car,10,2,5"])
def test_reject_invalid_control_points(tmp_path, bad):
    path = tmp_path / "entrances.csv"
    path.write_text("id,mode,way,node\n" + bad, encoding="utf-8")
    with pytest.raises(ValueError):
        od_benchmark._entrances(str(path))


def test_turn_counts_follow_filter_without_changing_source_access():
    from pathlib import Path

    path = str(Path(__file__).parent / "data" / "phase-a.osm")
    edges, tags, barriers = Q.build_inputs(path)
    before = [edge.values for edge in edges]
    relations = Q.read_restrictions(path)
    report, _ = Q.analyze(edges, tags, restrictions=relations, barriers=barriers, trip_pairs=0)
    assert [edge.values for edge in edges] == before
    turns = report["restrictions"]
    assert turns["generated_turns"] == 4
    E.keep_largest_components(edges, barriers=barriers)
    ways, *_ = E.read_osm(path)
    _, pairs = E.read_extras(path, ways)
    assert turns["retained_turns"] == len(E.build_turns(edges, pairs)) == 2
    assert "4 distinct turn features before filtering and 2 with" in Q.to_markdown(report)


def test_walking_only_report_has_a_complete_empty_driving_summary(tmp_path):
    es, tags, barriers = Q.build_inputs(street(tmp_path, tags='<tag k="motor_vehicle" v="no"/>'))
    report, _ = Q.analyze(es, tags, barriers=barriers)
    assert report["connectivity"]["car"]["edges"] == 0
    for key in ("pairs", "flagged", "flagged_pct", "suspect_ways"):
        assert report["trips"][key] == 0
    assert "0 one-way roads to review" in Q.to_markdown(report)
