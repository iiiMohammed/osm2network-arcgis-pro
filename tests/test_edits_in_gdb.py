"""The way of an edit through the layers: saved, put back, compared again. In a geodatabase in memory."""
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import fake_gdb
import numpy as np
import pytest
from test_arcgis_ops import ops  # noqa: F401
from test_edits import AT, CUT, NODES, SIDES, STREET, network

from osm2network import changes as C

ROADS = os.path.join("x.gdb", "OSM", "Roads")
RECORD = os.path.join("x.gdb", "Roads_Original")
SAVED = os.path.join("x.gdb", "Roads_Edits")


@pytest.fixture
def gdb(ops, monkeypatch):  # noqa: F811
    tables = fake_gdb.connect(ops.arcpy)
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: False)
    monkeypatch.setattr(ops, "_check_import", lambda *_: ([os.path.dirname(ROADS)] * (ROADS in tables), [], []))
    for name in ("_load_extras", "_create_signposts", "_write_signposts", "_ensure_gdb"):
        monkeypatch.setattr(ops, name, MagicMock())
    monkeypatch.setattr(ops.G, "build", MagicMock())

    def make(ways, keep_connected=False, extra=None, **tags):
        nodes = {**NODES, **(extra or {})}
        ids = np.array(sorted(nodes), dtype=np.int64)
        lons, lats = (np.array([nodes[n][k] for n in sorted(nodes)]) for k in (0, 1))
        street = {"highway": "residential", "name": "Old", **tags}
        ways = [(way, tag or street, refs) for way, tag, refs in ways]
        monkeypatch.setattr(ops, "_read_all", lambda *_: (ways, ids, lons, lats, [], [], {}))
        ops.import_osm("a.osm", "x.gdb", overwrite=True, spatial_ref=fake_gdb.SR, keep_connected=keep_connected)
    tables["make"], tables["ops"] = make, ops
    return tables


def street(gdb, way=10, layer=ROADS):
    return [row for row in gdb[layer].rows if row["osm_id"] == way]


def saved(gdb, *names):
    return sorted(tuple(row[n] for n in names) for row in gdb[SAVED].rows)


def test_nothing_is_reported_when_nobody_edited(gdb):
    for ways in (STREET, STREET, CUT):
        gdb["make"](ways)
    assert SAVED not in gdb and "keep_edit" in gdb[ROADS].fields
    assert not any("_Before_" in name for name in gdb)


def test_an_edit_survives_every_rebuild(gdb):
    gdb["make"](STREET)
    street(gdb)[0].update(name="Mine", car_ok=0)
    for tags in ({}, {}, {"ref": "7"}):
        gdb["make"](STREET, **tags)
        row, = street(gdb)
        assert (row["name"], row["car_ok"], row["car_min"]) == ("Mine", 0, None)
        assert saved(gdb, "field", "mine", "state") == [("car_ok", "0", "in the network"), ("name", "Mine", "in the network")]
    row["name"], row["car_ok"] = "Old", 1       # the user takes it back
    gdb["make"](STREET)
    assert street(gdb)[0]["name"] == "Old" and street(gdb)[0]["car_min"] and ("name",) not in saved(gdb, "field")


def test_a_street_that_osm_cut_later_keeps_its_edit(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](CUT)
    gdb["make"](CUT)
    assert [row["name"] for row in street(gdb)] == ["Mine", "Mine"] and len(saved(gdb, "field")) == 2


def test_a_deleted_street_stays_deleted(gdb):
    gdb["make"](STREET)
    gdb[ROADS].rows.remove(street(gdb)[0])
    for _ in range(3):
        gdb["make"](STREET)
        assert street(gdb) == []
        assert saved(gdb, "change", "state") == [("deleted", "in the network")]


def test_an_edit_without_its_street_waits_for_it(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET[1:])
    assert saved(gdb, "mine", "state") == [("Mine", "not in the network")]
    gdb["make"](STREET)
    assert street(gdb)[0]["name"] == "Mine" and saved(gdb, "mine", "state") == [("Mine", "in the network")]


