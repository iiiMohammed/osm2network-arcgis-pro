"""The parallel OD cost matrix with a stand-in for arcpy, in real separate processes."""
import json
import os
import textwrap

import pytest

from osm2network import od_matrix as M

# cost = distance along x; a destination is reached only from an origin with the same y
FAKE = '''
import os
from types import SimpleNamespace as NS
from contextlib import contextmanager

management = NS(Delete=lambda x: None)
def CheckOutExtension(name): return "CheckedOut"
class SpatialReference:
    def loadFromString(self, s): self.wkt = s
def Point(x, y): return (x, y)
def PointGeometry(p, sr):
    assert sr.wkt == "WKT"
    return p

class Rows(list):
    insertRow = list.append

class OD:
    defaultImpedanceCutoff = defaultDestinationCount = None
    def __init__(self, layer): self.data = {}
    @contextmanager
    def insertCursor(self, kind, fields):
        self.data[kind] = Rows()
        yield self.data[kind]
    def solve(self):
        assert self.travelMode == "driving mode" and self.ignoreInvalidLocations
        if all(oy == -1 for _, (ox, oy) in self.data["o"]):   # off the network
            return NS(solveSucceeded=False, solverMessages=lambda s: [
                [-2147201018, "Location is unlocated."], [30024, "Solve returned a failure."],
                [-2147200995, "Insufficient number of valid locations."]])
        if os.environ.get("FAKE_FAIL"):
            return NS(solveSucceeded=False, solverMessages=lambda s: [[30024, "Solve returned a failure."]])
        lines = []
        for o, (ox, oy) in self.data["o"]:
            near = sorted((abs(dx - ox), d) for d, (dx, dy) in self.data["d"] if dy == oy)
            near = [n for n in near if self.defaultImpedanceCutoff is None or n[0] <= self.defaultImpedanceCutoff]
            lines += [(o, d, k + 1, c, c * 2) for k, (c, d) in enumerate(near[:self.defaultDestinationCount])]
        ok = bool(lines)
        @contextmanager
        def cursor(kind, fields):
            yield lines
        return NS(solveSucceeded=ok, searchCursor=cursor,
                  solverMessages=lambda s: [] if ok else [[30212, "Solve did not find a solution."]])

nax = NS(MakeNetworkDatasetLayer=lambda n, l: None, GetTravelModes=lambda l: {"Driving": "driving mode"},
         OriginDestinationCostMatrix=OD, TimeUnits=NS(Minutes=1), DistanceUnits=NS(Kilometers=1),
         LineShapeType=NS(NoLine=0), MessageSeverity=NS(All=0),
         OriginDestinationCostMatrixInputDataType=NS(Origins="o", Destinations="d"),
         OriginDestinationCostMatrixOutputDataType=NS(Lines="l"))
'''
ORIGINS = [(7, 0.0, 0.0), (3, 5.0, 0.0), (9, 1.0, 1.0), (4, 2.0, 0.0), (1, 0.0, 9.0)]


@pytest.fixture
def job(tmp_path, monkeypatch):
    (tmp_path / "arcpy.py").write_text(textwrap.dedent(FAKE), encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    return {"network": "nd", "mode": "Driving", "origins": ORIGINS, "origins_sr": "WKT",
            "destinations": [(20, 1.0, 0.0), (21, 4.0, 0.0), (22, 6.0, 1.0)], "destinations_sr": "WKT",
            "cutoff": None, "destination_count": None}


def _solve(job, workers):
    parts, notes = M.run_parts(job, workers, poll_s=0.01)
    return M.merge(parts, ORIGINS).tolist(), notes


def test_any_number_of_processes_gives_the_table_of_one(job):
    one, notes = _solve(job, 1)
    assert one == [(7, 20, 1, 1.0, 2.0), (7, 21, 2, 4.0, 8.0), (3, 21, 1, 1.0, 2.0), (3, 20, 2, 4.0, 8.0),
                   (9, 22, 1, 5.0, 10.0), (4, 20, 1, 1.0, 2.0), (4, 21, 2, 2.0, 4.0)]
    assert notes == []
    for workers in (2, 3):
        assert _solve(job, workers)[0] == one
    # origin 1 reaches nothing: alone in its process, that solve finds no solution
    rows, notes = _solve(job, 5)
    assert rows == one and notes == ["Solve did not find a solution."]


def test_origins_off_the_network_do_not_fail_the_other_processes(job):
    job["origins"] = ORIGINS[:1] + [(5, 0.0, -1.0)]
    rows, notes = M.run_parts(job, 2, poll_s=0.01)
    assert [len(r) for r in rows] == [2, 0] and "Location is unlocated." in notes


def test_cutoff_and_count_reach_every_process(job):
    assert [r[:2] for r in _solve(dict(job, cutoff=1.0), 2)[0]] == [(7, 20), (3, 21), (4, 20)]
    assert [r[:2] for r in _solve(dict(job, destination_count=1), 2)[0]] == [(7, 20), (3, 21), (9, 22), (4, 20)]


def test_large_parts_are_solved_in_blocks(job, monkeypatch):
    import importlib
    import sys
    monkeypatch.syspath_prepend(os.environ["PYTHONPATH"])
    monkeypatch.delitem(sys.modules, "arcpy", raising=False)
    fake = importlib.import_module("arcpy")
    try:
        whole = M.solve_part(fake, dict(job, workers=1), 0)[0].tolist()
        monkeypatch.setattr(M, "ORIGINS_PER_SOLVE", 2)
        assert M.solve_part(fake, dict(job, workers=1), 0)[0].tolist() == whole
    finally:
        sys.modules.pop("arcpy", None)


def test_a_failed_process_fails_the_run_and_leaves_no_files(job, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_FAIL", "1")
    monkeypatch.setattr(M.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(RuntimeError, match="failed .exit code 1.. Solve failed: Solve returned a failure"):
        M.run_parts(job, 2, poll_s=0.01)
    assert not list(tmp_path.glob("osm2network_od_*"))


def test_cancel_stops_the_processes(job):
    with pytest.raises(RuntimeError, match="Cancelled"):
        M.run_parts(job, 2, cancelled=lambda: True, poll_s=0.01)


def test_worker_count(monkeypatch):
    monkeypatch.setattr(M.os, "cpu_count", lambda: 6)
    assert [M.worker_count(*x) for x in ((None, 100), (8, 100), (4, 3), (1, 100), (4, 1))] == [4, 6, 3, 1, 1]


def test_job_is_plain_json(job):
    assert json.loads(json.dumps(job))["origins"][0] == [7, 0.0, 0.0]
