"""Logical levels must protect disjoint endpoints without cutting real connectors."""
import numpy as np
import pytest

from osm2network import edges as E


def network(rows, xy, barriers=()):
    nodes = sorted(xy)
    lon, lat = zip(*(xy[n] for n in nodes))
    ways = [(wid, {"highway": "residential", **tags}, refs) for wid, tags, refs in rows]
    edges = list(E.build_edges(ways, np.array(nodes), lon, lat, barriers=barriers, urban_density=False))
    stats = E.assign_levels(edges, barriers)
    assert stats == E.assign_levels(edges, barriers)
    return {int(e.values[0]): dict(zip(E.FIELD_NAMES, e.values)) for e in edges}, stats


def test_bridge_tunnel_and_ramp_connect_only_at_shared_nodes():
    xy = {1: (-1, 0), 2: (0, 0), 3: (1, 0), 4: (0, 1), 5: (0, 0), 6: (0, -1)}
    rows = [(11, {"bridge": "yes"}, [1, 2]), (12, {"layer": "1"}, [2, 3]),
            (13, {"tunnel": "yes"}, [4, 5]), (14, {"layer": "-1"}, [5, 6]),
            (15, {"highway": "primary_link"}, [3, 6])]
    gate = E._barrier(5, 0, 0, {"barrier": "gate"}, "Generic")
    data, report = network(rows, xy, [gate])
    assert data[11]["t_elev"] == data[12]["f_elev"] == 1
    assert data[13]["t_elev"] == data[14]["f_elev"] == -1
    assert data[15]["f_elev"] == data[12]["t_elev"] == 1
    assert data[15]["t_elev"] == data[14]["t_elev"] == -1
    assert gate.values[[f[0] for f in E.BARRIER_FIELDS].index("elevation")] == -1
    assert report == dict(coincident_xy=1, level_ties=0, transition_nodes=2, invalid_hint_edges=0,
                          ambiguous_nodes=0, orphan_barriers=0)
    assert network(rows[::-1], xy, [gate]) == (data, report)


def test_equal_layer_coincident_distinct_nodes_and_orphan_do_not_connect():
    xy = {1: (-1, 0), 2: (0, 0), 3: (0, 0), 4: (1, 0), 5: (0, 0), 6: (0, 1)}
    rows = [(1, {}, [1, 2]), (2, {"layer": "0"}, [3, 4]), (3, {"layer": "+1"}, [5, 6])]
    orphan = E._barrier(7, 0, 0, {"barrier": "gate"}, "Generic")
    data, report = network(rows, xy, [orphan])
    assert report["coincident_xy"] == 1 and report["level_ties"] == 2 and report["orphan_barriers"] == 1
    point = orphan.values[[f[0] for f in E.BARRIER_FIELDS].index("elevation")]
    assert len({data[1]["t_elev"], data[2]["f_elev"], data[3]["f_elev"], point}) == 4
    assert data[3]["f_elev"] == 1
    assert network(rows[::-1], xy, [orphan]) == (data, report)


@pytest.mark.parametrize("bad", ["1.2", "0;1", "1000000000000000000000", "-2147483649", "2147483648"])
def test_invalid_layer_and_conflicting_hints_preserved_for_review(bad):
    rows = [(1, {"bridge": "yes", "layer": bad}, [1, 2]), (2, {"layer": "-2"}, [2, 3])]
    xy = {1: (-1, 0), 2: (0, 0), 3: (1, 0)}
    data, report = network(rows, xy)
    assert data[1]["osm_layer"] == bad and data[1]["f_elev"] == 1
    assert data[1]["t_elev"] == data[2]["f_elev"]
    assert report["invalid_hint_edges"] == report["ambiguous_nodes"] == 1
    assert network(rows[::-1], xy) == (data, report)