def test_a_conflict_is_shown_until_its_row_is_deleted(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    for _ in range(2):
        gdb["make"](STREET, name="Third")
        assert saved(gdb, "mine", "state") == [("Mine", "in the network, but OSM changed it too")]
    gdb[SAVED].rows.clear()
    gdb["make"](STREET, name="Third")
    assert street(gdb)[0]["name"] == "Mine" and saved(gdb, "mine", "state") == [("Mine", "in the network")]


def test_fields_of_the_user_come_along(gdb):
    gdb["make"](STREET)
    for name, kind, value in (("checked", "SHORT", 3), ("Note", "TEXT", "wide"), ("width", "DOUBLE", 7.5)):
        gdb[ROADS].add(name, kind)
        street(gdb)[0][name.lower()] = value
    for _ in range(3):
        gdb["make"](STREET)
        row = street(gdb)[0]
        assert (row["checked"], row["note"], row["width"]) == (3, "wide", 7.5)
        assert len(gdb[SAVED].rows) == 3


def test_a_mode_that_the_largest_network_closes_again_is_no_new_edit(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["car_ok"] = 0
    # both side streets now belong to islands for cars, and one of them stays the largest
    for _ in range(3):
        gdb["make"](STREET, keep_connected=True)
        assert {field for (field,) in saved(gdb, "field")} == {"car_ok"}


def test_an_edit_that_the_tool_changes_again_is_not_lost(gdb):
    island = [*STREET, (40, {"highway": "residential"}, [6, 7])]
    gdb["make"](island, keep_connected=True)
    assert street(gdb, 40)[0]["car_ok"] == 0
    street(gdb, 40)[0]["car_ok"] = 1
    for _ in range(3):
        gdb["make"](island, keep_connected=True)
        assert street(gdb, 40)[0]["car_ok"] == 0
        assert saved(gdb, "field", "mine", "state") == [("car_ok", "1", "changed again by the tool")]


def test_a_run_that_stops_after_the_delete_loses_nothing(gdb, monkeypatch):
    gdb["make"](STREET)
    gdb[ROADS].add("checked", "SHORT")
    street(gdb)[0].update(name="Mine", checked=1)
    ops = gdb["ops"]  # noqa: F811
    write = ops._insert_edges
    monkeypatch.setattr(ops, "_insert_edges", MagicMock(side_effect=RuntimeError("disk full")))
    with pytest.raises(RuntimeError, match="disk full"):
        gdb["make"](STREET)
    monkeypatch.setattr(ops, "_insert_edges", write)
    assert saved(gdb, "mine", "state") == [("1", "the run did not finish"), ("Mine", "the run did not finish")]
    gdb["make"](STREET)
    assert street(gdb)[0]["name"] == "Mine" and str(street(gdb)[0]["checked"]) == "1"


def test_a_busy_layer_of_edits_does_not_stop_a_run_that_replaced_the_roads(gdb, monkeypatch):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    ops = gdb["ops"]  # noqa: F811
    monkeypatch.setattr(ops, "_write_states", MagicMock(side_effect=RuntimeError("locked")))
    gdb["make"](STREET)
    assert street(gdb)[0]["name"] == "Mine" and "locked" in ops.arcpy.AddWarning.call_args.args[0]


def test_an_older_network_keeps_the_streets_that_are_marked(gdb):
    gdb["make"](STREET)
    del gdb[RECORD]
    street(gdb)[0].update(name="Mine", keep_edit=1)
    street(gdb, 21)[0]["name"] = "Not marked"
    for name in (None, "Third", "Fourth"):
        gdb["make"](STREET, **({"name": name} if name else {}))
        assert street(gdb)[0]["name"] == "Mine" and street(gdb)[0]["keep_edit"] == 1
    assert street(gdb, 21)[0]["name"] is None
    assert any("_Before_" in name for name in gdb)


def test_a_new_line_is_saved_and_said_to_be_missing(gdb):
    gdb["make"](STREET)
    gdb[ROADS].insert(["SHAPE@", "name"], [fake_gdb.wkb([(1, 1), (2, 2)]), "New"])
    for _ in range(2):
        gdb["make"](STREET)
        assert saved(gdb, "change", "state") == [("added", "not in the network")]
    assert "1 are not in the network" in gdb["ops"].arcpy.AddWarning.call_args.args[0]


def test_the_index_of_the_fields_is_the_one_of_the_table(gdb):
    gdb["make"](STREET)
    assert set(AT) < set(gdb[ROADS].fields)


def test_a_deletion_is_taken_back_with_its_row(gdb):
    gdb["make"](STREET)
    gdb[ROADS].rows.remove(street(gdb)[0])
    gdb["make"](STREET)
    gdb["make"](STREET)
    assert street(gdb) == []
    gdb[SAVED].rows.clear()
    for _ in range(2):
        gdb["make"](STREET)
        assert len(street(gdb)) == 1 and gdb[SAVED].rows == []


def test_a_kept_edit_survives_a_cut_by_the_user(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET)
    row, = street(gdb)
    line = C.parts(row["shape"])[0]
    middle = tuple((a + b) / 2 for a, b in zip(line[0], line[1]))
    gdb[ROADS].rows.append({**row, "objectid": 999, "shape": fake_gdb.wkb([middle, *line[1:]])})
    row["shape"] = fake_gdb.wkb([line[0], middle])
    gdb["make"](STREET)
    assert [r["name"] for r in street(gdb)] == ["Mine"] and saved(gdb, "change", "state") == [("value", "in the network")]


def test_half_a_record_is_no_record(gdb, monkeypatch):
    ops = gdb["ops"]  # noqa: F811
    monkeypatch.setattr(ops.Q, "SIZE", 2)
    gdb["make"](CUT)
    assert len(gdb[RECORD].rows) > 1 and ops._records(ROADS)
    gdb[RECORD].rows.pop()
    assert ops._records(ROADS) == {}
    gdb["make"](CUT)
    assert SAVED not in gdb and any("_Before_" in str(name) for name in gdb)


def test_a_deleted_street_that_osm_cut_later_stays_deleted(gdb):
    gdb["make"](STREET)
    gdb[ROADS].rows.remove(street(gdb)[0])
    for ways, rows in ((STREET, 1), (CUT, 2), (CUT, 2), (STREET, 1), (STREET, 1)):
        gdb["make"](ways)
        assert street(gdb) == [] and saved(gdb, "change", "state") == [("deleted", "in the network")] * rows


def test_an_edit_that_is_taken_back_after_a_failed_run_stays_away(gdb, monkeypatch):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb[ROADS].rows.remove(street(gdb, 21)[0])
    ops = gdb["ops"]  # noqa: F811
    with monkeypatch.context() as patch:
        patch.setattr(ops.arcpy.management, "Delete", MagicMock(side_effect=RuntimeError("locked")))
        with pytest.raises(RuntimeError, match="locked"):
            gdb["make"](STREET)
    street(gdb)[0]["name"] = "Old"
    gdb["make"](STREET)
    assert street(gdb)[0]["name"] == "Old" and street(gdb, 21) == []
    assert saved(gdb, "change", "state") == [("deleted", "in the network")]


def test_a_value_in_a_field_of_the_user_can_be_taken_back(gdb):
    gdb["make"](STREET)
    gdb[ROADS].add("checked", "SHORT")
    street(gdb)[0]["checked"] = 3
    for _ in range(2):
        gdb["make"](STREET)
        assert street(gdb)[0]["checked"] == 3
    street(gdb)[0]["checked"] = None
    gdb["make"](STREET)
    assert street(gdb)[0]["checked"] is None and gdb[SAVED].rows == []


def test_the_recovery_copy_has_the_record_and_the_edits(gdb):
    ops = gdb["ops"]  # noqa: F811
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET)
    backup = os.path.join("y.gdb", "OSM")
    api = ops.arcpy
    api.management.Copy = api.management.CopyFeatures
    api.management.Copy(ROADS, os.path.join(backup, "Roads"))
    real = api.Describe
    api.Describe = lambda path: SimpleNamespace(**{**vars(real(path)), **({"DSID": 77} if path.startswith("y.gdb") else {})})
    assert ops._copy_records([ROADS], "x.gdb", backup) == ["Roads_Original", "Roads_Edits"]
    edits = ops._find_edits(os.path.join(backup, "Roads"))
    assert edits.recorded and [c.mine for c in edits.changes] == ["Mine"]


def test_a_deletion_does_not_move_to_a_street_that_was_there_already(gdb):
    twice = [(10, None, [1, 4]), *SIDES, (11, {"highway": "residential"}, [1, 2, 3, 4])]
    gdb["make"](twice)
    gdb[ROADS].rows.remove(street(gdb)[0])
    for ways in (twice, twice[1:], twice[1:]):
        gdb["make"](ways)
        assert len(street(gdb, 11)) == 1
    assert saved(gdb, "change", "state") == [("deleted", "not in the network")]
    gdb["make"]([*SIDES, (12, None, [1, 4])])
    assert street(gdb, 12) == []


def test_the_layer_of_edits_follows_when_the_roads_are_gone(gdb):
    gdb["make"](STREET)
    gdb[ROADS].rows.remove(street(gdb)[0])
    gdb["make"](STREET)
    del gdb[ROADS]
    for _ in range(3):
        gdb["make"](CUT)
        assert street(gdb) == [] and len(gdb[SAVED].rows) == 2


def test_a_street_that_moved_a_little_is_noticed_in_degrees(gdb):
    gdb["make"](STREET)
    row, = street(gdb)
    row["shape"] = fake_gdb.wkb([(x, y + 0.004) for x, y in C.parts(row["shape"])[0]])
    gdb["make"](STREET)
    assert saved(gdb, "change", "state") == [("shape", "not in the network")]
    feet = SimpleNamespace(type="Projected", metersPerUnit=0.3048)
    assert gdb["ops"]._near(feet) == pytest.approx(C.TOLERANCE / 0.3048)


def test_emptied_roads_are_loaded_again(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET)
    gdb[ROADS].rows.clear()
    for _ in range(2):
        gdb["make"](STREET)
        assert len(gdb[ROADS].rows) == 3 and street(gdb)[0]["name"] == "Mine"
    assert not any("_Before_" in str(name) for name in gdb)


def test_a_deletion_is_taken_back_after_a_run_that_stopped_at_the_end(gdb, monkeypatch):
    gdb["make"](STREET)
    gdb[ROADS].rows.remove(street(gdb)[0])
    with monkeypatch.context() as patch:
        patch.setattr(gdb["ops"], "_write_states", MagicMock(side_effect=RuntimeError("locked")))
        gdb["make"](STREET)
    assert saved(gdb, "state") == [("the run did not finish",)]
    gdb[SAVED].rows.clear()
    gdb["make"](STREET)
    assert len(street(gdb)) == 1


def test_a_barrier_goes_with_its_deleted_street(gdb):
    ops = gdb["ops"]  # noqa: F811
    barriers = [SimpleNamespace(node=n, values=[None] * len(ops.E.BARRIER_FIELDS)) for n in (1, 2, 5)]
    edges, ways = network(STREET)
    removed = [e for e in edges if e.values[0] == 21]
    edits = SimpleNamespace(removed=removed, apply=lambda *_: [e for e in edges if e not in removed], edits=[])
    ids = np.array(sorted(NODES), dtype=np.int64)
    ops.E.build_edges, build = MagicMock(return_value=edges), ops.E.build_edges
    ops.E.close_unreached_points, close = MagicMock(return_value={}), ops.E.close_unreached_points
    ops.E.assign_levels, levels = MagicMock(return_value=dict.fromkeys(
        ("ambiguous_nodes", "invalid_hint_edges", "orphan_barriers"), 0)), ops.E.assign_levels
    try:
        ops._make_edges(ways, ids, [], [], False, barriers, edits=edits)
    finally:
        ops.E.build_edges, ops.E.close_unreached_points, ops.E.assign_levels = build, close, levels
    assert [b.node for b in barriers] == [1, 2]


def test_edited_barriers_are_saved_when_the_roads_were_emptied(gdb):
    ops, points = gdb["ops"], ROADS + "_Barriers"  # noqa: F811
    gdb["make"](STREET)
    gdb[points] = fake_gdb.Table([("delay", "DOUBLE")])
    gdb[points].insert(["delay"], [5.0])
    ops._empty_originals(ROADS)
    ops._save_originals(ROADS, None, [], [])
    gdb[points].rows[0]["delay"] = 9.0
    gdb[ROADS].rows.clear()
    edits = ops._find_edits(ROADS)
    ops._save_edits(ROADS, edits)
    assert [name for name in gdb if "_Barriers_Edited_" in str(name)] and not any("_Before_" in str(name) for name in gdb)


def test_deleted_streets_stay_deleted_in_a_new_dataset_in_degrees(gdb):
    gdb["make"](STREET)
    gdb[ROADS].rows.remove(street(gdb)[0])
    gdb[ROADS].insert(["SHAPE@", "name"], [fake_gdb.wkb([(51, 27), (51.001, 27)]), "New"])
    gdb["make"](STREET)
    del gdb[ROADS]
    gdb["make"](STREET)
    assert street(gdb) == []


def test_the_nodes_of_merged_streets_are_known(gdb):
    assert gdb["ops"]._nodes_by_way([(-7.0, "-3", "4"), (-7.0, "4", None), (None, "x", "")]) == {-7: {-3, 4}, 0: set()}


MERGED = [(-17, None, [1, 2, 3, 4]), *SIDES]


def test_a_turned_street_of_the_merge_tool_keeps_its_edits(gdb):
    gdb["make"](MERGED, oneway="yes")
    row, = street(gdb, -17)
    row.update(name="Mine", shape=fake_gdb.wkb(C.parts(row["shape"])[0][::-1]))
    for _ in range(2):
        gdb["make"](MERGED, oneway="yes")
        row, = street(gdb, -17)
        assert (row["name"], row["oneway"]) == ("Mine", "TF")


def test_a_marked_street_of_the_merge_tool_is_kept_without_a_record(gdb):
    gdb["make"](MERGED)
    del gdb[RECORD]
    street(gdb, -17)[0].update(name="Mine", keep_edit=1)
    gdb["make"](MERGED)
    assert street(gdb, -17)[0]["name"] == "Mine"


def test_barriers_are_saved_when_only_the_roads_are_gone(gdb):
    ops, points = gdb["ops"], ROADS + "_Barriers"  # noqa: F811
    assert ops._find_edits(ROADS) is None
    ops._save_edits(ROADS, None)
    ops.arcpy.AddWarning.assert_not_called()
    gdb["make"](STREET)
    gdb[points] = fake_gdb.Table([("delay", "DOUBLE")])
    gdb[points].insert(["delay"], [5.0])
    ops._empty_originals(ROADS)
    ops.arcpy.Describe = lambda path, real=ops.arcpy.Describe: SimpleNamespace(**{**vars(real(path)), "DSID": len(path)})
    ops._save_originals(ROADS, None, [], [])
    gdb[points].rows[0]["delay"] = 9.0
    del gdb[ROADS]
    ops._save_edits(ROADS, ops._find_edits(ROADS))
    assert [name for name in gdb if "_Barriers_Edited_" in str(name)]


def test_a_network_without_node_fields_gets_no_record(gdb):
    ops = gdb["ops"]  # noqa: F811
    gdb["make"](STREET)
    for name in ("from_node", "to_node", "way_pos"):
        del gdb[ROADS].fields[name]
    ops._empty_originals(ROADS)
    ops._save_originals(ROADS, None, [], [])
    assert gdb[RECORD].rows == [] and not ops._find_edits(ROADS).recorded


@pytest.mark.parametrize("ways", [[(10, None, [1, 2]), (31, None, [2, 3, 4]), *SIDES], [(31, None, [1, 2, 3, 4]), *SIDES]])
def test_a_marked_street_with_another_id_is_found_without_a_record(gdb, ways):
    gdb["make"](STREET)
    del gdb[RECORD]
    street(gdb)[0].update(name="Mine", keep_edit=1)
    gdb["make"](ways)
    assert {row["name"] for row in gdb[ROADS].rows if row["osm_id"] in (10, 31)} == {"Mine"}


def test_a_street_that_was_moved_and_then_deleted_stays_deleted(gdb):
    gdb["make"](STREET)
    row, = street(gdb)
    points = C.parts(row["shape"])[0]
    row["shape"] = fake_gdb.wkb([points[0], (points[1][0], points[1][1] + 0.0005), *points[2:]])
    gdb["make"](STREET)
    assert saved(gdb, "change", "state") == [("shape", "not in the network")]
    gdb[ROADS].rows.remove(street(gdb)[0])
    for _ in range(2):
        gdb["make"](STREET)
        assert street(gdb) == [] and saved(gdb, "change", "state") == [("deleted", "in the network")]


def test_keep_edit_works_in_capitals(gdb):
    gdb["make"](STREET)
    fields = gdb[ROADS].fields
    fields["keep_edit"] = ("KEEP_EDIT", *fields["keep_edit"][1:])
    street(gdb)[0].update(name="Mine", keep_edit=1)
    gdb["make"](STREET, name="Third")
    assert set(saved(gdb, "field", "state")) == {("name", "in the network"), ("keep_edit", "in the network")}


def test_a_deletion_does_not_move_after_a_run_that_emptied_the_roads(gdb, monkeypatch):
    twice = [(10, None, [1, 4]), *SIDES, (11, {"highway": "residential"}, [1, 2, 3, 4])]
    gdb["make"](twice)
    gdb[ROADS].rows.remove(street(gdb)[0])
    gdb["make"](twice)
    ops = gdb["ops"]  # noqa: F811
    ops._empty_originals(ROADS)
    gdb[ROADS].rows.clear()
    gdb["make"](twice[1:])
    assert len(street(gdb, 11)) == 1 and saved(gdb, "state") == [("not in the network",)]


@pytest.mark.parametrize("kind", ("BLOB", "TIMESTAMPOFFSET"))
def test_values_that_cannot_be_put_back_are_saved_with_the_layer(gdb, kind):
    gdb["make"](STREET)
    gdb[ROADS].add("photo", kind)
    gdb["make"](STREET)
    assert not any("_Before_" in str(name) for name in gdb)
    gdb[ROADS].add("photo", kind)
    street(gdb)[0]["photo"] = b"x"
    gdb["make"](STREET)
    assert [name for name in gdb if "Roads_Before_" in str(name)]
    assert "photo" in gdb["ops"].arcpy.AddWarning.call_args.args[0]


def test_an_upgraded_copy_says_what_it_does_not_have(gdb):
    ops, points = gdb["ops"], ROADS + "_Barriers"  # noqa: F811
    gdb["make"](STREET)
    ops._warn_copy(ROADS, ops._find_edits(ROADS))
    ops.arcpy.AddWarning.assert_not_called()
    gdb[points] = fake_gdb.Table([("delay", "DOUBLE")])
    ops._empty_originals(ROADS)
    ops._save_originals(ROADS, None, [], [])
    gdb[points].insert(["delay"], [9.0])
    ops._warn_copy(ROADS, ops._find_edits(ROADS))
    assert points in ops.arcpy.AddWarning.call_args.args[0]
    ops._empty_originals(ROADS)
    ops._warn_copy(ROADS, ops._find_edits(ROADS))
    assert "no record" in ops.arcpy.AddWarning.call_args.args[0]


@pytest.mark.parametrize("later", ([1, 2, 3, 4], [4, 3, 2, 1]))
def test_an_edit_on_a_street_of_the_merge_tool_waits_for_its_connection(gdb, later):
    closed = {"highway": "residential", "motor_vehicle": "no"}
    gdb["make"]([(-17, closed, [1, 2, 3, 4]), *SIDES])
    for row in street(gdb, -17):
        row["car_ok"] = 1
    cut = [(-17, closed, later), *SIDES, (30, {"highway": "service"}, [2, 6])]
    more = [(31, [5, 6, 7, 8]), (32, [5, 7]), (33, [6, 8])]
    apart = [(-17, closed, later), (30, {"highway": "footway"}, [2, 6]),
             *((way, {"highway": "service"}, refs) for way, refs in more)]
    gdb["make"](apart, keep_connected=True)
    assert set(saved(gdb, "state")) == {("changed again by the tool",)}
    gdb["make"](cut)
    assert [row["car_ok"] for row in street(gdb, -17)] == [1, 1]
    assert set(saved(gdb, "state")) == {("in the network",)}


def test_after_the_roads_were_emptied_a_value_that_osm_took_over_follows_osm(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET, name="Mine")
    assert saved(gdb, "state") == [("now in OSM too",)]
    gdb[ROADS].rows.clear()
    gdb["make"](STREET, name="Third")
    assert street(gdb)[0]["name"] == "Third"


def test_a_field_of_the_user_keeps_its_type_when_the_roads_are_gone(gdb):
    gdb["make"](STREET)
    gdb[ROADS].add("checked", "SHORT")
    street(gdb)[0]["checked"] = 3
    gdb["make"](STREET)
    for _ in range(2):
        del gdb[ROADS]
        gdb["make"](STREET)
        assert gdb[ROADS].fields["checked"][1] == "SmallInteger" and street(gdb)[0]["checked"] == 3


def test_an_upgraded_copy_of_an_enterprise_network_warns_about_all_edits(gdb, monkeypatch):
    ops = gdb["ops"]  # noqa: F811
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: True)
    ops._warn_copy(ROADS, ops._find_edits(ROADS))
    assert "enterprise" in ops.arcpy.AddWarning.call_args.args[0]


