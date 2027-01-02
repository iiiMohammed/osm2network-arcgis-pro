"""Turn schema validation without a Network Analyst license."""
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from osm2network import signposts

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ops(monkeypatch):
    api = MagicMock(ExecuteError=RuntimeError)
    monkeypatch.setitem(sys.modules, "arcpy", api)
    spec = importlib.util.find_spec("osm2network.arcgis_ops")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    api.mp.ArcGISProject.side_effect = OSError("CURRENT")       # not in an ArcGIS Pro window
    module.look_for_edits, module._unsaved_edits = module._unsaved_edits, lambda: False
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


def _line(meters):
    """A road that is longer in its coordinate system than on the ground."""
    return SimpleNamespace(length=9 * meters, getLength=lambda method, unit: {("PRESERVE_SHAPE", "METERS"): meters}[method, unit])


def test_traffic_join_keeps_ferry_times_fixed(ops, monkeypatch):
    api = ops.arcpy
    monkeypatch.setattr(ops, "_edge_fcid", lambda _: 9)
    api.da.SearchCursor.return_value.__enter__.return_value = [
        (11, 1, "B", 7, _line(300), "ferry"),
        (12, 1, "B", 2, _line(500), "secondary"),
    ]
    assert ops._fill_traffic_join("nd", "roads") == 2
    cursor = api.da.InsertCursor.return_value.__enter__.return_value
    assert [row.args[0][:5] for row in cursor.insertRow.call_args_list] == [
        [9, 12, 0, 1, 15], [9, 12, 1, 0, 15]]
    api.da.Editor.return_value.stopEditing.assert_called_once_with(True)       # all rows or none


def test_unknown_update_method_does_not_fall_back_to_rebuild(ops):
    with pytest.raises(RuntimeError, match="Unknown network update method"):
        ops.update_network("network", "new.osm", method="typo")
    assert not ops.arcpy.mock_calls


@pytest.mark.parametrize("busy", ["roads", "barriers", "turns", "traffic", "map"])
@pytest.mark.parametrize("enterprise", [True, False])
def test_rebuild_checks_sources_before_schema_changes(ops, monkeypatch, busy, enterprise):
    api = ops.arcpy
    api.CheckExtension.return_value = "Available"
    api.ListFields.side_effect = lambda fc: [SimpleNamespace(name=f[0].upper()) for f in (
        ops.E.FIELDS if fc == "roads" else ops.E.BARRIER_FIELDS)]
    gdb = "city.sde" if enterprise else "city.gdb"
    nd = os.path.join(gdb, "OSM", "OSM_ND")
    sources = ["roads", "barriers", "turns"]
    traffic = os.path.join(gdb, ops.T.TRAFFIC_JOIN_TABLE)
    target = traffic if busy == "traffic" else busy
    api.TestSchemaLock.side_effect = lambda path: path != target
    api.Exists.side_effect = lambda path: not path.endswith(("_Edits", "_Original", "_Drawn"))
    monkeypatch.setattr(ops, "_line_source", lambda _: sources[0])
    monkeypatch.setattr(ops, "extra_names", lambda _: sources[1:])
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: enterprise)
    monkeypatch.setattr(ops, "_read_all", lambda *_: ([],) * 7)
    monkeypatch.setattr(ops, "_make_edges", lambda *_: [])
    monkeypatch.setattr(ops, "_find_edits", lambda _: None)
    monkeypatch.setattr(ops.E, "build_turns", lambda *args, **kwargs: [])
    monkeypatch.setattr(ops, "_check_turn_capacity", lambda *_: None)
    if busy == "map":
        _on_a_map(ops, Route=nd)
    with pytest.raises(RuntimeError, match="all maps .*: Route" if busy == "map" else "exclusive schema lock") as exc:
        ops.update_network(nd, "new.osm")
    assert busy == "map" or target in str(exc.value)
    api.management.UnregisterAsVersioned.assert_not_called()
    api.management.Delete.assert_not_called()
    api.management.TruncateTable.assert_not_called()


def test_rebuild_skips_traffic_table_without_profiles(ops):
    ops.arcpy.Exists.return_value = False
    ops._check_rebuild_locks(["roads"], "city.gdb", False)
    ops.arcpy.TestSchemaLock.assert_called_once_with("roads")


@pytest.mark.parametrize("kwargs,reason", [
    ({"action": "typo"}, "Unknown network update action"),
    ({"preview_upgrade": True}, "Preview Upgrade"),
    ({"action": "Upgrade current network"}, "Backup Folder"),
    ({"action": "Create upgraded copy"}, "Target Geodatabase"),
    ({"action": "Upgrade current network", "method": "In place"}, "only available for Refresh"),
])
def test_invalid_action_fails_before_access(ops, kwargs, reason):
    with pytest.raises(RuntimeError, match=reason):
        ops.update_network("network", "input.osm", **kwargs)
    assert not ops.arcpy.mock_calls


def test_widen_does_not_shrink_or_recreate_existing_fields(ops, monkeypatch):
    monkeypatch.setattr(ops, "_turn_fids", lambda _: list(range(7)))
    ops._widen_turns("turns", 5)
    ops.arcpy.na.IncreaseMaximumEdges.assert_not_called()
    ops.arcpy.management.AddFields.assert_not_called()


def test_new_edges_are_added_before_inserting_turns(ops, monkeypatch):
    counts = iter([2, 8])
    monkeypatch.setattr(ops, "_turn_fids", lambda _: list(range(next(counts))))
    ops.arcpy.ListFields.side_effect = [[], ["edge_count"]]
    ops._widen_turns("turns", 8)
    ops.arcpy.na.IncreaseMaximumEdges.assert_called_once_with("turns", 8)
    ops.arcpy.management.AddFields.assert_called_once_with(
        "turns", [["edge_count", "SHORT", "Expected edge count", "", "", ""]])


def test_non_default_version_is_reported_and_prevents_unregister(ops):
    api = ops.arcpy
    api.da.ListVersions.return_value = [SimpleNamespace(name="sde.DEFAULT"), SimpleNamespace(name="owner.Edits")]
    ops._check_versions("roads.sde/OSM", preview=True)
    assert "owner.Edits" in api.AddWarning.call_args.args[0]
    with pytest.raises(RuntimeError, match="other than Default"):
        ops._unregister_versioned("roads.sde/OSM")
    api.management.UnregisterAsVersioned.assert_not_called()


def test_copy_never_overwrites_an_existing_owner(ops):
    api = ops.arcpy
    with pytest.raises(RuntimeError, match="different target"):
        ops._check_copy_target("source.gdb", "./source.gdb")
    api.Describe.return_value = SimpleNamespace(workspaceType="RemoteDatabase",
                                               connectionProperties=SimpleNamespace(user="Owner"))
    api.ListDatasets.return_value = ["gis.other.OSM"]
    api.ListFeatureClasses.return_value = []
    api.ListTables.return_value = ["gis.OWNER.TimeZones"]
    with pytest.raises(RuntimeError, match="must be empty"):
        ops._check_copy_target("one.sde", "two.sde")
    api.ListTables.return_value = []
    ops._check_copy_target("one.sde", "two.sde")
    api.management.Delete.assert_not_called()


def test_backup_validation_stops_before_source_changes(ops, tmp_path):
    original = tmp_path / "network.xml"
    original.write_text("<test/>", encoding="utf-8")
    api = ops.arcpy
    api.management.GetCount.side_effect = [[10], [11]]
    with pytest.raises(RuntimeError, match="Recovery copy verification failed"):
        ops._backup_network(str(tmp_path), "a.gdb/OSM/ND", ["a.gdb/OSM/Roads"], original, [], None, [])
    api.management.Delete.assert_not_called()
    api.management.UnregisterAsVersioned.assert_not_called()
    api.management.TruncateTable.assert_not_called()


def _on_a_map(ops, **sources):
    """An open project with two maps. sources: {name of a layer: its source}, None for one without a source."""
    def layer(name, source):
        item = MagicMock(dataSource=source)
        item.name = name
        item.supports.return_value = source is not None
        return item
    views = [MagicMock(), MagicMock()]
    views[0].listLayers.return_value = [layer("Basemap", None)]
    views[1].listLayers.return_value = [layer(*item) for item in sources.items()]
    ops.arcpy.mp.ArcGISProject.side_effect = lambda _: MagicMock(listMaps=lambda: views)


@pytest.mark.parametrize("name,source", [("Route", "x.gdb/OSM/OSM_ND"), ("Streets", "x.gdb/OSM/Roads")])
def test_an_overwrite_stops_when_a_layer_is_on_a_map(ops, monkeypatch, name, source):
    _dataset(ops, monkeypatch)
    _on_a_map(ops, **{name: source, "Other": "y.gdb/OSM/Roads"})
    with pytest.raises(RuntimeError, match="Nothing was changed. Remove these layers from all maps .*: %s.$" % name):
        _import(ops, monkeypatch)
    ops.arcpy.management.Delete.assert_not_called()


