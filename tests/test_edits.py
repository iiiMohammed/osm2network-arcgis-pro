"""The edits of a user in new OSM data, without ArcGIS."""
import datetime

import fake_gdb
import pytest

from osm2network import changes as C
from osm2network import edges as E
from osm2network import edits as D

import numpy as np

AT = {n: i for i, n in enumerate(E.FIELD_NAMES)}
# 1-2-3-4 along a street, 5-9 for the side streets that cut it into edges
NODES = {n: (50.0 + n * 0.001, 26.0) for n in range(1, 5)}
NODES.update({n: (50.0 + (n - 4) * 0.001, 26.001) for n in range(5, 9)})
SIDES = [(20 + k, {"highway": "service"}, [k, k + 4]) for k in (1, 4)]


def network(ways, **tags):
    street = {"highway": "residential", "name": "Old", **tags}
    ways = [(way, tag or street, refs) for way, tag, refs in ways]
    ids = np.array(sorted(NODES), dtype=np.int64)
    lons, lats = (np.array([NODES[n][k] for n in sorted(NODES)]) for k in (0, 1))
    return list(E.build_edges(ways, ids, lons, lats)), ways


def rows(edges):
    keys = [AT[k] for k in D.KEYS]
    return [(tuple(e.values[k] for k in keys), fake_gdb.wkb(e.coords), e.values) for e in edges]


def edited(old, way=10, **values):
    """The changes of a user who sets values on all edges of a way."""
    was = rows(old)
    now = [(key, shape, tuple(values.get(n, v) if key[0] == way else v for n, v in zip(E.FIELD_NAMES, row)))
           for key, shape, row in was]
    return C.find(was, now, E.FIELD_NAMES)


def value(edges, field, way=10):
    return [e.values[AT[field]] for e in edges if e.values[0] == way]


STREET = [(10, None, [1, 2, 3, 4]), *SIDES]
CUT = [*STREET, (30, {"highway": "service"}, [2, 6])]


def run(old, new, changes=None, tags=None, **values):
    before, _ = network(old)
    edges, ways = network(new, **(tags or {}))
    return D.apply(edges, ways, edited(before, **values) if changes is None else changes, before=lambda way: set())


def test_a_value_comes_back_and_the_copy_keeps_the_osm_value():
    edges, edits, original, removed, _ = run(STREET, STREET, name="Mine")
    assert value(edges, "name") == value(edges, "name_ar") == value(edges, "name_en") == ["Mine"]
    assert [e.state for e in edits] == [D.KEPT] and removed == []
    assert list(original.values()) == [{"name": "Old"}]


def test_a_real_translation_is_not_replaced_by_the_name():
    edges, *_ = run(STREET, STREET, tags={"name:ar": "شارع"}, name="Mine")
    assert value(edges, "name_ar") == ["شارع"] and value(edges, "name_en") == ["Mine"]


@pytest.mark.parametrize("now, state", [("Old", D.KEPT), ("Mine", D.SAME), ("Third", D.CHECK)])
def test_who_wins_when_osm_changed(now, state):
    edges, (edit,), original, *_ = run(STREET, STREET, tags={"name": now}, name="Mine")
    assert value(edges, "name") == ["Mine"] and (edit.state, edit.osm_now) == (state, now)
    assert list(original.values()) == [{"name": now}]


def test_a_change_of_another_field_in_osm_stays():
    edges, (edit,), *_ = run(STREET, STREET, tags={"ref": "7"}, name="Mine")
    assert value(edges, "ref") == ["7"] and edit.state == D.KEPT


def test_a_speed_changes_the_time_that_the_network_reads():
    edges, *_ = run(STREET, STREET, car_kph=50.0)
    length, = value(edges, "length_m")
    assert value(edges, "car_min") == [round(length / 1000 / 50 * 60, 6)]
    assert run(STREET, STREET, car_kph=0.0)[1][0].state == D.OPEN


def test_a_time_is_shared_by_the_pieces_of_a_cut_street():
    edges, edits, *_ = run(STREET, CUT, car_min=9.0)
    assert len(value(edges, "car_min")) == 2 and sum(value(edges, "car_min")) == pytest.approx(9, abs=1e-4)
    assert [e.state for e in edits] == [D.KEPT] * 2 and [float(e.change.mine) for e in edits] == value(edges, "car_min")


def test_a_closed_and_an_opened_mode():
    edges, *_ = run(STREET, STREET, car_ok=0)
    assert value(edges, "car_min") == [None] and value(edges, "car_ok") == [0]
    path = [(10, {"highway": "footway"}, [1, 2, 3, 4]), *SIDES]
    edges, *_ = run(path, path, car_ok=1, bike_ok=1)
    assert value(edges, "car_kph")[0] > 0 and value(edges, "car_min")[0] > 0 and value(edges, "bike_min")[0] > 0


def test_a_cut_street_gets_the_edit_on_every_piece():
    edges, edits, original, *_ = run(STREET, CUT, name="Mine")
    assert value(edges, "name") == ["Mine", "Mine"] and len(original) == 2
    assert [(e.state, e.change.key[1:3]) for e in edits] == [(D.KEPT, ("1", "2")), (D.KEPT, ("2", "4"))]


def test_joined_streets_need_the_same_edit():
    edges, edits, *_ = run(CUT, STREET, name="Mine")
    assert value(edges, "name") == ["Mine"] and [(e.state, e.change.key[1:3]) for e in edits] == [(D.KEPT, ("1", "4"))]
    old, _ = network(CUT)
    one = edited(old, name="Mine")[:1]
    edges, edits, original, *_ = run(CUT, STREET, one)
    assert value(edges, "name") == ["Old"] and edits[0].state == D.OPEN and not original
    two = [one[0], edited(old, name="Other")[1]]
    assert [e.state for e in run(CUT, STREET, two)[1]] == [D.OPEN] * 2


