"""The compact record of a layer finds exactly the rows that changed."""
import datetime
import random

import pytest

from osm2network import snapshot as Q

NAMES = ["name", "number", "own", "seen"]
ROWS = [(k, b"line%d" % k, "street %d" % (k % 7) if k % 5 else None, k / 3 if k % 4 else None, None,
         datetime.datetime(2026, 1, 1 + k % 28)) for k in range(1, 1000)]


def found(old, new, names=NAMES):
    a, b = Q.differences(list(Q.blocks(NAMES, old)), names, new)
    return [line for _, line, _ in a], [line for _, line, _ in b]


@pytest.fixture(params=[1, 7, 100000], autouse=True)
def size(request, monkeypatch):
    monkeypatch.setattr(Q, "SIZE", request.param)


def test_the_same_rows_have_no_differences():
    assert found(ROWS, ROWS) == ([], [])
    assert found([], []) == ([], [])


def test_each_kind_of_change_is_found():
    new = list(ROWS)
    new[10] = (*new[10][:2], "other", *new[10][3:])
    new[20] = (*new[20][:3], 5.5, *new[20][4:])
    new[30] = (*new[30][:4], "mine", new[30][5])
    new[40] = (new[40][0], b"moved", *new[40][2:])
    new[4] = (*new[4][:2], "", *new[4][3:])          # an empty text is no value
    assert ROWS[4][2] is None
    gone = new.pop(50)
    new.append((5000, b"added", None, None, None, None))
    a, b = found(ROWS, new)
    assert a == [ROWS[k][1] for k in (10, 20, 30, 40)] + [gone[1]]
    assert b == [new[k][1] for k in (10, 20, 30, 40)] + [b"added"]


def test_a_number_that_was_cleared_or_filled_is_a_change():
    new = [(*row[:3], 1.0 if row[3] is None else None, *row[4:]) for row in ROWS]
    assert list(map(len, found(ROWS, new))) == [999, 999]


def test_other_ids_and_another_order_lose_nothing():
    new = [(k, *row[1:]) for k, row in enumerate(random.Random(1).sample(ROWS, len(ROWS)), 10)]
    a, b = found(ROWS, new)
    # what is left out on one side is left out on the other
    assert sorted({r[1] for r in ROWS} - set(a)) == sorted({r[1] for r in ROWS} - set(b))


def test_values_come_back_as_they_were():
    changed = [(row[0], b"", *row[2:]) for row in ROWS]
    old, _ = Q.differences(list(Q.blocks(NAMES, ROWS)), ["number", "gone", "name", "seen"], [
        (row[0], row[1], row[3], None, row[2], row[5]) for row in changed])
    assert [values for _, _, values in old] == [(row[3], None, row[2], str(row[5])) for row in ROWS]


def test_a_large_whole_number_stays_exact():
    row = (1, b"", 2 ** 60 + 1)
    assert Q.Block(Q.pack(["n"], [row])).row(0, ["n"])[2] == (2 ** 60 + 1,)
    assert Q.differences([Q.pack(["n"], [row])], ["n"], [(1, b"", 2 ** 60)])[1]


def test_a_field_that_became_text_is_compared():
    rows = [(1, b"", 5.0)]
    assert Q.differences([Q.pack(["n"], rows)], ["n"], [(1, b"", "five")])[1] == [(1, b"", ("five",))]


def test_rows_that_are_not_in_the_order_of_their_ids_show_the_right_change():
    old = [(2, b"b", "old"), (1, b"a", "old")]
    rows = Q.differences(list(Q.blocks(["name"], old)), ["name"], [(2, b"b", "new"), old[1]])
    assert all(2 in [row[0] for row in side] for side in rows)      # another equal row does no harm
