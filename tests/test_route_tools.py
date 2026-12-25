"""The validation of the test route tools: ArcGIS Pro deletes an existing output after it, before a tool runs."""
import importlib
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest

import osm2network

ROOT = Path(__file__).resolve().parents[1]


class Parameter(SimpleNamespace):
    def __init__(self, **kwargs):
        super().__init__(**kwargs, value=None, values=None, error=None, filter=SimpleNamespace())

    @property
    def valueAsText(self):
        return None if self.value is None else str(self.value)

    def setErrorMessage(self, message):
        self.error = message


@pytest.mark.parametrize("name, outputs", [("SaveTestRoutes", [1]), ("CompareTestRoutes", [2, 3])])
def test_an_existing_output_is_an_error_in_the_validation(monkeypatch, name, outputs):
    ops = SimpleNamespace(output_problem=lambda path, validating: "exists" if path == "old" else None)
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "arcpy", SimpleNamespace(Parameter=Parameter))
        patch.setattr(osm2network, "arcgis_ops", ops, raising=False)
        patch.setattr(importlib, "reload", lambda module: module)
        tool = runpy.run_path(str(ROOT / "OSM2Network.pyt"))[name]()
    for k in outputs:
        for value, error in ((None, None), ("new", None), ("old", "exists")):
            p = tool.getParameterInfo()
            p[k].value = value
            tool.updateMessages(p)
            assert [q.error for q in p] == [error if i == k else None for i in range(len(p))]
