"""Verify pinned benchmark inputs or build reference-complete candidates locally.

See docs/benchmark-data.md. Verification uses only the standard library.
Preparation needs osmium-tool plus the project's optional osmium Python package.
"""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
FILTERS = ("w/highway", "w/route=ferry", "r/type=restriction")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(path, expected):
    if sha256(path) != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}")


def bounds(core, km):
    """Approximate geographic padding. The evaluation rectangle stays fixed."""
    if not math.isfinite(km) or km <= 0:
        raise ValueError("Provide a positive buffer in km.")
    a, b, c, d = core
    dy = km / 111
    dx = dy / math.cos(math.radians((b + d) / 2))
    return ",".join(f"{v:.7f}" for v in (a - dx, b - dy, c + dx, d + dy))


def intersects(start, end, core):
    """Clip the parameter interval of a segment to the core, including boundaries."""
    lo, hi = 0.0, 1.0
    for i in (0, 1):
        x, step = start[i], end[i] - start[i]
        if step == 0:
            if not core[i] <= x <= core[i + 2]:
                return False
        else:
            t1, t2 = (core[i] - x) / step, (core[i + 2] - x) / step
            lo, hi = max(lo, min(t1, t2)), min(hi, max(t1, t2))
    return lo <= hi


def inventory(path, core):
    """Read the unfiltered parent independently of osmium's tag/strategy selection.

    Keep ordered memberships and tags, including those of conditional-only rules.
    Count nonstandard rules and route relations separately from supported inputs.
    """
    import osmium as o

    relations = {}
    via_ways, node_ids = set(), set()
    for r in o.FileProcessor(path, o.osm.RELATION):
        typ = r.tags.get("type", "")
        if typ == "restriction":
            category = "restriction"
        elif r.tags.get("route") == "ferry":
            category = "ferry_relation"
        elif typ.startswith("restriction:") or any(t.k.startswith("restriction") for t in r.tags):
            category = "other_restriction"
        else:
            continue
        members = [(m.type, m.ref, m.role) for m in r.members]
        # A route or malformed restriction may lack a via. Use any direct way/node in that case.
        via = [item for item in members if item[2] == "via"] or members
        relations[r.id] = category, via, members, dict(r.tags)
        via_ways.update(ref for kind, ref, _ in via if kind == "w")
        node_ids.update(ref for kind, ref, _ in via if kind == "n")

    ferries = {}
    ways = {}
    for w in o.FileProcessor(path, o.osm.WAY).with_filter(o.filter.TagFilter(("route", "ferry"))):
        ways[w.id] = [n.ref for n in w.nodes]
        ferries[w.id] = ways[w.id], dict(w.tags)
    if via_ways:
        for w in o.FileProcessor(path, o.osm.WAY).with_filter(o.filter.IdFilter(via_ways)):
            ways[w.id] = [n.ref for n in w.nodes]
    for nodes in ways.values():
        node_ids.update(nodes)
    xy = {}
    if node_ids:
        for n in o.FileProcessor(path, o.osm.NODE).with_filter(o.filter.IdFilter(node_ids)):
            xy[n.id] = n.location.lon, n.location.lat
    inside = {n for n, point in xy.items() if intersects(point, point, core)}
    crossing = {wid for wid, nodes in ways.items() if any(n in inside for n in nodes)
                or any(i in xy and j in xy and intersects(xy[i], xy[j], core) for i, j in zip(nodes, nodes[1:]))}
    result = {"restriction": {}, "ferry_way": {}, "ferry_relation": {}, "other_restriction": {}}
    for rid, (category, via, members, tags) in relations.items():
        if any((kind == "n" and ref in inside) or (kind == "w" and ref in crossing) for kind, ref, _ in via):
            result[category][rid] = members, tags
    result["ferry_way"] = {wid: ferries[wid] for wid in ferries.keys() & crossing}
    return result


def compare(source, candidate):
    """Closure checks alone cannot detect the loss of an entire relation or ferry."""
    for kind in ("restriction", "ferry_way"):
        expected, actual = source[kind], candidate[kind]
        if expected != actual:
            changes = sorted(i for i in expected.keys() | actual.keys() if expected.get(i) != actual.get(i))
            raise ValueError(f"{kind}: {len(changes)} missing, added or changed in the core, first IDs: {changes[:5]}")
    conditional = sum(any(k.endswith(":conditional") for k in tags) and not any(
        (k == "restriction" or k.startswith("restriction:")) and not k.endswith(":conditional") for k in tags)
        for _, tags in source["restriction"].values())
    return {**{k: len(v) for k, v in source.items()}, "conditional_only": conditional,
            "inventory_sha256": hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()}


