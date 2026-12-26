"""Merge Streets With OSM without ArcGIS Pro: the dialog, the tables and the written file."""
import importlib
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

import osm2network
from osm2network import edges as E, fieldmap as F, rules

ROOT = Path(__file__).resolve().parents[1]
AMS = str(ROOT / "tests" / "data" / "amsterdam-centre-roads.osm.pbf")
DOMAIN = {1: "Local street", 2: "Main road", 3: "Unknown"}


class Parameter(SimpleNamespace):
    def __init__(self, **kwargs):
        super().__init__(**kwargs, value=None, values=None, altered=False, hasBeenValidated=False, error=None,
                         filter=SimpleNamespace(), filters=[SimpleNamespace() for _ in range(3)])

    @property
    def valueAsText(self):
        return None if self.value is None else str(self.value)

    def setErrorMessage(self, message):
        self.error = message

    def setWarningMessage(self, message):
        self.warning = message


@pytest.fixture
def dialog(monkeypatch):
    ops = SimpleNamespace(suggest_streets=Mock(return_value=([["highway", "CLASS"]], [["highway", "A", "primary"]])),
                          has_fields=lambda layer, fields: "GONE" not in fields, merge_streets=Mock(),
                          output_problems=lambda *_, **kw: {})
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "arcpy", SimpleNamespace(Parameter=Parameter))
        patch.setattr(osm2network, "arcgis_ops", ops, raising=False)
        patch.setattr(importlib, "reload", lambda module: module)
        tool = runpy.run_path(str(ROOT / "OSM2Network.pyt"))["MergeStreetsWithOSM"]()
    return tool, tool.getParameterInfo(), ops


def test_dialog_proposes_the_mapping_and_keeps_the_choices_of_the_user(dialog):
    tool, p, ops = dialog
    tool.updateParameters(p)
    ops.suggest_streets.assert_not_called()
    p[1].value, p[1].altered = "layer", True
    tool.updateParameters(p)
    assert p[3].values == [["highway", "CLASS"]] and p[4].values == [["highway", "A", "primary"]]
    # the user changes a value, then takes another field
    p[1].hasBeenValidated, p[3].altered = True, True
    p[4].values = [["highway", "A", "trunk"]]
    ops.suggest_streets.return_value = ([], [["highway", "A", "primary"], ["highway", "B", "tertiary"]])
    tool.updateParameters(p)
    assert ops.suggest_streets.call_args.args == ("layer", {"highway": "CLASS"})
    assert p[4].values == [["highway", "A", "trunk"], ["highway", "B", "tertiary"]]
    # another layer without the mapped fields: nothing is replaced silently
    p[1].hasBeenValidated, p[3].hasBeenValidated, p[3].values = False, True, [["highway", "GONE"]]
    tool.updateParameters(p)
    tool.updateMessages(p)
    assert p[3].values == [["highway", "GONE"]] and "no field GONE" in p[3].error
    # an empty table asks for a new proposal
    p[3].values, ops.suggest_streets.return_value = None, ([["name", "N"]], [])
    tool.updateParameters(p)
    assert p[3].values == [["name", "N"]]


def test_tables_given_by_a_script_keep_every_row(dialog):
    tool, p, ops = dialog
    p[1].value, p[1].altered, p[3].altered = "layer", True, True
    p[3].values = [["highway", "CLASS"]]
    p[4].values = [["highway", "A", "trunk"], ["highway", "Z", "crossing"], ["oneway", "R", "-1"]]
    tool.updateParameters(p)
    assert p[4].values == [["highway", "A", "trunk"], ["highway", "Z", "crossing"]]     # oneway has no field


def test_dialog_explains_wrong_rows(dialog):
    tool, p, _ = dialog
    p[3].values = [["name", "A"], ["name", "B"]]
    tool.updateMessages(p)
    assert "two fields" in p[3].error
    p[3].values, p[4].values = [["oneway", "A"]], [["oneway", "x", "primary"]]
    tool.updateMessages(p)
    assert "cannot be primary" in p[4].error


