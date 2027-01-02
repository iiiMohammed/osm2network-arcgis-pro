"""Exercise the Update tool's parameter states and calls without ArcGIS Pro."""
import importlib
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import osm2network

REFRESH = "Refresh existing network"
UPGRADE = "Upgrade current network"
COPY = "Create upgraded copy"


class Parameter(SimpleNamespace):
    def __init__(self, **kwargs):
        super().__init__(**kwargs, value=None, enabled=True, filter=SimpleNamespace(), error=None)

    @property
    def valueAsText(self):
        return None if self.value is None else str(self.value)

    def isInputValueDerived(self):
        return self.value == "from a model"

    def setErrorMessage(self, message):
        self.error = message


@pytest.fixture
def dialog(monkeypatch):
    ops = SimpleNamespace(UPDATE_REBUILD="Rebuild", UPDATE_IN_PLACE="In place", ACTION_REFRESH=REFRESH,
                          ACTION_UPGRADE=UPGRADE, ACTION_COPY=COPY, update_network=Mock(), check_unsaved_edits=Mock(),
                          missing_network=lambda nd: "restore it" if nd in ("gone", "from a model") else None)
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "arcpy", SimpleNamespace(Parameter=Parameter))
        patch.setattr(osm2network, "arcgis_ops", ops, raising=False)
        patch.setattr(importlib, "reload", lambda module: module)
        path = Path(__file__).resolve().parents[1] / "OSM2Network.pyt"
        tool = runpy.run_path(str(path))["UpdateOSMNetworkDataset"]()
    params = tool.getParameterInfo()
    params[0].value, params[1].value = "existing", "roads.osm"
    return tool, params, ops.update_network


def test_a_network_that_a_stopped_update_left_out_is_explained(dialog):
    tool, params, _ = dialog
    tool.updateMessages(params)
    params[0].value = "from a model"
    tool.updateMessages(params)
    assert params[0].error is None
    params[0].value = "gone"
    tool.updateMessages(params)
    assert params[0].error == "restore it"


@pytest.mark.parametrize("action,preview,target,output", [
    (REFRESH, False, None, "c.sde/me.OSM/me.ND"), (UPGRADE, False, None, "c.sde/me.OSM/me.ND"),
    (UPGRADE, True, None, None), (COPY, False, None, None), (COPY, False, "new.gdb", "new.gdb/OSM/ND")])
def test_the_next_tool_of_a_model_knows_the_output_before_the_run(dialog, action, preview, target, output):
    tool, p, update = dialog
    p[0].value, p[7].value, p[8].value, p[9].value = "c.sde/me.OSM/me.ND", action, preview, target
    tool.updateParameters(p)
    assert (p[3].value or "").replace("\\", "/") == (output or "")
    update.assert_not_called()


@pytest.mark.parametrize("name,inputs,out,output", [
    ("ImportOSMRoads", {1: "a.gdb"}, 6, "a.gdb/OSM/Roads"),
    ("AddOSMAttributeIndexes", {0: "a.gdb/OSM/Roads"}, 1, "a.gdb/OSM/Roads"),
    ("BuildOSMNetworkDataset", {0: "a.gdb/OSM/Roads"}, 4, "a.gdb/OSM/OSM_ND"),
    ("CreateOSMNetworkDataset", {1: "a.gdb"}, 8, "a.gdb/OSM/OSM_ND")])
def test_tools_name_their_network_or_roads_before_the_run(monkeypatch, name, inputs, out, output):
    monkeypatch.setitem(sys.modules, "arcpy", Mock(Parameter=Parameter))
    monkeypatch.setattr(importlib, "reload", lambda module: module)
    path = Path(__file__).resolve().parents[1] / "OSM2Network.pyt"
    tool = runpy.run_path(str(path))[name]()
    params = tool.getParameterInfo()
    tool.updateParameters(params)
    assert params[out].value is None        # an input is missing
    for i, value in inputs.items():
        params[i].value = value
    tool.updateParameters(params)
    assert params[out].parameterType == "Derived" and params[out].value.replace("\\", "/") == output