def test_a_copy_in_an_enterprise_geodatabase_gets_no_keep_edit(gdb, monkeypatch):
    ops = gdb["ops"]  # noqa: F811
    gdb["make"](STREET)
    street(gdb)[0].update(name="Mine", keep_edit=1)
    found = ops._find_edits(ROADS)
    del gdb[ROADS]
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: True)
    monkeypatch.setattr(ops, "_find_edits", lambda _: found)
    for name in ("_save_edits", "_finish_edits"):
        monkeypatch.setattr(ops, name, MagicMock())
    gdb["make"](STREET)
    assert "keep_edit" not in gdb[ROADS].fields and street(gdb)[0]["name"] == "Mine"


def test_a_marked_street_keeps_only_its_edits_after_a_run_without_a_record(gdb):
    gdb["make"](STREET)
    street(gdb)[0].update(name="Mine", ref="5", keep_edit=1)
    gdb["make"](STREET)
    gdb["ops"]._empty_originals(ROADS)
    for row in gdb[SAVED].rows:
        row["state"] = "the run did not finish"
    street(gdb)[0]["ref"] = "6"
    gdb["make"](STREET, highway="tertiary", name="Third")
    row, = street(gdb)
    assert (row["name"], row["ref"], row["highway"], row["keep_edit"]) == ("Mine", "6", "tertiary", 1)
    assert saved(gdb, "field", "mine") == [("keep_edit", "1"), ("name", "Mine"), ("ref", "6")]


