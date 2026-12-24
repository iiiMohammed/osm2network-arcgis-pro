"""Field contract for mode-specific access, approach costs and direction names."""
import numpy as np
import pytest

from osm2network import edges as E
from osm2network import rules


def build(tags, refs=(1, 2), barriers=(), extra=(), profile="Generic", split_at=()):
    nodes = np.arange(1, 10)
    ways = [(1, {"highway": "residential", **tags}, refs), *extra]
    edges = list(E.build_edges(ways, nodes, nodes * 0.0001, nodes * 0.0, split_at=split_at, barriers=barriers,
                               profile=profile, urban_density=False))
    assert all(len(e.values) == len(E.FIELDS) for e in edges)
    return [dict(zip(E.FIELD_NAMES, e.values)) for e in edges]


def values(point):
    assert len(point.values) == len(E.BARRIER_FIELDS)
    return dict(zip((f[0] for f in E.BARRIER_FIELDS), point.values))


@pytest.mark.parametrize("access", ["private", "destination", "permit", "delivery", "customers", "residents"])
def test_access_tags_preserved_and_avoid_flags_respect_overrides(access):
    tags = {"access": "no", "vehicle": access, "bicycle": "yes", "foot": "permissive"}
    barrier = E._barrier(1, 0, 0, {"barrier": "gate", **tags}, "Generic")
    for row in [build(tags)[0], values(barrier)]:
        assert [row[f"{m}_access"] for m in ("car", "bike", "foot")] == [access, "yes", "permissive"]
        assert [row[f"{m}_prv"] for m in ("car", "bike", "foot")] == [1, 0, 0]
        assert all(row[f"{m}_ok"] for m in ("car", "bike", "foot"))


def test_locked_gate_opens_only_to_modes_tagged_yes_and_bicycle_beats_vehicle():
    explicit = {"barrier": "gate", "vehicle": "yes", "foot": "yes", "bicycle": "no"}
    assert rules.barrier_access(explicit)[0] == (True, True, False)
    assert rules.barrier_access({**explicit, "locked": "yes"})[0] == (True, True, False)
    # Common on tracks: a vehicle gate that walkers and cyclists pass beside.
    track = {"barrier": "gate", "locked": "yes", "motor_vehicle": "private", "foot": "yes", "bicycle": "yes"}
    assert rules.barrier_access(track)[0] == (False, True, True)
    assert rules.barrier_access({"barrier": "gate", "locked": "yes", "access": "yes"})[0] == (False, False, False)
    [row] = build({"surface": "sand"})
    assert row["unpaved"] and not row["car_prv"] and row["car_access"] is None


def signal(node, signal_direction=None, **tags):
    data = {"highway": "traffic_signals", **tags}
    if signal_direction is not None:
        data["traffic_signals:direction"] = signal_direction
    return E._barrier(node, node * 0.0001, 0.0, data, "Saudi Arabia")


@pytest.mark.parametrize("directions,ft,tf,junction", [
    (["forward"], 20, 0, 0),
    (["backward"], 0, 20, 0),
    (["forward", "forward"], 20, 0, 0),
    (["backward", "backward", "backward"], 0, 20, 0),
    (["forward", "backward"], 20, 20, 0),
    (["forward", None], 0, 0, 20),
    ([None, None, None], 0, 0, 20),
    (["both"], 0, 0, 20),
    (["unsupported"], 0, 0, 20),
])
def test_directional_signals_have_one_charge_per_applicable_direction(directions, ft, tf, junction):
    bars = [signal(i, direction) for i, direction in enumerate(directions, 2)]
    E._halve_clustered_signals(bars)
    legacy = [values(b)["delay_s"] for b in bars]
    rows = build({}, range(1, 3 + len(bars)), bars, profile="Saudi Arabia")
    assert len(rows) == len(bars) + 1
    assert sum(r["ft_delay"] for r in rows) == pytest.approx(ft)
    assert sum(r["tf_delay"] for r in rows) == pytest.approx(tf)
    assert rows[0]["tf_delay"] == rows[-1]["ft_delay"] == 0
    assert sum(values(b)["junction_s"] for b in bars) == pytest.approx(junction)
    assert [values(b)["control_dir"] for b in bars] == directions
    assert [values(b)["delay_s"] for b in bars] == legacy
    assert build({}, range(1, 3 + len(bars)), bars, profile="Saudi Arabia") == rows


def test_only_directional_component_moves_from_gate_to_approach():
    bar = signal(2, "forward", barrier="gate", direction="backward")
    a, b = build({}, [1, 2, 3], [bar], profile="Saudi Arabia")
    assert values(bar)["junction_s"] == 60 and values(bar)["delay_s"] == 80
    assert (a["ft_delay"], b["ft_delay"], a["tf_delay"], b["tf_delay"]) == (20, 0, 0, 0)


