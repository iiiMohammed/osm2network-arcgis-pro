"""Exercise absolute arrivals and result accounting without a Pro installation."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("mixed_load", Path(__file__).parent / "arcgis" / "mixed_load.py")
mixed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mixed)


class Clock:
    def __init__(self):
        self.now = 0.0

    def read(self):
        return self.now

    def wait(self, seconds):
        assert seconds >= 0
        self.now += seconds


def simulate(sequence, rounds=2, rate=4):
    clock = Clock()
    script = iter(sequence)

    def solve(kind, index):
        duration, status = next(script, (0.01, "ok"))
        clock.wait(duration)
        if status == "timeout":
            raise TimeoutError("sensitive error detail")
        return dict(solve_ms=duration * 800, status=status, warning_codes=[1] if status == "partial" else [])

    return mixed.run(solve, 4, rounds, rate, clock.read, clock.wait)


WARM = [(0.01, "ok")] * 4


def test_balanced_reproducible_schedule_and_fixed_arrivals():
    slots = list(mixed.schedule(10, 4, 4))
    assert slots == list(mixed.schedule(10, 4, 4))
    assert len(set(k for _, k, _ in slots[::4])) > 1
    for i in range(10):
        block = slots[4 * i:4 * i + 4]
        assert {kind for _, kind, _ in block} == set(mixed.CASES)
        assert {group for _, _, group in block} == {1 + i % 3}
    trial = simulate(WARM + [(0.4, "ok")])
    assert trial["complete"] and len(trial["warmup"]) == 4
    first, second, third = trial["records"][:3]
    assert [r["scheduled_ms"] for r in (first, second, third)] == [0, 250, 500]
    assert second["queue_ms"] == pytest.approx(150)
    assert second["request_ms"] == pytest.approx(10)
    assert second["total_ms"] == pytest.approx(160)
    assert third["queue_ms"] == pytest.approx(0)
    assert all(m["success_per_s"] == pytest.approx(1) for m in trial["summary"].values())


@pytest.mark.parametrize("args", [(0, 4, 2), (5, float("nan"), 2), (10, 0, 2), (1, 101, 2), (10, 4, 1)])
def test_valid_schedule_required(args):
    with pytest.raises(ValueError):
        list(mixed.schedule(*args))


def test_drops_are_visible_and_do_not_reset_the_clock():
    trial = simulate(WARM + [(1.6, "ok")])
    assert [r["status"] for r in trial["records"][:4]] == ["ok", "dropped", "dropped", "ok"]
    assert trial["records"][3]["queue_ms"] == pytest.approx(850)
    assert sum(m["dropped"] for m in trial["summary"].values()) == 2
    assert not trial["complete"] and not trial["stop_reason"]


def test_timeout_warning_partial_and_cancelled_accounting():
    trial = simulate(WARM + [(0.02, "partial"), (0.01, "timeout"), (0.02, "failed")])
    assert "sensitive" not in json.dumps(trial)
    assert trial["stop_reason"] == "consecutive failures"
    assert not trial["complete"]
    for key, value in (("warning_requests", 1), ("partial", 1), ("failed", 2), ("timeouts", 1), ("cancelled", 5)):
        assert sum(m[key] for m in trial["summary"].values()) == value
    assert all(m["solve_ms"]["p50"] is None for m in trial["summary"].values())


def test_short_circuit_slow_call_and_bad_warmup():
    trial = simulate(WARM + [(11, "ok")])
    assert trial["stop_reason"] == "slow request"
    assert sum(m["cancelled"] for m in trial["summary"].values()) == 7
    trial = simulate([(0.01, "failed")])
    assert trial["stop_reason"] == "warmup failed"
    assert len(trial["warmup"]) == 1 and all(m["cancelled"] == 2 for m in trial["summary"].values())


def test_tail_requires_sufficient_successful_samples():
    assert mixed.percentiles(range(10)) == dict(p50=4.5, p95=None, p99=None)
    assert mixed.percentiles(range(999))["p99"] is None
    assert mixed.percentiles(range(1000))["p99"] == pytest.approx(989.01)
    assert all(m["solve_ms"]["p99"] == pytest.approx(8) for m in simulate([], 1000)["summary"].values())


def test_only_valid_points_and_local_datasets(tmp_path):
    points = [[0.0, 1.0] for _ in range(50)]
    data = [points, points]
    assert mixed.read_points(json.dumps(data)) == data
    for malformed in ([], [points], [points, points[:10]], [points, [[0, float("inf")]] * 50],
                      [points, [[True, 1]] * 50], [points, [None] * 50]):
        with pytest.raises(ValueError):
            mixed.read_points(json.dumps(malformed))
    with pytest.raises(ValueError, match="absolute local"):
        mixed.benchmark("https://gis.example.com/network", tmp_path / "points.json", 4326, 1, 1)


@pytest.mark.parametrize("kind", mixed.CASES)
@pytest.mark.parametrize("state", ["ok", "failed", "short", "partial"])
def test_native_results_must_be_complete(kind, state):
    points = [(i, -i) for i in range(50)]
    inserted = {}
    inputs, output, expected = mixed.CASES[kind]

    class Cursor:
        def __init__(self, group):
            self.group = group

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def insertRow(self, row):
            inserted.setdefault(self.group, []).append(row[0])

        def __iter__(self):
            return iter([(2.0,)] * expected)

    class Solver:
        def __init__(self, layer):
            assert layer == "nd"

        def insertCursor(self, name, fields):
            assert fields == ["SHAPE@XY"]
            return Cursor(name)

        def solve(self):
            assert self.travelMode == "Driving"
            if kind == "ServiceArea":
                assert self.defaultImpedanceCutoffs == [5, 10, 15]
            if kind == "ClosestFacility":
                assert self.defaultTargetFacilityCount == 1
            return SimpleNamespace(
                solveSucceeded=state != "failed", isPartialSolution=state == "partial",
                solverMessages=lambda severity: [[severity, "sensitive detail"]],
                count=lambda out: expected - (state == "short"), fieldNames=lambda out: ["Total_Minutes"],
                searchCursor=lambda out, fields: Cursor(out))

    nax = SimpleNamespace(MessageSeverity=SimpleNamespace(Warning=1, Error=2))
    setattr(nax, kind, Solver)
    setattr(nax, kind + "InputDataType", SimpleNamespace(**{key: key for key in inputs}))
    setattr(nax, kind + "OutputDataType", SimpleNamespace(**{output: output}))
    record = mixed.solve_one(nax, "nd", "Driving", kind, points)
    assert inserted == {key: points[i:j] for key, (i, j) in inputs.items()}
    assert record["status"] == ("partial" if state == "short" else state)
    assert record["warning_codes"] == [1] and "sensitive" not in json.dumps(record)
    if state == "failed":
        assert record["error_codes"] == [2]
    if state == "ok" and kind != "ServiceArea":
        assert record["minutes_sum"] == 2 * expected