def test_a_build_stops_when_its_old_network_is_on_a_map(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    _on_a_map(ops, OSM_ND="x.gdb/OSM/OSM_ND")
    with pytest.raises(RuntimeError, match="Nothing was changed. .*: OSM_ND.$"):
        _create(ops, monkeypatch)
    ops.arcpy.management.Delete.assert_not_called()


@pytest.mark.parametrize("action,stops", [("Upgrade current network", True), ("Create upgraded copy", False)])
def test_an_upgrade_stops_when_its_network_is_on_a_map(ops, monkeypatch, action, stops):
    monkeypatch.setattr(ops, "_turn_fids", lambda _: ["f"] * 5)
    monkeypatch.setattr(ops, "_owns_traffic", lambda *_: False)
    for name in ("_check_upgrade_fields", "_check_copy_target"):
        monkeypatch.setattr(ops, name, MagicMock(side_effect=RuntimeError("went on")))
    _dataset(ops, monkeypatch)
    _on_a_map(ops, Route="x.gdb/OSM/OSM_ND")
    sources = ["x.gdb/OSM/" + name for name in ("Roads", "Roads_Barriers", "Roads_Turns")]
    with pytest.raises(RuntimeError, match="all maps .*: Route" if stops else "went on"):
        ops._upgrade("x.gdb/OSM/OSM_ND", sources, None, [], [], [], action, False, "copy.gdb", "backup")


def test_layers_of_other_data_on_a_map_do_not_stop_the_tool(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    _on_a_map(ops, Roads="y.gdb/OSM/Roads", OSM_ND="y.gdb/OSM/OSM_ND")
    assert _import(ops, monkeypatch)[0]


def test_a_preview_warns_of_layers_on_a_map(ops, monkeypatch):
    message = monkeypatch.setattr(ops, "_msg", MagicMock()) or ops._msg
    _on_a_map(ops, OSM_ND="x.gdb/OSM/OSM_ND")
    ops._check_rebuild_locks(["x.gdb/OSM/Roads"], "x.gdb", False, True, ["x.gdb/OSM/OSM_ND"])
    assert "OSM_ND" in ops.arcpy.AddWarning.call_args.args[0]
    message.assert_not_called()         # not "no blockers"


def test_preview_reports_all_locks_including_join(ops):
    api = ops.arcpy
    api.TestSchemaLock.return_value = False
    ops._check_rebuild_locks(["roads", "turns"], "traffic.gdb", True, preview=True)
    messages = [call.args[0] for call in api.AddWarning.call_args_list]
    assert len(messages) == 3
    for name, message in zip(["roads", "turns", ops.T.TRAFFIC_JOIN_TABLE], messages):
        assert name in message and "Stop services" in message and "registered" in message
    api.management.Delete.assert_not_called()


def test_recovery_and_final_build_reject_network_build_errors(ops):
    result = MagicMock(messageCount=1)
    result.getSeverity.return_value = 1
    result.getMessage.return_value = "WARNING 030116: Build errors"
    with pytest.raises(RuntimeError, match="030116"):
        ops._check_build(result, "current")
    result.getMessage.return_value = "Unrelated warning"
    ops._check_build(result, "current")


HINT = "At least one feature in the network dataset should have hierarchy value 1."


@pytest.mark.parametrize("lines, fine", [
    ([HINT], True), ([HINT, "Source table [Roads_Barriers], Object ID [3]: Standalone"], False),
    (["Source table [Roads_Barriers], Object ID [1]: Standalone"], False), (["Another problem with 1 feature."], False),
    ([], False), (None, False)])
def test_an_area_without_a_motorway_has_no_build_error(ops, tmp_path, lines, fine):
    log = tmp_path / "BuildErrors_1.txt"
    if lines is not None:
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = MagicMock(messageCount=1)
    result.getSeverity.return_value = 1
    result.getMessage.return_value = 'WARNING 030116: Built with some errors.  Error details are at "%s".' % log
    if fine:
        ops._check_build(result, "nd")
    else:
        with pytest.raises(RuntimeError, match="030116"):
            ops._check_build(result, "nd")


def test_a_stopped_update_leaves_a_way_back(ops, tmp_path):
    nd = str(tmp_path / "x.gdb" / "OSM" / "OSM_ND")
    ops.arcpy.Exists.side_effect = lambda path: path != nd
    (tmp_path / "x.gdb_OSM_ND_recovery.xml").mkdir()        # it cannot be read
    text = ops.missing_network(nd)
    (tmp_path / "x.gdb_OSM_ND_recovery.xml").rmdir()
    assert text.index("copy the layers") < text.index("Overwrite")      # a failed Overwrite can make them unreadable
    (tmp_path / "x.gdb_OSM_ND_recovery.xml").write_text("<EvaluatedNetworkAttributes/> a template of the user")
    ops._drop_recovery(nd)
    assert "recovery.xml" not in ops.missing_network(nd) and (tmp_path / "x.gdb_OSM_ND_recovery.xml").exists()
    (tmp_path / "x.gdb_OSM_ND_recovery.xml").write_bytes(b"<x/>" + ops.RECOVERY_MARK)
    assert "x.gdb_OSM_ND_recovery.xml" in ops.missing_network(nd)
    with pytest.raises(RuntimeError, match="x.gdb_OSM_ND_recovery.xml"):
        ops.update_network(nd, "new.osm")
    ops._drop_recovery(nd)
    assert not (tmp_path / "x.gdb_OSM_ND_recovery.xml").exists()
    ops.arcpy.Exists.side_effect = lambda path: False
    assert ops.missing_network(nd) is None and ops.missing_network("Network layer") is None


def test_enterprise_upgrade_requires_owner_and_default(ops, monkeypatch):
    props = SimpleNamespace(user="owner", version="sde.DEFAULT")
    ops.arcpy.Describe.return_value = SimpleNamespace(connectionProperties=props)
    monkeypatch.setattr(ops, "_dataset_name", lambda _: "gis.OWNER.Roads")
    ops._check_upgrade_owner("gis.sde", "roads")
    props.user = "reader"
    with pytest.raises(RuntimeError, match="owner"):
        ops._check_upgrade_owner("gis.sde", "roads")
    props.user, props.version = "owner", "owner.Edits"
    with pytest.raises(RuntimeError, match="Default"):
        ops._check_upgrade_owner("gis.sde", "roads")


MADE = {"Roads": ("osm_id", "highway", "car_ok", "foot_ok"), "Roads_Barriers": ("osm_id", "barrier", "car_ok"),
        "Roads_Turns": ("osm_id", "restriction", "car_r"), "Roads_Signposts": tuple(f[0] for f in signposts.FIELDS)}


def _network(*edges, junctions=(), turns=(), zone="", signs=None, traffic=None):
    """What Describe says about a network dataset."""
    def sources(names):
        return [SimpleNamespace(name=name) for name in names]
    return SimpleNamespace(
        dataType="NetworkDataset", edgeSources=sources(edges), junctionSources=sources(junctions), turnSources=sources(turns),
        systemJunctionSource=SimpleNamespace(name="ND_Junctions"), timeZoneTableName=zone,
        supportsDirections=signs is not None, supportsHistoricalTrafficData=traffic is not None,
        directions=SimpleNamespace(signpostFeatureClassName=signs, signpostStreetsTableName="" if signs == "" else "Streets"),
        historicalTrafficData=SimpleNamespace(profilesTableName=traffic, joinTableName="Join"))


class _Field(str):
    """A text field, which is also its name."""
    type, length, defaultValue, domain = "String", 9, None, ""
    name = aliasName = property(str)


def _dataset(ops, monkeypatch, items=(), hide=(), sr="UTM", table=True, root=(), enterprise=False, owner="", busy=None):
    """A geodatabase with a network of this toolbox in x.gdb/OSM. items: {name: a description or fields} on top of it."""
    network = _network("Roads", junctions=["Roads_Barriers"], turns=["Roads_Turns"], signs="Roads_Signposts")
    network.systemJunctionSource.name = "OSM_ND_Junctions"
    found = {**MADE, "OSM_ND_Junctions": (), "OSM_ND": network, **dict(items)}
    found = {owner + name: what for name, what in found.items() if name not in hide}
    about = {"x.gdb/OSM/" + name: SimpleNamespace(dataType="FeatureClass", fields=what) if isinstance(what, tuple) else what
             for name, what in found.items()}
    about["x.gdb/OSM"] = SimpleNamespace(
        dataType="FeatureDataset", spatialReference=SimpleNamespace(name=sr, factoryCode=1, type="Projected"),
        children=[SimpleNamespace(name=name) for name in found])
    ops.arcpy.da.Walk.side_effect = lambda path, datatype, onerror=None: [
        (path, [], [n for n in found if datatype in ("Any", about["x.gdb/OSM/" + n].dataType)] if path.endswith("OSM") else [])]
    if table:
        about["x.gdb/Roads_Signposts_Streets"] = SimpleNamespace(fields=[f[0] for f in ops.G.STREET_FIELDS])
    for name in root:
        about["x.gdb/" + name] = SimpleNamespace(dataType="FeatureClass", fields=("mine",))
    short = {"x.gdb/" + name[len(owner):] for name in found if name != owner + "OSM_ND"}
    gone = []
    ops.arcpy.management.Delete.side_effect = gone.append
    ops.arcpy.Exists.side_effect = lambda path: path not in gone and path in about or path in short and not any(
        g == "x.gdb/OSM" or os.path.basename(path) in (os.path.basename(g), os.path.basename(g) + "_Junctions") for g in gone)
    ops.arcpy.TestSchemaLock.side_effect = lambda path: path != busy
    ops.arcpy.ValidateTableName.side_effect = lambda name, _: name.replace(" ", "_")
    ops.arcpy.ListDatasets.return_value = [owner + "OSM"]
    about["x.gdb"] = SimpleNamespace(connectionProperties=SimpleNamespace(user="GIS"))
    if owner:       # listed by the qualified name, found by both
        about.update({path.replace("/OSM", "/%sOSM" % owner, 1): what for path, what in list(about.items())})
    monkeypatch.setattr(ops, "_check_versions", MagicMock())

    def describe(path):
        what = about[path]
        if hasattr(what, "fields"):
            what.fields, what.DSID = [_Field(name) for name in what.fields], 1
            what.spatialReference = SimpleNamespace(type="Projected", metersPerUnit=1.0)
        return what
    ops.arcpy.Describe.side_effect = describe
    ops.arcpy.ListFields.side_effect = lambda path: [_Field(name) for name in about[path].fields]
    ops.arcpy.ListFeatureClasses.return_value = [n for n in found if about["x.gdb/OSM/" + n].dataType == "FeatureClass"]
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: enterprise)


def _import(ops, monkeypatch, **options):
    monkeypatch.setattr(ops, "_read_all", MagicMock(return_value=([], [], [5.0], [52.0], [], [], {})))
    for name in ("_make_edges", "_ensure_gdb", "_insert_edges", "_load_extras", "_create_signposts", "_write_signposts",
                 "_save_originals", "_finish_edits"):
        monkeypatch.setattr(ops, name, MagicMock(return_value=[]))
    monkeypatch.setattr(ops.E, "build_turns", MagicMock(return_value=[]))
    monkeypatch.setattr(ops.G, "build", MagicMock(return_value=[]))
    made = monkeypatch.setattr(ops, "_new_roads_fc", MagicMock()) or ops._new_roads_fc
    ops.import_osm("a.osm", "x.gdb", overwrite=True, **options)
    return [c.args[0] for c in ops.arcpy.management.Delete.call_args_list], made.call_args.args[2]


def test_an_overwrite_without_other_data_replaces_the_dataset(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    assert _import(ops, monkeypatch)[0] == ["x.gdb/OSM/OSM_ND", "x.gdb/OSM", "x.gdb/Roads_Signposts_Streets"]
    assert ops.arcpy.management.CreateFeatureDataset.called


def _junctions_stay(ops):
    """ArcGIS Pro deletes the network without an error and leaves its junctions at the root."""
    exists = ops.arcpy.Exists.side_effect
    ops.arcpy.Exists.side_effect = lambda path: path == "x.gdb/OSM_ND_Junctions" or exists(path)


@pytest.mark.parametrize("items", [(), {"Hydrants": ("mine",)}])
def test_an_overwrite_stops_before_the_roads_go_when_a_part_of_the_network_is_left(ops, monkeypatch, items):
    _dataset(ops, monkeypatch, items)
    _junctions_stay(ops)
    with pytest.raises(RuntimeError, match="OSM_ND_Junctions is left in x.gdb. The roads are still there"):
        _import(ops, monkeypatch)
    ops.arcpy.management.Delete.assert_called_once_with("x.gdb/OSM/OSM_ND")


def test_the_junctions_of_another_owner_do_not_stop_a_delete(ops, monkeypatch):
    _dataset(ops, monkeypatch, owner="db.gis.", enterprise=True)
    ops.arcpy.Exists.side_effect = lambda path: True
    ops._delete_network("x.gdb/OSM/OSM_ND")


def test_a_build_and_an_update_stop_when_a_part_of_the_network_is_left(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    _junctions_stay(ops)
    with pytest.raises(RuntimeError, match="did not delete the network OSM_ND completely"):
        _create(ops, monkeypatch)
    ops.arcpy.na.CreateNetworkDatasetFromTemplate.assert_not_called()
    with pytest.raises(RuntimeError, match="did not delete the network OSM_ND completely"):
        ops._replace_without_network("x.gdb/OSM/OSM_ND", "x.gdb", ["x.gdb/OSM/Roads"], [], "x.gdb/OSM/Roads", True)
    ops.arcpy.management.TruncateTable.assert_not_called()


def test_an_overwrite_stops_when_pro_leaves_the_old_roads_behind(ops, monkeypatch):
    _dataset(ops, monkeypatch, hide=["OSM_ND", "OSM_ND_Junctions"])
    monkeypatch.setattr(ops, "_empty_originals", MagicMock())
    ops.arcpy.management.Delete.side_effect = None      # no error, and the roads are still there
    with pytest.raises(RuntimeError, match="Left in x.gdb: Roads, Roads_Barriers, .*_Streets. Do not .*new geodatabase"):
        _import(ops, monkeypatch)
    assert not ops._empty_originals.called and not ops.arcpy.management.CreateFeatureDataset.called


def test_an_overwrite_knows_its_layers_by_their_enterprise_names(ops, monkeypatch):
    _dataset(ops, monkeypatch, owner="db.gis.", enterprise=True)
    ops.arcpy.ListDatasets.return_value += ["db.hr.OSM"]        # the network of another owner has the same names
    assert _import(ops, monkeypatch)[0][0] == "x.gdb/OSM"
    ops._own_datasets = lambda _: ["x.gdb/db.gis.OSM"]
    with pytest.raises(RuntimeError, match="OSM_ND uses roads"):
        ops._check_shared("x.gdb", ["x.gdb/OSM/db.gis.Roads"], [])


def test_the_datasets_of_other_owners_are_left_out(ops, monkeypatch):
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: True)
    ops.arcpy.ListDatasets.return_value = ["db.gis.OSM", "db.hr.OSM"]
    user = ops.arcpy.Describe.return_value.connectionProperties
    for user.user, found in (("GIS", ["x.sde/db.gis.OSM"]), ("LOGIN", ["x.sde/db.gis.OSM", "x.sde/db.hr.OSM"])):
        assert ops._own_datasets("x.sde") == found


def test_an_overwrite_leaves_the_layers_of_the_user_in_place(ops, monkeypatch):
    topology = SimpleNamespace(dataType="Topology", featureClassNames=["Mine"])
    _dataset(ops, monkeypatch, {"Mine": ("name",), "Rules": topology, "MyND": _network("Mine"), "ND_Junctions": ()})
    deleted, sr = _import(ops, monkeypatch)
    assert deleted == ["x.gdb/OSM/OSM_ND", "x.gdb/OSM/Roads_Signposts", "x.gdb/OSM/Roads_Turns", "x.gdb/OSM/Roads_Barriers",
                       "x.gdb/OSM/Roads", "x.gdb/Roads_Signposts_Streets"]
    assert sr.name == "UTM" and not ops.arcpy.management.CreateFeatureDataset.called


@pytest.mark.parametrize("case, options, text", [
    (dict(items={"Both": _network("Roads", "Mine")}), {}, "uses the roads .*Both"),
    (dict(items={"Rules": SimpleNamespace(dataType="Topology", featureClassNames=["Roads", "Mine"])}), {}, "Rules"),
    (dict(items={"Roads": SimpleNamespace(dataType="FeatureClass", fields=MADE["Roads"], relationshipClassNames=["Links"])}),
     {}, "Links"),
    (dict(items={"Roads": ("mine",)}, hide=("OSM_ND", "OSM_ND_Junctions")), {}, "has the .*name of a layer.*Roads"),
    (dict(items={"Mine": ("name",)}), dict(spatial_ref=SimpleNamespace(name="Other", factoryCode=2)), "must stay"),
    (dict(items={"Mine": ("name",)}, enterprise=True), {}, "enterprise"),
    (dict(busy="x.gdb/OSM/Roads_Turns"), {}, "schema lock is required on x.gdb/OSM/Roads_Turns"),
    (dict(items={"MyND": _network("Mine", signs="Roads_Signposts")}), {}, "OSM/MyND uses roads_signposts"),
    (dict(items={"Ground": SimpleNamespace(dataType="Terrain")}), {}, "can depend on them: Ground"),
    (dict(table=False, root=["Roads_Signposts_Streets"]), {}, "Roads_Signposts_Streets already exists"),
    (dict(hide=tuple(MADE) + ("OSM_ND", "OSM_ND_Junctions"), root=["Roads"]), {}, "Roads already exists"),
])
def test_an_overwrite_stops_before_it_deletes_anything(ops, monkeypatch, case, options, text):
    _dataset(ops, monkeypatch, **case)
    with pytest.raises(RuntimeError, match="(?s)" + text):
        _import(ops, monkeypatch, **options)
    assert not ops.arcpy.management.Delete.called and not ops._read_all.called


def test_a_relationship_of_the_signpost_table_stops_an_overwrite(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    ops.arcpy.Describe("x.gdb/Roads_Signposts_Streets").relationshipClassNames = ["Links"]
    with pytest.raises(RuntimeError, match="Links"):
        ops._check_import("x.gdb/OSM/Roads", True)


def test_user_data_on_the_system_junctions_stops_an_overwrite(ops, monkeypatch):
    _dataset(ops, monkeypatch, {"Rules": SimpleNamespace(dataType="Topology", featureClassNames=["OSM_ND_Junctions"])})
    with pytest.raises(RuntimeError, match="rules|Rules"):
        ops._check_import("x.gdb/OSM/Roads", True)
    _dataset(ops, monkeypatch)
    ops.arcpy.Describe("x.gdb/OSM/OSM_ND_Junctions").relationshipClassNames = ["Links"]
    with pytest.raises(RuntimeError, match="Links"):
        ops._check_import("x.gdb/OSM/Roads", True)


def test_a_dataset_is_listed_when_walk_finds_nothing(ops, monkeypatch):
    _dataset(ops, monkeypatch, {"Mine": ("name",)})
    about = ops.arcpy.Describe("x.gdb/OSM")
    children = vars(about).pop("children")      # not read otherwise: that makes a later template incomplete
    names = ops._sort_dataset("x.gdb/OSM", "x.gdb/OSM/Roads")
    about.children = children
    ops.arcpy.da.Walk.side_effect = lambda path, onerror, datatype: onerror(OSError(path)) or iter(())
    assert ops._sort_dataset("x.gdb/OSM", "x.gdb/OSM/Roads") == names and names[0] == ["OSM_ND"]


def test_a_dataset_that_cannot_be_read_stops_an_overwrite(ops, monkeypatch):
    _dataset(ops, monkeypatch)

    def walk(path, onerror, datatype):
        yield path, [], ["Roads"]
        onerror(OSError("cannot read"))
    ops.arcpy.da.Walk.side_effect = walk
    with pytest.raises(OSError, match="cannot read"):
        ops._check_import("x.gdb/OSM/Roads", True)


def test_a_network_name_is_checked_before_the_import(ops, monkeypatch):
    _dataset(ops, monkeypatch, {"Mine": ("name",)}, root=["Other", "Used_Junctions"])
    ops.arcpy.CheckExtension.return_value = "Available"
    ops.import_osm = MagicMock()
    ops.arcpy.ListDatasets.return_value = ["OSM", "City"]
    exists, describe = ops.arcpy.Exists.side_effect, ops.arcpy.Describe.side_effect
    ops.arcpy.Describe.side_effect = lambda path: SimpleNamespace(children=[]) if path == "x.gdb/City" else describe(path)
    ops.arcpy.Exists.side_effect = lambda path: path == "x.gdb/City/City_ND" or path == "x.gdb" or exists(path)
    for name in ("roads", "Roads_Turns", "Mine", "Other", "City_ND", "my net", "Used", "N" * 151):
        with pytest.raises(RuntimeError, match="[Cc]hoose another|not a valid name"):
            ops.complete("a.osm", "x.gdb", network_name=name, overwrite=True, time_zone=None)
    assert not ops.import_osm.called


def test_oversized_turn_stops_before_overwrite(ops, monkeypatch):
    monkeypatch.setattr(ops, "_read_all", MagicMock(return_value=([],) * 7))
    monkeypatch.setattr(ops, "_make_edges", MagicMock(return_value=[]))
    build = MagicMock(side_effect=ValueError("turn exceeds 50 edges"))
    monkeypatch.setattr(ops.E, "build_turns", build)
    _dataset(ops, monkeypatch)
    with pytest.raises(ValueError, match="50 edges"):
        ops.import_osm("roads.osm", "x.gdb", overwrite=True)
    assert build.call_args.kwargs["strict"]
    ops.arcpy.management.Delete.assert_not_called()
    ops.arcpy.management.CreateFeatureDataset.assert_not_called()


def test_legacy_road_insert_filters_fields_without_reordering_values(ops):
    api = ops.arcpy
    additions = {f[0] for f in ops.E.ROUTING_FIELDS}
    old = [name for name in ops.E.FIELD_NAMES if name not in additions]
    api.ListFields.return_value = [SimpleNamespace(name=n.upper()) for n in reversed(old)]
    row = SimpleNamespace(values=ops.E.FIELD_NAMES, coords=[(1.0, 2.0), (3.0, 4.0)])
    ops._insert_edges("roads", [row])
    cursor = api.da.InsertCursor
    cursor.assert_called_once_with("roads", ["SHAPE@JSON"] + old)
    assert cursor.return_value.__enter__.return_value.insertRow.call_args.args[0][1:] == old


def test_partial_new_schema_stops_before_replacing_network(ops):
    ops.arcpy.Exists.return_value = True
    ops.arcpy.ListFields.return_value = [SimpleNamespace(name="FT_DELAY")]
    with pytest.raises(RuntimeError, match="Partial routing schema"):
        ops._has_routing_fields("roads", "points")
    ops.arcpy.management.Delete.assert_not_called()


def test_profile_join_uses_directional_approach_time(ops, monkeypatch):
    api = ops.arcpy
    monkeypatch.setattr(ops, "_edge_fcid", lambda _: 8)
    api.ListFields.return_value = [SimpleNamespace(name=name) for name in ("FT_DELAY", "TF_DELAY")]
    api.da.SearchCursor.return_value.__enter__.return_value = [(4, 1, "B", 1, _line(500), "primary", 30, 0)]
    assert ops._fill_traffic_join("nd", "roads") == 2
    cursor = api.da.InsertCursor.return_value.__enter__.return_value
    assert [row.args[0][:5] for row in cursor.insertRow.call_args_list] == [
        [8, 4, 0, 1, 20], [8, 4, 1, 0, 30]]


@pytest.mark.parametrize("method", ["Rebuild", "In place"])
def test_refresh_blocks_partial_source_schema_before_edit_session(ops, monkeypatch, method):
    api = ops.arcpy
    api.CheckExtension.return_value = "Available"
    old = [f for f in ops.E.FIELDS if f not in ops.E.ROUTING_FIELDS]
    api.ListFields.side_effect = lambda fc: [SimpleNamespace(name=f[0]) for f in (
        old + [("ft_delay",)] if fc == "roads" else ops.E.BARRIER_FIELDS)]
    monkeypatch.setattr(ops, "_line_source", lambda _: "roads")
    monkeypatch.setattr(ops, "_read_all", lambda *_: ([],) * 7)
    with pytest.raises(RuntimeError, match="Partial routing schema"):
        ops.update_network(os.path.join("test.sde", "OSM", "Network"), "new.osm", method=method)
    api.da.Editor.assert_not_called()
    api.management.Delete.assert_not_called()
    api.management.UnregisterAsVersioned.assert_not_called()


@pytest.mark.parametrize("traffic", [True, False])
def test_refresh_does_not_rewrite_another_networks_traffic(ops, tmp_path, traffic):
    xml = tmp_path / "template.xml"
    xml.write_text("<Data xmlns:xsi='http://www.w3.org/2001/XMLSchema-instance'>"
                   "<EdgeFeatureSources><EdgeFeatureSource><Name>Roads</Name></EdgeFeatureSource>"
                   "</EdgeFeatureSources>" + (ops.T.traffic_data() if traffic else "") + "</Data>")
    api = ops.arcpy
    api.Exists.return_value = True
    api.Describe.return_value.DSID = 15
    api.da.SearchCursor.return_value.__enter__.return_value = [(15,), (25,)]
    with pytest.raises(RuntimeError, match="Traffic"):
        ops._check_traffic_source(xml, "shared.gdb", "Roads", ["Roads"])
    api.management.TruncateTable.assert_not_called()
    api.management.Delete.assert_not_called()
    if traffic:
        api.da.SearchCursor.return_value.__enter__.return_value = [(15,), (15,)]
        ops._check_traffic_source(xml, "shared.gdb", "Roads", ["Roads"])


def _edge(ops):
    return ops.E.Edge([(50.0, 26.0), (50.1, 26.0)], tuple(range(len(ops.E.FIELD_NAMES))))


def test_roads_of_an_older_network_get_only_the_fields_they_have(ops):
    api = ops.arcpy
    old = [n for n in ops.E.FIELD_NAMES if n not in ops.E.NEWER_FIELDS]
    api.ListFields.return_value = [SimpleNamespace(name=n) for n in ["OBJECTID", "Shape"] + old]
    ops._insert_edges("roads", [_edge(ops)])
    fields = api.da.InsertCursor.call_args.args[1]
    row = api.da.InsertCursor.return_value.__enter__.return_value.insertRow.call_args.args[0]
    assert fields == ["SHAPE@JSON"] + old
    assert row[1:] == [ops.E.FIELD_NAMES.index(n) for n in old]


@pytest.mark.parametrize("fail", [False, True])
def test_in_place_saves_deletes_and_new_rows_together(ops, monkeypatch, fail):
    api = ops.arcpy
    editor = api.da.Editor.return_value
    # rows are written while the session that deleted the old ones is still open
    monkeypatch.setattr(ops, "_insert_edges", lambda *_: editor.insert())
    if fail:
        editor.insert.side_effect = RuntimeError("disk full")
    monkeypatch.setattr(ops, "_write_extras", lambda *_: editor.extras())
    args = ("city.sde", ["roads", "barriers", "turns"], [], [], [], "sr")
    if fail:
        with pytest.raises(RuntimeError, match="disk full"):
            ops._replace_in_network(*args)
    else:
        ops._replace_in_network(*args)
    calls = [c[0] for c in editor.method_calls]
    end = ["abortOperation", "stopEditing"] if fail else ["extras", "stopOperation", "stopEditing"]
    assert calls == ["startEditing", "startOperation", "insert"] + end
    editor.stopEditing.assert_called_once_with(not fail)
    assert api.da.UpdateCursor.call_count == 3
    api.management.Append.assert_not_called()


@pytest.mark.parametrize("rows,supports,owns", [
    ([(7,)], False, True), ([(8,)], True, False), ([], True, True), ([], False, False)])
def test_traffic_tables_belong_to_one_network(ops, monkeypatch, rows, supports, owns):
    monkeypatch.setattr(ops, "_edge_fcid", lambda _: 7)
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = rows
    ops.arcpy.Describe.return_value.supportsHistoricalTrafficData = supports
    assert ops._owns_traffic("nd", os.path.join("city.gdb", "OSM", "Roads")) is owns


@pytest.mark.parametrize("traffic", [True, False])
def test_rebuild_empties_only_its_own_traffic_table(ops, monkeypatch, traffic):
    monkeypatch.setattr(ops, "_insert_edges", lambda *_: None)
    ops.arcpy.Exists.return_value = False
    ops._replace_without_network("nd", "city.gdb", ["roads"], [], "roads", traffic)
    emptied = [c.args[0] for c in ops.arcpy.management.TruncateTable.call_args_list]
    assert emptied == ["roads"] + ([os.path.join("city.gdb", ops.T.TRAFFIC_JOIN_TABLE)] if traffic else [])


def _nearest(ops, routes, count=1, types=("Metro",), matrix=(), extra=(), restrictions=(), max_minutes=None):
    """Run nearest_stations with the rows of its three solvers; returns (solvers, inserted rows, result)."""
    api = ops.arcpy
    points = [(1, "p1", "node/1", "A", None, None, "Metro", "entrance", "1"),
              (2, "p2", "node/1", "A", None, None, "Metro", "entrance", "2"),
              (3, "p3", "node/9", "B", None, None, "Metro; Train", "station", None),
              (4, "p4", "node/7", None, None, None, "Bus", "stop", None),
              (5, "p5", "node/8", "C", None, None, "Metro", "station", None)]
    api.ListFields.return_value = [SimpleNamespace(name=n) for n in ops.S.FIELD_NAMES]
    cursors = [MagicMock(), MagicMock()]
    cursors[0].__enter__.return_value = points
    cursors[1].__enter__.return_value = [(10, "o10"), (11, "o11")]
    api.da.SearchCursor.side_effect = cursors
    api.CheckExtension.return_value = "Available"
    api.nax.GetTravelModes.return_value = {"Walking": SimpleNamespace(
        attributeParameters={("Walking: Avoid Private Roads", "Restriction Usage"): 5}, restrictions=list(restrictions))}
    solvers = []
    for name, rows in (("ClosestFacility", routes), ("OriginDestinationCostMatrix", matrix), ("Route", extra)):
        solver = getattr(api.nax, name).return_value
        solver.solve.return_value.solverMessages.return_value = []
        solver.solve.return_value.searchCursor.return_value.__enter__.return_value = rows
        solvers.append(solver)
    ops._gap = lambda *_: 0.0
    api.Exists.return_value = False
    result = ops.nearest_stations("nd", "origins", "stations", "gdb/out", count=count, types=types, max_minutes=max_minutes)
    cursor = api.da.InsertCursor.return_value.__enter__.return_value
    return solvers, [c.args[0] for c in cursor.insertRow.call_args_list], result


def _inserted(solver):
    return [c.args[0] for c in solver.insertCursor.return_value.__enter__.return_value.insertRow.call_args_list]


AVOID = ["Walking: Not Allowed", "Walking: Avoid Private Roads"]


def test_nearest_stations_keeps_the_best_entrance_of_each_station(ops):
    routes = [("10", "2", 3.0, 0.25, "r1"), ("10", "1", 4.0, 0.33, "r2"), ("10", "3", 9.0, 0.75, "r3")]
    solvers, rows, result = _nearest(ops, routes, count=2)
    assert solvers[0].defaultTargetFacilityCount == 3  # both entrances of A, then B
    assert [(r[0], r[1], r[2], r[8], r[10], r[11]) for r in rows] == [
        (10, 1, "node/1", "2", 3.0, 250.0), (10, 2, "node/9", None, 9.0, 750.0)]
    assert result == (1, 2)
    assert "1 origins reach no station" in ops.arcpy.AddWarning.call_args.args[0]
    assert not solvers[1].solve.called  # the mode avoids nothing


def test_nearest_stations_finds_a_faster_station_over_a_road_to_avoid(ops):
    routes = [("10", "2", 3.0, 0.25, "r1"), ("10", "1", 4.0, 0.33, "r2"), ("10", "3", 9.0, 0.75, "r3")]
    matrix = [("10", "1", 2.0), ("10", "2", 3.0), ("10", "5", 7.0), ("10", "3", 9.0)]
    solvers, rows, _ = _nearest(ops, routes, 2, matrix=matrix, extra=[("10_5", 8.0, 0.6, "r5")], restrictions=AVOID)
    assert ops.arcpy.nax.TravelMode.return_value.restrictions == ["Walking: Not Allowed"]
    assert _inserted(solvers[1])[0] == ("10", pytest.approx(9.001), "o10")  # only as far as the second station
    assert _inserted(solvers[2]) == [("10_5", 1, "o10"), ("10_5", 2, "p5")]
    assert [(r[1], r[2], r[10]) for r in rows] == [(1, "node/1", 3.0), (2, "node/8", 8.0)]


def test_nearest_stations_applies_the_time_limit_to_the_real_time(ops):
    routes = [("10", "2", 3.0, 0.25, "r1"), ("10", "3", 9.0, 0.75, "r3")]
    solvers, rows, result = _nearest(ops, routes, 2, restrictions=AVOID, max_minutes=5)
    assert _inserted(solvers[1])[0][1] == pytest.approx(5.001)
    assert [r[2] for r in rows] == ["node/1"] and result == (1, 2)


def test_nearest_stations_ignores_other_types(ops):
    solvers, _, _ = _nearest(ops, [])
    assert [r[0] for r in _inserted(solvers[0])] == ["1", "2", "3", "5", "10", "11"]


def _order(ops, line_rows, stop_rows, **kw):
    cursors = [MagicMock(), MagicMock()]
    cursors[0].__enter__.return_value, cursors[1].__enter__.return_value = line_rows, stop_rows
    ops.arcpy.da.SearchCursor.side_effect = cursors
    ops.arcpy.Exists.return_value = False
    ops.order_line_stops("lines", ["no", "dir"], "stops", ["no", "dir"], "gdb/out", "name", **kw)
    cursor = ops.arcpy.da.InsertCursor.return_value.__enter__.return_value
    return [c.args[0] for c in cursor.insertRow.call_args_list]


def test_order_line_stops_matches_numbers_and_text(ops):
    line = [[SimpleNamespace(X=46.70, Y=24.7), SimpleNamespace(X=46.71, Y=24.7)]]
    rows = _order(ops, [(line, 250.0, 1)], [(7, (46.708, 24.6999), "250", "1", "B"), (8, (46.702, 24.6999), "250", "1", None),
                                            (9, (46.702, 24.7), None, "1", "C")])
    assert [r[:5] for r in rows] == [("250 / 1", 1, 8, None, 1), ("250 / 1", 2, 7, "B", 1)]
    assert "1 stops are left out: 1 name no line" in ops.arcpy.AddWarning.call_args.args[0]


def test_order_line_stops_needs_one_feature_per_direction(ops):
    line = [[SimpleNamespace(X=46.70, Y=24.7), SimpleNamespace(X=46.71, Y=24.7)]]
    with pytest.raises(RuntimeError, match="Two features have the line 1 / 1"):
        _order(ops, [(line, 1, 1), (line, 1, 1)], [])


def test_signposts_reference_the_inserted_roads_in_travel_direction(ops, monkeypatch):
    monkeypatch.setattr(ops, "_edge_fcid", lambda _: 6)
    cursor = ops.arcpy.da.InsertCursor.return_value.__enter__.return_value
    cursor.insertRow.side_effect = [41, None, None]
    sign = ops.G.Signpost([(5.0, 52.0), (5.1, 52.0)], (None,) * len(ops.G.FIELDS), [(1, False), (0, True)])
    ops._write_signposts(os.path.join("city.gdb", "OSM", "Roads"), [sign], [100, 200])
    assert [c.args[0] for c in cursor.insertRow.call_args_list[1:]] == [
        [41, 1, 6, 200, 1.0, 0.0], [41, 2, 6, 100, 0.0, 1.0]]
    assert [c.args[0] for c in ops.arcpy.da.InsertCursor.call_args_list] == [
        os.path.join("city.gdb", "OSM", "Roads_Signposts"), os.path.join("city.gdb", "Roads_Signposts_Streets")]


def test_only_the_toolbox_signposts_are_replaced(ops):
    roads = os.path.join("city.gdb", "OSM", "Roads")
    ops.arcpy.Exists.return_value = True
    own = ops.T._signpost_names(("ROADS_Signposts", "Roads_Signposts_Streets"))
    assert ops._owns_signposts(own, roads)
    assert not ops._owns_signposts(ops.T._signpost_names(("MySigns", "MySigns_Streets")), roads)
    assert not ops._owns_signposts("", roads)
    ops.arcpy.Exists.return_value = False
    assert not ops._owns_signposts(own, roads)


def test_park_and_walk_takes_the_fastest_place_and_a_real_walk_within_the_limit(ops):
    api = ops.arcpy
    api.ListFields.return_value = [SimpleNamespace(name=n) for n in ops.K.FIELD_NAMES]
    tables = [[(1, "p1", "way/1", "A", 40), (2, "p2", "way/2", "B", None), (3, "p3", "way/3", "C", None),
               (4, "p4", "way/4", "D", None)],
              [(10, "o10")], [(20, "d20"), (21, "d21")]]
    api.da.SearchCursor.side_effect = [MagicMock(__enter__=MagicMock(return_value=t)) for t in tables]
    api.CheckExtension.return_value = "Available"
    api.nax.GetTravelModes.return_value = {"Walking": "walking", "Driving": "driving"}
    answers = {"OriginDestinationCostMatrix": [[("1", "20", 9.0), ("2", "20", 1.0), ("3", "20", 11.0)],
                                               [("10", "1", 3.0), ("10", "2", 8.0)]],
               "ClosestFacility": [[("10", "2", 8.0, 6.0, "drive")], [("2", "20", 1.0, 0.1, "walk")]]}
    solvers = []
    for name, results in answers.items():
        made = [MagicMock() for _ in results]
        for solver, rows in zip(made, results):
            solver.solve.return_value.solverMessages.return_value = []
            solver.solve.return_value.searchCursor.return_value.__enter__.return_value = rows
        getattr(api.nax, name).side_effect = made
        solvers += made
    ops._gap = lambda *_: 0.0
    api.Exists.return_value = False
    ops._lonlat = lambda shape: (0.0 if shape != "p4" else 1.0, 0.0)
    assert ops.park_and_walk("nd", "origins", "goals", "lots", "gdb/out", 10.0, 1) == (1, 2)
    cursor = api.da.InsertCursor.return_value.__enter__.return_value
    assert [c.args[0] for c in cursor.insertRow.call_args_list] == [
        (10, 20, 1, "Drive", "way/2", "B", None, 8.0, 6000.0, 9.0, 0.0, "drive"),
        (10, 20, 1, "Walk", "way/2", "B", None, 1.0, 100.0, 9.0, 0.0, "walk")]
    assert [s.travelMode for s in solvers] == ["walking", "driving", "driving", "walking"]
    assert [r[0] for r in _inserted(solvers[0])] == ["1", "2", "3", "20", "21"]     # D is 100 km away
    assert _inserted(solvers[1]) == [("10", "o10"), ("1", "p1"), ("2", "p2")]       # C is too far to walk
    assert "1 trips have no parking place" in api.AddWarning.call_args.args[0]


def _shape(points):
    """A route shape whose JSON has the given (lon, lat, measure) points."""
    shape = MagicMock(pointCount=len(points))
    shape.projectAs.return_value.JSON = json.dumps({"hasM": True, "paths": [points]})
    return shape


OLD = [(0.0, 0.0, 0.0), (0.01, 0.0, 2.0), (0.02, 0.0, 4.0), (0.03, 0.0, 6.0)]


def _compare(ops, now, saved=None, parts=True, solve=None, **kw):
    """Run compare_test_routes with one saved route per item of saved; now: {trip number: (minutes, points)}.

    parts: whether short trips beside the lost road still have a route. solve: used in place of _solve_trips.
    """
    api = ops.arcpy
    _files(ops)
    api.nax.GetTravelModes.return_value = {"Driving": "driving"}
    ops.has_fields = lambda *_: True
    saved = saved or [OLD]
    rows = [("T%d" % k, "Driving", 0.0, 0.0, 0.03, 0.0, 6.0, 3300.0, _shape(p)) for k, p in enumerate(saved)]
    api.da.SearchCursor.return_value.__enter__.return_value = rows
    solved = [{k: (m, 3300.0, _shape(p)) for k, (m, p) in now.items()}]
    calls = []

    def near(nd, mode, trips):
        calls.append(trips)
        # later solves look for the cause: the road is lost between 0.01 and 0.02
        return solved.pop() if solved else {k: (0.0, 50.0, _shape(OLD)) for k, ((a, _), (b, _)) in trips.items()
                                            if b < 0.01001 or a > 0.01999}
    if solve:
        ops._solve_trips = solve
    elif parts:
        ops._solve_trips = lambda nd, mode, trips, errors=None: near(nd, mode, trips)
    else:
        ops._solve_trips = lambda nd, mode, trips, errors=None: solved.pop() if solved else {}
    written = {}
    ops._write_features = lambda path, kind, fields, sr, rows, **_: written.update({path: [
        dict(zip([f[0] for f in fields], r)) for r in rows]})
    result = ops.compare_test_routes("x.gdb/OSM/nd", "x.gdb/saved", "x.gdb/changes", "x.gdb/places", **kw)
    return result, written, calls


def test_compare_test_routes_without_changes(ops):
    result, written, calls = _compare(ops, {0: (6.0, OLD)})
    assert result == (0, 0) and written == {"x.gdb/changes": [], "x.gdb/places": []} and len(calls) == 1
    assert calls[0] == {0: ((0.0, 0.0), (0.03, 0.0))}       # the saved ends, not the ends of the route
    assert not ops.arcpy.AddWarning.called


def test_compare_test_routes_reports_a_broken_and_a_slower_trip(ops):
    slow = [(x, y, m if x < 0.015 else m + 6.0) for x, y, m in OLD]
    result, written, _ = _compare(ops, {1: (12.0, slow)}, [OLD, OLD])
    assert result == (2, 1)
    changes = written["x.gdb/changes"]
    assert [(r["trip"], r["change"], r["part"], r["min_after"]) for r in changes] == [
        ("T0", "Broken", "Before", None), ("T1", "Slower", "Before", 12.0), ("T1", "Slower", "After", 12.0)]
    assert changes[1]["min_diff"] == pytest.approx(6) and changes[1]["pct_diff"] == pytest.approx(100)
    place, = written["x.gdb/places"]
    assert (place["trips"], place["broken"], place["slower"], place["max_diff"]) == (2, 1, 1, pytest.approx(6))
    assert "2 of 2 trips" in ops.arcpy.AddWarning.call_args.args[0]


def test_compare_scales_the_measures_of_a_distance_mode(ops):
    # the same route and time; the measures are in kilometers in one and minutes in the other
    result, _, _ = _compare(ops, {0: (6.0, [(x, y, m / 3) for x, y, m in OLD])})
    assert result == (0, 0)


def test_a_trip_with_both_ends_at_one_place_is_not_broken(ops):
    assert ops._timed_line(None, 0.0) == ops._timed_line(SimpleNamespace(pointCount=0), 0.0) == []
    result, written, _ = _compare(ops, {0: (0.0, [])})
    assert result == (1, 0) and written["x.gdb/changes"][0]["change"] == "End moved"


@pytest.mark.parametrize("place, lost", [(0.03, 0.0), (0.0, 0.03)])
def test_the_end_that_moved_to_the_other_end_is_shown(ops, place, lost):
    point = SimpleNamespace(pointCount=1, x=place)
    timed = ops._timed_line
    ops._timed_line = lambda shape, minutes: [] if shape is point else timed(shape, minutes)
    ops._lonlat = lambda shape: (shape.x, 0.0)
    spots = []
    group = ops.W.group
    ops.W.group = lambda changes: spots.extend(c.spot[0][0] for c in changes) or group(changes)
    try:
        _compare(ops, {}, solve=lambda nd, mode, trips, errors=None: {k: (0.0, 0.0, point) for k in trips})
    finally:
        ops.W.group = group
    assert spots == [lost]


def test_a_route_without_a_line_gets_the_place_of_its_stops(ops):
    line = SimpleNamespace(pointCount=2)
    result = ops.arcpy.nax.Route.return_value.solve.return_value
    result.solverMessages.return_value = []
    result.searchCursor.return_value.__enter__.side_effect = [
        [("0", 0.0, 0.0, None), ("1", 6.0, 3.3, line)], [("0", 5.0, 6.0), ("0", 5.0, 6.0), ("1", 1.0, 2.0)]]
    ops.arcpy.Point = lambda x, y: (x, y)
    ops.arcpy.PointGeometry = lambda point, sr: point
    solved = ops._solve_trips("nd", "mode", {0: ((0, 0), (1, 1)), 1: ((0, 0), (1, 1))})
    assert solved == {0: (0.0, 0.0, (5.0, 6.0)), 1: (6.0, 3300.0, line)}


def test_saved_routes_without_measures_are_left_out(ops):
    flat = [p[:2] for p in OLD]
    for bad in (flat, OLD[:1] + [(0.01, 0.0, None)] + OLD[2:], OLD[:1] + [(0.01, 0.0, "NaN")] + OLD[2:]):
        assert ops._timed_line(_shape(bad), 6.0) == []
        assert _compare(ops, {0: (6.0, OLD)}, [OLD, bad])[0] == (0, 0)
        assert "1 lines are not complete" in ops.arcpy.AddWarning.call_args.args[0]


def test_compare_warns_when_the_network_has_no_route_at_all(ops):
    result, _, _ = _compare(ops, {})
    assert result == (1, 1) and any("is built" in c.args[0] for c in ops.arcpy.AddWarning.call_args_list)


def test_the_place_is_found_when_every_trip_is_broken(ops):
    _, written, _ = _compare(ops, {})
    place, = written["x.gdb/places"]
    assert (place["trips"], place["broken"]) == (1, 1) and 1000 < place["stretch_m"] < 1500


def test_short_trips_that_shrink_to_one_place_have_lost_their_road(ops):
    # the road from 0.01 to 0.02 is gone; the ends of a trip on it move to the nearer end of the road
    def solve(nd, mode, trips, errors=None):
        if len(trips) == 1:         # the whole trip
            return {}
        moved = {k: [x if x <= .01 or x >= .02 else .01 if x < .015 else .02 for (x, _) in ends] for k, ends in trips.items()}
        return {k: (0.0, 111000.0 * (b - a), _shape(OLD)) for k, (a, b) in moved.items() if b <= .01 or a >= .02}
    _, written, _ = _compare(ops, {}, solve=solve)
    place, = written["x.gdb/places"]
    assert 900 < place["stretch_m"] < 1500


def test_random_trips_that_could_not_be_made_are_reported(ops):
    _files(ops)
    ops.arcpy.nax.GetTravelModes.return_value = {"Driving": 1, "Cycling": 2}
    ops._random_trips = lambda nd, name, count, seed: [((0, 0), (1, 1))] * (3 if name == "Driving" else 0)
    ops._solve_trips = lambda nd, mode, trips, errors=None: {k: (1.0, 1.0, _shape(OLD)) for k in trips}
    ops._write_features = MagicMock()
    assert ops.save_test_routes("x.gdb/OSM/nd", "x.gdb/out", travel_modes=("Driving", "Cycling"), count=3) == 3
    text, = [c.args[0] for c in ops.arcpy.AddWarning.call_args_list]
    assert "0 of 3" in text and "Cycling" in text


def test_no_place_is_named_when_no_trip_has_a_route(ops):
    _, written, _ = _compare(ops, {}, [OLD, OLD], parts=False)
    assert written["x.gdb/places"] == [] and [r["place"] for r in written["x.gdb/changes"]] == [None, None]
    assert any("cause of 2 broken trips was not found" in c.args[0] for c in ops.arcpy.AddWarning.call_args_list)


def _files(ops, *existing):
    """A geodatabase x.gdb with a network in the feature dataset OSM, an empty one named Tests, and existing items."""
    def describe(path):
        kind = ("NetworkDataset" if path.endswith("nd") else "FeatureDataset" if path.endswith(("OSM", "Tests")) else
                "Workspace" if path.endswith((".gdb", ".gpkg", "folder")) else "FeatureClass")
        if path.startswith("gone"):
            raise OSError("does not exist")
        return SimpleNamespace(catalogPath=path, dataType=kind, spatialReference="sr",
                               workspaceType="FileSystem" if path.endswith("folder") else "LocalDatabase")
    ops.arcpy.CheckExtension.return_value = "Available"
    ops.arcpy.ListDatasets.return_value = ["OSM", "Tests"]
    ops.arcpy.Exists.side_effect = lambda path: path in existing
    ops.arcpy.Describe.side_effect = describe
    ops.arcpy.da.Walk.side_effect = lambda path, datatype: [(path, [], ["nd"] if path.endswith("OSM") else [])]


@pytest.mark.parametrize("path, text", [
    ("x.gdb/Trips", "never replaces data"),
    ("x.gdb/OSM", "never replaces data"),
    ("x.gdb/Tests/Trips", "never replaces data"),
    ("x.gdb/Trips/", "never replaces data"),
    ("x.gdb/nd", "x.gdb/OSM/nd exists"),            # Pro would allow a second item with the name of the network
    ("x.gdb/Tests/nd", "x.gdb/OSM/nd exists"),
    ("x.gdb/OSM/New", "outside the feature dataset"),
    ("folder/New.shp", "in a geodatabase"),
    ("x.gpkg/New", "in a geodatabase"),
    ("gone.gdb/New", "gone.gdb does not exist"),
])
def test_test_routes_refuse_an_output(ops, path, text):
    _files(ops, "x.gdb/Trips", "x.gdb/OSM", "x.gdb/OSM/nd")
    assert text in ops.output_problem(path, geodatabase_only=True)
    with pytest.raises(RuntimeError, match=text):
        ops.save_test_routes("x.gdb/OSM/nd", path)
    for outputs in ((path, "x.gdb/B"), ("x.gdb/A", path)):
        with pytest.raises(RuntimeError, match=text):
            ops.compare_test_routes("x.gdb/OSM/nd", "x.gdb/Saved", *outputs)
    assert not ops.arcpy.management.Delete.called and not ops.arcpy.nax.Route.called


def test_test_routes_accept_a_new_output(ops):
    _files(ops)
    for path in ("x.gdb/New", "x.gdb/Tests/New", "memory/New"):
        assert ops.output_problem(path) is None
    assert ops.output_problem("gone.gdb/New", validating=True) is None      # an earlier step of a model makes it


def test_the_two_outputs_need_their_own_names(ops):
    _files(ops)
    for a, b in (("x.gdb/out", "x.gdb/Out"), ("x.gdb/Tests/Result", "x.gdb/Result/"), ("x.gdb/A", "y/../x.gdb/A")):
        with pytest.raises(RuntimeError, match="is used twice"):
            ops.compare_test_routes("x.gdb/OSM/nd", "x.gdb/saved", a, b)


def test_one_name_in_two_places_of_a_database_is_one_output(ops):
    key = ops._output_key
    assert key("x.sde/gis.owner.Result") == key("x.sde/gis.owner.Net/gis.owner.Result") == key("X.sde/result")
    assert key("x.gdb/A") != key("x.gdb/B") and key("x.gdb/A") != key("y.gdb/A") and key("a/A.shp") != key("b/A.shp")
    assert key("a/A") == key("a/A.shp") and key("x.gdb/../a.shp") == key("a.shp")


def test_other_tools_refuse_only_what_exists(ops, tmp_path):
    _files(ops, "x.gdb/Trips", "x.gdb/OSM/nd")
    assert "x.gdb/Trips exists" in ops.output_problem("x.gdb/Trips")
    assert "x.gdb/OSM/nd exists" in ops.output_problem("x.gdb/nd")
    assert "gone.gdb does not exist" in ops.output_problem("gone.gdb/New")
    for path in ("x.gdb/New", "x.gdb/OSM/New", "folder/New.shp", "x.gpkg/New", "memory/New"):
        assert ops.output_problem(path) is None
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "Old.shp").write_text("")
    assert "Old.shp exists" in ops.output_problem(str(folder / "Old"))      # Pro adds the extension
    (folder / "Table.dbf").write_text("")
    assert "Table.dbf exists" in ops.output_problem(str(folder / "Table.shp"))
    for k, end in enumerate(("PRJ", "cpg", "shx", "shp.xml", "name.atx")):
        (folder / ("Part%d.%s" % (k, end))).write_text("")
        for name in ("part%d", "Part%d.shp", "Part%d.dbf"):
            assert "exists" in ops.output_problem(str(folder / (name % k)))
    (folder / "Town.osm.pbf").write_text("")
    (folder / "Town.gpx").write_text("")
    assert ops.output_problem(str(folder / "Town.shp")) is None
    old, new = tmp_path / "old.osm", str(tmp_path / "new.osm")
    old.write_text("old")
    assert list(ops.output_problems(["x.gdb/New", None], [str(old), new, None])) == [str(old)]


def test_no_shapefile_is_written_into_a_geodatabase(ops, tmp_path):
    _files(ops)
    (tmp_path / "x.gdb").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "x.gdb", target_is_directory=True)
    assert "as a folder, not as a geodatabase" in ops.output_problem(str(tmp_path / "link" / "New"))


def test_the_dialog_does_not_look_into_every_dataset(ops):
    _files(ops, "x.gdb/Trips", "x.gdb/OSM/nd")
    assert "x.gdb/Trips exists" in ops.output_problem("x.gdb/Trips", validating=True)
    assert "x.gdb/Trips exists" in ops.output_problem("x.gdb/Tests/Trips", validating=True)
    assert ops.output_problem("x.gdb/nd", validating=True) is None
    assert not ops.arcpy.ListDatasets.called


def test_no_function_works_over_an_old_output(ops, tmp_path):
    """Called from Python there is no validation, so the functions refuse too, before they read anything."""
    _files(ops, "x.gdb/old")
    ops.arcpy.da.SearchCursor.side_effect = AssertionError("read")
    fc, new, path = "x.gdb/old", "x.gdb/new", tmp_path / "old.osm"
    path.write_text("old")
    file, free = str(path), str(tmp_path / "free.osm")
    for run in (lambda: ops.check_network("nd", out_routes=fc),
                lambda: ops.merge_streets("a.osm", "l", file),
                lambda: ops.merge_streets("a.osm", "l", free, out_streets=fc),
                lambda: ops.merge_streets("a.osm", "l", free, out_review=fc),
                lambda: ops.merge_streets("a.osm", "l", free, out_links=fc),
                lambda: ops.import_stations("a.osm", fc),
                lambda: ops.import_lines("a.osm", fc, new),
                lambda: ops.import_lines("a.osm", new, fc),
                lambda: ops.order_line_stops("l", ["a"], "s", ["a"], fc),
                lambda: ops.nearest_stations("nd", "o", "s", fc),
                lambda: ops.import_parking("a.osm", fc),
                lambda: ops.check_with_gps("a.osm", ["a.gpx"], out_streets=fc),
                lambda: ops.check_with_gps("a.osm", ["a.gpx"], out_repairs=fc),
                lambda: ops.check_with_gps("a.osm", ["a.gpx"], out_osm=file),
                lambda: ops.apply_gps_repairs("a.osm", "l", file),
                lambda: ops.park_and_walk("nd", "o", "d", "p", fc),
                lambda: ops.quality_report("a.osm", fc),
                lambda: ops.quality_report("a.osm", None, file),
                lambda: ops.solve_od_matrix("nd", "o", "d", fc),
                lambda: ops.create_network("x.gdb/OSM/Roads", template_out=file),
                lambda: ops.download_extract("https://example.com/a.osm", file)):
        with pytest.raises(RuntimeError, match="never replaces data"):
            run()
    assert path.read_text() == "old" and not ops.arcpy.management.Delete.called


def test_a_cancelled_run_is_cleaned_up_and_keeps_its_error(ops, tmp_path):
    ops.arcpy.management.Delete.side_effect = [RuntimeError("locked"), None]
    file = tmp_path / "a.osm"
    file.write_text("half")
    with pytest.raises(KeyboardInterrupt):
        with ops._undo_on_error(["a", "b"], str(file)):
            raise KeyboardInterrupt
    assert ops.arcpy.management.Delete.call_count == 2 and not file.exists()
    assert "locked" in ops.arcpy.AddWarning.call_args.args[0]


def test_several_outputs_are_written_together_or_not_at_all(ops):
    ops._write_features = MagicMock(side_effect=[None, None, RuntimeError("disk full")])
    with pytest.raises(RuntimeError, match="disk full"):
        ops._write_together(("a", 1), ("b", 2), ("c", 3))
    assert [c.args for c in ops.arcpy.management.Delete.call_args_list] == [("a",), ("b",)]


def test_a_failed_download_leaves_other_files_alone(ops, tmp_path):
    out, other = tmp_path / "a.osm", tmp_path / "a.osm.part"
    other.write_text("mine")
    ops.urllib = MagicMock()
    ops.urllib.request.urlopen.return_value.__exit__.return_value = False
    read = ops.urllib.request.urlopen.return_value.__enter__.return_value.read
    read.side_effect = [b"half", OSError("connection lost")]
    with pytest.raises(OSError, match="lost"):
        ops.download_extract("https://example.com/a.osm", str(out))
    assert [p.name for p in tmp_path.iterdir()] == ["a.osm.part"]
    ops.urllib.request.urlopen.return_value.__enter__.return_value.headers = {"Content-Length": "3"}
    read.side_effect = [b"al", b""]
    with pytest.raises(RuntimeError, match="2 of 3 bytes"):
        ops.download_extract("https://example.com/a.osm", str(out))
    assert not out.exists()
    read.side_effect = [b"all", b""]
    ops.download_extract("https://example.com/a.osm", str(out))
    assert out.read_bytes() == b"all" and other.read_text() == "mine"


def test_a_download_never_replaces_a_file_made_meanwhile(ops, tmp_path):
    out = tmp_path / "b.osm"
    ops.urllib = MagicMock()
    ops.urllib.request.urlopen.return_value.__exit__.return_value = False
    read = ops.urllib.request.urlopen.return_value.__enter__.return_value.read
    ops.urllib.request.urlopen.return_value.__enter__.return_value.headers = {}
    read.side_effect = lambda _: b"" if out.exists() else out.write_text("mine") and b"new"
    with pytest.raises(FileExistsError, match="while this tool was running"):
        ops.download_extract("https://example.com/b.osm", str(out))
    assert out.read_text() == "mine" and [p.name for p in tmp_path.iterdir()] == ["b.osm"]


def test_a_network_never_takes_the_place_of_other_data(ops):
    _files(ops, "x.gdb/OSM/Mine")
    ops._has_routing_fields = lambda *_: True
    with pytest.raises(RuntimeError, match="not a network dataset"):
        ops.create_network("x.gdb/OSM/Roads", "Mine")
    assert not ops.arcpy.management.Delete.called


def test_time_zones_of_another_network_stop_the_tool_first(ops):
    ops.arcpy.Exists.return_value = True
    ops._check_import = MagicMock(return_value=([], [], []))
    ops._sort_dataset = MagicMock(return_value=[["OSM_ND"], [], [], []])
    ops.arcpy.Describe.return_value.dataType = "NetworkDataset"
    ops.import_osm = MagicMock()
    own = [SimpleNamespace(name="OBJECTID", type="OID"), SimpleNamespace(name="MSTIMEZONE", type="String")]
    noted = own + [SimpleNamespace(name="note", type="String")]
    cursor = ops.arcpy.da.SearchCursor.return_value.__enter__
    ops.arcpy.CheckExtension.return_value = "Available"
    for rows, fields in (([("A",), ("B",)], own), ([("A",)], noted), ([], [SimpleNamespace(name="other", type="String")])):
        cursor.return_value, ops.arcpy.ListFields.return_value = rows, fields
        for run in (lambda: ops.complete("a.osm", "x.gdb", overwrite=True), lambda: ops.create_network("x.gdb/OSM/Roads")):
            with pytest.raises(RuntimeError, match="other data"):
                run()
    assert not ops.arcpy.management.Delete.called and not ops.import_osm.called
    for rows, fields in (([("A",)], own), ([], own), ([("UTC",)], noted), ([("UTC",), ("A",)], own)):
        cursor.return_value, ops.arcpy.ListFields.return_value = rows, fields
        ops._check_time_zone_table("x.gdb", "UTC")


def test_shared_tables_stay_while_another_network_uses_them(ops, monkeypatch):
    _dataset(ops, monkeypatch, {"Second": _network("Mine", zone="TimeZones", traffic="OSM_DailyProfiles")}, root=["TimeZones"])
    ops.arcpy.ListFields.side_effect = lambda _: [SimpleNamespace(name="MSTIMEZONE", type="String")]
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = [("A",)]
    ops._check_time_zone_table("x.gdb", "A")
    ops._check_time_zone_table("x.gdb", "UTC", ["x.gdb/OSM/Second"])       # the network goes too
    with pytest.raises(RuntimeError, match="Second uses timezones.*choose A"):
        ops._check_time_zone_table("x.gdb", "UTC")
    ops._check_traffic_tables("x.gdb")      # there are none yet
    ops.arcpy.Exists.side_effect = lambda _: True
    with pytest.raises(RuntimeError, match="was not made by this toolbox"):
        ops._check_traffic_tables("x.gdb")
    monkeypatch.setattr(ops, "has_fields", lambda *_: True)
    ops._check_traffic_tables("x.gdb", ["x.gdb/OSM/Second"])
    with pytest.raises(RuntimeError, match="Second uses osm_dailyprofiles"):
        ops._check_traffic_tables("x.gdb")
    assert not ops.arcpy.management.Delete.called


def test_a_build_replaces_only_a_network_on_these_roads(ops, monkeypatch):
    _dataset(ops, monkeypatch, {"Mine": ("name",), "MyND": _network("Mine")})
    ops.arcpy.CheckExtension.return_value = "Available"
    with pytest.raises(RuntimeError, match="MyND exists and uses other layers"):
        ops.create_network("x.gdb/OSM/Roads", "MyND", time_zone=None)
    assert not ops.arcpy.management.Delete.called


def test_a_second_network_on_the_same_roads_stops_first(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    ops.arcpy.CheckExtension.return_value = "Available"
    ops._has_routing_fields = lambda *_: True
    with pytest.raises(RuntimeError, match="OSM_ND uses these roads"):
        ops.create_network("x.gdb/OSM/Roads", "OSM_ND2", time_zone=None)
    assert not ops.arcpy.management.CreateFileGDB.called and not ops.arcpy.management.Delete.called


def test_the_old_network_stays_until_the_new_template_is_ready(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    ops.arcpy.CheckExtension.return_value = "Available"
    ops._has_routing_fields = lambda *_: True
    ops.arcpy.management.CreateFeatureDataset.return_value.getOutput.return_value = "work/plain.gdb/OSM"
    ops._export_template = MagicMock(side_effect=RuntimeError("incomplete"))
    with pytest.raises(RuntimeError, match="incomplete"):
        ops.create_network("x.gdb/OSM/Roads", time_zone=None)
    ops._export_template.assert_called_once()
    assert ops._export_template.call_args[0][0] == "work/plain.gdb/OSM/OSM_ND"
    assert ops.arcpy.na.CreateNetworkDataset.call_args[0][:3] == (
        "work/plain.gdb/OSM", "OSM_ND", ["Roads", "Roads_Barriers", "Roads_Turns"])
    scratch = ops.arcpy.management.CreateFileGDB.return_value.getOutput.return_value
    ops.arcpy.management.Delete.assert_called_once_with(scratch)
    ops._export_template.side_effect = None
    monkeypatch.setattr(ops.T, "build_file", MagicMock(side_effect=RuntimeError("unexpected layout")))
    with pytest.raises(RuntimeError, match="unexpected layout"):
        ops.create_network("x.gdb/OSM/Roads", time_zone=None)
    assert {c.args[0] for c in ops.arcpy.management.Delete.call_args_list} == {scratch}
    listed = ops.arcpy.ListFeatureClasses.return_value
    ops.arcpy.ListFeatureClasses.return_value = ["db.gis." + name.lower() for name in listed]
    with pytest.raises(RuntimeError, match="unexpected layout"):
        ops.create_network("x.gdb/OSM/Roads", time_zone=None)
    assert ops.arcpy.na.CreateNetworkDataset.call_args[0][2] == ["roads", "roads_barriers", "roads_turns"]


@pytest.mark.parametrize("case, text", [("versioned", "registered as versioned"), ("Links", "Links"), ("Rules", "Rules")])
def test_a_build_keeps_the_old_network_when_it_cannot_replace_it(ops, monkeypatch, case, text):
    rules = {"Rules": SimpleNamespace(dataType="Topology", featureClassNames=["OSM_ND_Junctions"])} if case == "Rules" else {}
    _dataset(ops, monkeypatch, rules, enterprise=case == "versioned")
    ops.arcpy.Describe("x.gdb/OSM").isVersioned = True
    ops.arcpy.CheckExtension.return_value = "Available"
    ops._has_routing_fields = lambda *_: True
    if case == "Links":
        ops.arcpy.Describe("x.gdb/OSM/OSM_ND_Junctions").relationshipClassNames = ["Links"]
    with pytest.raises(RuntimeError, match=text):
        ops.create_network("x.gdb/OSM/Roads", time_zone=None)
    assert not ops.arcpy.management.Delete.called and not ops.arcpy.management.CreateFileGDB.called


@pytest.mark.parametrize("options", [{}, {"preview_upgrade": True}])
@pytest.mark.parametrize("layer, link, text", [
    ("OSM_ND_Junctions", "Links", "Links"), ("Roads", "Roads__ATTACHREL", "attachments"), ("Roads", None, "Rules"),
    ("Roads", "Visits", None), ("Roads", "Inspections", "Inspections"), ("Roads", "", "attribute rules")])
def test_an_update_stops_when_user_data_is_in_the_way(ops, monkeypatch, options, layer, link, text):
    items = {name: SimpleNamespace(dataType="RelationshipClass", isComposite=name == "Inspections")
             for name in ("Visits", "Inspections")}
    if link is None:
        items["Rules"] = SimpleNamespace(dataType="Topology", featureClassNames=["Roads"])
    _dataset(ops, monkeypatch, items)
    about = ops.arcpy.Describe("x.gdb/OSM/" + layer)
    about.relationshipClassNames = [link] if link else []
    about.attributeRules = [SimpleNamespace(isEnabled=link == "")]
    ops.arcpy.CheckExtension.return_value = "Available"
    ops.arcpy.management.GetCount.return_value = [1]
    ops.arcpy.ListFields.side_effect = lambda *_: [SimpleNamespace(name=name) for name in ops.E.FIELD_NAMES]
    for name, value in (("_line_source", "x.gdb/OSM/Roads"), ("_read_all", ([],) * 7), ("_has_routing_fields", True),
                        ("_make_edges", []), ("_check_turn_capacity", None), ("_owns_traffic", False),
                        ("_turn_fids", ["f"] * 5), ("_export_template", None)):
        monkeypatch.setattr(ops, name, MagicMock(return_value=value))
    monkeypatch.setattr(ops.E, "build_turns", MagicMock(return_value=[]))
    options = {**options, "action": ops.ACTION_UPGRADE} if options else {}
    if not text:            # a relationship class on the roads does not stop Truncate Table
        monkeypatch.setattr(ops, "_check_upgrade_fields", MagicMock(side_effect=RuntimeError("went on")))
        ops._export_template.side_effect = RuntimeError("went on")
        with pytest.raises(RuntimeError, match="went on"):
            ops.update_network("x.gdb/OSM/OSM_ND", "new.osm", **options)
        return
    with pytest.raises(RuntimeError, match="Nothing was changed.*" + text):
        ops.update_network("x.gdb/OSM/OSM_ND", "new.osm", **options)
    assert not ops._export_template.called and not ops.arcpy.management.Delete.called


def test_long_field_names_need_a_place_that_keeps_them(ops):
    _files(ops)
    for path, table, ok in (("folder/od", True, False), ("folder/od.dbf", True, False), ("folder/od.csv", True, True),
                            ("folder/New.shp", False, False), ("folder/New", False, False), ("x.gdb/New", False, True),
                            ("x.gdb/New", True, True), ("x.gpkg/New", False, True)):
        problem = ops.output_problem(path, table=table, long_names=not table)
        assert (problem is None) == ok, (path, problem)


def test_a_shapefile_gets_no_null_values(ops):
    fields = [("name", "TEXT", 9, ""), ("places", "LONG", None, ""), ("day", "DATE", None, "")]
    insert = ops.arcpy.da.InsertCursor.return_value.__enter__.return_value.insertRow
    for path, row in (("folder/a.shp", ["", 0, None, "xy"]), ("x.gdb/a", [None, None, None, "xy"])):
        ops._write_features(path, "POINT", fields, "sr", [(None, None, None, "xy")])
        assert list(insert.call_args.args[0]) == row
    ops.arcpy.AddWarning.assert_called_once()
    ops._write_features("folder/a.shp", "POINT", fields, "sr", [(None, 5, None, "xy")])
    ops.arcpy.AddWarning.assert_called_once()       # no number was empty


def test_a_signpost_table_is_replaced_only_with_overwrite(ops, monkeypatch):
    _dataset(ops, monkeypatch, hide=tuple(MADE) + ("OSM_ND", "OSM_ND_Junctions"))
    del_fds = ops.arcpy.Exists.side_effect
    ops.arcpy.Exists.side_effect = lambda path: path != "x.gdb/OSM" and del_fds(path)
    ops.arcpy.ListDatasets.return_value = []
    with pytest.raises(RuntimeError, match="Turn on Overwrite"):
        ops._check_import("x.gdb/OSM/Roads", False)
    assert ops._check_import("x.gdb/OSM/Roads", True)[0] == ["x.gdb/Roads_Signposts_Streets"]


def test_nothing_is_imported_when_the_network_cannot_be_made(ops, tmp_path):
    ops.import_osm = MagicMock()
    ops.arcpy.CheckExtension.return_value = "Unavailable"
    with pytest.raises(RuntimeError, match="extension"):
        ops.complete("a.osm", "x.gdb", overwrite=True)
    ops.arcpy.CheckExtension.return_value = "Available"
    ops._is_enterprise = lambda _: False
    with pytest.raises(RuntimeError, match="Traffic profile CSV"):
        ops.complete("a.osm", "x.gdb", overwrite=True, traffic=str(tmp_path / "gone.csv"))
    assert not ops.import_osm.called


def test_a_file_of_a_failed_run_is_removed(ops, tmp_path, monkeypatch):
    """Left behind, it would refuse the same run again."""
    osm = str(ROOT / "tests" / "data" / "quality.osm")
    report = str(tmp_path / "report.md")
    _files(ops)
    ops._write_features = MagicMock(side_effect=RuntimeError("disk full"))
    for _ in range(2):
        with pytest.raises(RuntimeError, match="disk full"):
            ops.quality_report(osm, "x.gdb/issues", report)
    assert not os.path.exists(report)
    from osm2network import quality
    with monkeypatch.context() as patch:
        patch.setattr(quality, "to_markdown", lambda *_: "\ud800")      # cannot be written
        for _ in range(2):
            with pytest.raises(UnicodeEncodeError):
                ops.quality_report(osm, None, report)
    assert not os.path.exists(report)

    merged = tmp_path / "merged.osm"
    rep = {"links": [], "driving_speeds": 0, "speeds": 0, "outside": 0, "not_connected": 0}
    ops.M = SimpleNamespace(merge_file=lambda *_, **kw: merged.write_text("new") and (rep, [], []), Options=MagicMock(),
                            ADVICE={})
    ops.arcpy.Describe.side_effect = None
    ops.arcpy.Describe.return_value.dataType = "FeatureDataset"
    ops.arcpy.ListFields.return_value = [SimpleNamespace(name="N", type="String", domain="")]
    ops.arcpy.da.ListSubtypes.return_value = {}
    for _ in range(2):
        with pytest.raises(RuntimeError, match="disk full"):
            ops.merge_streets("a.osm", "layer", str(merged), [["name", "N"]], out_review="x.gdb/review")
    assert not merged.exists()


def test_layers_of_a_failed_repair_are_removed(ops):
    _files(ops)
    rep = dict.fromkeys(("recordings", "drives", "km", "with_pct", "against_pct", "off_pct", "driven_km", "street_km"), 1)
    ops.gps = SimpleNamespace(DRIVES=2, read_gpx=lambda *_, **kw: [], check=lambda *_, **kw: ([], [], dict(rep, by_car=1)),
                              REVERSE="r", LINK="l", STREET="s")
    ops._repair = MagicMock(side_effect=RuntimeError("damaged"))
    with pytest.raises(RuntimeError, match="damaged"):
        ops.check_with_gps("a.osm", ["a.gpx"], out_streets="x.gdb/streets", out_osm="b.osm")
    ops.arcpy.management.Delete.assert_called_once_with("x.gdb/streets")


def test_a_network_that_cannot_be_used_is_named(ops):
    _files(ops)
    with pytest.raises(RuntimeError, match="not a network dataset"):
        ops.save_test_routes("x.gdb", "x.gdb/New")
    ops.arcpy.nax.GetTravelModes.side_effect = ValueError("Unexpected operation")
    with pytest.raises(RuntimeError, match="cannot be read .Unexpected operation"):
        ops.save_test_routes("x.gdb/OSM/nd", "x.gdb/New")


def test_nothing_is_left_of_an_output_that_fails(ops):
    def rows():
        yield (1,)
        raise ValueError("no more")
    fields = [("n", "LONG", None, "N")]
    ops.arcpy.da.InsertCursor.return_value.__exit__.return_value = False
    with pytest.raises(ValueError):
        ops._write_features("x.gdb/out", "POLYLINE", fields, "sr", rows())
    ops.arcpy.management.Delete.assert_called_once_with("x.gdb/out")
    ops.arcpy.management.Delete.reset_mock()
    ops.arcpy.management.CreateFeatureclass.side_effect = RuntimeError("exists")
    with pytest.raises(RuntimeError):
        ops._write_features("x.gdb/out", "POLYLINE", fields, "sr", [(1,)])
    assert not ops.arcpy.management.Delete.called       # it is not ours
    ops.arcpy.management.CreateFeatureclass.side_effect = None
    ops.arcpy.da.InsertCursor.side_effect = RuntimeError("disk full")
    with pytest.raises(RuntimeError, match="disk full"):
        ops._write_features("x.gdb/out", "POLYLINE", fields, "sr", [(1,)])
    ops.arcpy.management.Delete.assert_called_once_with("x.gdb/out")


def test_a_slash_after_an_output_is_left_out(ops):
    ops._write_changes = MagicMock()
    result = ops.compare_test_routes
    ops.compare_test_routes = lambda nd, saved, *out, **kw: result(nd, saved, *(p + "\\" for p in out), **kw)
    _compare(ops, {0: (6.0, OLD)})
    assert ops._write_changes.call_args.args[-2:] == ("x.gdb/changes", "x.gdb/places")


def test_changes_are_not_left_behind_when_the_places_fail(ops):
    ops._write_features = MagicMock(side_effect=[None, RuntimeError("exists")])
    with pytest.raises(RuntimeError, match="exists"):
        ops._write_changes("nd", [], {}, {}, [], "x.gdb/changes", "x.gdb/places")
    ops.arcpy.management.Delete.assert_called_once_with("x.gdb/changes")
    ops._write_features = MagicMock(side_effect=RuntimeError("exists"))
    ops.arcpy.management.Delete.reset_mock()
    with pytest.raises(RuntimeError, match="exists"):
        ops._write_changes("nd", [], {}, {}, [], "x.gdb/changes", "x.gdb/places")
    assert not ops.arcpy.management.Delete.called       # it is not ours


def test_the_error_of_a_failed_solve_is_shown(ops):
    result = ops.arcpy.nax.Route.return_value.solve.return_value
    result.solveSucceeded = False
    severity = ops.arcpy.nax.MessageSeverity
    result.solverMessages.side_effect = lambda kind: [(1, "evaluator failed")] if kind is severity.Error else []
    assert ops._solve_by_mode("nd", {"Walking": "mode"}, [("A", "Walking", (0, 0), (1, 1))]) == {}
    text = ops.arcpy.AddWarning.call_args.args[0]
    assert "Walking" in text and "evaluator failed" in text


def _datums(ops, **names):
    """Give each path a coordinate system of the named datum."""
    ops.arcpy.Describe.side_effect = lambda path: SimpleNamespace(
        extent=None, spatialReference=SimpleNamespace(name=names[path], GCS=SimpleNamespace(name=names[path])))


def test_own_trips_in_the_datum_of_the_network_go_the_way_of_the_roads(ops):
    ops.has_fields = lambda *_: False
    _datums(ops, layer="Ain el Abd", nd="Ain el Abd")
    shape = MagicMock(pointCount=2)
    shape.projectAs.return_value = SimpleNamespace(firstPoint=SimpleNamespace(X=1.0, Y=2.0),
                                                   lastPoint=SimpleNamespace(X=3.0, Y=4.0))
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = [(1, shape)]
    assert ops._own_trips("nd", "layer", None, ["Driving"]) == [("Trip 1", "Driving", (1.0, 2.0), (3.0, 4.0))]
    assert ops.arcpy.da.SearchCursor.call_args.kwargs == {} and len(shape.projectAs.call_args.args) == 1


def test_own_trips_get_names_for_every_travel_mode(ops):
    _datums(ops, layer="Ain el Abd", nd="WGS 84")
    ops.has_fields = lambda *_: False

    def drawn(x):
        return SimpleNamespace(pointCount=2, firstPoint=SimpleNamespace(X=x, Y=1.0),
                               lastPoint=SimpleNamespace(X=x + 1, Y=2.0))
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = [
        (1, drawn(5.0), "Ambulance"), (2, drawn(6.0), "Ambulance"), (3, None, "Lost"), (4, drawn(7.0), None)]
    trips = ops._own_trips("nd", "layer", "label", ["Driving", "Walking"])
    assert [t[:2] for t in trips] == [(n, m) for n in ("Ambulance", "Ambulance (2)", "Trip 4")
                                      for m in ("Driving", "Walking")]
    assert trips[0][2:] == ((5.0, 1.0), (6.0, 2.0))
    assert "1 trips without a line" in ops.arcpy.AddWarning.call_args.args[0]
    assert "datum_transformation" in ops.arcpy.da.SearchCursor.call_args.kwargs


def test_a_line_drawn_into_the_saved_routes_is_a_new_trip(ops):
    _datums(ops, layer="Ain el Abd", nd="WGS 84")
    ops.has_fields = lambda *_: True
    line = SimpleNamespace(pointCount=2, firstPoint=SimpleNamespace(X=7.0, Y=1.0), lastPoint=SimpleNamespace(X=8.0, Y=2.0))
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = [
        (1, line, "A", "Cycling", 5.0, 1.0, 6.0, 2.0), (2, line) + (None,) * 6, (3, line, "B", "Walking") + (None,) * 4]
    assert ops._own_trips("nd", "layer", None, ["Driving"]) == [
        ("A", "Cycling", (5.0, 1.0), (6.0, 2.0)), ("Trip 2", "Driving", (7.0, 1.0), (8.0, 2.0)),
        ("B", "Walking", (7.0, 1.0), (8.0, 2.0))]


def test_compare_leaves_out_lines_that_were_never_solved(ops):
    real = ops.compare_test_routes

    def with_a_drawn_line(*args, **kw):
        ops.arcpy.da.SearchCursor.return_value.__enter__.return_value.append((None,) * 8 + (_shape(OLD),))
        return real(*args, **kw)
    ops.compare_test_routes = with_a_drawn_line
    assert _compare(ops, {0: (6.0, OLD)})[0] == (0, 0)
    assert "1 lines are not complete saved routes" in ops.arcpy.AddWarning.call_args.args[0]


def test_saved_trips_keep_their_travel_mode_and_ends(ops):
    _datums(ops, layer="Ain el Abd", nd="WGS 84")
    ops.has_fields = lambda *_: True
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = [
        (1, None, "A", "Cycling", 5.0, 1.0, 6.0, 2.0)]
    assert ops._own_trips("nd", "layer", None, ["Driving"]) == [("A", "Cycling", (5.0, 1.0), (6.0, 2.0))]


def test_an_emoji_counts_twice_in_the_length_of_a_name(ops):
    car = chr(0x1F697)
    assert ops._cut_name("1" + 119 * car) == "1" + 63 * car       # 127 units, half a car does not fit
    assert ops._cut_name(100 * car, 100) == 50 * car and ops._cut_name("A" * 128) == "A" * 128


def test_names_that_are_too_long_for_the_result_are_cut(ops):
    _datums(ops, layer="WGS 84", nd="WGS 84")
    ops.has_fields = lambda *_: True
    ops.arcpy.da.SearchCursor.return_value.__enter__.return_value = [
        (1, None, "A" * 201, "Driving", 5.0, 1.0, 6.0, 2.0)]
    assert ops._own_trips("nd", "layer", None, ["Driving"])[0][0] == "A" * 128
    ops._write_features = lambda path, kind, fields, sr, rows, **_: written.extend(rows)
    written = []
    change = ops.W.Change(ops.W.BROKEN, OLD, [])
    ops._write_changes("nd", [("A" * 201, "Driving", 0, 0, 0, 0, 6.0, 3300.0)], {}, {0: change}, [], "changes", None)
    assert [row[0] for row in written] == ["A" * 128]


def test_repairs_from_mapillary_only_are_not_applied(ops, monkeypatch):
    api, g = ops.arcpy, ops.gps
    line = [(46.7, 24.7), (46.71, 24.7)]
    found = [g.Repair(g.REVERSE, source, line, osm_id=n, drives=2, back=0, joins=2)
             for n, source in ((5, g.OWN), (6, g.MAPILLARY))]
    monkeypatch.setattr(g, "read_gpx", lambda *a, **k: ["track"])
    monkeypatch.setattr(g, "check", lambda *a, **k: ([], found, {
        "recordings": 1, "by_car": 1, "drives": 2, "km": 1.0, "with_pct": 90.0, "against_pct": 10.0, "off_pct": 0.0,
        "driven_km": 1.0, "street_km": 9.0}))
    applied = []
    monkeypatch.setattr(g, "apply_repairs", lambda src, dst, r, *a, **k: applied.extend(r) or {g.REVERSE: len(r)})
    ops.check_with_gps("a.osm", ["a.gpx"], out_osm="b.osm")
    assert [r.osm_id for r in applied] == [5]
    assert "1 proposals rest on Mapillary only" in api.AddWarning.call_args.args[0]
    ops.check_with_gps("a.osm", ["a.gpx"])
    assert len(applied) == 1        # nothing is written unless it is asked for
    with pytest.raises(RuntimeError, match="your own GPS tracks"):
        ops.check_with_gps("a.osm")


def test_track_points_come_with_the_fields_that_were_chosen(ops):
    cursor = ops.arcpy.da.SearchCursor
    cursor.return_value.__enter__.return_value = [("t", 46.1, 24.1, "v")]
    assert list(ops._point_rows("layer", "seen", None, "car")) == [("t", 46.1, 24.1, None, "v")]
    assert cursor.call_args.args == ("layer", ["seen", "SHAPE@X", "SHAPE@Y", "car"])
    cursor.return_value.__enter__.return_value = [("t", 46.1, 24.1, "7", "v")]
    assert list(ops._point_rows("layer", "seen", "trip", "car")) == [("t", 46.1, 24.1, "7", "v")]


def test_an_edited_curve_and_another_datum_are_read_as_they_are(ops):
    Point = SimpleNamespace
    arc = [Point(X=46.0, Y=24.0), Point(X=46.001, Y=24.001), Point(X=46.002, Y=24.0)]

    class Shape(list):
        hasCurves = True

        def densify(self, *args):
            return [arc]
    ops.arcpy.ListTransformations.return_value = ["Local_To_WGS_1984"]
    ops.has_fields, ops._repair = MagicMock(return_value=True), MagicMock()
    cursor = ops.arcpy.da.SearchCursor
    cursor.return_value.__enter__.return_value = [
        ("missing street", "own", 2, 0, None, None, Shape([[arc[0], arc[2]]]))]
    ops.apply_gps_repairs("a.osm", "layer", "b.osm")
    assert ops._repair.call_args.args[2][0].coords == [(p.X, p.Y) for p in arc]
    assert cursor.call_args.kwargs["datum_transformation"] == "Local_To_WGS_1984"
    assert ops.arcpy.ListTransformations.call_args.args[2] is ops.arcpy.Describe.return_value.extent


def test_the_editor_link_opens_the_way_or_the_place(ops):
    line = [(46.1, 24.1), (46.2, 24.2), (46.3, 24.3)]
    assert ops._edit_url(12, line).endswith("edit?way=12")
    for no_way in (None, -4):
        assert ops._edit_url(no_way, line).endswith("edit#map=19/24.200000/46.200000")


def test_edits_are_saved_before_anything_is_deleted(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    steps = MagicMock()
    steps.delete.side_effect = ops.arcpy.management.Delete.side_effect
    ops.arcpy.management.Delete = steps.delete
    monkeypatch.setattr(ops, "_save_edits", steps.save)
    _import(ops, monkeypatch)
    assert [c[0] for c in steps.method_calls] == ["save", "delete", "delete", "delete"]
    steps.save.side_effect = RuntimeError("disk full")
    steps.delete.reset_mock()
    with pytest.raises(RuntimeError, match="disk full"):
        _import(ops, monkeypatch)
    steps.delete.assert_not_called()


def test_the_record_stays_when_the_old_roads_cannot_be_deleted(ops, monkeypatch):
    monkeypatch.setattr(ops, "_originals", lambda _: ["x.gdb/Roads_Original"])
    ops.arcpy.management.Delete.side_effect = RuntimeError("locked")
    with pytest.raises(RuntimeError, match="locked"):
        ops._replace_without_network("nd", "x.gdb", ["roads"], [], "roads", False)
    _dataset(ops, monkeypatch)
    ops.arcpy.management.Delete.side_effect = RuntimeError("locked")
    monkeypatch.setattr(ops, "_save_edits", MagicMock())
    monkeypatch.setattr(ops, "_find_edits", MagicMock())
    with pytest.raises(RuntimeError, match="locked"):
        _import(ops, monkeypatch)
    ops.arcpy.management.TruncateTable.assert_not_called()


@pytest.mark.parametrize("name", ["Roads_Edits", "roads_original", "Roads_Drawn"])
def test_a_network_cannot_have_a_name_that_the_edits_need(ops, monkeypatch, name):
    _dataset(ops, monkeypatch)
    with pytest.raises(RuntimeError, match="The roads use the name"):
        ops._check_import("x.gdb/OSM/Roads", True, network_name=name)


@pytest.mark.parametrize("kind, good, bad", [
    ("SmallInteger", "3", "70000"), ("SmallInteger", "-32768", "-32769"),
    ("Integer", "70000", "3000000000"), ("Double", "1.5", "inf"), ("Single", "1.5", "1e39"),
    ("Double", "2.5", "nan"), ("String", "abc", "abcd"), ("Date", "2026-12-27 10:00:00", "soon"), ("BigInteger", "5", "five"),
    ("Guid", "{12345678-1234-1234-1234-1234567890AB}", "12")])
def test_a_value_of_the_users_field_must_fit(ops, kind, good, bad):
    field = SimpleNamespace(type=kind, length=3)
    assert str(ops._typed(good, field)) == good and ops._typed(None, field) is None
    with pytest.raises(ValueError):
        ops._typed(bad, field)


@pytest.mark.parametrize("name", ["Roads_Edits", "Roads_Original", "Roads_Drawn"])
def test_other_data_with_a_name_for_the_edits_stops_the_tool(ops, monkeypatch, name):
    _dataset(ops, monkeypatch, root=[name])
    with pytest.raises(RuntimeError, match=name):
        _import(ops, monkeypatch)
    with pytest.raises(RuntimeError, match=name):
        ops._check_edit_names("x.gdb/OSM/Roads")
    ops.arcpy.management.Delete.assert_not_called()


def test_a_network_without_copies_gets_its_old_layers_saved(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    ops.arcpy.management.GetCount.return_value = ["3"]
    ops._save_edits("x.gdb/OSM/Roads", ops._find_edits("x.gdb/OSM/Roads"))
    copies = [c.args for c in ops.arcpy.management.CopyFeatures.call_args_list]
    assert [source for source, _ in copies] == ["x.gdb/OSM/Roads", "x.gdb/OSM/Roads_Barriers", "x.gdb/OSM/Roads_Turns"]
    assert all(target.startswith("x.gdb/Roads") and "_Before_" in target for _, target in copies)
    assert "cannot tell" in ops.arcpy.AddWarning.call_args.args[0]


def test_an_incomplete_copy_stops_the_tool(ops):
    ops.arcpy.management.GetCount.side_effect = [["3"], ["2"]]
    with pytest.raises(RuntimeError, match="2 of 3"):
        ops._copy_layer("a", "b")


def test_a_file_geodatabase_is_known_without_asking_arcgis(ops):
    assert not ops._is_enterprise(r"C:\GIS\City.GDB\OSM\Roads") and not ops._is_enterprise("/gis/city.gdb")
    ops.arcpy.Exists.assert_not_called()
    ops.arcpy.Describe.return_value = SimpleNamespace(dataType="Workspace", workspaceType="RemoteDatabase")
    assert ops._is_enterprise("/old.gdb/city.sde/OSM/Roads")


@pytest.mark.parametrize("name", ["Roads_Edits", "roads_original", "Roads_Drawn"])
def test_a_feature_dataset_cannot_have_a_name_that_the_edits_need(ops, monkeypatch, name):
    ops.arcpy.Exists.return_value = False
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: False)
    with pytest.raises(RuntimeError, match="another name for the feature dataset"):
        ops._check_import("x.gdb/%s/Roads" % name, False)


def _user_edits(ops, pending=True):
    """ArcGIS Pro refuses Truncate Table while the user has unsaved edits."""
    ops._unsaved_edits = ops.look_for_edits
    ops.arcpy.management.TruncateTable.side_effect = RuntimeError(
        "ERROR 160592: Truncation not allowed while editing.") if pending else None


@pytest.mark.parametrize("pending", [True, False])
def test_unsaved_edits_of_the_user_are_noticed(ops, pending):
    _user_edits(ops, pending)
    assert ops._unsaved_edits() is pending
    tools = ops.arcpy.management
    table = tools.TruncateTable.call_args.args[0]
    assert table.startswith("memory")
    tools.Delete.assert_called_once_with(table)
    ops.arcpy.EnvManager.assert_called_once_with(addOutputsToMap=False)


def test_another_error_of_the_test_for_unsaved_edits_is_not_hidden(ops):
    ops.arcpy.management.TruncateTable.side_effect = RuntimeError("ERROR 999999")
    with pytest.raises(RuntimeError, match="999999"):
        ops.look_for_edits()


@pytest.mark.parametrize("fails", ["UnregisterAsVersioned", "Delete"])
def test_an_update_that_stops_after_unregistering_says_so(ops, monkeypatch, fails):
    about = ops.arcpy.Describe.return_value
    about.isVersioned = True
    ops.arcpy.management.UnregisterAsVersioned.side_effect = lambda *_: setattr(about, "isVersioned", False)
    getattr(ops.arcpy.management, fails).side_effect = RuntimeError("locked")
    ops.arcpy.CheckExtension.return_value = "Available"
    monkeypatch.setattr(ops, "_line_source", lambda _: "roads")
    monkeypatch.setattr(ops, "_read_all", lambda *_: ([],) * 7)
    for name in ("_has_routing_fields", "_check_turn_capacity", "_make_edges", "_register_as_versioned", "_check_rebuild_locks",
                 "_check_edit_names", "_check_junctions", "_check_can_empty", "_check_versions"):
        monkeypatch.setattr(ops, name, MagicMock())
    for name in ("_find_edits", "_owns_traffic", "_owns_signposts"):
        monkeypatch.setattr(ops, name, lambda *_: None)
    for name in ("build_turns", "build_edges"):
        monkeypatch.setattr(ops.E, name, MagicMock(return_value=[]))
    monkeypatch.setattr(ops, "_export_template", lambda _, path: open(path, "w").close())
    monkeypatch.setattr(ops, "_is_enterprise", lambda _: True)
    ops.arcpy.ListFields.side_effect = lambda _: [SimpleNamespace(name=name) for name in ops.E.FIELD_NAMES]
    with pytest.raises(RuntimeError, match="locked"):
        ops.update_network(os.path.join("test.sde", "OSM", "Network"), "new.osm", method="Rebuild")
    ops._register_as_versioned.assert_not_called()
    said = [c.args[0] for c in ops.arcpy.AddError.call_args_list]
    assert [text for text in said if "is not registered as versioned now" in text] == said
    assert len(said) == (fails == "Delete")


def _create(ops, monkeypatch, traffic="p.csv"):
    """Run create_network on a dataset of _dataset. Returns the steps that change the geodatabase."""
    steps = MagicMock()
    steps.delete.side_effect = ops.arcpy.management.Delete.side_effect
    ops.arcpy.management.Delete = steps.delete
    ops.arcpy.na.CreateNetworkDatasetFromTemplate = steps.create
    ops.arcpy.na.BuildNetwork = steps.build
    ops.arcpy.CheckExtension.return_value = "Available"
    for name in ("_plain_template", "_check_traffic_tables", "_traffic_tables", "_relink_turns", "_drop_recovery",
                 "_read_profiles"):
        monkeypatch.setattr(ops, name, MagicMock())
    for name in ("_has_routing_fields", "_has_rows"):
        monkeypatch.setattr(ops, name, lambda *_: True)
    monkeypatch.setattr(ops, "_has_signposts", lambda *_: False)
    monkeypatch.setattr(ops, "_fill_traffic_join", steps.join)
    monkeypatch.setattr(ops.T, "build_file", MagicMock())
    try:
        ops.create_network("x.gdb/OSM/Roads", time_zone=None, traffic=traffic)
    finally:
        steps.names = [c[0] for c in steps.method_calls]
    return steps.names


def test_the_traffic_table_is_filled_before_the_network_exists(ops, monkeypatch):
    _dataset(ops, monkeypatch)
    assert _create(ops, monkeypatch) == ["delete", "join", "create", "build"]   # a table of a network needs an edit session


def test_an_edit_session_saves_everything_or_nothing(ops):
    with ops._editing("city.gdb"):
        pass
    session = ops.arcpy.da.Editor.return_value
    session.stopEditing.assert_called_once_with(True)
    with pytest.raises(RuntimeError, match="disk full"):
        with ops._editing("city.gdb"):
            raise RuntimeError("disk full")
    session.abortOperation.assert_called_once_with()
    session.stopEditing.assert_called_with(False)