def test_dialog_never_writes_over_the_input(dialog):
    tool, p, ops = dialog
    for out, wrong in (("a.osm.pbf", True), ("b.osm", True), ("b.osm.pbf", False)):
        p[0].value, p[2].value, p[2].error = "a.osm.pbf", out, None
        tool.updateMessages(p)
        assert bool(p[2].error) is wrong
    p[1].value, p[3].values = "layer", [["name", SimpleNamespace(value="N")], [None, None]]
    tool.execute(p, None)
    ops.merge_streets.assert_called_once_with("a.osm.pbf", "layer", "b.osm.pbf", [["name", "N"]], None, "residential",
                                              "user", None, None, "needed", None, None, None, [], False, None)
    p[9].value, p[10].value = "Join all", "g.gdb/links"
    tool.execute(p, None)
    assert ops.merge_streets.call_args.args[9:11] == ("all", "g.gdb/links")


def test_dialog_says_when_there_is_nothing_to_move_streets_off(dialog):
    tool, p, ops = dialog
    p[14].setWarningMessage = MagicMock()
    for move, plots, walks, warned in ((False, False, None, False), (True, False, None, True), (True, True, None, False),
                                       (True, False, "walks", False)):
        p[14].value, p[15].value = move, walks
        p[11].value = "parcels" if plots else None
        p[13].values = [["1", "Building plot"]]
        p[14].setWarningMessage.reset_mock()
        tool.updateParameters(p)
        p[13].values = [["1", "Building plot"]]
        tool.updateMessages(p)
        assert p[14].setWarningMessage.called is warned and p[15].enabled is move
    tool.execute(p, None)
    assert ops.merge_streets.call_args.args[14:] == (True, "walks")


@pytest.fixture
def ops(monkeypatch):
    api = MagicMock()
    api.ExecuteError = type("ExecuteError", (Exception,), {})
    monkeypatch.setitem(sys.modules, "arcpy", api)
    spec = importlib.util.find_spec("osm2network.arcgis_ops")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Cursor(list):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_classes_that_appear_late_in_the_layer_are_proposed(ops):
    api = ops.arcpy
    rows = [("residential", "a")] * 5 + [("crossing", "b")]
    api.ListFields.return_value = [SimpleNamespace(name=n, type="String", domain="") for n in ("CLASS", "TITLE")]
    api.da.ListSubtypes.return_value = {}
    api.da.SearchCursor.side_effect = lambda _, names: Cursor(
        [tuple(dict(zip(("CLASS", "TITLE"), r))[n] for n in names) for r in rows])
    for chosen in (None, {"highway": "CLASS"}):
        values = ops.suggest_streets("layer", chosen, limit=3)[1]
        assert sorted(values) == [["highway", "crossing", "crossing"], ["highway", "residential", "residential"]]


