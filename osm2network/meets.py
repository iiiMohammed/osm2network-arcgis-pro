"""Which streets meet in a merged network, compared with the same merge before streets were moved (see shift.py).

Moving a street must not change where cars and walkers can go. Only the finished network shows that: a street that was
moved can be joined to another one, take another junction, or be taken for a way that OSM has. numpy only, no ArcGIS.
"""
from collections import Counter, defaultdict
import heapq
import math

import numpy as np

from . import rules

AGAIN_M = 50.0          # the same two streets that meet at most this far away meet at the same place
AROUND_M = 30.0         # a junction makes no difference when the way round is this short
LENGTH_M = 50.0         # more than the ends of a street slide (shift.FAR_M each): it was cut or left out


class Network(object):
    """A merged network: ways [(id, tags, refs)], in which new ways have ids below 0, and lines, the user's line of each.

    lat: the latitude for the metres, the same for networks that are compared.
    """

    def __init__(self, ways, ids, lons, lats, lines, is_car, lat):
        self.ids, self.lons, self.lats = np.asarray(ids), np.asarray(lons), np.asarray(lats)
        self.ky = 110574.0
        self.kx = 111320.0 * math.cos(math.radians(lat))
        flat = np.concatenate([np.asarray(refs, np.int64) for _, _, refs in ways] + [np.zeros(0, np.int64)])
        k = np.minimum(np.searchsorted(self.ids, flat), len(self.ids) - 1)
        missing = set(flat[self.ids[k] != flat].tolist())       # at the edge of an extract
        if missing:
            ways = [(w, tags, [r for r in refs if r not in missing]) for w, tags, refs in ways]
        number = iter(lines)
        # the user's line n is the street -1 - n, whatever its number of ways
        self.ways = [(-1 - next(number) if w < 0 else w, tags, refs) for w, tags, refs in ways if w < 0 or "highway" in tags]
        self.ways = [way for way in self.ways if way[2]]
        self.cars = {w for w, tags, _ in self.ways if is_car(tags)}
        streets, self.length, self.ends = defaultdict(set), defaultdict(float), defaultdict(Counter)
        for w, _, refs in self.ways:
            if w < 0:
                for r in refs:
                    streets[r].add(w)
                p = self.places(refs)
                self.ends[w].update((refs[0], refs[-1]))
                self.length[w] += float(np.hypot(*np.diff(p, axis=0).T).sum())
        for w, _, refs in self.ways:
            if w >= 0:
                for r in refs:
                    if r in streets:
                        streets[r].add(w)
        nodes = [r for r, at in streets.items() if len(at) > 1]
        self.pairs = defaultdict(list)      # two streets -> the places where they meet
        for r, p in zip(nodes, self.places(nodes).tolist()):
            at = sorted(streets[r])
            for i, a in enumerate(at):
                if a < 0:
                    for b in at[i + 1:]:
                        self.pairs[a, b].append(p)

    def places(self, refs):
        k = np.searchsorted(self.ids, np.asarray(refs, np.int64))
        return np.column_stack([self.lons[k] * self.kx, self.lats[k] * self.ky])

    def around(self, wanted):
        """For each (street, street, place): is there a short way between the two around there, in both directions?"""
        cells = {(math.floor(p[0] / 100) + i, math.floor(p[1] / 100) + j)
                 for _, _, p in wanted for i in (-1, 0, 1) for j in (-1, 0, 1)}
        at, graph, nodes = {}, [defaultdict(list) for _ in range(3)], defaultdict(set)
        for w, tags, refs in self.ways if wanted else ():
            p = self.places(refs)
            low, high = np.floor(p.min(0) / 100).astype(int).tolist(), np.floor(p.max(0) / 100).astype(int).tolist()
            if (high[0] - low[0] + 1) * (high[1] - low[1] + 1) < 50 and not any(
                    (i, j) in cells for i in range(low[0], high[0] + 1) for j in range(low[1], high[1] + 1)):
                continue
            inside = [(math.floor(x / 100), math.floor(y / 100)) in cells for x, y in p.tolist()]
            flow = rules.oneway(tags) if w in self.cars else "B"
            for r, x, near in zip(refs, p.tolist(), inside):
                if near:
                    at[r] = x
                    nodes[w].add(r)
            for a, b, x, y, i, j in zip(refs, refs[1:], p.tolist(), p[1:].tolist(), inside, inside[1:]):
                if i or j:
                    d = math.dist(x, y)
                    graph[2][a].append((b, d))
                    graph[2][b].append((a, d))
                    if w in self.cars:
                        for one, two, against in ((a, b, "TF"), (b, a, "FT")):
                            if flow != against:
                                graph[0][one].append((two, d))
                                graph[1][two].append((one, d))
        out = []
        for a, b, p in wanted:
            start = min(((math.dist(at[r], p), r) for r in nodes[a]), default=None)
            use = graph[:2] if a in self.cars and b in self.cars else graph[2:]
            out.append(start is not None and all(_reaches(g, start, nodes[b]) for g in use))
        return out


    def cuts(self, w):
        """How many ends a user's line has in the network: more than two when a part in the middle is missing."""
        return sum(n % 2 for n in self.ends[w].values()) if w in self.ends else 0


def _reaches(graph, start, goals):
    """Is one of the goals at most AROUND_M from the start (metres already used, node)?"""
    heap, seen = [start], set()
    while heap:
        far, r = heapq.heappop(heap)
        if far > AROUND_M:
            return False
        if r in goals:
            return True
        if r not in seen:
            seen.add(r)
            for to, d in graph.get(r, ()):
                heapq.heappush(heap, (far + d, to))
    return False


def changed(before, after):
    """What the move changed: [(streets, place in metres)], a junction lost or made, or a street cut or left out."""
    out = []
    for old, new in ((before, after), (after, before)):
        gone = [(a, b, p) for (a, b), places in old.pairs.items() for p in places
                if min((math.dist(p, q) for q in new.pairs.get((a, b), ())), default=math.inf) > AGAIN_M]
        out += [((a, b), p) for (a, b, p), fine in zip(gone, new.around(gone)) if not fine]
    for w in sorted(set(before.length) | set(after.length)):
        if abs(before.length.get(w, 0.0) - after.length.get(w, 0.0)) > LENGTH_M or after.cuts(w) > before.cuts(w) > 0:
            out.append(((w,), None))
    return out