def test_barriers_with_a_picture_are_saved(gdb):
    ops, points = gdb["ops"], ROADS + "_Barriers"  # noqa: F811
    gdb["make"](STREET)
    gdb[points] = fake_gdb.Table([("delay", "DOUBLE"), ("photo", "BLOB")])
    gdb[points].insert(["delay"], [5.0])
    ops._empty_originals(ROADS)
    ops._save_originals(ROADS, None, [], [])
    assert ops._layers_to_save(ROADS, ops._find_edits(ROADS)) == []
    gdb[points].rows[0]["photo"] = b"x"
    assert ops._layers_to_save(ROADS, ops._find_edits(ROADS)) == [(points, True)]


def test_a_deletion_does_not_move_after_a_run_that_wrote_a_part_of_the_roads(gdb):
    twice = [(10, None, [1, 4]), *SIDES, (11, {"highway": "residential"}, [1, 2, 3, 4])]
    gdb["make"](twice)
    gdb[ROADS].rows.remove(street(gdb)[0])
    gdb["make"](twice)
    gdb["ops"]._empty_originals(ROADS)
    gdb[ROADS].rows.remove(street(gdb, 11)[0])
    for row in gdb[SAVED].rows:
        row["state"] = "the run did not finish"
    gdb["make"](twice[1:])
    assert len(street(gdb, 11)) == 1 and saved(gdb, "state") == [("not in the network",)]