def test_a_turned_line_turns_the_one_way():
    turned = [(10, None, [4, 3, 2, 1]), *SIDES]
    edges, (edit,), *_ = run(STREET, turned, oneway="FT")
    assert value(edges, "oneway") == ["TF"] and edit.state == D.KEPT
    assert run(STREET, turned, ft_delay=9.0)[1][0].state == D.OPEN


def test_another_way_between_the_same_nodes_is_the_same_street_only_with_the_same_length():
    renamed = [(11, None, [1, 2, 3, 4]), *SIDES]
    edges, (edit,), *_ = run(STREET, renamed, name="Mine")
    assert value(edges, "name", 11) == ["Mine"] and edit.state == D.KEPT
    detour = [(11, None, [1, 6, 7, 4]), *SIDES]
    assert run(STREET, detour, name="Mine")[1][0].state == D.OPEN


def test_a_deleted_street_stays_deleted():
    old, _ = network(STREET)
    changes = C.find(rows(old), [r for r in rows(old) if r[0][0] != 10], E.FIELD_NAMES)
    edges, edits, _, removed, _ = run(STREET, CUT, changes)
    assert value(edges, "name") == [] and len(removed) == 2 and [e.state for e in edits] == [D.KEPT] * 2
    assert run(STREET, SIDES, changes)[1][0].state == D.OPEN


def test_a_street_that_left_osm_is_reported():
    assert run(STREET, SIDES, name="Mine")[1][0].state == D.OPEN


def test_keep_edit_needs_no_review_and_own_fields_come_along():
    old, _ = network(STREET)
    changes = edited(old, name="Mine")
    key = changes[0].key
    changes += [C.Change(C.VALUE, key, f, None, v, b"", 1.0) for f, v in ((D.KEEP_FIELD, "1"), ("my_note", "x"))]
    edges, edits, _, _, extra = run(STREET, STREET, changes, tags={"name": "Third"})
    assert {e.state for e in edits} == {D.KEPT} and list(extra.values()) == [{D.KEEP_FIELD: "1", "my_note": "x"}]


def test_a_marked_street_of_an_old_network_keeps_all_values():
    old, _ = network(STREET)
    row = dict(zip(E.FIELD_NAMES, old[0].values), name="Mine", car_min=4.0, keep_edit=1)
    changes = D.from_marked(tuple(row[k] for k in D.KEYS), row["length_m"], list(row), row.values())
    edges, ways = network(STREET, name="Third", surface="gravel")
    edges, edits, *_ = D.apply(edges, ways, changes)
    assert value(edges, "name") == ["Mine"] and value(edges, "car_min") == [4.0]
    assert {e.state for e in edits} <= {D.KEPT, D.SAME}


def test_an_edit_that_a_later_step_changes_is_reported():
    edges, edits, original, *_ = run(STREET, STREET, car_ok=0)
    D.verify(edits, original)
    assert edits[0].state == D.KEPT
    e = next(e for e in edges if e.values[0] == 10)
    e.values = tuple(1 if i == AT["car_ok"] else v for i, v in enumerate(e.values))
    D.verify(edits, original)
    assert edits[0].state == D.OVERRULED and "car_ok" not in original[id(e)]


@pytest.mark.parametrize("key", [(None, None, None, None), (10.0, "x", "4", 0), (10.0,), ("99", "1", "4", "0")])
def test_a_key_that_leads_nowhere_changes_nothing(key):
    edges, (edit,), *_ = run(STREET, STREET, [C.Change(C.VALUE, key, "name", "Old", "Mine", b"")])
    assert value(edges, "name") == ["Old"] and edit.state == D.OPEN


def test_the_same_file_twice_gives_the_same_edits():
    path = "tests/data/amsterdam-centre-roads.osm.pbf"
    ways, ids, lons, lats = E.read_osm(path, log=lambda *_: None)
    osm = rows(E.build_edges(ways, ids, lons, lats))
    fields = {"name": "Mine", "car_kph": 33.0, "car_min": 1.5, "oneway": "FT", "car_ok": 0}
    for k, (field, mine) in enumerate(fields.items()):
        now = [(key, s, tuple(mine if n == field and i % 50 == k else v for n, v in zip(E.FIELD_NAMES, row)))
               for i, (key, s, row) in enumerate(osm)]
        changes = C.find(osm, now, E.FIELD_NAMES)
        edges, edits, original, *_ = D.apply(E.build_edges(ways, ids, lons, lats), ways, changes)
        assert len(edits) > 100 and {e.state for e in edits} == {D.KEPT}
        # the copy as the tool writes it: the new values, with the OSM value where the user edited
        copy = [(r[0], r[1], tuple(original.get(id(e), {}).get(n, v) for n, v in zip(E.FIELD_NAMES, r[2])))
                for e, r in zip(edges, rows(edges))]
        again = C.find(copy, rows(edges), E.FIELD_NAMES)
        assert [c[:5] for c in again] == [c[:5] for c in changes]


def change(key=1, field="name", mine="Mine", kind=C.VALUE, shape=b"line"):
    return C.Change(kind, (float(key), "1", "4", 0), field, "Old", mine, shape)


