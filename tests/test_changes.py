"""Finding the edits of a user without ArcGIS."""
import json
import random
import struct
import time

import pytest

from osm2network import changes as C

FIELDS = ["name", "car_kph"]


def wkb(*lines):
    single = [struct.pack("<BII", 1, 2, len(p)) + b"".join(struct.pack("<2d", *xy) for xy in p) for p in lines]
    return single[0] if len(lines) == 1 else struct.pack("<BII", 1, 5, len(lines)) + b"".join(single)


def street(way, points, name="A", kph=30.0):
    return (float(way), "1", "2", 0), wkb(points), (name, kph)


LINE = [(0.0, 0.0), (100.0, 0.0), (100.0, 80.0)]
OLD = [street(1, LINE), street(2, [(0.0, 0.0), (0.0, 50.0)]), street(3, [(9.0, 9.0), (20.0, 9.0)])]


def kinds(new, old=OLD):
    return [(c.kind, int(c.key[0]), c.field, c.original, c.mine) for c in C.find(old, new, FIELDS)]


def test_nothing_changed_in_any_order():
    assert kinds(OLD) == kinds(OLD[::-1]) == []


def test_changed_values_name_the_field_and_both_values():
    new = [street(1, LINE, "B", 50.0), *OLD[1:]]
    assert kinds(new) == [("value", 1, "name", "A", "B"), ("value", 1, "car_kph", "30", "50")]


def test_an_emptied_text_is_an_edit_only_when_there_was_one():
    assert kinds([street(1, LINE, ""), *OLD[1:]]) == [("value", 1, "name", "A", None)]
    assert kinds([street(1, LINE, "")], [street(1, LINE, None)]) == []


def test_a_deleted_and_a_drawn_street_are_saved_whole():
    drawn = (None, None, None, None), wkb([(5.0, 5.0), (6.0, 6.0)]), ("New", None)
    deleted, added = C.find(OLD, [*OLD[1:], drawn], FIELDS)
    assert (deleted.kind, json.loads(deleted.original), deleted.shape) == ("deleted", {"name": "A", "car_kph": 30.0}, OLD[0][1])
    assert (added.kind, json.loads(added.mine), added.shape) == ("added", {"name": "New"}, drawn[1])


def test_a_street_that_pro_only_cut_in_two_has_not_changed():
    cut = [street(1, [(0.0, 0.0), (40.0, 0.0001)]), street(1, [(40.0, 0.0001), (100.0, 0.0), (100.0, 80.0)])]
    assert kinds([*OLD[1:], *cut]) == kinds([*OLD[1:], *cut[::-1]]) == []


def test_an_edit_on_one_half_of_a_cut_street_keeps_the_line_of_that_half():
    half = [(40.0, 0.0), (100.0, 0.0), (100.0, 80.0)]
    change, = C.find(OLD, [street(1, [(0.0, 0.0), (40.0, 0.0)]), street(1, half, kph=20.0), *OLD[1:]], FIELDS)
    assert (change.kind, change.field, change.mine, change.shape) == ("part", "car_kph", "20", wkb(half))


def test_a_missing_piece_of_a_cut_street_is_not_silent():
    assert kinds([street(1, [(0.0, 0.0), (40.0, 0.0)]), *OLD[1:]]) == [("shape", 1, None, None, None)]


def test_a_cut_street_with_a_changed_half_is_not_deleted():
    a, b = [(0.0, 0.0), (40.0, 0.0)], [(40.0, 0.0), (100.0, 0.0), (100.0, 80.0)]
    moved = [street(1, a), street(1, [(40.0, 0.0), (100.0, 9.0), (100.0, 80.0)]), *OLD[1:]]
    assert [k[:2] for k in kinds(moved)] == [("shape", 1), ("added", 1)]
    gap = [street(1, a), street(1, [(100.0, 0.0), (100.0, 80.0)]), *OLD[1:]]
    assert [k[:2] for k in kinds(gap)] == [("shape", 1), ("added", 1)]
    same = [street(1, a, "Mine"), street(1, b, "Mine", 20.0), *OLD[1:]]
    assert kinds(same) == [("value", 1, "name", "A", "Mine"), ("part", 1, "car_kph", "30", "20")]


def test_a_moved_barrier_is_a_new_shape():
    old, new = ([((5.0,), struct.pack("<BIdd", 1, 1, x, 0.0), ("gate",))] for x in (1.0, 9.0))
    assert [c.kind for c in C.find(old, new, ["barrier"])] == ["shape"]


def test_a_copy_of_a_street_is_a_new_street():
    copy = street(1, [(0.0, 7.0), (100.0, 7.0)], "Copy")
    assert [k[:2] for k in kinds([copy, *OLD])] == [("added", 1)]
    assert [k[:2] for k in kinds([*OLD, street(1, LINE)])] == [("added", 1)]     # exactly on top of it


