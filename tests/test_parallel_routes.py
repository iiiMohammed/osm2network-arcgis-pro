"""Offline coverage for the standalone fixed-pair batch runner."""
import csv
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

spec = importlib.util.spec_from_file_location("parallel_routes", Path(__file__).parents[1] / "tools" / "parallel_routes.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
NETWORK = "city.gdb/OSM/OSM_ND"
PAIRS = [(str(i), 45 + i, 26, 45 + i, 27) for i in range(11)]


@pytest.mark.parametrize("factor,expected", [
    (None, 1), ("", 1), ("0", 1), (0, 1), ("1", 1), ("2", 2), ("50%", 3), ("100%", 4), ("40%", 2),
    ("0%", 1), ("10%", 1), ("6", 4), ("99", 4),
])
def test_factor_is_a_ceiling(monkeypatch, factor, expected):
    monkeypatch.setattr(runner.os, "cpu_count", lambda: 5)
    assert runner._workers(factor, 20) == expected
    assert runner._workers(factor, 1) == 1
    monkeypatch.setattr(runner.os, "cpu_count", lambda: 1)
    assert runner._workers(factor, 20) == 1


@pytest.mark.parametrize("bad", ["-1", "-1%", "none", "12.3%", "101%", "1/4", "3%%"])
def test_bad_factor_fails_before_loading_network(bad):
    with pytest.raises(ValueError):
        runner.solve_batch(NETWORK, PAIRS, bad)


@pytest.mark.parametrize("bad", [[], PAIRS * 2, [("", 1, 1, 2, 2)], [("a", 1, float("nan"), 2, 3)],
                                 [("a", 181, 0, 0, 0)], [("a", 0, 0, 0, -91)]])
def test_bad_pairs(bad):
    with pytest.raises(ValueError):
        runner.solve_batch(NETWORK, bad, 0)


@pytest.mark.parametrize("network", ["https://example.com/test.gdb/route", "connection.sde/Network", "roads.gdb.txt/Roads"])
def test_no_remote_solver(network):
    with pytest.raises(ValueError, match="file geodatabase"):
        runner.solve_batch(network, PAIRS, 2)


def test_worker_partition_and_reassembly(monkeypatch):
    api = SimpleNamespace(env=SimpleNamespace(parallelProcessingFactor="50%"))
    monkeypatch.setitem(sys.modules, "arcpy", api)
    monkeypatch.setattr(runner.os, "cpu_count", lambda: 4)
    jobs = []

    def worker(job):
        jobs.append(job)
        return [r for chunk in job[2] for r in chunk[::-1]], 0.1, len(jobs)

    pool = MagicMock()
    pool.return_value.__enter__.return_value.map.side_effect = map
    monkeypatch.setattr(runner, "ProcessPoolExecutor", pool)
    monkeypatch.setattr(runner, "_worker", worker)
    serial = runner.solve_batch(NETWORK, PAIRS, "0", 2)
    pool.assert_not_called()
    parallel = runner.solve_batch(NETWORK, PAIRS, chunk_size=2)
    assert parallel["workers"] == 2
    assert pool.call_args.kwargs["mp_context"].get_start_method() == "spawn"
    assert len(jobs) == 3
    assert jobs[1][0] == jobs[2][0] == str(Path(NETWORK).absolute())
    assert jobs[1][2] == [PAIRS[:2], PAIRS[4:6], PAIRS[8:10]]
    assert jobs[2][2] == [PAIRS[2:4], PAIRS[6:8], PAIRS[10:]]
    assert parallel["results"] == serial["results"] == PAIRS
    assert api.env.parallelProcessingFactor == "50%"


def test_single_writer_never_accepts_partial_results(monkeypatch, tmp_path):
    source, output = tmp_path / "pairs.csv", tmp_path / "result.json"
    with source.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "o_lon", "o_lat", "d_lon", "d_lat"])
        writer.writerows(PAIRS)
    args = [NETWORK, str(source), str(output), "--factor", "0"]
    for invalid in (PAIRS[:-1], PAIRS + PAIRS):
        monkeypatch.setattr(runner, "_worker", MagicMock(return_value=(invalid, 0.1, 10)))
        with pytest.raises(RuntimeError):
            runner.main(args)
        assert not output.exists()
    monkeypatch.setattr(runner, "_worker", MagicMock(return_value=(PAIRS, 0.1, 10)))
    runner.main(args)
    result = json.loads(output.read_text())
    assert len(result["results"]) == len(PAIRS) and "pids" not in result
    with pytest.raises(SystemExit):
        runner.main(args)


def test_license_and_layer_released_on_failure(monkeypatch):
    api = MagicMock()
    monkeypatch.setitem(sys.modules, "arcpy", api)
    api.CheckOutExtension.return_value = "CheckedOut"
    monkeypatch.setattr(runner, "_solve", MagicMock(side_effect=RuntimeError("failed solve")))
    with pytest.raises(RuntimeError, match="failed solve"):
        runner.solve_batch(NETWORK, PAIRS, 0)
    api.management.Delete.assert_called_once()
    assert api.management.Delete.call_args.args[0].startswith("routes_")
    api.CheckInExtension.assert_called_once_with("Network")