@pytest.mark.parametrize("field", ("car kph", "OBJECTID"))
def test_a_wrong_field_typed_by_hand_does_not_stop_the_run(gdb, field):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET)
    gdb[SAVED].rows[0].update(field=field, state=None)
    gdb["make"](STREET)
    assert (field, "not in the network") in saved(gdb, "field", "state") and street(gdb)[0]["name"] == "Mine"


def test_a_processing_extent_elsewhere_does_not_hide_the_edits(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["ops"].arcpy.management.GetCount = lambda _: ["0"]
    gdb["make"](STREET)
    assert street(gdb)[0]["name"] == "Mine" and saved(gdb, "mine", "state") == [("Mine", "in the network")]


def test_field_names_in_capitals_are_the_fields_of_the_toolbox(gdb):
    gdb["make"](STREET)
    fields = gdb[ROADS].fields
    fields.update({name: (name.upper(), *rest) for name, (_, *rest) in fields.items() if name in AT})
    street(gdb)[0]["car_ok"] = 0
    gdb["make"](STREET)
    assert saved(gdb, "field", "mine") == [("car_ok", "0")] and street(gdb)[0]["car_min"] is None


def test_drawn_streets_are_collected_with_their_values(gdb):
    def draw(name, *line):
        row = {**dict.fromkeys(gdb[ROADS].fields), "shape": fake_gdb.Line(fake_gdb.wkb(line)), "highway": "service", "name": name}
        gdb[ROADS].insert(list(row)[1:], list(row.values())[1:])
    path = os.path.join("x.gdb", "Roads_Drawn")
    gdb["make"](STREET)
    draw("Mine", NODES[2], NODES[6])
    gdb["ops"]._warn_copy(ROADS, gdb["ops"]._find_edits(ROADS))
    assert "the 1 streets that you drew" in gdb["ops"].arcpy.AddWarning.call_args.args[0]
    for names in (["Mine"], ["Mine"], ["Mine", "Other"]):
        if len(names) > 1:
            gdb[ROADS].add("Lanes", "LONG")
            draw("Before", NODES[3], NODES[7])
            gdb["ops"]._save_drawn(ROADS, [row["objectid"] for row in gdb[ROADS].rows if row["name"] == "Before"])   # stopped
            gdb[ROADS].rows[-1].update(name="Other", lanes=3)
        gdb["make"](STREET)
        assert [row.get("lanes") for row in gdb[path].rows] == [None, 3][:len(names)]
        assert [row["name"] for row in gdb[path].rows] == names and {row["highway"] for row in gdb[path].rows} == {"service"}
        assert saved(gdb, "change", "state") == [("added", "not in the network")] * len(names)


@pytest.mark.parametrize("stop", [False, True])
def test_a_street_that_is_deleted_again_does_not_come_back_for_an_old_line(gdb, monkeypatch, stop):
    gdb["make"](STREET)
    row, = street(gdb)
    line = C.parts(row["shape"])[0]
    gdb[ROADS].rows.remove(row)
    gdb[ROADS].insert(["shape", "highway"], [fake_gdb.Line(fake_gdb.wkb(line)), "service"])
    for _ in range(2):
        gdb["make"](STREET)
        assert len(street(gdb)) == 1        # the drawn street is not in the network: no gap
    gdb[ROADS].rows.remove(street(gdb)[0])
    if stop:
        with monkeypatch.context() as stopped:
            stopped.setattr(gdb["ops"], "_save_originals", MagicMock(side_effect=RuntimeError("stopped")))
            with pytest.raises(RuntimeError, match="stopped"):
                gdb["make"](STREET)
    for _ in range(2):
        gdb["make"](STREET)
        assert street(gdb) == [] and ("deleted", "in the network") in saved(gdb, "change", "state")


def test_a_deletion_that_is_taken_back_after_a_stopped_run_stays_taken_back(gdb, monkeypatch):
    gdb["make"](STREET)
    row, = street(gdb)
    gdb[ROADS].rows.remove(row)
    with monkeypatch.context() as stopped:
        stopped.setattr(gdb["ops"], "_save_originals", MagicMock(side_effect=RuntimeError("stopped")))
        with pytest.raises(RuntimeError, match="stopped"):
            gdb["make"](STREET)
    assert street(gdb) == [] and saved(gdb, "change", "state") == [("deleted", "the run did not finish")]
    gdb[ROADS].rows.append({**row, "objectid": 999, "keep_edit": None})
    for _ in range(2):
        gdb["make"](STREET)
        assert len(street(gdb)) == 1 and saved(gdb, "change") == []


@pytest.mark.parametrize("source, mine, field", [("name", "Mine", "name_ar"), ("car_kph", 6.0, "car_min")])
def test_a_value_that_is_set_back_to_osm_does_not_follow_the_other_edit_again(gdb, source, mine, field):
    gdb["make"](STREET, name="Theirs")
    osm = street(gdb)[0][field]
    street(gdb)[0][source] = mine
    gdb["make"](STREET, name="Theirs")
    assert street(gdb)[0][field] != osm     # it follows the edit
    street(gdb)[0][field] = osm
    for _ in range(3):
        gdb["make"](STREET, name="Theirs")
        assert (street(gdb)[0][source], street(gdb)[0][field]) == (mine, osm)
        assert (field, "now in OSM too") in saved(gdb, "field", "state")
    street(gdb)[0][field] = osm = "Third" if field == "name_ar" else 9.0
    for _ in range(2):
        gdb["make"](STREET, name="Theirs")
        assert street(gdb)[0][field] == osm


@pytest.mark.parametrize("stopped", [False, True])
def test_two_drawn_streets_with_one_line_are_both_collected(gdb, stopped):
    gdb["make"](STREET)
    line = fake_gdb.Line(fake_gdb.wkb([NODES[2], NODES[6]]))
    for name in ("One", "Two"):
        gdb[ROADS].insert(["shape", "highway", "name", "ref"], [line, "service", name, ""])
    if stopped:
        gdb["ops"]._save_drawn(ROADS, [row["objectid"] for row in gdb[ROADS].rows if row["name"] in ("One", "Two")])
    for _ in range(2):
        gdb["make"](STREET)
        assert [row["name"] for row in gdb[os.path.join("x.gdb", "Roads_Drawn")].rows] == ["One", "Two"]


def test_a_field_with_the_name_of_a_turn_field_comes_along(gdb):
    gdb["make"](STREET)
    for name in ("EdgeFID", "Edge1FID"):
        gdb[ROADS].add(name, "LONG")
        street(gdb)[0][name.lower()] = 123
    gdb["make"](STREET)
    assert street(gdb)[0]["edgefid"] == street(gdb)[0]["edge1fid"] == 123
    about = gdb["ops"].arcpy.Describe(ROADS)
    about.name = "Roads_Turns"
    assert "edge1fid" not in gdb["ops"]._value_fields(about)


def test_a_layer_of_the_user_with_osm_fields_is_not_the_layer_of_drawn_streets(gdb):
    gdb["make"](STREET)
    gdb[os.path.join("x.gdb", "Roads_Drawn")] = fake_gdb.Table()
    gdb[os.path.join("x.gdb", "Roads_Drawn")].fields = dict(gdb[ROADS].fields)      # a copy of the roads
    with pytest.raises(RuntimeError, match="Roads_Drawn is not a layer of this toolbox"):
        gdb["ops"]._check_edit_names(ROADS)


@pytest.mark.parametrize("source, first, later, field", [("name", "Mine", "Other", "name_ar"), ("car_kph", 6.0, 9.0, "car_min")])
def test_a_new_edit_changes_what_follows_from_it_after_all_was_set_back(gdb, source, first, later, field):
    gdb["make"](STREET)
    osm = {name: street(gdb)[0][name] for name in (source, field)}
    street(gdb)[0][source] = first
    gdb["make"](STREET)
    street(gdb)[0].update(osm)
    gdb["make"](STREET)
    street(gdb)[0][source] = later
    for _ in range(2):
        gdb["make"](STREET)
        assert street(gdb)[0][source] == later and street(gdb)[0][field] != osm[field]


def test_a_new_speed_changes_the_time_of_a_street_that_was_marked_before(gdb):
    gdb["make"](STREET)
    time = street(gdb)[0]["car_min"]
    gdb["ops"]._empty_originals(ROADS)
    street(gdb)[0]["keep_edit"] = 1
    gdb["make"](STREET)
    street(gdb)[0].update(keep_edit=0, car_kph=6.0)
    for _ in range(2):
        gdb["make"](STREET)
        assert street(gdb)[0]["car_kph"] == 6.0 and street(gdb)[0]["car_min"] > 2 * time


def test_barriers_without_a_record_are_saved_when_the_roads_are_gone(gdb):
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET)
    points = ROADS + "_Barriers"
    gdb[points] = fake_gdb.Table([("delay", "DOUBLE")])
    del gdb[ROADS]
    assert gdb["ops"]._layers_to_save(ROADS, gdb["ops"]._find_edits(ROADS)) == []
    gdb[points].insert(["delay"], [9.0])
    assert gdb["ops"]._layers_to_save(ROADS, gdb["ops"]._find_edits(ROADS)) == [(points, False)]