def osmium(*args):
    return subprocess.run(["osmium", *args], check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def extract(roads, destination, bbox):
    osmium("extract", "-s", "smart", "-S", "types=restriction", "-b", bbox, roads, "-o", destination)
    osmium("check-refs", "-r", destination)


def prepare(sources, temporary, source_files, snapshot):
    files = []
    for meta in source_files:
        path = sources / meta["url"].split("/")[-1]
        verify(path, meta["sha256"])
        if osmium("fileinfo", "-g", "header.option.osmosis_replication_timestamp", path) != snapshot:
            raise ValueError(f"Wrong source epoch for {path.name}")
        files.append(path)
    raw = files[0]
    if len(files) > 1:
        raw = temporary / "merged.osm.pbf"
        osmium("merge", *files, "-o", raw)
    roads = temporary / "roads.osm.pbf"
    osmium("tags-filter", raw, *FILTERS, "-o", roads)
    return raw, roads


def load_series(series, city=None):
    manifest = json.loads((BENCH / f"{series}.json").read_text(encoding="utf-8"))
    verify(BENCH / "cities.csv", manifest["cities_sha256"])
    with (BENCH / "cities.csv").open(encoding="utf-8", newline="") as f:
        rows = {r["city"]: r for r in csv.DictReader(f)}
    if set(manifest["cities"]) != set(rows) or (city is not None and city not in rows):
        raise ValueError("Manifest cities must match the benchmark catalog.")
    if series == "v2":
        if {r["region"] for r in manifest["cities"].values()} != set(manifest["sources"]):
            raise ValueError("Source regions must match the selected cities.")
        if not all(manifest["sources"].values()):
            raise ValueError("A source region has no input.")
    selected = {city: rows[city]} if city else rows
    for name in selected:
        verify(BENCH / "od" / f"{name}.csv", manifest["cities"][name]["od_sha256"])
    return manifest, selected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["verify", "prepare"])
    parser.add_argument("--series", choices=["v1", "v2"], required=True)
    parser.add_argument("--city", help="default: all cities")
    parser.add_argument("--data", type=Path, required=True, help="directory with city OSM PBFs, or destination for prepare")
    parser.add_argument("--sources", type=Path, help="local Geofabrik snapshots for prepare")
    parser.add_argument("--control", choices=["narrow", "wide"], help="use the alternative v2 buffer for a sensitivity check")
    args = parser.parse_args(argv)
    manifest, cities = load_series(args.series, args.city)
    if args.control and args.series != "v2":
        parser.error("Only v2 has control widths.")
    targets = {name: (r[args.control] if args.control else r) for name, r in manifest["cities"].items()}
    if args.command == "verify":
        if args.sources:
            parser.error("verify only accepts the pinned files.")
        for name in cities:
            verify(args.data / f"{name}.osm.pbf", targets[name]["pbf_sha256"])
            print(f"{name}: verified PBF and OD hashes")
        return
    if args.series != "v2" or not args.sources:
        parser.error("prepare needs --series v2 and --sources DIR")
    args.data.mkdir(parents=True, exist_ok=True)
    for region, inputs in manifest["sources"].items():
        group = [name for name in cities if manifest["cities"][name]["region"] == region]
        if not group:
            continue
        with tempfile.TemporaryDirectory(dir=args.data) as temp:
            raw, roads = prepare(args.sources, Path(temp), inputs, manifest["snapshot"])
            for name in group:
                row = manifest["cities"][name]
                core = tuple(map(float, cities[name]["bbox"].split(",")))
                bbox = bounds(core, targets[name]["halo_km"])
                candidate = Path(temp) / f"{name}.osm.pbf"
                extract(roads, candidate, bbox)
                stats = compare(inventory(raw, core), inventory(candidate, core))
                if stats != row["core"]:
                    raise ValueError(f"{name}: source inventory differs from manifest")
                # Compare exactly the same rectangle and all its approaches at every width.
                core_pbf = Path(temp) / f"{name}-core.osm.pbf"
                extract(candidate, core_pbf, cities[name]["bbox"])
                verify(core_pbf, row["core_pbf_sha256"])
                verify(candidate, targets[name]["pbf_sha256"])
                # Install only verified results, never overwrite an existing input.
                os.link(candidate, args.data / candidate.name)
                print(name, bbox, sha256(candidate), stats)


if __name__ == "__main__":
    main()