def test_edits_of_earlier_runs_are_tried_again_until_the_user_deletes_them():
    rows = [(1, change(1), D.OPEN), (2, change(2), D.KEPT), (3, change(3), D.OVERRULED), (4, change(4), D.OPEN),
            (5, change(4), D.OPEN), (6, change(5), D.SAME), (7, change(6), D.OPEN)]
    # as they are read back from the layer: keys are text there
    rows = [(oid, c._replace(key=tuple(map(C.text, c.key))), state) for oid, c, state in rows]
    found = D.Edits([change(6, mine="Newer")], rows)
    assert [c.mine for c in found.changes] == ["Newer", "Mine", "Mine", "Mine"] and found.old_rows == [2, 5, 6, 7]
    assert [c.key[0] for c in D.Edits([], rows, everything=True).changes] == list("12346")


def test_a_street_with_keep_edit_also_keeps_what_osm_agreed_with():
    rows = [(1, change(1), D.SAME), (2, change(2), D.SAME)]
    found = D.Edits([change(1, D.KEEP_FIELD, "1")], rows)
    assert len(found.changes) == 2 and found.old_rows == [2]


def test_without_the_roads_a_street_with_keep_edit_also_keeps_what_osm_agreed_with():
    rows = [(1, change(1), D.SAME), (2, change(2), D.SAME), (3, change(1, D.KEEP_FIELD, "1"), D.KEPT)]
    assert len(D.Edits([], rows, everything=True).changes) == 2


def test_new_streets_do_not_replace_each_other():
    new = [C.Change(C.ADDED, (None,) * 4, None, None, "{}", shape) for shape in (b"a", b"b")]
    assert len(D.Edits(new[:1], [(1, new[1], D.OPEN), (2, new[0], D.OPEN)]).changes) == 2


def test_an_edit_that_osm_changed_too_stays_marked_until_its_row_is_deleted():
    old, _ = network(STREET)
    changes = edited(old, name="Mine")
    for rows, state in (([(1, changes[0], D.CHECK)], D.CHECK), ([], D.KEPT)):
        found = D.Edits(changes, rows)
        found.apply(*network(STREET))
        found.verify()
        assert found.counts() == {state: 1}


@pytest.mark.parametrize("field, mine", [("car_kph", "fast"), ("name", "x" * 256), ("car_ok", "")])
def test_a_value_that_does_not_fit_the_field_stays_out(field, mine):
    old, _ = network(STREET)
    c, = edited(old, name="Mine")
    edges, (edit,), *_ = run(STREET, STREET, [c._replace(field=field, original=None, mine=mine)])
    assert edit.state == D.OPEN and value(edges, field) == value(old, field)


@pytest.mark.parametrize("field, mine", [("ft_delay", 30.0), ("tf_delay", 30.0), ("crossing_min", 9.0), ("wait_min", 9.0)])
def test_a_delay_is_not_given_to_every_piece_of_a_cut_street(field, mine):
    edges, (edit,), *_ = run(STREET, CUT, **{field: mine})
    assert edit.state == D.OPEN and mine not in value(edges, field)
    edges, (edit,), *_ = run(STREET, STREET, **{field: mine})
    assert edit.state == D.KEPT and value(edges, field) == [mine]


def test_an_opened_ferry_takes_the_time_of_its_crossing():
    ferry = [(10, {"route": "ferry", "duration": "00:30", "foot": "no", "bicycle": "no", "motor_vehicle": "yes"},
              [1, 2, 3, 4]), *SIDES]
    edges, *_ = run(ferry, ferry, foot_ok=1, bike_ok=1)
    assert value(edges, "walk_min") == value(edges, "bike_min") == value(edges, "crossing_min") == [pytest.approx(30)]


@pytest.mark.parametrize("field, mine", [("car_ok", "70000"), ("car_kph", "inf"), ("car_kph", "nan"), ("f_elev", "3000000000")])
def test_a_number_that_does_not_fit_stays_out(field, mine):
    old, _ = network(STREET)
    c, = edited(old, name="Mine")
    assert run(STREET, STREET, [c._replace(field=field, original=None, mine=mine)])[1][0].state == D.OPEN


def test_a_name_that_was_cleared_on_a_marked_street_stays_cleared():
    old, _ = network(STREET)
    row = dict(zip(E.FIELD_NAMES, old[0].values), name=None, name_ar=None, name_en=None, keep_edit=1)
    changes = D.from_marked(tuple(row[k] for k in D.KEYS), row["length_m"], list(row), row.values())
    assert value(run(STREET, STREET, changes)[0], "name") == [None]


def test_edits_with_a_short_key_do_not_replace_each_other():
    rows = [(k, C.Change(C.VALUE, ("7", None, None, None), "name", "Old", "Mine", shape), D.OPEN)
            for k, shape in enumerate((b"a", b"b"), 1)]
    assert D.Edits([], rows).old_rows == []


def test_a_new_edit_wins_over_older_ones_that_disagree():
    old, _ = network(CUT)
    ways = edited(old, name="A")[0], edited(old, name="B")[1]
    joined, = edited(network(STREET)[0], name="Mine")
    found = D.Edits([joined], [(1, ways[0], D.OPEN), (2, ways[1], D.OPEN)])
    edges = found.apply(*network(STREET))
    assert value(edges, "name") == ["Mine"] and found.counts() == {D.KEPT: 1} and found.old_rows == [1, 2]


def test_an_edit_that_fits_only_on_a_part_of_a_street_is_tried_again():
    old, _ = network(STREET)
    street, = edited(old, name="A")
    half = edited(network(CUT)[0], name="B")[0]
    found = D.Edits([], [(1, street, D.OPEN), (2, half, D.OPEN)])
    edges = found.apply(*network(CUT))
    assert value(edges, "name") == ["Old", "A"] and found.counts() == {D.KEPT: 1, D.OPEN: 2} and found.old_rows == []