def test_streets_with_coded_values_reach_the_output_file(ops, tmp_path):
    api = ops.arcpy
    ways, ids, lons, lats = E.read_osm(AMS, log=lambda *_: None)
    at = dict(zip(ids.tolist(), zip(lons, lats)))
    x, y = at[next(w for w in ways if w[1].get("highway") == "residential")[2][0]]
    point = lambda dx, dy: SimpleNamespace(X=x + dx, Y=y + dy)      # noqa: E731
    rows = [{"ROADCLASS": 1, "STREETNAME": "New Street"}, {"ROADCLASS": 3, "STREETNAME": None},
            {"ROADCLASS": 9, "STREETNAME": None}]
    shapes = [[[point(0, 0), point(0.0004, 0.0011)]], None, [[point(5, 5), point(5.1, 5)]]]
    fields = [SimpleNamespace(name="ROADCLASS", type="SmallInteger", domain="Kinds"),
              SimpleNamespace(name="STREETNAME", type="String", domain="")]
    api.ListFields.return_value = fields
    api.da.ListSubtypes.return_value = {0: {"SubtypeField": "", "Name": "Streets"}}
    api.da.ListDomains.return_value = [SimpleNamespace(name="Kinds", domainType="CodedValue", codedValues=DOMAIN)]
    api.Describe.return_value.catalogPath = "x.gdb/Streets"

    def search(_, names, **kwargs):
        if "SHAPE@" in names:
            return Cursor([(k, shape and Shape(shape)) + tuple(r[n] for n in names[2:])
                           for k, (r, shape) in enumerate(zip(rows, shapes), 11)])
        return Cursor([tuple(r[n] for n in names) for r in rows])

    class Shape(list):
        hasCurves = False

    api.da.SearchCursor.side_effect = search
    table, values = ops.suggest_streets("layer")
    assert sorted(table) == [["highway", "ROADCLASS"], ["name", "STREETNAME"]]
    assert ["highway", "Local street", "residential"] in values and ["highway", "Unknown", F.IGNORE] in values

    out = str(tmp_path / "out.osm.pbf")
    api.Exists.return_value = False
    api.Describe.return_value.dataType = "FeatureDataset"
    rep = ops.merge_streets(AMS, "layer", out, [["highway", "ROADCLASS"], ["name", "STREETNAME"]],
                            [["highway", "Local street", "secondary"], ["highway", "Unknown", F.IGNORE]],
                            out_streets="g.gdb/new", out_review="g.gdb/review")
    assert os.path.exists(out) and rep["outside"] == 1
    added = [w for w in E.read_osm(out, log=lambda *_: None)[0] if w[0] < 0]
    assert added and all(w[1]["highway"] == "secondary" and w[1]["name"] == "New Street" for w in added)
    warnings = " ".join(str(c.args[0]) for c in api.AddWarning.call_args_list)
    assert "ROADCLASS = 9" in warnings and "ROADCLASS = 3" not in warnings
    with pytest.raises(api.ExecuteError, match="no field OTHER"):
        ops.merge_streets(AMS, "layer", str(tmp_path / "other.osm.pbf"), [["name", "OTHER"]])


def test_dialog_proposes_the_land_use_and_keeps_the_choices_of_the_user(dialog):
    tool, p, ops = dialog
    p[11].value = "parcels"
    tool.updateMessages(p)
    assert "only suggested" in p[12].warning
    ops.suggest_parcel_uses = Mock(return_value=[["Garden", "Park"], ["Villa", "Building plot"]])
    p[12].value, p[12].altered, p[13].values = "LANDUSE", True, [["Garden", "Unknown"]]
    tool.updateParameters(p)
    assert p[13].values == [["Garden", "Unknown"], ["Villa", "Building plot"]]
    p[0].value, p[1].value, p[2].value = "a.osm", "layer", "b.osm"
    p[1].hasBeenValidated = True
    tool.execute(p, None)
    assert ops.merge_streets.call_args.args[11:] == ("parcels", "LANDUSE", p[13].values, False, None)


def test_dialog_starts_the_land_use_again_for_another_field(dialog):
    tool, p, ops = dialog
    p[11].value, p[12].value, p[12].altered = "parcels", "A", True
    ops.suggest_parcel_uses = Mock(return_value=[["1", "Unknown"], ["2", "Unknown"]])
    tool.updateParameters(p)
    p[13].values, p[13].hasBeenValidated = [["1", "Street"], ["2", "Unknown"]], True
    p[12].value = "B"
    ops.suggest_parcel_uses.return_value = [["1", "Unknown"], ["3", "Unknown"]]
    tool.updateParameters(p)
    assert p[13].values == [["1", "Unknown"], ["3", "Unknown"]]


def test_dialog_starts_the_land_use_again_for_another_layer(dialog):
    tool, p, ops = dialog
    p[11].value, p[11].altered, p[12].value, p[12].altered = "north", True, "USE", True
    ops.suggest_parcel_uses = Mock(return_value=[["1", "Unknown"]])
    tool.updateParameters(p)
    p[12].hasBeenValidated = p[13].hasBeenValidated = True
    p[11].value = "south"
    ops.suggest_parcel_uses.return_value = [["7", "Unknown"]]
    tool.updateParameters(p)
    assert p[13].values == [["7", "Unknown"]]