def test_refresh_keeps_the_existing_parameter_order_and_defaults(dialog):
    tool, p, update = dialog
    assert [x.name for x in p] == [
        "in_network", "in_osm_file", "keep_connected", "out_network", "speed_profile", "urban_density",
        "update_method", "update_action", "preview_upgrade", "target_gdb", "backup_folder"]
    assert [x.datatype for x in p[7:]] == ["GPString", "GPBoolean", "DEWorkspace", "DEFolder"]
    assert all(x.parameterType == "Optional" for x in p[7:])
    assert p[6].value == "Rebuild" and p[6].filter.list == ["Rebuild", "In place"]
    assert p[7].value == REFRESH and p[7].filter.list == [REFRESH, UPGRADE, COPY]
    assert p[8].value is False and p[9].filter.list == ["Local Database", "Remote Database"]
    p[6].value = "In place"
    p[7].value = None
    tool.updateParameters(p)
    assert p[6].enabled and not any(x.enabled for x in p[8:])
    update.return_value = "existing"
    tool.execute(p, None)
    update.assert_called_once_with("existing", "roads.osm", True, "Generic", p[5].value,
                                   method="In place", action=REFRESH, preview_upgrade=False,
                                   target_gdb=None, backup_folder=None)
    assert p[3].value == "existing"


@pytest.mark.parametrize("action,required", [(UPGRADE, 10), (COPY, 9)])
def test_only_the_active_destination_is_required(dialog, action, required):
    tool, p, update = dialog
    p[7].value = action
    tool.updateParameters(p)
    tool.updateMessages(p)
    assert not p[6].enabled and p[8].enabled
    assert [i for i in (9, 10) if p[i].enabled] == [required]
    assert [i for i, field in enumerate(p) if field.error] == [required]
    update.assert_not_called()


@pytest.mark.parametrize("action,target", [(UPGRADE, None), (COPY, None), (COPY, "copy.sde")])
def test_preview_needs_no_destination_and_sets_no_output(dialog, action, target):
    tool, p, update = dialog
    p[7].value, p[8].value, p[9].value = action, True, target
    tool.updateParameters(p)
    tool.updateMessages(p)
    assert not any(x.error for x in p)
    assert p[9].enabled == (action == COPY) and not p[10].enabled
    update.return_value = None
    tool.execute(p, None)
    assert update.call_args.kwargs == dict(action=action, method="Rebuild", preview_upgrade=True,
                                           target_gdb=target, backup_folder=None)
    assert p[3].value is None
    tool.execute.__globals__["arcgis_ops"].check_unsaved_edits.assert_not_called()      # nothing is replaced


@pytest.mark.parametrize("action,output", [(COPY, "copy"), (UPGRADE, "existing")])
def test_switching_actions_ignores_inactive_values(dialog, action, output):
    tool, p, update = dialog
    p[6].value, p[7].value = "In place", action
    p[9].value, p[10].value = "copy.gdb", "backups"
    tool.updateParameters(p)
    tool.updateMessages(p)
    assert not any(x.error for x in p)
    update.return_value = output
    tool.execute(p, None)
    assert update.call_args.kwargs == dict(action=action, method="Rebuild", preview_upgrade=False,
                                           target_gdb="copy.gdb" if action == COPY else None,
                                           backup_folder="backups" if action == UPGRADE else None)
    assert p[3].value == output


def test_switching_back_to_refresh_never_silently_clears_preview(dialog):
    tool, p, _ = dialog
    p[7].value, p[8].value = COPY, True
    tool.updateParameters(p)
    p[7].value = REFRESH
    tool.updateParameters(p)
    tool.updateMessages(p)
    assert p[8].enabled and p[8].value and p[8].error