def meters(*points):
    return fake_gdb.wkb([(p * 100.0, 0.0) if not isinstance(p, tuple) else p for p in points])


def test_streets_that_the_user_merged_leave_no_gap():
    line = meters
    old = [((10.0, "1", "2", 0), line(1, 2), ("Old",)), ((10.0, "2", "4", 1), line(2, 3, 4), ("Old",))]
    for whole in (line(1, 2, 3, 4), line(4, 3, 2, 1)):
        changes = C.find(old, [(old[0][0], whole, ("Old",))], ["name"])
        edges, edits, _, removed, _ = run(CUT, CUT, changes)
        assert {c.kind for c in changes} == {C.SHAPE, C.DELETED}
        assert len(value(edges, "name")) == 2 and not removed and {e.state for e in edits} == {D.OPEN}
    changes = C.find(old, [(old[0][0], line(1, 1.5), ("Old",))], ["name"])
    assert len(run(CUT, CUT, changes)[3]) == 1


def test_a_bike_is_pushed_on_a_footway():
    footway = [(10, {"highway": "footway"}, [1, 2, 3, 4]), *SIDES]
    closed = [(10, {"highway": "footway", "bicycle": "no"}, [1, 2, 3, 4]), *SIDES]
    right, = value(network(footway)[0], "bike_min")
    for now in (closed, footway):
        assert value(run(closed, now, bike_ok=1)[0], "bike_min") == [pytest.approx(right, rel=1e-5)]


def test_a_run_that_did_not_finish_leaves_the_roads_in_charge():
    assert D.Edits([], [(1, change(), D.PENDING)]).changes == []
    assert D.Edits([], [(1, change(), D.PENDING)], everything=True).changes == [change()]
    gone = change(2, None, None, C.DELETED)
    cut = change(3, None, None, C.DELETED)     # the new roads would have had it under this key
    assert D.Edits([gone], [(1, cut, D.PENDING)], applied={gone.key}).back == []
    assert D.Edits([gone], [(1, change(), D.KEPT)], applied={gone.key}).back == [gone]
    other = gone._replace(key=(7.0, "8", "9", 0))       # its row is gone because the user removed it
    assert D.Edits([gone, other], [(1, cut, D.PENDING)], applied={gone.key, other.key}).back == [other]


@pytest.mark.parametrize("lines, gap", [
    ([meters(1, 2), meters(2, 4)], False), ([meters((100, 5), (400, 5))], False),
    ([meters((100, 0), (250, 90), (400, 0))], False),
    ([meters(1, 2)], True), ([meters(1, 2), meters(3, 4)], True), ([meters((100, 50), (400, 50))], True)])
def test_a_deleted_street_that_the_user_drew_again_leaves_no_gap(lines, gap):
    old, _ = network(STREET)
    key, _, row = rows(old)[1 if old[0].values[0] != 10 else 0]
    changes = [C.Change(C.DELETED, key, None, "{}", None, meters(1, 4))]
    changes += [C.Change(C.ADDED, (None,) * 4, None, None, "{}", line) for line in lines]
    assert bool(run(STREET, STREET, changes)[3]) == gap


HALF = [(10, None, [1, 2]), (31, None, [2, 3, 4]), *SIDES]


def test_a_street_of_which_a_part_got_another_id_keeps_its_edits():
    edges, edits, *_ = run(STREET, HALF, name="Mine")
    assert value(edges, "name") == value(edges, "name", 31) == ["Mine"] and [e.state for e in edits] == [D.KEPT] * 2
    old, _ = network(STREET)
    gone = C.find(rows(old), [r for r in rows(old) if r[0][0] != 10], E.FIELD_NAMES)
    assert len(run(STREET, HALF, gone)[3]) == 2
    turned = [(10, None, [1, 2]), (31, None, [4, 3, 2]), *SIDES]
    assert run(STREET, turned, oneway="FT")[1][0].state == D.OPEN
    twice = [*HALF, (32, None, [2, 3, 4])]
    assert run(STREET, twice, name="Mine")[1][0].state == D.OPEN


def test_a_part_that_was_another_street_before_does_not_get_the_edit():
    old, _ = network(STREET)
    edges, ways = network(HALF)
    changes = edited(old, name="Mine")
    assert D.apply(edges, ways, changes, before=lambda way: {2, 4} if way == 31 else set())[1][0].state == D.OPEN


@pytest.mark.parametrize("field", ["highway", "oneway", "car_ok"])
def test_a_value_that_the_network_needs_cannot_be_empty(field):
    old, _ = network(STREET)
    edges, (edit,), *_ = run(STREET, STREET, **{field: None})
    assert edit.state == D.OPEN and value(edges, field) == value(old, field)


def test_a_way_whose_parts_kept_its_id_can_be_edited():
    parts = [(10, None, [1, 2, 3]), (10, None, [3, 4]), *SIDES, (30, {"highway": "service"}, [2, 6])]
    old, _ = network(parts)
    for ends in ((1, 2), (2, 3), (3, 4)):
        change, = [c for c in edited(old, name="Mine") if c.key[1:3] == tuple(map(str, ends))]
        edges, (edit,), *_ = run(parts, parts, [change])
        assert edit.state == D.KEPT and [e.ends for e in edges if e.values[AT["name"]] == "Mine"] == [ends]


