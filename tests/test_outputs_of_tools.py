"""The validation of every tool: ArcGIS Pro deletes an existing output after it, before a tool runs."""
import importlib
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import osm2network

ROOT = Path(__file__).resolve().parents[1]


class Parameter(SimpleNamespace):
    def __init__(self, **kwargs):
        super().__init__(**kwargs, value=None, values=None, altered=False, hasBeenValidated=False, error=None,
                         enabled=True, filter=SimpleNamespace(), filters=[SimpleNamespace() for _ in range(3)])

    @property
    def valueAsText(self):
        return None if self.value is None else str(self.value)

    def setErrorMessage(self, message):
        self.error = message

    def setWarningMessage(self, message):
        pass


@pytest.fixture
def toolbox(monkeypatch):
    """The tools with the real check of the outputs. x.gdb/old and old.osm exist."""
    api = MagicMock(Parameter=Parameter, ExecuteError=RuntimeError)
    api.Exists.side_effect = lambda path: path == "x.gdb/old"
    api.Describe.side_effect = lambda path: SimpleNamespace(dataType="Workspace", workspaceType="LocalDatabase")
    api.ListDatasets.return_value = []
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "arcpy", api)
        spec = importlib.util.find_spec("osm2network.arcgis_ops")
        ops = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ops)
        ops.windows_time_zones = lambda: ["UTC"]
        patch.setattr(osm2network, "arcgis_ops", ops, raising=False)
        patch.setattr(importlib, "reload", lambda module: module)
        found = runpy.run_path(str(ROOT / "OSM2Network.pyt"))
    return found["Toolbox"]().tools


def test_every_tool_refuses_an_existing_output(toolbox, tmp_path):
    """A new tool is checked too: any output that is not derived needs _refuse_existing in updateMessages."""
    checked = 0
    for cls in toolbox:
        tool = cls()
        for k, q in enumerate(tool.getParameterInfo()):
            if q.direction != "Output" or q.parameterType == "Derived":
                continue
            old, new = "x.gdb/old", "x.gdb/new"
            if q.datatype == "DEFile":
                old, new = str(tmp_path / "old.osm"), str(tmp_path / "new.osm")
                Path(old).write_text("old")
            for value, refused in ((old, True), (new, False)):
                p = tool.getParameterInfo()
                p[k].value = value
                assert hasattr(tool, "updateMessages"), cls.__name__
                tool.updateMessages(p)
                assert ("never replaces data" in (p[k].error or "")) is refused, (cls.__name__, q.name, value)
            checked += 1
    assert checked >= 22


def test_two_outputs_with_one_name_are_refused(toolbox):
    for name, a, b in (("MergeStreetsWithOSM", 7, 8), ("ImportOSMTransitLines", 1, 2), ("CheckStreetsWithGPSTracks", 10, 11)):
        tool = next(cls for cls in toolbox if cls.__name__ == name)()
        p = tool.getParameterInfo()
        p[a].value, p[b].value = "x.gdb/Same", "x.gdb/same"
        tool.updateMessages(p)
        assert p[a].error is None and "used twice" in p[b].error


def test_a_file_that_is_set_stays_within_reach(toolbox):
    tool = next(cls for cls in toolbox if cls.__name__ == "CheckStreetsWithGPSTracks")()
    p = {q.name: q for q in tool.getParameterInfo()}
    for value, repair, enabled in ((None, False, False), ("a.osm", False, True), (None, True, True)):
        p["out_osm_file"].value, p["repair_streets"].value = value, repair
        tool.updateParameters(list(p.values()))
        assert p["out_osm_file"].enabled is enabled and p["street_class"].enabled is repair


def test_every_tool_that_replaces_roads_stops_at_unsaved_edits(toolbox, monkeypatch):
    names = ["CreateOSMNetworkDataset", "ImportOSMRoads", "AddOSMAttributeIndexes", "BuildOSMNetworkDataset",
             "UpdateOSMNetworkDataset"]
    tools = {cls.__name__: cls for cls in toolbox}
    ops = MagicMock(ACTION_REFRESH="Refresh")
    ops.check_unsaved_edits.side_effect = RuntimeError("unsaved")
    for name in names:
        monkeypatch.setitem(tools[name].execute.__globals__, "arcgis_ops", ops)
        with pytest.raises(RuntimeError, match="unsaved"):
            tools[name]().execute([Parameter() for _ in range(15)], None)
    assert [call[0] for call in ops.method_calls] == ["check_unsaved_edits"] * len(names)
