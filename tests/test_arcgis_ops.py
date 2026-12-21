"""Turn schema validation without a Network Analyst license."""
import importlib.util
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def ops(monkeypatch):
    api = MagicMock(ExecuteError=RuntimeError)
    monkeypatch.setitem(sys.modules, "arcpy", api)
    spec = importlib.util.find_spec("osm2network.arcgis_ops")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_legacy_turn_capacity(ops):
    ops.arcpy.ListFields.return_value = [SimpleNamespace(name=n) for n in ["EDGE2FID", "EDGE1FID", "EDGE1END"]]
    ops._check_turn_capacity("turns", [SimpleNamespace(edge_count=2)])
    with pytest.raises(RuntimeError, match="needs 4 edges.*supports 2"):
        ops._check_turn_capacity("turns", [SimpleNamespace(edge_count=4)])


def test_link_checks_the_entire_turn_but_ignores_unused_slots(ops):
    api = ops.arcpy
    fields = ["Edge%dFID" % i for i in range(1, 6)]
    api.ListFields.return_value = [SimpleNamespace(name=n) for n in reversed(fields)]
    api.na.UpdateByGeometry.return_value.messageCount = 0
    api.da.SearchCursor.return_value.__enter__.return_value = [
        (11, 22, -1, None, None, 2),
        (11, 22, 33, 44, -1, 4),
        (11, 22, 33, -1, None, 4),
        (11, 22, None, 44, None, 4),
    ]
    ops._link_turns("turns")
    api.da.SearchCursor.assert_called_once_with("turns", fields + ["edge_count"])
    assert "2 of 4" in api.AddWarning.call_args.args[0]


def test_traffic_join_keeps_ferry_times_fixed(ops, monkeypatch):
    api = ops.arcpy
    monkeypatch.setattr(ops, "_edge_fcid", lambda _: 9)
    api.da.SearchCursor.return_value.__enter__.return_value = [
        (11, 1, "B", 7, 300, "ferry"),
        (12, 1, "B", 2, 500, "secondary"),
    ]
    assert ops._fill_traffic_join("nd", "roads") == 2
    cursor = api.da.InsertCursor.return_value.__enter__.return_value
    assert [row.args[0][:5] for row in cursor.insertRow.call_args_list] == [
        [9, 12, 0, 1, 15], [9, 12, 1, 0, 15]]


def test_unknown_update_method_does_not_fall_back_to_rebuild(ops):
    with pytest.raises(RuntimeError, match="Unknown network update method"):
        ops.update_network("network", "new.osm", method="typo")
    assert not ops.arcpy.mock_calls


@pytest.mark.parametrize("busy", ["roads", "barriers", "turns", "traffic"])
@pytest.mark.parametrize("enterprise", [True, False])
def test_rebuild_checks_sources_before_schema_changes(ops, monkeypatch, busy, enterprise):
    api = ops.arcpy
    api.CheckExtension.return_value = "Available"
    gdb = "city.sde" if enterprise else "city.gdb"
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    sources = ["roads", "barriers", "turns"]
    traffic = os.path.join(gdb, ops.T.TRAFFIC_JOIN_TABLE)
    target = traffic if busy == "traffic" else busy
    api.TestSchemaLock.side_effect = lambda path: path != target
    monkeypatch.setattr(ops, "_line_source", lambda _: sources[0])
    monkeypatch.setattr(ops, "extra_names", lambda _: sources[1:])
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: enterprise)
    monkeypatch.setattr(ops, "_read_all", lambda *_: ([],) * 6)
    monkeypatch.setattr(ops, "_make_edges", lambda *_: [])
    monkeypatch.setattr(ops.E, "build_turns", lambda *args, **kwargs: [])
    monkeypatch.setattr(ops, "_check_turn_capacity", lambda *_: None)
    with pytest.raises(RuntimeError, match="exclusive schema lock") as exc:
        ops.update_network(nd, "new.osm")
    assert target in str(exc.value)
    api.management.UnregisterAsVersioned.assert_not_called()
    api.management.Delete.assert_not_called()
    api.management.TruncateTable.assert_not_called()


def test_rebuild_skips_traffic_table_without_profiles(ops):
    ops.arcpy.Exists.return_value = False
    ops._check_rebuild_locks(["roads"], "city.gdb")
    ops.arcpy.TestSchemaLock.assert_called_once_with("roads")