def test_a_number_of_the_merge_tool_counts_only_in_the_same_place():
    merged = [(-17, None, [1, 2, 3, 4]), *SIDES]
    change, = [c._replace(shape=b"line") for c in edited(network(merged)[0], way=-17, name="Mine")]
    edges, ways = network(merged)
    here = NODES[1], NODES[4]
    for ends, length, state in ((here, change.length, D.KEPT), (here[::-1], change.length, D.OPEN), (None, change.length, D.OPEN),
                                ((NODES[5], NODES[8]), change.length, D.OPEN), (here, 200.0, D.OPEN)):
        edit, = D.apply(edges, ways, [change._replace(length=length)], ends=lambda _, ends=ends: ends)[1]
        assert edit.state == state


def test_an_edit_does_not_go_to_another_way_when_the_old_ways_are_not_known():
    edges, ways = network([(11, None, [1, 2, 3, 4]), *SIDES])
    assert D.apply(edges, ways, edited(network(STREET)[0], name="Mine"))[1][0].state == D.OPEN


def test_a_line_at_one_end_of_a_short_street_does_not_stand_for_it():
    short = C.Change(C.DELETED, (10.0, "1", "4", 0), None, "{}", None, meters((0, 0), (8, 0)))
    for line, found in (((8, 0), (90, 0)), False), (((0, 1), (8, 1)), True):
        assert bool(D._covered([short, C.Change(C.ADDED, (None,) * 4, None, None, "{}", meters(*line))], C.TOLERANCE)) == found


def test_a_cleared_time_does_not_make_a_street_free():
    old, _ = network(STREET)
    edges, (edit,), *_ = run(STREET, STREET, car_min=None)
    assert edit.state == D.OPEN and value(edges, "car_min") == value(old, "car_min")
    assert run(STREET, STREET, car_min=-1.0)[1][0].state == D.OPEN
    edges, edits, *_ = run(STREET, STREET, car_min=None, car_kph=50.0)
    assert value(edges, "car_min") == [pytest.approx(value(edges, "length_m")[0] * 0.06 / 50, rel=1e-4)]
    edges, edits, *_ = run(STREET, STREET, car_min=None, car_ok=0)
    assert value(edges, "car_min") == [None] and {e.state for e in edits} == {D.KEPT}


def test_a_street_of_the_merge_tool_keeps_its_name_after_its_end_was_moved():
    merged = [(-17, None, [1, 2, 3, 4]), *SIDES]
    name, = edited(network(merged)[0], way=-17, name="Mine")
    moved = name._replace(kind=C.SHAPE, field=None, original=None, mine=None, shape=meters(1, 5))
    places = {meters(1, 4): (NODES[1], NODES[4]), meters(1, 5): (NODES[1], NODES[8])}
    edges, ways = network(merged)
    edits = D.apply(edges, ways, [name._replace(shape=meters(1, 4)), moved], oids=[None, 1], ends=lambda c: places[c.shape])[1]
    assert [e.state for e in edits] == [D.KEPT, D.OPEN]


def test_a_line_at_the_junction_of_a_deleted_loop_does_not_stand_for_it():
    loop = C.Change(C.DELETED, (10.0, "1", "1", 0), None, "{}", None, meters((0, 0), (90, 0), (90, 90), (0, 0)))
    for line, found in (((0, 0), (0, -90)), False), (((0, 0), (91, 1), (90, 90)), True):
        assert bool(D._covered([loop, C.Change(C.ADDED, (None,) * 4, None, None, "{}", meters(*line))], C.TOLERANCE)) == found


RING = [(10, None, [1, 2, 3, 7, 1]), (21, {"highway": "service"}, [1, 5]), (23, {"highway": "service"}, [3, 4])]


@pytest.mark.parametrize("half", (0, 1))
def test_an_edit_on_a_ring_survives_a_new_vertex_and_a_new_side_street(monkeypatch, half):
    monkeypatch.setitem(NODES, 9, (50.0015, 26.0))
    old = network(RING)[0]
    was = rows(old)
    ring = [i for i, (key, *_) in enumerate(was) if key[0] == 10]
    assert len(ring) == 2
    name = [tuple("Mine" if i == ring[half] and n == "name" else v for n, v in zip(E.FIELD_NAMES, row))
            for i, (*_, row) in enumerate(was)]
    changes = C.find(was, [(key, shape, row) for (key, shape, _), row in zip(was, name)], E.FIELD_NAMES)
    new = [(10, None, [1, 9, 2, 3, 7, 1]), *RING[1:], (30, {"highway": "service"}, [2, 6])]
    edges, edits, *_ = run(RING, new, changes)
    assert value(edges, "name") == (["Old", "Old", "Mine"] if half else ["Mine", "Mine", "Old"])
    assert {e.state for e in edits} == {D.KEPT}


def test_the_length_of_the_roads_now_wins_over_the_one_of_an_older_edit():
    now, = edited(network(STREET)[0], name="Mine")
    older = now._replace(field="ft_delay", original="0", mine="2", length=now.length * 0.9)
    edges, ways = network([(11, None, [1, 2, 3, 4]), *SIDES])
    D.apply(edges, ways, [now, older], oids=[None, 1], before=lambda way: {1, 4} if way == 10 else set())
    assert value(edges, "name", 11) == ["Mine"]


def test_a_time_that_osm_took_over_is_not_an_edit_any_more():
    time, = value(network(STREET)[0], "car_min")
    edges, (edit,), original, *_ = run(STREET, STREET, car_min=time * 1.0002, tags={})
    assert edit.state == D.SAME and [time] == value(edges, "car_min") == [o["car_min"] for o in original.values()]


def test_the_case_of_a_field_name_does_not_make_another_edit():
    found = D.Edits([change(field="checked", mine="4")], [(1, change(field="Checked", mine="3"), D.PENDING)], everything=True)
    assert [(c.field, c.mine) for c in found.changes] == [("checked", "4")] and found.old_rows == [1]


