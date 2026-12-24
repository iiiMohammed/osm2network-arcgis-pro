"""Solve independent two-stop routes on a read-only local file network.

Run this standalone script with the ArcGIS Pro Python interpreter:

    propy tools/parallel_routes.py C:\\GIS\\City.gdb\\OSM\\OSM_ND pairs.csv routes.json --factor 2

Input CSV columns are id, o_lon, o_lat, d_lon, d_lat (WGS84 degrees). Each ID
must be unique. Output preserves input order and includes minutes, kilometers,
two located stops [source ID, source OID, position, side] and a WKB digest.
Location IDs apply to this build only. Keep the network unchanged throughout.

An explicit factor overrides arcpy.env.parallelProcessingFactor. Blank and 0
run in the current process, n and n% request up to four independent readers,
limited by CPUs and available batches. For a script importing solve_batch,
protect the entry point with if __name__ == "__main__". Use a standalone Pro
Python process, not the interactive Python pane. Workers each need Network
Analyst. One process writes the completed output. A failed or partial solve
fails the entire request. This does not change the cost of a single route.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import re
from time import perf_counter
import uuid


def _workers(factor, chunks):
    value = str(factor).strip() if factor is not None else ""
    if not value or value == "0":
        return 1
    if not re.fullmatch(r"[0-9]+%?", value):
        raise ValueError("Specify 0, a whole number of workers or a percentage.")
    cores = os.cpu_count() or 1
    requested = int(value.rstrip("%"))
    if value.endswith("%"):
        if requested > 100:
            raise ValueError("Percentage must be between 0% and 100%.")
        requested = (cores * requested + 50) // 100
    return max(1, min(chunks, cores, requested, 4))


def _inputs(rows):
    pairs = []
    seen = set()
    for name, x, y, u, v in rows:
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError("Each route needs a unique nonempty string ID.")
        seen.add(name)
        xy = tuple(map(float, (x, y, u, v)))
        if any(not -limit <= val <= limit for val, limit in zip(xy, (180, 90, 180, 90))):
            raise ValueError("Invalid WGS84 coordinates for " + name)
        pairs.append((name, *xy))
    if not pairs:
        raise ValueError("Supply at least one route.")
    return pairs


def _solve(arcpy, layer, mode, sr, chunk):
    na = arcpy.nax
    route = na.Route(layer)
    route.travelMode = mode
    route.ignoreInvalidLocations = False
    route.timeUnits = na.TimeUnits.Minutes
    route.distanceUnits = na.DistanceUnits.Kilometers
    # Avoid truncating user IDs or exposing them to the network field parser.
    names = {"R%d" % i: pair[0] for i, pair in enumerate(chunk)}
    fields = ["RouteName", "Name", "Sequence", "SHAPE@"]
    with route.insertCursor(na.RouteInputDataType.Stops, fields) as cursor:
        for key, (_, x, y, u, v) in zip(names, chunk):
            for pos, point in enumerate(((x, y), (u, v)), 1):
                geom = arcpy.PointGeometry(arcpy.Point(*point), sr)
                cursor.insertRow([key, key + str(pos), pos, geom])
    result = route.solve()
    if not result.solveSucceeded or result.isPartialSolution:
        raise RuntimeError("Incomplete route batch: %s" % result.solverMessages(na.MessageSeverity.All))
    out = na.RouteOutputDataType
    snaps = {}
    fields = ["Name", "Status", "SourceID", "SourceOID", "PosAlong", "SideOfEdge"]
    with result.searchCursor(out.Stops, fields) as cursor:
        for name, status, *location in cursor:
            if status != 0 or name in snaps:
                raise RuntimeError("Invalid or duplicate network location")
            snaps[name] = location
    if len(snaps) != 2 * len(names):
        raise RuntimeError("Unexpected stop count")
    fields = ["Name", "Total_Minutes", "Total_Kilometers", "SHAPE@WKB"]
    with result.searchCursor(out.Routes, fields) as cursor:
        for key, minutes, km, shape in cursor:
            if not shape or not all(math.isfinite(t) and t >= 0 for t in (minutes, km)):
                raise RuntimeError("Missing geometry or invalid route totals")
            yield (names[key], minutes, km, [snaps[key + "1"], snaps[key + "2"]], hashlib.sha256(shape).hexdigest())


def _worker(job):
    started = perf_counter()
    network, mode, chunks = job
    import arcpy

    if arcpy.CheckOutExtension("Network") != "CheckedOut":
        raise RuntimeError("Network Analyst is required in each process.")
    try:
        layer = "routes_" + uuid.uuid4().hex
        arcpy.nax.MakeNetworkDatasetLayer(network, layer)
        try:
            travel_mode = arcpy.nax.GetTravelModes(layer)[mode]
            sr = arcpy.SpatialReference(4326)
            results = [row for chunk in chunks for row in _solve(arcpy, layer, travel_mode, sr, chunk)]
        finally:
            arcpy.management.Delete(layer)
    finally:
        arcpy.CheckInExtension("Network")
    return results, perf_counter() - started, os.getpid()


def solve_batch(network, rows, factor=None, chunk_size=100, mode="Driving"):
    """Partition complete O-D pairs, leaving each worker access to the entire network."""
    started = perf_counter()
    if not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("Chunk size must be a positive integer.")
    path = Path(network).absolute()
    if not any(p.suffix.lower() == ".gdb" for p in path.parents) or "://" in str(network):
        raise ValueError("Use a local file geodatabase network dataset.")
    pairs = _inputs(rows)
    chunks = [pairs[i:i + chunk_size] for i in range(0, len(pairs), chunk_size)]
    if factor is None:
        import arcpy
        factor = arcpy.env.parallelProcessingFactor
    workers = _workers(factor, len(chunks))
    jobs = [(str(path), mode, chunks[i::workers]) for i in range(workers)]
    if workers == 1:
        completed = [_worker(jobs[0])]
    else:
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as pool:
            completed = list(pool.map(_worker, jobs))
    by_id = {}
    for results, _, _ in completed:
        for row in results:
            if row[0] in by_id:
                raise RuntimeError("Duplicate output ID")
            by_id[row[0]] = row
    if by_id.keys() != {pair[0] for pair in pairs}:
        raise RuntimeError("Route IDs do not match input")
    ordered = [by_id[pair[0]] for pair in pairs]
    return dict(workers=workers, chunk_size=chunk_size, elapsed_s=perf_counter() - started, results=ordered,
                worker_seconds=[s for _, s, _ in completed], pids=[pid for _, _, pid in completed])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("network")
    parser.add_argument("csv", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", default="Driving")
    parser.add_argument("--factor")
    parser.add_argument("--chunk-size", default=100, type=int)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Choose a new output file.")
    fields = ("id", "o_lon", "o_lat", "d_lon", "d_lat")
    with args.csv.open(encoding="utf-8-sig", newline="") as source:
        data = [tuple(row[k] for k in fields) for row in csv.DictReader(source)]
    report = solve_batch(args.network, data, args.factor, args.chunk_size, args.mode)
    del report["pids"]
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, allow_nan=False)


if __name__ == "__main__":
    main()
