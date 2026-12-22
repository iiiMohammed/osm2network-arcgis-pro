"""Check the Pro acceptance controls on CI without requiring a solver license."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from osm2network import edges

spec = spec_from_file_location("phase_a", Path(__file__).parent / "arcgis" / "phase_a.py")
phase = module_from_spec(spec)
spec.loader.exec_module(phase)


def load(path):
    ways, ids, lons, lats = edges.read_osm(str(path))
    barriers, _ = edges.read_extras(str(path), ways, nodes=(ids, lons, lats))
    gate, = barriers
    assert gate.node == 42 and gate.values[3:6] == (0, 1, 1)
    roads = list(edges.build_edges(ways, ids, lons, lats, split_at=[42]))
    assert len(roads) == 18
    assert [r.ends for r in roads if r.values[0] == 41] == [(41, 42), (42, 43)]
    return {int(r.values[0]): dict(zip(edges.FIELD_NAMES, r.values)) for r in roads}


def test_mutations_reach_network_inputs(tmp_path):
    original = load(phase.FIXTURE)
    assert original[31]["highway"] == "trunk"  # Include hierarchy level 1 in every build.
    tree = ET.parse(phase.FIXTURE)
    assert [rel.get("id") for rel in tree.findall("relation")] == ["101", "102"]
    phase.mutate(tree.getroot())
    assert [rel.get("id") for rel in tree.findall("relation")] == ["102"]
    changed = tmp_path / "changed.osm"
    tree.write(changed, encoding="utf-8", xml_declaration=True)
    updated = load(changed)
    assert set(original) == set(updated)
    assert [original[31]["oneway"], updated[31]["oneway"]] == ["FT", "TF"]
    assert updated[32]["car_min"] < original[32]["car_min"] * 0.8
    assert all(original[wid] == updated[wid] for wid in original if wid not in (31, 32))


def sample(changed):
    # Synthetic solver responses for testing the acceptance assertions themselves.
    totals = {"11-13": 0.25, "12-13": 0.3, "forward": 3.0, "reverse": 0.5, "cost": 0.5} if changed else {}
    routes = {name: dict(ways=ways, oids=list(range(len(ways))), total=totals.get(name, 1.0))
              for name, _, _, _, ways in phase.cases(changed)}
    turns = [[102, 23, 21], [102, 23, 22]]
    if not changed:
        turns.extend([[101, 11, 13], [101, 12, 13]])
    return dict(routes=routes, turns=turns)


@pytest.mark.parametrize("case", ["turn", "entry", "exit", "bike", "direction", "cost", "gate", "restore"])
def test_acceptance_rejects_faults(case):
    before, updated, restored = sample(False), sample(True), sample(False)
    phase.compare(before, updated, restored)
    if case == "turn":
        before["turns"].pop()
    elif case == "entry":
        before["routes"]["12-13"]["ways"] = [12, 13]
    elif case == "exit":
        updated["routes"]["23-21"]["ways"] = [23, 21]
    elif case == "bike":
        before["routes"]["11-13-bike"]["ways"] = [11, 14, 15, 13]
    elif case == "direction":
        updated["routes"]["reverse"]["ways"] = [32, 33]
    elif case == "cost":
        updated["routes"]["cost"]["total"] = 1.0
    elif case == "gate":
        before["routes"]["gate"]["ways"] = [43]
    else:
        restored["routes"]["cost"]["total"] = 0.5
    with pytest.raises(AssertionError):
        phase.compare(before, updated, restored)


@pytest.mark.parametrize("size", [5, 50, 51])
def test_pro_capacity_fixture(tmp_path, size):
    spec = spec_from_file_location("capacity", Path(__file__).parent / "arcgis" / "turn_capacity.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    path = str(tmp_path / "chain.osm")
    module.write_chain(path, size)
    ways, *nodes = edges.read_osm(path)
    _, pairs = edges.read_extras(path, ways)
    roads = list(edges.build_edges(ways, *nodes))
    assert len(roads) == size + 2
    if size == 51:
        with pytest.raises(ValueError, match="needs 51 edges"):
            edges.build_turns(roads, pairs, strict=True)
    else:
        turn, = edges.build_turns(roads, pairs, strict=True)
        assert turn.edge_count == size