def test_ambiguous_direction_at_shared_node_uses_junction_once():
    bar = signal(2, "backward")
    rows = build({}, [1, 2, 3], [bar], [(2, {"highway": "primary"}, [4, 2, 5])], profile="Saudi Arabia")
    assert len(rows) == 4
    assert all(r["ft_delay"] == r["tf_delay"] == 0 for r in rows)
    assert values(bar)["control_state"] == "ambiguous" and values(bar)["junction_s"] == 20


def test_distinct_carriageways_do_not_share_cost_by_proximity():
    bars = [signal(2, "backward"), signal(3, "backward")]
    rows = build({}, [1, 2, 5], bars, [(2, {"highway": "primary"}, [4, 3, 6])], profile="Saudi Arabia")
    assert [r["tf_delay"] for r in rows] == [0, 20, 0, 20]


def charges(ways, bars, path):
    """Signal seconds along a path of nodes, from the built edges and the junctions passed."""
    nodes = np.arange(1, 10)
    edges = E.build_edges(ways, nodes, nodes * 0.0001, nodes * 0.0, split_at=nodes, barriers=bars,
                          profile="Saudi Arabia", urban_density=False)
    steps = {}
    for e in edges:
        row = dict(zip(E.FIELD_NAMES, e.values))
        a, b = int(row["from_node"]), int(row["to_node"])
        steps[a, b], steps[b, a] = row["ft_delay"], row["tf_delay"]
    junctions = {b.node: values(b)["junction_s"] for b in bars}
    return sum(steps[a, b] + junctions.get(b, 0) for a, b in zip(path, path[1:]))


MAIN = {"highway": "primary", "name": "Main"}


SIDE = {"highway": "residential"}


@pytest.mark.parametrize("ways,facing", [
    ([(1, MAIN, [1, 2, 3, 4, 5])], ("forward", "forward")),
    ([(1, MAIN, [1, 2, 3]), (2, MAIN, [3, 4, 5])], ("forward", "forward")),
    ([(1, {**MAIN, "bridge": "yes"}, [1, 2, 3]), (2, MAIN, [5, 4, 3])], ("forward", "backward")),
    ([(1, MAIN, [3, 2, 1]), (2, MAIN, [3, 4, 5])], ("backward", "forward")),
    ([(1, MAIN, [1, 2]), (2, MAIN, [2, 3, 4]), (3, MAIN, [4, 5])], ("forward", "forward")),  # split at both signals
    ([(1, MAIN, [1, 2, 3]), (2, MAIN, [3, 4, 5]), (3, SIDE, [7, 3]), (4, SIDE, [3, 8])], ("forward", "forward")),
])
def test_close_signals_are_charged_once_where_the_way_is_split(ways, facing):
    # about 22 m apart
    undirected = [signal(2), signal(4)]
    assert charges(ways, undirected, [1, 2, 3, 4, 5]) == pytest.approx(20)
    assert charges(ways, undirected, [5, 4, 3, 2, 1]) == pytest.approx(20)
    directed = [signal(2, facing[0]), signal(4, facing[1])]
    assert charges(ways, directed, [1, 2, 3, 4, 5]) == pytest.approx(20)
    assert charges(ways, directed, [5, 4, 3, 2, 1]) == 0
    assert all(values(b)["control_state"] == f for b, f in zip(directed, facing))


def test_a_line_of_close_signals_is_one_group_even_when_longer_than_the_spacing():
    # about 22 m between neighbours, 44 m from the first to the last
    assert charges([(1, MAIN, [1, 2, 4, 6, 7])], [signal(2), signal(4), signal(6)],
                   [1, 2, 4, 6, 7]) == pytest.approx(20)


def test_distant_signals_are_charged_separately_across_a_split():
    ways = [(1, MAIN, [1, 2, 3]), (2, MAIN, [3, 7, 8])]
    assert charges(ways, [signal(2), signal(7)], [1, 2, 3, 7, 8]) == pytest.approx(40)


def test_directional_head_covers_what_a_shared_junction_leaves_unpaid():
    # Node 3 also belongs to a close pair on the crossing road, so it charges 10 s there.
    ways = [(1, MAIN, [1, 2, 3, 4]), (2, {"highway": "primary", "name": "Cross"}, [6, 3, 5, 7])]
    bars = [signal(2, "forward"), signal(3), signal(5)]
    assert charges(ways, bars, [1, 2, 3, 4]) == pytest.approx(20)
    assert charges(ways, bars, [6, 3, 5, 7]) == pytest.approx(20)


def test_opposing_one_way_ends_are_not_treated_as_one_road():
    ways = [(1, {**MAIN, "oneway": "yes"}, [1, 2, 3]), (2, {**MAIN, "oneway": "yes"}, [6, 4, 3]),
            (3, {"highway": "residential", "oneway": "yes"}, [3, 9])]
    bars = [signal(2), signal(4)]
    assert charges(ways, bars, [1, 2, 3, 9]) == charges(ways, bars, [6, 4, 3, 9]) == pytest.approx(20)