def test_parcels_are_read_with_their_use_and_holes(ops):
    api, point = ops.arcpy, lambda x, y: SimpleNamespace(X=x, Y=y)
    square = [point(0, 0), point(0, 9), point(9, 9), point(0, 0)]
    shape = type("Shape", (list,), {"hasCurves": False})([square + [None] + square])
    api.ListFields.return_value = [SimpleNamespace(name="LANDUSE", domain="Uses")]
    api.da.ListSubtypes.return_value = {}
    codes = {1: "ممر مشاة", 2: "سكني"}
    api.da.ListDomains.return_value = [SimpleNamespace(name="Uses", domainType="CodedValue", codedValues=codes)]
    api.Describe.return_value.catalogPath = "x.gdb/Parcels"
    api.AddFieldDelimiters.side_effect = lambda _, name: name
    asked = []

    def search(_, names, where_clause=None, **kwargs):
        asked.append(where_clause)
        return Cursor([(7, shape, 1), (8, None, 1), (9, shape, 2), (10, shape, None)] if "SHAPE@" in names
                      else [(1,), (2,), (None,)])

    api.da.SearchCursor.side_effect = search
    assert ops.suggest_parcel_uses("parcels", "LANDUSE") == [["سكني", "Building plot"], ["ممر مشاة", "Passage for walking"]]
    codes[2] = ""         # a code without a description
    assert ops.suggest_parcel_uses("parcels", "LANDUSE") == [["2", "Unknown"], ["ممر مشاة", "Passage for walking"]]
    codes[2] = "سكني"
    land = ops._LayerParcels("parcels", "landuse", [["سكني", "Park"]])
    ring = [(0, 0), (0, 9), (9, 9), (0, 0)]
    assert land.near([(1, 1)]) == [([ring, ring], "passage"), ([ring, ring], "park"), ([ring, ring], None)]
    land.passages((0, 0, 5, 5))
    assert ops.suggest_parcel_uses("parcels", "landuse") == [["سكني", "Building plot"], ["ممر مشاة", "Passage for walking"]]
    by_code = ops._LayerParcels("parcels", "LANDUSE", [["سكني", "Building plot"], ["2", "Park"]])
    assert by_code.use[2] == "park"
    land.passages((0, 0, 5, 5))
    assert asked[-1] == "LANDUSE IN (1)"
    with pytest.raises(api.ExecuteError, match="Shop is not a use"):
        ops._LayerParcels("parcels", "LANDUSE", [["سكني", "Shop"]])
    with pytest.raises(api.ExecuteError, match="no field OTHER"):
        ops._LayerParcels("parcels", "OTHER")


def test_links_of_loose_ends_are_written(ops, monkeypatch):
    links = [(0, 8.04, True, "not connected otherwise", (4.9, 52.3), (4.9, 52.4)),
             (None, 12.0, False, "may be a dead end", (4.8, 52.3), (4.8, 52.4))]
    rep = {"links": links, "driving_speeds": 0, "speeds": 0, "outside": 0, "not_connected": 0}

    def merge_file(osm, out, read, options, log, parcels, sidewalks):
        assert options.join == "all"
        read((0, 0, 1, 1))
        return rep, [], []

    monkeypatch.setattr(ops.M, "merge_file", merge_file)
    monkeypatch.setattr(ops, "_read_streets", lambda *a: a[-1].append(77))
    ops.arcpy.ListFields.return_value = [SimpleNamespace(name="N", type="String", domain="")]
    ops.arcpy.da.ListSubtypes.return_value = {}
    rows = ops.arcpy.da.InsertCursor.return_value.__enter__.return_value.insertRow
    ops.arcpy.Exists.return_value = False
    ops.arcpy.Describe.return_value.dataType = "FeatureDataset"
    ops.merge_streets("a.osm", "layer", "b.osm", [["name", "N"]], join="all", out_links="g.gdb/links")
    assert [c.args[0][:4] for c in rows.call_args_list] == [(77, "joined", 8.0, "not connected otherwise"),
                                                            (None, "suggested", 12.0, "may be a dead end")]