def test_a_street_that_the_user_opens_keeps_to_its_speed_limit():
    closed = [(10, {"highway": "residential", "motor_vehicle": "no", "maxspeed": "10"}, [1, 2, 3, 4]), *SIDES]
    assert value(run(closed, closed, car_ok=1)[0], "car_kph") == [8.0]
    assert value(run(closed, closed, car_ok=1, maxspeed_kph=20.0)[0], "car_kph") == [16.0]
    assert value(run(closed, closed, car_ok=1, maxspeed_kph=None)[0], "car_kph") == [25.0]


def test_a_street_that_the_user_opens_in_a_town_is_as_fast_as_the_others():
    closed = [(10, {"highway": "secondary", "motor_vehicle": "no"}, [1, 2, 3, 4]), *SIDES]
    changes = edited(network(closed)[0], car_ok=1)
    for area in ("rural", "urban"):
        edges, ways = network(closed)
        for e in edges:
            e.area = area
        out = D.apply(edges, ways, changes, before=lambda way: set())[0]
        assert value(out, "car_kph") == [D.rules.car_speed({"highway": "secondary"}, area=area)]


def test_a_ferry_opened_for_walking_keeps_its_time_when_its_car_speed_changes():
    ferry = [(10, {"route": "ferry", "duration": "00:30", "foot": "no", "bicycle": "no", "motor_vehicle": "yes"},
              [1, 2, 3, 4]), *SIDES]
    assert value(run(ferry, ferry, foot_ok=1, car_kph=25.0)[0], "walk_min") == [pytest.approx(30)]


def test_a_row_without_a_field_deletes_nothing():
    edges, (edit,), _, removed, _ = run(STREET, STREET, [change(10, None)])
    assert value(edges, "name") == ["Old"] and removed == [] and edit.state == D.OPEN


def test_a_date_in_the_record_is_the_same_as_in_the_roads():
    day = datetime.datetime(2026, 12, 27)
    old, new = (((10.0, "1", "4", 0), b"", (10.0, "1", "4", 0, name, when)) for name, when in (("Old", str(day)), ("Mine", day)))
    assert [c.field for c in C.find([old], [new], [*D.KEYS, "name", "checked_on"])] == ["name"]


@pytest.mark.parametrize("cut", ([], [(30, {"highway": "service"}, [3, 4])]))
def test_a_loop_that_osm_turned_keeps_the_direction_of_the_user_on_the_ground(cut):
    side = (21, {"highway": "service"}, [1, 5])
    old = network([(10, None, [1, 2, 3, 7, 1]), side])[0]
    line = meters(*(NODES[n] for n in (1, 2, 3, 7, 1)))
    changes = [c._replace(shape=line) for c in edited(old, oneway="FT")]
    for refs, oneway in (([1, 2, 3, 7, 1], "FT"), ([1, 7, 3, 2, 1], "TF")):
        edges = run(STREET, [(10, None, refs), side, *cut], changes)[0]
        assert set(value(edges, "oneway")) == {oneway}


def test_an_older_edit_of_a_turned_loop_is_judged_by_its_own_line():
    side = (21, {"highway": "service"}, [1, 5])
    old = network([(10, None, [1, 2, 3, 7, 1]), side])[0]
    line, back = (meters(*(NODES[n] for n in refs)) for refs in ([1, 2, 3, 7, 1], [1, 7, 3, 2, 1]))
    delay, way = edited(old, oneway="FT", ft_delay=9.0)[::-1]
    assert (delay.field, way.field) == ("ft_delay", "oneway")
    edges, ways = network([(10, None, [1, 7, 3, 2, 1]), side])
    out = D.apply(edges, ways, [way._replace(shape=back, mine="TF"), delay._replace(shape=line)], oids=[None, 1])
    assert value(out[0], "oneway") == ["TF"] and value(out[0], "ft_delay") == [0.0]
    assert {e.change.field: e.state for e in out[1]} == {"oneway": D.KEPT, "ft_delay": D.OPEN}
    # the next run without the roads has only the new line
    part, = (e for e in D.apply(*network([(10, None, [1, 7, 3, 2, 1]), side]), [way._replace(shape=line)])[1])
    assert part.change.mine == "TF" and part.coords == network([(10, None, [1, 7, 3, 2, 1]), side])[0][0].coords


def test_a_conflict_stays_flagged_when_osm_cuts_the_street():
    edits = D.Edits([], [(1, change(10), D.CHECK)], everything=True)
    edits.apply(*network(CUT))
    edits.verify()
    assert [e.state for e in edits.edits] == [D.CHECK, D.CHECK]


def test_an_edit_on_a_side_of_a_ring_stays_there_when_osm_turns_the_ring():
    # sides 1-2-3 and 3-7-6-5-1
    old = [(10, None, [1, 2, 3, 7, 6, 5, 1]), (21, {"highway": "service"}, [1, 8]), (24, {"highway": "service"}, [3, 4])]
    new = [(10, None, [1, 5, 6, 7, 3, 2, 1]), *old[1:]]
    edges, _ = network(old)
    was = rows(edges)
    side = min((e for e in edges if e.values[0] == 10), key=lambda e: e.values[AT["length_m"]])
    now = [(k, s, tuple("Mine" if edges[i] is side and n == "name" else v for n, v in zip(E.FIELD_NAMES, row)))
           for i, (k, s, row) in enumerate(was)]
    out = run(old, new, C.find(was, now, E.FIELD_NAMES))[0]
    mine, = (e for e in out if e.values[AT["name"]] == "Mine")
    assert set(mine.coords) == set(side.coords)


