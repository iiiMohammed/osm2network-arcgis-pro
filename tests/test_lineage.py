import csv

import pytest

from osm2network import lineage as L


def changes(old, new):
    return list(L.compare(L.directions("old", old), L.directions("new", new)))


def test_identity_is_independent_of_vertex_shift_and_cursor_order():
    rows = changes([(91, 1, 2, 4), (80, 8, 7, 2)], [(80, 8, 7, 7), (91, 1, 2, 0)])
    assert len(rows) == 4 and {r[0] for r in rows} == {"matched"}
    assert ("matched", "old:91:1:2:FT:4", "new:91:1:2:FT:0") in rows
    assert ("matched", "old:91:2:1:TF:4", "new:91:2:1:TF:0") in rows
    rows = changes([(1, 10, 20, 0)], [(1, 20, 10, 0)])
    assert ("reversed", "old:1:10:20:FT:0", "new:1:10:20:TF:0") in rows


def test_split_merge_stay_directional_and_require_an_ordered_chain():
    whole = [(90, 1, 3, 1)]
    parts = [(90, 1, 2, 1), (90, 2, 3, 5)]
    rows = changes(whole, parts)
    assert len(rows) == 4 and all(r[0] == "split" for r in rows)
    assert rows[-2:] == [("split", "old:90:3:1:TF:1", "new:90:3:2:TF:5"),
                         ("split", "old:90:3:1:TF:1", "new:90:2:1:TF:1")]
    assert [r[0] for r in changes(parts, whole)] == ["merged"] * 4
    assert {r[0] for r in changes(whole, [(90, 1, 2, 1), (90, 2, 3, 0)])} == {"added", "removed"}


@pytest.mark.parametrize("old,new", [
    ([(1, 2, 3, 0)], [(2, 2, 3, 0)]),
    ([(1, 5, 5, 2)], [(1, 5, 5, 2)]),
    ([(1, 2, 3, 0), (1, 2, 3, 1)], [(1, 2, 3, 0)]),
])
def test_ambiguous_never_migrated(old, new):
    rows = changes(old, new)
    assert len(rows) == 2 * (len(old) + len(new))
    assert all(status == "ambiguous" and not (a and b) for status, a, b in rows)


def test_invalid_sources_are_rejected():
    rows = list(L.directions("first", [(1, 2, 3, 0)]))
    for invalid in ([], rows[:1], rows + rows, rows + [rows[0]._replace(snapshot="third")]):
        with pytest.raises(ValueError):
            list(L.compare(invalid, L.directions("next", [(1, 2, 3, 0)])))
    with pytest.raises(ValueError, match="different snapshot"):
        list(L.compare(rows, rows))
    for row in [(1, 2, 3, -1), (1, 0, 3, 1), (float(2**54), 2, 3, 4)]:
        with pytest.raises(ValueError):
            list(L.directions("first", [row]))


def test_export_compare_read_only(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import sys

    def cursor(fc, fields):
        assert fields == ["osm_id", "from_node", "to_node", "way_pos"]
        return nullcontext([(1.0, "10000000000000001", "30", 0)])

    monkeypatch.setitem(sys.modules, "arcpy", SimpleNamespace(da=SimpleNamespace(SearchCursor=cursor)))
    a, b, result = [str(tmp_path / f) for f in ("a.csv", "b.csv", "result.csv")]
    for name, path in (("first", a), ("second", b)):
        L.main(["export", "roads", name, path])
    L.main(["compare", a, b, result])
    with open(result) as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2 and rows[0]["previous"] == "first:1:10000000000000001:30:FT:0"
    with pytest.raises(FileExistsError):
        L.main(["compare", a, b, result])


def test_export_leaves_out_drawn_streets_and_no_partial_file(tmp_path, monkeypatch, capsys):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import sys

    rows = [(1.0, "2", "3", 0), (None, None, None, None), (None, "", "5", None), (4.0, "5", "6", 0)]
    monkeypatch.setitem(sys.modules, "arcpy", SimpleNamespace(
        da=SimpleNamespace(SearchCursor=lambda fc, fields: nullcontext(iter(rows)))))
    path = tmp_path / "a.csv"
    L.main(["export", "roads", "first", str(path)])
    assert [s.way for s in L.read(path)] == [1, 1, 4, 4]
    assert "2 streets without an OSM way" in capsys.readouterr().err

    for bad in ([(1.5, "2", "3", 0)], [(1.0, "", "3", 0)], [(1.0, "2", "3", None)]):
        rows[:] = [(1.0, "2", "3", 0), *bad]
        with pytest.raises(ValueError):
            L.main(["export", "roads", "second", str(tmp_path / "b.csv")])
    rows[:] = [(None, None, None, None)]
    with pytest.raises(ValueError, match="nothing to compare"):
        L.main(["export", "roads", "second", str(tmp_path / "b.csv")])
    with pytest.raises(ValueError):     # one snapshot, twice
        L.main(["compare", str(path), str(path), str(tmp_path / "c.csv")])
    assert [p.name for p in tmp_path.iterdir()] == ["a.csv"]


def test_competing_chains_do_not_depend_on_cursor_order():
    old = [(1, 1, 4, 0), (1, 4, 2, 2), (1, 2, 5, 3)]
    new = [(1, 1, 2, 0), (1, 2, 3, 1), (1, 3, 4, 2), (1, 4, 5, 3)]
    rows = changes(old, new)
    assert sorted(rows) == sorted(changes(old[::-1], new[::-1]))
    assert {r[0] for r in rows} == {"ambiguous"}


def test_chain_cannot_skip_intermediate_segments_of_the_same_way():
    old = [(1, 1, 3, 0)]
    new = [(1, 1, 2, 0), (1, 7, 8, 1), (1, 2, 3, 2)]
    assert {r[0] for r in changes(old, new)} == {"added", "removed"}