@pytest.mark.parametrize("old_release", [False, True])
def test_only_parcels_near_the_loose_ends_are_read_and_each_once(ops, old_release):
    api, boxes = ops.arcpy, []
    api.Point.side_effect = lambda x, y: (x, y)
    api.Array.side_effect = list

    def polygon(points, _):
        x, y = zip(*points)
        # without a name the datum stays as it is (Esri, Geometry.projectAs): here that is some kilometres off
        return SimpleNamespace(projectAs=lambda _, name=None: tuple(
            v + (name != "Old_To_WGS_1984") * 0.05 for v in (min(x), min(y), max(x), max(y))))

    def parcel(x, y):
        ring = [(x, y), (x, y + 1e-4), (x + 1e-4, y + 1e-4), (x, y)]
        return type("Shape", (list,), {"hasCurves": False})([[SimpleNamespace(X=a, Y=b) for a, b in ring]])

    # about 11 m from the first place, 200 m from every place, near the last two places and on the border of their squares
    rows = [(1, parcel(50.0, 26.0001)), (2, parcel(50.002, 26.0)), (3, parcel(50.1, 26.1)), (4, None)]

    def search(_, names, spatial_filter=None, **kwargs):
        if spatial_filter is None:
            boxes.append(None)
            return Cursor(rows)
        if old_release:
            raise TypeError("spatial_filter")
        w, s, e, n = spatial_filter
        boxes.append(spatial_filter)
        return Cursor([r for r in rows if r[1] is None or any(w <= p.X <= e and s <= p.Y <= n for p in r[1][0])])

    api.Polygon.side_effect, api.da.SearchCursor.side_effect = polygon, search
    api.ListTransformations.return_value = ["Old_To_WGS_1984"]
    land = ops._LayerParcels("parcels")
    dy = 1 / 110.574
    edge = 26.1 - 26.1 % dy
    rows[2] = (3, parcel(50.1, edge))
    got = land.near([(50.0, 26.0), (50.1, edge - 1e-5), (50.1, edge + 1e-5)])
    assert [rings[0][0] for rings, use in got] == [(50.0, 26.0001), (50.1, edge)] and got[0][1] is None
    assert (land.asked, land.found) == (3, 2) and len(boxes) == (1 if old_release else 3)
    assert land.near([]) == []
    assert not api.management.method_calls          # the user's layer keeps its selection: nothing is run on it


@pytest.mark.parametrize("found,warned", [(0, True), (2, False)])
def test_parcels_that_lie_nowhere_near_are_named(ops, monkeypatch, found, warned):
    rep = {"links": [], "driving_speeds": 0, "speeds": 0, "outside": 0, "not_connected": 0}

    def merge_file(osm, out, read, options, log, parcels, sidewalks):
        read((0, 0, 1, 1))
        parcels.asked, parcels.found = 5, found
        return rep, [], []

    monkeypatch.setattr(ops.M, "merge_file", merge_file)
    monkeypatch.setattr(ops, "_read_streets", lambda *a: a[-1].append(1))
    api = ops.arcpy
    api.ListFields.return_value = [SimpleNamespace(name="N", type="String", domain="")]
    api.da.ListSubtypes.return_value = {}
    ops.merge_streets("a.osm", "layer", "b.osm", [["name", "N"]], parcels="parcels")
    assert any("None of your parcels" in str(c.args[0]) for c in api.AddWarning.call_args_list) is warned