def test_an_edit_on_a_ring_with_equal_sides_never_moves_to_the_other_side():
    # sides 1-2-6 and 6-5-1 have the same length
    old = [(10, None, [1, 2, 6, 5, 1]), (21, {"highway": "service"}, [1, 8]), (24, {"highway": "service"}, [6, 4])]
    was = rows(network(old)[0])
    for side in (0, 1):
        now = [(k, s, tuple("Mine" if i == side and n == "name" else v for n, v in zip(E.FIELD_NAMES, row)))
               for i, (k, s, row) in enumerate(was)]
        changes = C.find(was, now, E.FIELD_NAMES)
        assert value(run(old, old, changes)[0], "name") == ["Mine" if i == side else "Old" for i in (0, 1)]
        edges, (edit,), *_ = run(old, [(10, None, [1, 5, 6, 2, 1]), *old[1:]], changes)
        assert value(edges, "name") == ["Old", "Old"] and edit.state == D.OPEN


def test_a_deleted_side_of_a_ring_that_begins_at_another_node_now_never_takes_the_other_side():
    old = network(RING)[0]
    for side in [e for e in old if e.values[0] == 10]:
        gone = C.find(rows(old), [r for e, r in zip(old, rows(old)) if e is not side], E.FIELD_NAMES)
        for refs in ([2, 3, 7, 1, 2], [7, 1, 2, 3, 7], [3, 2, 1, 7, 3]):
            removed = run(RING, [(10, None, refs), *RING[1:]], gone)[3]
            assert all(set(e.coords) <= set(side.coords) for e in removed)


@pytest.mark.parametrize("field", ["ft_delay", "tf_delay"])
def test_a_negative_delay_is_not_taken(field):
    edges, (edit,), *_ = run(STREET, STREET, **{field: -60.0})
    assert edit.state == D.OPEN and value(edges, field) == value(network(STREET)[0], field)


def test_an_edit_on_a_street_of_the_merge_tool_does_not_go_to_another_number():
    edges, (edit,), *_ = run([(-17, None, [1, 2, 3, 4]), *SIDES], [(-18, None, [1, 2, 3, 4]), *SIDES],
                             edited(network([(-17, None, [1, 2, 3, 4]), *SIDES])[0], -17, name="Mine"))
    assert edit.state == D.OPEN and value(edges, "name", -18) == ["Old"]


ROUND = {1: (50.0, 26.0), 2: (50.001, 26.0), 3: (50.001, 26.001), 4: (50.0, 26.0012)}


@pytest.fixture
def roundabout(monkeypatch):
    """A ring 1-2-3-4-1 with a side street at each node, so four edges."""
    monkeypatch.setattr("test_edits.NODES", {**ROUND, **{n + 4: (x + 0.0005, y + 0.003) for n, (x, y) in ROUND.items()}})
    return [(20 + n, {"highway": "service"}, [n, n + 4]) for n in ROUND]


@pytest.mark.parametrize("new", [
    [(10, None, [3, 4, 1, 2]), (11, None, [2, 3])], [(10, None, [2, 1, 4, 3]), (11, None, [2, 3])],
    [(10, None, [3, 2, 1, 4, 3])], [(10, None, [2, 1, 4, 3, 2])]])
def test_an_edit_on_a_roundabout_that_osm_cut_or_began_elsewhere_stays_on_its_part(roundabout, new):
    old = [(10, None, [1, 2, 3, 4, 1]), *roundabout]
    edges = network(old)[0]
    for part in [e for e in edges if e.values[0] == 10]:
        gone = C.find(rows(edges), [r for e, r in zip(edges, rows(edges)) if e is not part], E.FIELD_NAMES)
        before, ways = network([*new, *roundabout])
        removed = D.apply(before, ways, gone, before=lambda way: {1, 2, 3, 4} if way == 10 else set())[3]
        assert all(set(e.coords) == set(part.coords) for e in removed)
        if set(part.coords) == {ROUND[2], ROUND[3]}:
            assert len(removed) == 1


def test_two_edited_parts_of_a_ring_that_osm_joined_keep_their_edit(roundabout):
    old = [(10, None, [1, 2, 3, 4, 1]), *roundabout]
    edges = network(old)[0]
    was = rows(edges)
    now = [(k, s, tuple("Mine" if k[0] == 10 and k[3] in (1, 2) and n == "name" else v for n, v in zip(E.FIELD_NAMES, row)))
           for k, s, row in was]
    out, edits, *_ = run(old, [old[0], *(w for w in roundabout if w[0] != 23)], C.find(was, now, E.FIELD_NAMES))
    assert value(out, "name") == ["Old", "Mine", "Old"] and {e.state for e in edits} == {D.KEPT}


def test_a_street_that_bends_a_little_to_the_other_side_now_keeps_its_edit(monkeypatch):
    monkeypatch.setitem(NODES, 2, (50.002, 26.00005))
    changes = edited(network(STREET)[0], name="Mine")
    monkeypatch.setitem(NODES, 2, (50.002, 25.99995))
    assert value(run(STREET, STREET, changes)[0], "name") == ["Mine"]


def test_an_edit_does_not_go_to_a_new_street_that_is_as_long_as_the_edited_one_was(monkeypatch):
    changes = edited(network(STREET)[0], name="Mine")
    length = changes[0].length
    for n, place in {2: (50.002, 26.0003), 3: (50.003, 25.9997), 10: (50.0025, 25.99999)}.items():      # drawn again
        monkeypatch.setitem(NODES, n, place)
    edges, ways = network([*STREET, (40, {"highway": "service", "name": "New"}, [1, 10, 4])])
    new, = value(edges, "length_m", 40)
    assert abs(new - length) < 1 and abs(value(edges, "length_m")[0] - length) > 0.01 * length + 1
    D.apply(edges, ways, changes, before=lambda way: {1, 4} if way == 10 else set())
    assert value(edges, "name") == ["Mine"] and value(edges, "name", 40) == ["New"]