def test_a_ring_split_into_ways_is_followed_once():
    ring = {"highway": "tertiary", "junction": "roundabout"}
    chains = list(E._road_chains([(1, ring, [1, 2, 3]), (2, ring, [3, 4, 1]), (3, ring, [5, 6, 7, 5])]))
    assert sorted(len(c) for c in chains) == [1, 2]


def test_reverse_oneway_and_directional_stop():
    bar = E._barrier(2, 0.0002, 0.0, {"highway": "stop", "direction": "backward"}, "Generic")
    a, b = build({"oneway": "-1"}, [1, 2, 3], [bar])
    assert values(bar)["junction_s"] == 0 and b["tf_delay"] == 2
    assert a["tf_delay"] == a["ft_delay"] == b["ft_delay"] == 0


@pytest.mark.parametrize("tags,state", [({"motor_vehicle": "no"}, "no_car"), ({"oneway": "-1"}, "no_approach")])
def test_unreachable_direction_is_not_charged_to_the_other_direction(tags, state):
    bar = signal(2, "forward")
    rows = build(tags, [1, 2, 3], [bar], profile="Saudi Arabia")
    assert all(r["ft_delay"] == r["tf_delay"] == 0 for r in rows)
    assert values(bar)["control_state"] == state
    assert values(bar)["junction_s"] == 0 and values(bar)["delay_s"] == 20


def test_ferry_crossing_proportional_interval_is_not_waiting():
    rows = build({"route": "ferry", "duration": "00:12", "interval": "30", "oneway": "yes"}, [1, 2, 4], split_at=[2])
    assert [r["crossing_min"] for r in rows] == pytest.approx([4, 8])
    assert all(r["crossing_src"] == "duration" and r["crossing_min"] == r["car_min"] for r in rows)
    assert all(r["interval_min"] == 30 and r["wait_min"] is None and r["oneway"] == "FT" for r in rows)
    [fallback] = build({"route": "ferry", "duration": "bad"})
    assert fallback["crossing_src"] == "speed" and fallback["interval_min"] is None
    assert build({"route": "ferry"}, [1, 10, 2]) == []


def test_untranslated_names_are_distinguishable_from_tagged_names():
    [fallback] = build({"name": "Main", "name:ar": " "})
    assert fallback["ar_source"] == fallback["en_source"] == "name"
    [specific] = build({"name:ar": "\u0637\u0631\u064a\u0642"})
    assert specific["ar_source"] == "name:ar" and specific["name_ar"] == "\u0637\u0631\u064a\u0642"
    assert specific["name_en"] is specific["en_source"] is None
    [unnamed] = build({"ref": "42"})
    assert unnamed["ar_source"] is unnamed["en_source"] is None


def test_way_position_is_offset_in_original_refs_even_after_a_gap():
    rows = build({}, [3, 4, 7, 6, 15, 1, 5], split_at=[7])
    assert [(r["from_node"], r["to_node"], r["way_pos"]) for r in rows] == [
        ("3", "7", 0), ("7", "6", 2), ("1", "5", 5)
    ]


def test_xml_and_pbf_preserve_fields_and_ignore_relation_only_ferry(tmp_path):
    osmium = pytest.importorskip("osmium")
    xml, pbf = tmp_path / "controls.osm", tmp_path / "controls.osm.pbf"
    xml.write_text("""<osm version="0.6">
        <node id="1" lat="0" lon="0"/>
        <node id="2" lat="0" lon="0.001">
          <tag k="highway" v="traffic_signals"/><tag k="traffic_signals:direction" v="forward"/>
        </node>
        <node id="3" lat="0" lon="0.002"/>
        <way id="10"><nd ref="1"/><nd ref="2"/><nd ref="3"/>
          <tag k="highway" v="primary"/><tag k="access" v="destination"/>
          <tag k="bridge" v="yes"/><tag k="layer" v="2"/><tag k="name:en" v="Main"/>
        </way>
        <relation id="11"><member type="way" ref="10" role=""/>
          <tag k="route" v="ferry"/><tag k="type" v="route"/>
        </relation>
    </osm>""", encoding="utf-8")
    with osmium.SimpleWriter(str(pbf)) as writer:
        for obj in osmium.FileProcessor(str(xml)):
            writer.add(obj)

    def read(path):
        ways, *nodes = E.read_osm(str(path))
        barriers, _ = E.read_extras(str(path), ways)
        edges = list(E.build_edges(ways, *nodes, barriers=barriers))
        E.assign_levels(edges, barriers)
        return [dict(zip(E.FIELD_NAMES, e.values)) for e in edges]

    a, b = read(xml)
    assert read(pbf) == [a, b]
    assert a["osm_layer"] == "2" and a["osm_bridge"] == "yes" and a["f_elev"] == 2
    assert a["highway"] == "primary" and b["crossing_min"] is None
    assert a["car_access"] == "destination" and a["en_source"] == "name:en"
    assert a["ft_delay"] == 2 and b["ft_delay"] == 0