def test_a_moved_line_is_a_new_shape_and_a_turned_one_is_not():
    assert kinds([street(1, [(0.0, 0.0), (100.0, 3.0), (100.0, 80.0)]), *OLD[1:]]) == [("shape", 1, None, None, None)]
    assert kinds([street(1, LINE[::-1]), *OLD[1:]]) == []


def test_a_cut_ring_has_not_changed():
    ring = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
    old = [street(1, ring)]
    assert kinds([street(1, ring[:3]), street(1, ring[2:])], old) == []
    assert kinds([street(1, ring[::-1])], old) == []


@pytest.mark.parametrize("kind, extra", [(2, 0), (1002, 1), (2002, 1), (3002, 2), (0x80000002, 1), (0x40000002, 1),
                                         (0xC0000002, 2)])
def test_z_and_m_values_are_left_out(kind, extra):
    line = struct.pack("<BII", 1, kind, 2) + struct.pack("<%dd" % (4 + 2 * extra), 1, 2, *[9] * extra, 3, 4, *[9] * extra)
    assert C.parts(line) == [[(1, 2), (3, 4)]]
    assert C.parts(struct.pack(">BII4d", 0, 2, 2, 1, 2, 3, 4)) == [[(1, 2), (3, 4)]]
    assert C.parts(wkb(LINE, LINE)) == [LINE, LINE] and C.parts(b"") == []


@pytest.mark.parametrize("seed", range(20))
def test_random_edits_are_found_exactly(seed):
    pick = random.Random(seed)
    old = [street(way, [(way * 50.0, 0.0), (way * 50.0 + pick.uniform(5, 40), 0.0), (way * 50.0 + 40, pick.uniform(5, 99))],
                  pick.choice([None, "A", "B"]), float(pick.randint(5, 120))) for way in range(400)]
    new, expected = [], []
    for row in old:
        way, (name, kph) = int(row[0][0]), row[2]
        what = pick.choice(["same"] * 12 + ["value", "deleted", "added", "cut", "shape"])
        line = C.parts(row[1])[0]
        if what == "value":
            new.append(street(way, line, name, kph + 1))
            expected.append(("value", way, "car_kph"))
        elif what == "deleted":
            expected.append(("deleted", way, None))
        elif what == "cut":
            t = pick.random()
            middle = tuple(round(a + t * (b - a), 4) for a, b in zip(line[0], line[1]))
            new += [street(way, [line[0], middle], name, kph), street(way, [middle, *line[1:]], name, kph)]
        elif what == "shape":
            new.append(street(way, [line[0], line[2]], name, kph))
            expected.append(("shape", way, None))
        else:
            new.append(row)
            if what == "added":
                new.append(((None,) * 4, wkb([(1.0, way), (2.0, way)]), ("New", None)))
                expected.append(("added", None, None))
    if seed % 2:
        pick.shuffle(new)
    found = [(c.kind, c.key[0] and int(c.key[0]) if c.key[0] is not None else None, c.field) for c in C.find(old, new, FIELDS)]
    assert sorted(found, key=repr) == sorted(expected, key=repr)


@pytest.mark.parametrize("oneway, ft, tf, expected", [
    ("FT", 5.0, 0.0, [("oneway", "TF")]), ("TF", 5.0, 0.0, []), ("B", 5.0, 0.0, [("oneway", "B")]),
    ("TF", 5.0, 9.0, [("ft_delay", "9")])])
def test_a_turned_one_way_street_keeps_its_meaning(oneway, ft, tf, expected):
    fields = ["oneway", "ft_delay", "tf_delay"]
    for line, kinds in ((LINE[::-1], []), ([(100.0, 80.0), (90.0, 3.0), (0.0, 0.0)], ["shape"])):
        found = C.find([((1,), wkb(LINE), ("FT", 5.0, 0.0))], [((1,), wkb(line), (oneway, ft, tf))], fields)
        assert [c.kind for c in found if c.kind != "value"] == kinds
        assert [(c.field, c.mine) for c in found if c.kind == "value"] == expected


def test_many_edited_rows_without_a_key_are_compared_quickly():
    old = [((), b"%d" % i, (i, None)) for i in range(20000)]
    new = [(key, line, (i, "x")) for key, line, (i, _) in old]
    start = time.perf_counter()
    assert C.differ(old, new) and not C.differ(old, old[::-1])
    assert time.perf_counter() - start < 5


def test_a_closed_line_that_was_turned_and_moved_has_another_direction():
    ring = [(0, 0), (10, 0), (10, 10), (0, 0)]
    old, new = wkb(ring), wkb([(0, 0), (10, 13), (10, 0), (0, 0)])
    assert C._is_turned(old, new) and not C._is_turned(old, wkb([(0, 0), (10, 0), (10, 13), (0, 0)]))
