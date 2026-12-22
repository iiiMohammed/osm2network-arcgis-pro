"""Data-quality report and fixed OD benchmark from the command line (no ArcGIS needed).

  python tools/od_benchmark.py quality   --osm khobar.osm.pbf [--md report.md] [--csv issues.csv] [--json q.json]
  python tools/od_benchmark.py generate  --osm khobar.osm.pbf --od benchmarks/od/khobar.csv [--pairs 300 --seed 1]
                                         [--profile "Saudi Arabia"] [--urban-density on|off]
                                         (same profile and urban density for check and rebaseline)
  python tools/od_benchmark.py check     --osm khobar.osm.pbf --od benchmarks/od/khobar.csv [--md out.md] [--gate]
  python tools/od_benchmark.py rebaseline --osm khobar.osm.pbf --od benchmarks/od/khobar.csv

See docs/quality-and-benchmark.md.
"""
import argparse
import csv
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from osm2network import edges as E  # noqa: E402
from osm2network import odbench as B  # noqa: E402
from osm2network import quality as Q  # noqa: E402
from osm2network import rules as R  # noqa: E402


def _graph(path, profile, urban_density=R.URBAN_DENSITY_DEFAULT):
    ways, ids, lons, lats = E.read_osm(path, log=_log)
    es = E.keep_largest_components(E.build_edges(ways, ids, lons, lats, profile=profile,
                                                 urban_density=urban_density), log=_log)
    return B.DriveGraph(es)


def _log(msg):
    print(msg, file=sys.stderr)


def _entrances(path):
    """An entrance identifies the intended endpoint even on parallel roads."""
    if not path:
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["id", "mode", "way", "node"]:
            raise ValueError("Expected entrance CSV header id,mode,way,node")
        rows, seen = [], set()
        for row in reader:
            key = (row["id"], row["mode"])
            if (None in row or not all(row.values()) or not row["id"].strip() or key in seen
                    or row["mode"] not in ("car", "foot", "bike")):
                raise ValueError("Invalid or duplicate entrance at line %d" % reader.line_num)
            seen.add(key)
            rows.append(dict(row, way=int(row["way"]), node=int(row["node"])))
    if not rows:
        raise ValueError("No entrance records")
    return rows


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _bands(text):
    out = []
    for part in text.split(","):
        a, b = part.split("-")
        out.append((float(a), float(b)))
    return tuple(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("quality", "generate", "check", "rebaseline"))
    ap.add_argument("--osm", required=True, help=".osm.pbf or .osm extract")
    ap.add_argument("--entrances", help="quality: CSV of audited endpoints (id,mode,way,node), requires --json")
    ap.add_argument("--od", help="benchmark CSV")
    ap.add_argument("--name", help="name shown in reports (default: CSV file name)")
    ap.add_argument("--profile", default=R.DEFAULT_PROFILE, choices=sorted(R.SPEED_PROFILES),
                    help="car speed profile, as in the toolbox (use the same one for generate, check and rebaseline)")
    ap.add_argument("--urban-density", choices=("on", "off"), default="on" if R.URBAN_DENSITY_DEFAULT else "off",
                    help="slow untagged roads in urban areas, as the toolbox parameter (default: on)")
    ap.add_argument("--pairs", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--bands", default="0.5-3,3-10,10-30,30-100", help="straight-line km bands")
    ap.add_argument("--md", help="write a Markdown report (appends; use $GITHUB_STEP_SUMMARY in CI)")
    ap.add_argument("--csv", help="quality: write issues as CSV")
    ap.add_argument("--json", help="write the summary as JSON")
    ap.add_argument("--gate", action="store_true", help="check: exit 1 if the benchmark fails")
    ap.add_argument("--min-in-range", type=float, default=90.0)
    ap.add_argument("--max-drift", type=float, default=0.03)
    a = ap.parse_args(argv)
    name = a.name or (os.path.splitext(os.path.basename(a.od))[0] if a.od else os.path.basename(a.osm))

    if a.entrances and (a.command != "quality" or not a.json):
        ap.error("--entrances requires quality and --json")
    if a.command == "quality":
        try:
            entrances = _entrances(a.entrances)
        except ValueError as err:
            ap.error(str(err))
        es, tags, barriers = Q.build_inputs(a.osm, log=_log)
        summary, issues = Q.analyze(es, tags, restrictions=Q.read_restrictions(a.osm), barriers=barriers,
                                    entrances=entrances, snapshot=_digest(a.osm))
        md = Q.to_markdown(summary, "OSM data quality: " + name)
        print(md)
        if a.md:
            with open(a.md, "a", encoding="utf-8") as f:
                f.write(md + "\n")
        if a.csv:
            with open(a.csv, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=Q.ISSUE_FIELDS, lineterminator="\n")
                w.writeheader()
                w.writerows(issues)
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=1, ensure_ascii=False)
        return 0

    if not a.od:
        ap.error("--od is required for " + a.command)
    graph = _graph(a.osm, a.profile, a.urban_density == "on")
    _log("driving graph: %d nodes, %d directed edges" % (graph.n, len(graph.src)))

    if a.command == "generate":
        rows = B.generate(graph, a.pairs, a.seed, _bands(a.bands))
        B.write_csv(a.od, rows)
        _log("wrote %d trips to %s" % (len(rows), a.od))
        return 0

    rows = B.read_csv(a.od)
    if a.command == "rebaseline":
        B.rebaseline(graph, rows)
        lost = [r["id"] for r in rows if r["base_min"] == ""]
        if lost:
            _log("no route any more for trips: %s" % ", ".join(map(str, lost)))
            return 1
        B.write_csv(a.od, rows)
        _log("updated %d trips in %s" % (len(rows), a.od))
        return 0

    results, summary = B.check(graph, rows)
    md = B.summary_markdown(name, summary, results)
    errs = B.gate(summary, a.min_in_range, a.max_drift)
    md += "\n" + ("**PASS**" if not errs else "**FAIL**: " + "; ".join(errs)) + "\n"
    print(md)
    if a.md:
        with open(a.md, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "results": results}, f, indent=1)
    return 1 if (a.gate and errs) else 0


if __name__ == "__main__":
    sys.exit(main())
