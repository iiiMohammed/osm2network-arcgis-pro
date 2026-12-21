"""Turn restrictions whose via members are one or more ways."""
import pytest

from osm2network import edges as E


def point(n):
    return (4.9 + n / 1000, 52.37)


def edge(way, a, b, *shape):
    return E.Edge([point(a), *shape, point(b)], (float(way),), (a, b))


def restriction(via=(20,), value="no_u_turn", **tags):
    return (100, {"restriction": value, **tags}, 10, via, 30)


@pytest.mark.parametrize("via", [(20, 21), (21, 20)])
def test_via_ways_split_reversed_and_out_of_edge_order(via):
    bend = (4.9025, 52.371)
    es = [edge(10, 0, 1), edge(20, 3, 2, bend), edge(20, 2, 1), edge(21, 3, 4), edge(30, 5, 4)]
    r = restriction(via)
    turns = E.build_turns(es, [r])
    turn, = turns
    assert turn.edge_count == 5
    assert turn.values == (100, "no_u_turn", 1, 1)
    assert turn.coords == [E.turn_point(point(1), point(0)), point(1),
                           E.turn_point(point(1), point(2)), point(2), bend, point(3),
                           E.turn_point(point(3), point(4)), point(4),
                           E.turn_point(point(4), point(5))]


def test_only_blocks_early_and_final_exits_for_the_original_approach():
    es = [edge(10, 0, 1), edge(20, 1, 2), edge(20, 2, 3), edge(30, 3, 4),
          edge(40, 1, 5), edge(41, 2, 6), edge(42, 3, 7)]
    r = restriction(value="only_straight_on", **{"except": "bicycle;psv"})
    turns = E.build_turns(es, [r])
    assert [t.edge_count for t in turns] == [2, 2, 3, 4]
    assert all(t.values[2:] == (1, 0) for t in turns)
    assert all(t.coords[0] == E.turn_point(point(1), point(0)) for t in turns)
    assert [t.coords[-1] for t in turns] == [E.turn_point(point(a), point(b))
                                            for a, b in [(1, 0), (1, 5), (2, 6), (3, 7)]]


def test_duplicates_merge_modes():
    es = [edge(10, 0, 1), edge(20, 1, 2), edge(30, 2, 3)]
    car = restriction(**{"except": "bicycle"})
    bike = restriction(**{"except": "motorcar"})
    assert E.build_turns(es, [car])[0].values[2:] == (1, 0)
    turn, = E.build_turns(es, [car, bike])
    assert turn.values[2:] == (1, 1)


@pytest.mark.parametrize("middle", [
    [], [edge(20, 1, 1)], [edge(20, 1, 2), edge(20, 3, 4)],
    [edge(20, 1, 4), edge(20, 2, 3), edge(20, 3, 2)],
    [edge(20, 1, 2), edge(20, 2, 4), edge(20, 2, 5)],
    [edge(20, 1, 4), edge(10, 1, 7)],
])
def test_missing_loop_disconnected_branch_or_ambiguous(middle):
    es = [edge(10, 0, 1), *middle, edge(30, 4, 5)]
    assert not E.build_turns(es, [restriction()])


def test_disjoint_pieces_of_one_way_cannot_be_linked_by_another_via_way():
    es = [edge(10, 0, 1), edge(20, 1, 2), edge(21, 2, 3), edge(20, 3, 4), edge(30, 4, 5)]
    assert not E.build_turns(es, [restriction((20, 21))])


def test_node_turn_wins_over_conflicting_interior_edge():
    es = [edge(10, 0, 1), edge(20, 1, 2), edge(30, 2, 3)]
    node = (101, {"restriction": "no_right_turn"}, 20, 2, 30)
    turn, = E.build_turns(es, [restriction(), node])
    assert turn.edge_count == 2 and turn.values[0] == 101


def test_arcgis_edge_limit():
    es = [edge(10, 0, 1)] + [edge(20, n, n + 1) for n in range(1, 49)]
    turn, = E.build_turns(es + [edge(30, 49, 50)], [restriction()])
    assert turn.edge_count == 50
    too_long = es + [edge(20, 49, 50), edge(30, 50, 51), edge(40, 1, 52)]
    messages = []
    assert not E.build_turns(too_long, [restriction()], log=messages.append)
    assert "0 converted, 1 skipped (1 over edge limit" in messages[0]
    assert not E.build_turns(too_long, [restriction(value="only_straight_on")])  # no partial prefix bans


def test_only_skips_all_exits_if_one_conflicts_with_a_node_turn():
    es = [edge(10, 0, 1), edge(20, 1, 2), edge(30, 2, 3), edge(40, 1, 4), edge(41, 2, 5)]
    node = (101, {"restriction": "no_left_turn"}, 20, 2, 30)
    turns = E.build_turns(es, [restriction(value="only_straight_on"), node])
    assert [t.values[0] for t in turns] == [101]


def test_shared_interior_is_legal_but_duplicate_exterior_pair_is_not():
    es = [edge(10, 0, 1), edge(20, 1, 2), edge(30, 2, 3), edge(40, 2, 4), edge(21, 1, 2)]
    shared = (101, {"restriction": "no_left_turn"}, 10, (20,), 40)
    conflict = (102, {"restriction": "no_left_turn"}, 10, (21,), 30)
    turns = E.build_turns(es, [restriction(), shared, conflict])
    assert [t.values[0] for t in turns] == [100, 101]
