"""Exact origin-destination cost matrix, with the origins shared between processes.

Every process solves its part of the origins against all destinations on the whole network, so
each cost is the one a single solve gives. Splitting a matrix by origins and solving the parts
in separate processes is the approach of Esri's sample tools
(https://github.com/Esri/large-network-analysis-tools).

ArcGIS Pro runs a toolbox inside ArcGISPro.exe, so the parts run in python.exe of the same
Python environment: ``python -m osm2network.od_matrix <job.json> <part>``.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np

DEFAULT_WORKERS = 4
MAX_WORKERS = 32
DEFAULT_MODE = "Driving"
ORIGINS_PER_SOLVE = 1000   # keeps the memory of one solve bounded
# Solver codes for a part without any pair, not a fault. 30212 "Solve did not find a solution." (Esri
# tool errors and warnings, 030212). -2147200995 "Insufficient number of valid locations": every
# origin of the part is off the network (as returned by ArcGIS Pro 3.8).
NO_PAIRS = {30212, -2147200995}
DTYPE = np.dtype([("OriginOID", "i8"), ("DestinationOID", "i8"), ("DestinationRank", "i4"),
                  ("Total_Minutes", "f8"), ("Total_Kilometers", "f8")])


def worker_count(requested, origins):
    """Processes to start: no more than asked for, than there are origins or CPUs."""
    return max(1, min(int(requested or DEFAULT_WORKERS), origins, os.cpu_count() or 1, MAX_WORKERS))


def python_exe():
    """python.exe of the running environment. In ArcGIS Pro sys.executable is ArcGISPro.exe."""
    exe = os.path.join(sys.exec_prefix, "python.exe")
    return exe if os.path.exists(exe) else sys.executable


def run_parts(job, workers, cancelled=lambda: False, poll_s=0.2):
    """Run every part in its own process. Returns ([rows of each part], [messages])."""
    folder = tempfile.mkdtemp(prefix="osm2network_od_")
    running, logs = [], []
    try:
        path = os.path.join(folder, "job.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(job, workers=workers), f)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for part in range(workers):
            # arcpy locks its scratch geodatabase, so each process gets a temporary folder of its own
            temp = os.path.join(folder, "temp%d" % part)
            os.mkdir(temp)
            logs.append(open(os.path.join(folder, "log%d.txt" % part), "w+", encoding="utf-8", errors="replace"))
            running.append(subprocess.Popen(
                [python_exe(), "-m", "osm2network.od_matrix", path, str(part)], cwd=root, stdin=subprocess.DEVNULL,
                stdout=logs[-1], stderr=subprocess.STDOUT,
                env=dict(os.environ, TEMP=temp, TMP=temp, PYTHONIOENCODING="utf-8"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        while True:
            codes = [p.poll() for p in running]
            failed = next((k for k, code in enumerate(codes) if code), None)
            if failed is not None:
                logs[failed].seek(0)
                raise RuntimeError("Process %d of %d failed (exit code %d). %s" % (
                    failed + 1, workers, codes[failed], logs[failed].read()[-3000:].strip()
                    or "It ended without a message, for example because memory ran out."))
            if None not in codes:
                break
            if cancelled():
                raise RuntimeError("Cancelled.")
            time.sleep(poll_s)
        rows, messages = [], []
        for part in range(workers):
            rows.append(np.load(os.path.join(folder, "part%d.npy" % part), allow_pickle=False))
            with open(os.path.join(folder, "part%d.json" % part), encoding="utf-8") as f:
                messages += json.load(f)
        return rows, list(dict.fromkeys(messages))
    finally:
        for p in running:
            if p.poll() is None:
                p.kill()
            p.wait()
        for log in logs:
            log.close()
        shutil.rmtree(folder, ignore_errors=True)


def merge(parts, origins):
    """One table in the order of the origins, nearest destination first."""
    table = np.concatenate(parts)
    order = {oid: k for k, (oid, _, _) in enumerate(origins)}
    position = np.array([order[int(oid)] for oid in table["OriginOID"]], dtype=np.int64)
    table = table[np.lexsort((table["DestinationRank"], position))]
    ids = [table[name] for name in ("OriginOID", "DestinationOID")]
    if len(table) and max(int(x.max()) for x in ids) < 2 ** 31:   # 32-bit fields work in every Pro 3 version
        table = table.astype([(n, "i4" if n.endswith("OID") else t) for n, t in DTYPE.descr])
    return table


def solve_part(arcpy, job, part):
    """Solve every n-th origin against all destinations. Returns (rows, messages)."""
    na = arcpy.nax
    if arcpy.CheckOutExtension("Network") != "CheckedOut":
        raise RuntimeError("The Network Analyst extension is not available.")
    # a layer opens the network once; a solver on the catalog path is slower (docs/performance.md)
    layer = "osm2network_od"
    na.MakeNetworkDatasetLayer(job["network"], layer)
    mode = na.GetTravelModes(layer)[job["mode"]]
    origins = job["origins"][part::job["workers"]]
    found, messages = [], []
    for first in range(0, len(origins), ORIGINS_PER_SOLVE):
        od = na.OriginDestinationCostMatrix(layer)
        od.travelMode = mode
        od.timeUnits = na.TimeUnits.Minutes
        od.distanceUnits = na.DistanceUnits.Kilometers
        od.lineShapeType = na.LineShapeType.NoLine
        od.ignoreInvalidLocations = True
        if job["cutoff"] is not None:
            od.defaultImpedanceCutoff = job["cutoff"]
        if job["destination_count"] is not None:
            od.defaultDestinationCount = job["destination_count"]
        kinds = na.OriginDestinationCostMatrixInputDataType
        for kind, points, wkt in ((kinds.Origins, origins[first:first + ORIGINS_PER_SOLVE], job["origins_sr"]),
                                  (kinds.Destinations, job["destinations"], job["destinations_sr"])):
            sr = arcpy.SpatialReference()
            sr.loadFromString(wkt)
            with od.insertCursor(kind, ["Name", "SHAPE@"]) as cursor:
                for oid, x, y in points:
                    cursor.insertRow([str(oid), arcpy.PointGeometry(arcpy.Point(x, y), sr)])
        result = od.solve()
        notes = result.solverMessages(na.MessageSeverity.All)
        messages += [str(text) for _, text in notes]
        if not result.solveSucceeded:
            # the pairs of these origins are left out, as in one solve of the whole matrix
            if NO_PAIRS.intersection(int(code) for code, _ in notes):
                continue
            raise RuntimeError("Solve failed: " + "; ".join(str(text) for _, text in notes))
        fields = ["OriginName", "DestinationName", "DestinationRank", "Total_Time", "Total_Distance"]
        with result.searchCursor(na.OriginDestinationCostMatrixOutputDataType.Lines, fields) as cursor:
            found += [(int(o), int(d), rank, minutes, km) for o, d, rank, minutes, km in cursor]
    return np.array(found, dtype=DTYPE), messages


def main(argv):
    path, part = argv[0], int(argv[1])
    with open(path, encoding="utf-8") as f:
        job = json.load(f)
    import arcpy
    try:
        rows, messages = solve_part(arcpy, job, part)
    except RuntimeError as ex:
        sys.exit(str(ex))   # the tool shows this text
    out = os.path.join(os.path.dirname(path), "part%d" % part)
    np.save(out + ".npy", rows, allow_pickle=False)
    with open(out + ".json", "w", encoding="utf-8") as f:
        json.dump(messages, f)


if __name__ == "__main__":
    main(sys.argv[1:])