def test_the_bend_of_a_line_is_the_same_in_degrees_and_on_a_map():
    arc = [(x, 0.3 * (x / 100 - x * x / 10000) * 400) for x in range(0, 101, 10)]
    for lat in (0, 25, 52):
        degrees = [(10 + x / 111320 / np.cos(np.radians(lat)), lat + y / 111320) for x, y in arc]
        assert D._bend(degrees) == pytest.approx(D._bend([(x + 5e5, y + 3e6) for x, y in arc]), abs=0.002)


@pytest.mark.parametrize("field", ["oneway", "bike_oneway"])
@pytest.mark.parametrize("wrong", ["ft", "No", "X"])
def test_a_direction_that_the_network_does_not_know_is_not_taken(field, wrong):
    edges, (edit,), *_ = run(STREET, STREET, **{field: wrong})
    assert edit.state == D.OPEN and value(edges, field) == ["B"]


def test_a_street_beside_the_deleted_one_stays_when_osm_cuts_it_later(monkeypatch):
    monkeypatch.setitem(NODES, 9, (50.0025, 25.9999))
    monkeypatch.setitem(NODES, 10, (50.003, 25.998))
    beside = (11, {"highway": "service"}, [1, 9, 4])
    old, _ = network([*STREET, beside])
    gone = C.find(rows(old), [r for r in rows(old) if r[0][0] != 10], E.FIELD_NAMES)
    edges, ways = network([beside, *SIDES, (30, {"highway": "service"}, [9, 10])])
    assert len(value(edges, "length_m", 11)) == 2
    _, (edit,), _, removed, _ = D.apply(edges, ways, gone, before=lambda way: {1, 4} if way in (10, 11) else set())
    assert removed == [] and edit.state == D.OPEN


def test_an_edit_on_a_part_of_a_roundabout_that_osm_removed_does_not_go_to_the_rest(roundabout):
    old = [(10, None, [1, 2, 3, 4, 1]), *roundabout]
    edges = network(old)[0]
    was = rows(edges)
    part = [i for i, (key, *_) in enumerate(was) if key[0] == 10 and key[3] == 1]
    named = [(k, s, tuple("Mine" if i in part and n == "name" else v for n, v in zip(E.FIELD_NAMES, row)))
             for i, (k, s, row) in enumerate(was)]
    for now in ([r for i, r in enumerate(was) if i not in part], named):
        left, ways = network([(10, None, [3, 4, 1, 2]), *roundabout])
        out, (edit,), _, removed, _ = D.apply(left, ways, C.find(was, now, E.FIELD_NAMES),
                                              before=lambda way: {1, 2, 3, 4} if way == 10 else set())
        assert removed == [] and value(out, "name") == ["Old"] * 3 and edit.state == D.OPEN


def test_a_mode_is_open_or_closed():
    assert run(STREET, STREET, car_ok=2)[1][0].state == D.OPEN
    row = change(field="ONEWAY", mine="X")
    assert D.Edits([], [(1, row, None)], everything=True).changes[0].field == "oneway"


@pytest.mark.parametrize("change", ["moved", "removed", "gap", "turned"])
@pytest.mark.parametrize("kind", ["name", "delete"])
def test_an_edit_on_half_of_a_roundabout_never_goes_to_the_two_parts_of_the_other_half(monkeypatch, kind, change):
    # eight nodes, side streets at 1, 5 and 7: the parts 5-7 and 7-1 together are as long as the edited 1-5
    circle = {n: (50 + 0.0002 * np.cos(n * np.pi / 4), 26 + 0.00018 * np.sin(n * np.pi / 4)) for n in range(1, 9)}
    arms = {n + 10: (50 + 4 * (circle[n][0] - 50), 26 + 4 * (circle[n][1] - 26)) for n in (1, 5, 7)}
    monkeypatch.setattr("test_edits.NODES", {**circle, **arms})
    sides = [(20 + n, {"highway": "service"}, [n, n + 10]) for n in (1, 5, 7)]
    old = [(10, None, [*range(1, 9), 1]), *sides]
    edges = network(old)[0]
    was = rows(edges)
    mine, = (i for i, e in enumerate(edges) if e.values[0] == 10 and e.ends == (1, 5))
    if kind == "delete":
        now = [row for i, row in enumerate(was) if i != mine]
    else:
        now = [(k, s, tuple("Mine" if i == mine and n == "name" else v for n, v in zip(E.FIELD_NAMES, row)))
               for i, (k, s, row) in enumerate(was)]
    changes = C.find(was, now, E.FIELD_NAMES)
    if change == "moved":
        x, y = circle[3]
        monkeypatch.setitem(NODES, 3, (50 + 1.2 * (x - 50), 26 + 1.2 * (y - 26)))
    refs = {"moved": old[0][2], "removed": [5, 6, 7, 8, 1], "gap": [3, 4, 5, 6, 7, 8, 1, 2],
            "turned": [1, 8, 7, 6, 5]}[change]
    out, edits, _, removed, _ = D.apply(*network([(10, None, refs), *sides]), changes,
                                        before=lambda way: {1, 5, 7} if way == 10 else {way - 20, way - 10})
    other = [e for e in out if e.values[0] == 10 and not {circle[2], circle[4]} & set(e.coords)]
    assert len(other) == 2 and {e.values[AT["name"]] for e in other} == {"Old"} and not removed
    assert {e.state for e in edits} == {D.OPEN}
