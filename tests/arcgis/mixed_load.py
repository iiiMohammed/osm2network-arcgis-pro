"""Measure one local Network Analyst worker at a fixed aggregate arrival rate.

    propy tests/arcgis/mixed_load.py <network> <points.json> <wkid> <out.json> [--rate 4] [--rounds 1000]

Use an isolated test network. Supply a JSON array of groups, each with 50 [x,y]
pairs in the network's spatial reference. Reserve the first group for warmup.
The rest rotate in order. Each round schedules four requests in shuffled order:
a two-stop Route, the closest of ten facilities, a 5/10/15 minute Service Area
and a 25 by 25 OD matrix. Use a connected sample with complete solutions.

The clock keeps advancing during a solve. A slot waiting over one second is
dropped. Stop the batch after three consecutive failures or a ten-second call.
The time limit is checked when the native call returns. Successful latency
percentiles exclude warmup, failures, partial solutions and dropped slots.
Inspect the counts and raw records before comparing latencies. This experiment
measures the local solver, without HTTP, server queues or serialization.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import time

# Each input group maps to a half-open range of point indexes.
CASES = {
    "Route": ({"Stops": (0, 2)}, "Routes", 1),
    "ClosestFacility": ({"Incidents": (0, 1), "Facilities": (1, 11)}, "Routes", 1),
    "ServiceArea": ({"Facilities": (0, 1)}, "Polygons", 3),
    "OriginDestinationCostMatrix": ({"Origins": (0, 25), "Destinations": (25, 50)}, "Lines", 625),
}
SEED = 70206
MAX_WAIT = 1.0
MAX_CALL = 10.0


def read_points(data):
    groups = json.loads(data)
    if not isinstance(groups, list) or len(groups) < 2:
        raise ValueError("Supply a warmup group and at least one timed group")
    for points in groups:
        if not isinstance(points, list) or len(points) != 50 or not all(
                isinstance(p, list) and len(p) == 2 and
                all(type(x) in (int, float) and math.isfinite(x) for x in p) for p in points):
            raise ValueError("Expected 50 finite [x, y] pairs per group")
    return groups


def schedule(rounds, rate, groups):
    if not 1 <= rounds <= 10000 or not 0.1 <= rate <= 100 or groups < 2:
        raise ValueError("Use 1 to 10000 rounds, 0.1 to 100 requests/s and at least two point groups")
    rng = random.Random(SEED)
    for i in range(rounds):
        order = list(CASES)
        rng.shuffle(order)
        for j, kind in enumerate(order):
            yield (i * len(order) + j) / rate, kind, 1 + i % (groups - 1)


def percentiles(values):
    data = sorted(values)

    def at(q, minimum):
        if len(data) < minimum:
            return None
        index = (len(data) - 1) * q
        lo = int(index)
        return data[lo] + (index - lo) * (data[math.ceil(index)] - data[lo])

    return {"p50": at(0.5, 1), "p95": at(0.95, 20), "p99": at(0.99, 1000)}


def summarize(records, seconds):
    summary = {}
    for kind in CASES:
        rows = [r for r in records if r["solver"] == kind]
        good = [r for r in rows if r["status"] == "ok"]
        counts = {s: sum(r["status"] == s for r in rows) for s in ("ok", "partial", "failed", "dropped", "cancelled")}
        summary[kind] = {
            "scheduled": len(rows), **counts, "success_per_s": len(good) / seconds,
            "warning_requests": sum(bool(r.get("warning_codes")) for r in rows),
            "timeouts": sum(r.get("timeout", False) for r in rows),
            **{field: percentiles(r[field] for r in good) for field in ("queue_ms", "solve_ms", "request_ms", "total_ms")},
        }
    return summary


def run(solve, groups, rounds, rate, clock=time.perf_counter, sleep=time.sleep):
    """Use absolute deadlines and one synchronous worker. Keep every scheduled slot."""
    slots = list(schedule(rounds, rate, groups))
    records = []
    warmup = []
    stopped = None
    failures = 0

    def request(record):
        nonlocal failures, stopped
        start = clock()
        try:
            record.update(solve(record["solver"], record["group"]))
        except Exception as exc:
            # Exception text can contain sensitive connection and dataset paths.
            record.update(status="failed", error=type(exc).__name__, timeout=isinstance(exc, TimeoutError))
        duration = clock() - start
        record["request_ms"] = duration * 1000
        record["total_ms"] = record["queue_ms"] + record["request_ms"]
        failures = 0 if record["status"] == "ok" else failures + 1
        if duration >= MAX_CALL:
            stopped = "slow request"
        elif failures >= 3:
            stopped = "consecutive failures"

    for kind in CASES:
        warmup.append({"solver": kind, "group": 0, "queue_ms": 0.0})
        request(warmup[-1])
        if warmup[-1]["status"] != "ok":
            stopped = "warmup failed"
        if stopped:
            break
    start = clock()
    for offset, kind, group in slots:
        record = {"solver": kind, "group": group, "scheduled_ms": offset * 1000}
        records.append(record)
        if stopped:
            record["status"] = "cancelled"
            continue
        due = start + offset
        wait = due - clock()
        if wait > 0:
            sleep(wait)
        lag = max(0.0, clock() - due)
        record["queue_ms"] = lag * 1000
        if lag > MAX_WAIT:
            record["status"] = "dropped"
            continue
        request(record)

    # Include the final arrival interval in a complete run. Retain actual
    # elapsed time for a stopped run, which is never a valid baseline.
    seconds = max(clock() - start, 1e-9 if stopped else len(slots) / rate)
    summary = summarize(records, seconds)
    return {"rate": rate, "rounds": rounds, "seed": SEED, "elapsed_s": seconds, "stop_reason": stopped,
            "complete": not stopped and all(d["ok"] == rounds for d in summary.values()),
            "summary": summary, "warmup": warmup, "records": records}


def solve_one(nax, layer, mode, kind, points):
    inputs, output, expected = CASES[kind]
    solver = getattr(nax, kind)(layer)
    solver.travelMode = mode
    if kind == "ServiceArea":
        solver.defaultImpedanceCutoffs = [5, 10, 15]
    elif kind == "ClosestFacility":
        solver.defaultTargetFacilityCount = 1
    for group, (a, b) in inputs.items():
        data_type = getattr(getattr(nax, kind + "InputDataType"), group)
        with solver.insertCursor(data_type, ["SHAPE@XY"]) as cur:
            for xy in points[a:b]:
                cur.insertRow([tuple(xy)])
    start = time.perf_counter()
    result = solver.solve()
    solve_ms = (time.perf_counter() - start) * 1000
    record = {"solve_ms": solve_ms, "warning_codes": [m[0] for m in result.solverMessages(nax.MessageSeverity.Warning)]}
    if not result.solveSucceeded:
        return dict(record, status="failed", error_codes=[m[0] for m in result.solverMessages(nax.MessageSeverity.Error)])
    out = getattr(getattr(nax, kind + "OutputDataType"), output)
    rows = result.count(out)
    partial = result.isPartialSolution or rows != expected
    if rows and kind != "ServiceArea":
        fields = result.fieldNames(out)
        cost = next(f for f in ("Total_Minutes", "Total_Time", "Total_DriveTime") if f in fields)
        with result.searchCursor(out, [cost]) as cur:
            record["minutes_sum"] = round(sum(r[0] for r in cur), 5)
    return dict(record, status="partial" if partial else "ok", rows=rows)


def benchmark(network, points_file, wkid, rounds, rate):
    if wkid <= 0 or "://" in network or not Path(network).is_absolute():
        raise ValueError("Supply the absolute local dataset path and a positive WKID")
    data = Path(points_file).read_bytes()
    groups = read_points(data)
    import arcpy
    if arcpy.Describe(network).spatialReference.factoryCode != wkid:
        raise ValueError("Point WKID does not match the network")
    arcpy.CheckOutExtension("Network")
    try:
        layer = "mixed_load_nd"
        arcpy.nax.MakeNetworkDatasetLayer(network, layer)
        mode = arcpy.nax.GetTravelModes(layer)["Driving"]

        def solve(kind, index):
            return solve_one(arcpy.nax, layer, mode, kind, groups[index])

        result = run(solve, len(groups), rounds, rate)
        return dict(result, arcgis_pro=arcpy.GetInstallInfo()["Version"], wkid=wkid,
                    points_sha256=hashlib.sha256(data).hexdigest(), impedance=mode.impedance, hierarchy=mode.useHierarchy)
    finally:
        arcpy.CheckInExtension("Network")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("network")
    cli.add_argument("points_file")
    cli.add_argument("wkid", type=int)
    cli.add_argument("output", type=Path)
    cli.add_argument("--rate", type=float, default=4.0)
    cli.add_argument("--rounds", type=int, default=1000)
    args = cli.parse_args()
    if args.output.exists():
        cli.error("Choose a new output path")
    result = benchmark(args.network, args.points_file, args.wkid, args.rounds, args.rate)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, allow_nan=False)
    print(json.dumps(result["summary"], indent=2))
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
