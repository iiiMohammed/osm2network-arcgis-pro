"""Export directed OSM segment keys and audit changes without carrying over ObjectIDs.

Run with the ArcGIS Pro Python environment for export. Comparison uses the
standard library. One snapshot must represent one road source and generation.
"""
import argparse
import csv
import os
import re
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from typing import NamedTuple


class Segment(NamedTuple):
    snapshot: str
    way: int
    start: int
    end: int
    direction: str
    position: int

    @property
    def key(self):
        return ":".join(map(str, self))

    @property
    def endpoints(self):
        return self.start, self.end

    @property
    def identity(self):
        return self.way, self.start, self.end


def _integer(value):
    n = int(value)
    if isinstance(value, float) and (value != n or abs(n) >= 2**53):
        raise ValueError("Source identifier is not an exact integer")
    return n


def _validate(segment):
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", segment.snapshot)
            or segment.direction not in ("FT", "TF") or segment.position < 0
            or not all((segment.way, segment.start, segment.end))):
        raise ValueError("Invalid source key: " + segment.key)
    return segment


def directions(snapshot, rows):
    """Expand (way, first node, last node, vertex offset) into both physical directions.

    A key is independent of passability. It does not grant permission to travel.
    """
    for row in rows:
        way, first, last, pos = map(_integer, row)
        yield _validate(Segment(snapshot, way, first, last, "FT", pos))
        yield Segment(snapshot, way, last, first, "TF", pos)


@contextmanager
def _new_file(path):
    """A new CSV file, deleted again when the run fails: a part of it would look like a complete one."""
    f = open(path, "x", newline="", encoding="utf-8")
    try:
        with f:
            yield csv.writer(f)
    except BaseException:
        os.remove(path)
        raise


def export(roads, snapshot, output):
    """Export the current generation. Read actual source identifiers, never OID@.

    Streets without an OSM way, such as those that the user drew, are left out. Returns their number.
    """
    import arcpy

    fields = ["osm_id", "from_node", "to_node", "way_pos"]
    left_out = written = 0

    def known(rows):
        nonlocal left_out, written
        for row in rows:
            if row[0] is None:
                left_out += 1
                continue
            if any(value is None or value == "" for value in row):     # a gap would look like a change
                raise ValueError("A street of OSM way %d has no from_node, to_node or way_pos" % row[0])
            written += 1
            yield row

    with arcpy.da.SearchCursor(roads, fields) as cursor, _new_file(output) as writer:
        writer.writerow(Segment._fields)
        writer.writerows(directions(snapshot, known(cursor)))
        if not written:
            raise ValueError("No street has an OSM way, so there is nothing to compare")
    return left_out


def read(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        if tuple(next(reader, [])) != Segment._fields:
            raise ValueError("Expected a directed segment export")
        for snapshot, way, first, last, direction, pos in reader:
            yield _validate(Segment(snapshot, int(way), int(first), int(last), direction, int(pos)))


class _Index:
    def __init__(self, segments):
        self.exact = defaultdict(list)
        self.endpoints = defaultdict(list)
        self.outgoing = defaultdict(list)
        self.snapshot = None
        keys = {}
        positions = defaultdict(list)
        for s in segments:
            _validate(s)
            if self.snapshot is None:
                self.snapshot = s.snapshot
            if s.snapshot != self.snapshot:
                raise ValueError("Mixed snapshot identifiers")
            key = s.way, s.position, s.direction
            if key in keys:
                raise ValueError("Duplicate direction at a source position")
            keys[key] = s
            if s.direction == "FT":
                positions[s.way].append(s.position)
            self.exact[s.identity].append(s)
            self.endpoints[s.endpoints].append(s)
            self.outgoing[s.way, s.direction, s.start].append(s)
        if not keys:
            raise ValueError("Empty snapshot")
        self.order = {(way, pos): i for way, offsets in positions.items() for i, pos in enumerate(sorted(offsets))}
        for (way, pos, direction), s in keys.items():
            other = keys.get((way, pos, "TF" if direction == "FT" else "FT"))
            if other is None or s.endpoints != other.endpoints[::-1]:
                raise ValueError("Missing or inconsistent reverse direction")

    def chain(self, segment):
        """A unique ordered chain on the same source way, with no invented links."""
        node = segment.start
        seen = set()
        chain = []
        while node != segment.end:
            hops = self.outgoing.get((segment.way, segment.direction, node), ())
            if len(hops) != 1 or node in seen:
                return []
            seen.add(node)
            hop = hops[0]
            if chain:
                step = self.order[hop.way, hop.position] - self.order[hop.way, chain[-1].position]
                if step != (1 if hop.direction == "FT" else -1):
                    return []
            chain.append(hop)
            node = hop.end
        return chain if len(chain) > 1 else []


def compare(before, after):
    """Yield (status, old key, new key). All changes are review records only.

    Unique way and oriented endpoints survive vertex insertions. A split or
    merge requires a continuous chain. Repeated traversals, loops and changed
    way IDs are never resolved by proximity, order or feature ID.
    """
    old, new = _Index(before), _Index(after)
    if old.snapshot == new.snapshot:
        raise ValueError("Use different snapshot identifiers")
    used_old, used_new = set(), set()
    for identity, prior in old.exact.items():
        current = new.exact.get(identity, ())
        if not current:
            continue
        if len(prior) == len(current) == 1 and prior[0].start != prior[0].end:
            status = "matched" if prior[0].direction == current[0].direction else "reversed"
            yield status, prior[0].key, current[0].key
        else:
            for s in prior:
                yield "ambiguous", s.key, ""
            for s in current:
                yield "ambiguous", "", s.key
        used_old.update(prior)
        used_new.update(current)

    # A crossing edit can look like a split from one side and a merge from
    # the other. Reserve nothing until we have seen all competing chains.
    candidates = []
    references = Counter()
    uncertain = set()
    for src, dst, done, found, change in ((old, new, used_old, used_new, "split"),
                                          (new, old, used_new, used_old, "merged")):
        for group in src.exact.values():
            if len(group) != 1 or group[0] in done:
                continue
            s = group[0]
            path = dst.chain(s)
            if not path or any(h in found or len(dst.exact[h.identity]) != 1 for h in path):
                continue
            candidates.append((change, s, path))
            references.update([s, *path])
    for change, s, path in candidates:
        if any(references[h] > 1 for h in [s, *path]):
            uncertain.update([s, *path])
            continue
        for h in path:
            a, b = (s, h) if change == "split" else (h, s)
            used_old.add(a)
            used_new.add(b)
            yield change, a.key, b.key

    for src, dst, used, change in ((old, new, used_old, "removed"), (new, old, used_new, "added")):
        for group in src.exact.values():
            for s in group:
                if s in used:
                    continue
                ambiguous = s in uncertain or len(group) > 1 or s.start == s.end or s.endpoints in dst.endpoints
                status = "ambiguous" if ambiguous else change
                yield (status, s.key, "") if change == "removed" else (status, "", s.key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("export")
    snapshot.add_argument("roads")
    snapshot.add_argument("snapshot")
    snapshot.add_argument("output")
    diff = commands.add_parser("compare")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument("output")
    args = parser.parse_args(argv)
    if args.command == "export":
        left_out = export(args.roads, args.snapshot, args.output)
        if left_out:
            print("%d streets without an OSM way, such as streets that you drew, are not in the snapshot." % left_out,
                  file=sys.stderr)
    else:
        with _new_file(args.output) as writer:
            writer.writerow(("status", "previous", "current"))
            writer.writerows(compare(read(args.before), read(args.after)))


if __name__ == "__main__":
    main()