@pytest.mark.parametrize("moved,warned", [({}, False), ({"shift_m": (3.0, 0.1)}, True), ({"bent": True}, True)])
def test_parcels_that_stay_behind_are_named(ops, monkeypatch, moved, warned):
    rep = {"links": [], "driving_speeds": 0, "speeds": 0, "outside": 0, "not_connected": 0, "shift_m": (0.1, 0.1), **moved}

    def merge_file(osm, out, read, options, log, parcels, sidewalks):
        read((0, 0, 1, 1))
        return rep, [], []

    monkeypatch.setattr(ops.M, "merge_file", merge_file)
    monkeypatch.setattr(ops, "_read_streets", lambda *a: a[-1].append(1))
    api = ops.arcpy
    api.ListFields.return_value = [SimpleNamespace(name="N", type="String", domain="")]
    api.da.ListSubtypes.return_value = {}
    ops.merge_streets("a.osm", "layer", "b.osm", [["name", "N"]], parcels="parcels")
    assert any("your parcels were not" in str(c.args[0]) for c in api.AddWarning.call_args_list) is warned


def test_wrong_tables_are_refused():
    for fields, values in (([["colour", "A"]], []), ([["name", "A"], ["name", "B"]], []),
                           ([["oneway", "A"]], [["oneway", "x", "primary"]])):
        with pytest.raises(ValueError):
            F.from_tables(fields, values)


def test_tables_give_the_mapping_back():
    rows = [{"NAME": "a", "ONE_WAY": v} for v in ("FT", "TF", "?")]
    mapping = F.suggest(rows)
    back = F.from_tables(*F.to_tables(mapping))
    assert [F.tags(r, back) for r in rows] == [F.tags(r, mapping) for r in rows]
    assert F.check(rows, mapping) != F.check(rows, back)      # "?" is now ignored on purpose


@pytest.mark.parametrize("name", ["CheckStreetsWithGPSTracks", "ApplyGPSRepairs"])
def test_gps_repairs_offer_only_classes_for_cars(monkeypatch, name):
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "arcpy", SimpleNamespace(Parameter=Parameter))
        patch.setattr(osm2network, "arcgis_ops", SimpleNamespace(), raising=False)
        patch.setattr(importlib, "reload", lambda module: module)
        params = runpy.run_path(str(ROOT / "OSM2Network.pyt"))[name]().getParameterInfo()
    classes = next(p for p in params if p.name == "street_class").filter.list
    assert "residential" in classes and all(rules.modes({"highway": c})[0] for c in classes)


@pytest.mark.parametrize("old_release", [False, True])
def test_sidewalks_are_read_around_the_streets_only_when_streets_may_move(ops, monkeypatch, old_release):
    rep = {"links": [], "driving_speeds": 0, "speeds": 0, "outside": 0, "not_connected": 0, "shifted": 2}
    seen, reads = [], []

    def merge_file(osm, out, read, options, log, parcels, sidewalks):
        read((0, 0, 1, 1))
        seen.append((options.shift, parcels, sidewalks))
        return rep, [], []

    monkeypatch.setattr(ops.M, "merge_file", merge_file)
    monkeypatch.setattr(ops, "_read_streets", lambda *a: a[-1].append(1))
    api = ops.arcpy
    api.ListFields.return_value = [SimpleNamespace(name="N", type="String", domain="")]
    api.da.ListSubtypes.return_value = {}
    ops.merge_streets("a.osm", "layer", "b.osm", [["name", "N"]], sidewalks="walks")
    ops.merge_streets("a.osm", "layer", "b.osm", [["name", "N"]], shift=True, sidewalks="walks")
    assert seen[0] == (False, None, None) and seen[1][:2] == (True, None)
    land, ring = seen[1][2], [(0, 0), (1, 0), (1, 1)]
    land.all_rows = old_release
    monkeypatch.setattr(land, "_read", lambda box, where=None: reads.append(box) or [(1, 0, [ring], None)])
    assert land.areas((0, 0, 1, 1), None) == land.areas((0.5, 0.5, 2, 2), None) == [[ring]]
    assert len(reads) == (1 if old_release else 2)
    assert not old_release or land.areas((5, 5, 6, 6), None) == []