def test_a_deleted_street_of_the_merge_tool_does_not_delete_one_with_another_number(gdb):
    gdb["make"]([(-17, None, [1, 2, 3, 4]), *SIDES])
    gdb[ROADS].rows.remove(street(gdb, -17)[0])
    gdb["make"]([(-18, None, [1, 2, 3, 4]), *SIDES])
    assert len(street(gdb, -18)) == 1 and saved(gdb, "state") == [("not in the network",)]


@pytest.mark.parametrize("first", ["delete", "name"])
def test_an_edit_on_a_street_that_got_an_old_number_does_not_bring_the_old_edit_to_it(gdb, first):
    gdb["make"]([(-7, None, [-1, -2]), *STREET], extra={-1: (50.01, 26.01), -2: (50.013, 26.01)})
    if first == "delete":
        gdb[ROADS].rows.remove(street(gdb, -7)[0])
    else:
        street(gdb, -7)[0]["name"] = "First"
    gdb["make"](STREET)
    there = {-1: (50.02, 26.02), -2: (50.023, 26.02)}     # merged again: the number is now a street somewhere else
    gdb["make"]([(-7, None, [-1, -2]), *STREET], extra=there)
    assert street(gdb, -7)[0]["name"] == "Old"
    street(gdb, -7)[0]["name"] = "Mine"
    for _ in range(2):
        gdb["make"]([(-7, None, [-1, -2]), *STREET], extra=there)
        assert [row["name"] for row in street(gdb, -7)] == ["Mine"]


@pytest.mark.parametrize("editing", [False, True])
def test_a_failure_keeps_the_edits_of_earlier_runs(gdb, editing):
    ops = gdb["ops"]  # noqa: F811
    gdb["make"](STREET)
    street(gdb)[0]["name"] = "Mine"
    gdb["make"](STREET)
    before, edits = saved(gdb, "field", "mine"), ops._find_edits(ROADS)
    edits.old_rows, edits.edits = [row["objectid"] for row in gdb[SAVED].rows], [
        SimpleNamespace(oid=None, change=C.Change(C.VALUE, ("10", "1", "2", "0"), "name", "Old", "Mine", b"", None),
                        coords=None, fresh=True, state=None)]
    ops._unsaved_edits = lambda: editing        # then there is no edit session that takes the deletes back
    insert = ops.arcpy.da.InsertCursor
    ops.arcpy.da.InsertCursor = MagicMock(side_effect=RuntimeError("disk full"))
    with pytest.raises(RuntimeError, match="disk full"):
        ops._write_edits(ROADS, edits)
    assert saved(gdb, "field", "mine") == before
    ops.arcpy.da.InsertCursor = insert
    ops._write_edits(ROADS, edits)
    assert saved(gdb, "field", "mine") == [("name", "Mine")]
