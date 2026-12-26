"""Find the street that a loose end was meant to reach, and decide whether it is safe to join the two.

A loose end is extended straight ahead to the first street in its way, the idea of extend_lines in
neatnet. The first thing met is the only target, so a join never crosses another street, a median or
a carriageway. Whether the join is made or only proposed depends on what the network needs:

  a street that no car can reach   must be joined somewhere, or it could not be used (as in the
                                   floating and sink island checks of Atlas Checks)
  a one-way street                 cannot stop at a dead end: cars would never get out, or in
  any other loose end              may be a real dead end, so the join is only proposed

See NOTICE for the two projects. The code here is our own. numpy only, no ArcGIS dependency.
"""
import heapq
import math
from collections import defaultdict

import numpy as np

LOOK_BACK = 12.0        # metres of the line that give the direction of its end
FACING = 20.0           # degrees: two loose ends that point at each other are one street
GRAZE = 30.0            # degrees: a street met at a smaller angle runs beside the end, not across it
NODE_M = 3.0            # a junction this close to the place that is met is used instead of a new one
AROUND_M = 150.0        # a car that gets to the target within this distance already has its way there


class Gap(object):
    """One loose end and the place that it points at.

    way, end: position in the list of ways and 0 or -1. target: (way, segment, position 0..1 on it).
    kind: "street" (meets it), "end" (another loose end that points back), or None with why not.
    """
    __slots__ = ("node", "way", "end", "point", "gap", "kind", "target", "place", "angle", "around", "path", "why")

    def __init__(self, node, way, end, point):
        self.node, self.way, self.end, self.point = node, way, end, point
        self.gap = self.angle = self.around = self.target = self.place = self.kind = self.why = None
        self.path = False


def heading(points):
    """Unit vector of the last LOOK_BACK metres of a line, towards its last point."""
    left, k = LOOK_BACK, len(points) - 1
    last = points[k]
    while k > 0:
        step = float(np.hypot(*(points[k] - points[k - 1])))
        if step >= left or k == 1:
            start = points[k] + (points[k - 1] - points[k]) * min(1.0, left / max(step, 1e-9))
            d = last - start
            return d / max(float(np.hypot(*d)), 1e-9)
        left -= step
        k -= 1
    return np.zeros(2)


def _near(ways, at, spots, reach, look):
    """Segments (x1, y1, x2, y2, way, position) of the ways to look at within reach of one of the spots."""
    size = 2 * reach
    cells = {(math.floor(x / size) + i, math.floor(y / size) + j) for x, y in spots for i in (-1, 0, 1) for j in (-1, 0, 1)}
    rows, own = [], []
    for w in look:
        _, tags, refs = ways[w]
        if "highway" not in tags:
            continue
        pts = [at(r) for r in refs]
        for k, (a, b) in enumerate(zip(pts, pts[1:])):
            if a is None or b is None:
                continue
            steps = int(max(abs(a[0] - b[0]), abs(a[1] - b[1])) // size) + 1
            if any((math.floor((a[0] + (b[0] - a[0]) * i / steps) / size),
                    math.floor((a[1] + (b[1] - a[1]) * i / steps) / size)) in cells for i in range(steps + 1)):
                rows.append((a[0], a[1], b[0], b[1]))
                own.append((w, k))
    return np.array(rows).reshape(-1, 4), np.array(own, int).reshape(-1, 2)


def _within(graph, start, goals, limit):
    """Shortest distance over the network from start to one of the goals, or None when it is over the limit."""
    dist, heap = {start: 0.0}, [(0.0, start)]
    while heap:
        c, u = heapq.heappop(heap)
        if u in goals:
            return c
        if c > dist[u]:
            continue
        for v, w in graph.get(u, ()):
            if c + w <= limit and c + w < dist.get(v, 1e18):
                dist[v] = c + w
                heapq.heappush(heap, (c + w, v))
    return None


def find(ways, at, ends, reach, is_car, is_closed, is_open=None, look=None):
    """Look straight ahead from every loose end.

    ways: [(id, tags, refs)]; at(ref): (x, y) in metres or None; ends: [(way, 0 or -1)] to look at;
    is_car(tags): it is a street; is_closed(tags): never join it (bridge, tunnel, motorway);
    is_open(tags): a car may drive there, for the way round. None: every street.
    look: the positions of all ways that come within AROUND_M or 4 times reach of an end, to save time. None: all ways.
    Returns a Gap for every end with something in its way within reach.
    """
    if not ends:
        return []
    look = range(len(ways)) if look is None else look
    line = {}
    for w, end in ends:
        pts = [np.array(at(r), float) for r in ways[w][2]]
        line[w, end] = pts if end == -1 else pts[::-1]
    spots = [line[e][-1] for e in ends]
    segs, own = _near(ways, at, spots, reach, look)
    size, cells = 2 * reach, defaultdict(list)
    for k, (x1, y1, x2, y2) in enumerate(segs.tolist()):
        steps = int(max(abs(x1 - x2), abs(y1 - y2)) // size) + 1
        for c in {(math.floor((x1 + (x2 - x1) * i / steps) / size), math.floor((y1 + (y2 - y1) * i / steps) / size))
                  for i in range(steps + 1)}:
            cells[c].append(k)
    car = np.array([is_car(ways[w][1]) for w in own[:, 0].tolist()], bool)
    closed = np.array([is_closed(ways[w][1]) for w in own[:, 0].tolist()], bool)
    graph = defaultdict(list)       # without directions: a loop is a loop
    uses = defaultdict(int)
    for w in look:
        _, tags, refs = ways[w]
        if is_car(tags):
            for a, b in zip(refs, refs[1:]):
                p, q = at(a), at(b)
                if p is not None and q is not None:
                    d = math.hypot(p[0] - q[0], p[1] - q[1])
                    if is_open is None or is_open(tags):
                        graph[a].append((b, d))
                        graph[b].append((a, d))
                    uses[a] += 1
                    uses[b] += 1
    out = []
    for w, end in ends:
        pts = line[w, end]
        p, u = pts[-1], heading(pts)
        node = ways[w][2][end]
        i, j = math.floor(p[0] / size), math.floor(p[1] / size)
        c = np.array(sorted({k for a in (-1, 0, 1) for b in (-1, 0, 1) for k in cells.get((i + a, j + b), ())}), int)
        if not len(c):
            continue
        a, d = segs[c, :2], segs[c, 2:] - segs[c, :2]
        ln = np.maximum(np.hypot(*d.T), 1e-9)
        gap = Gap(node, w, end, p)
        # another loose end ahead that points back at this one
        best = None
        for k in np.flatnonzero(car[c]).tolist():
            g = int(c[k])
            refs = ways[own[g, 0]][2]
            for r, inner, q in ((refs[own[g, 1]], refs[own[g, 1] + 1], segs[g, :2]),
                                (refs[own[g, 1] + 1], refs[own[g, 1]], segs[g, 2:])):
                if uses[r] != 1 or r == node:
                    continue
                v = q - p
                far = float(np.hypot(*v))
                if far > reach or (best and far >= best[0]):
                    continue
                other = q - np.array(at(inner), float)
                other = other / max(float(np.hypot(*other)), 1e-9)
                limit = math.cos(math.radians(FACING))
                if (far < 1.0 or v @ u >= limit * far) and -(other @ u) >= limit:
                    best = (far, g, r, q, float(np.degrees(np.arccos(np.clip(-(other @ u), -1, 1)))))
        # the first street straight ahead
        den = u[0] * d[:, 1] - u[1] * d[:, 0]
        v = a - p
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (v[:, 0] * d[:, 1] - v[:, 1] * d[:, 0]) / den
            s = (v[:, 0] * u[1] - v[:, 1] * u[0]) / den
        hit = (den != 0) & (t > 0.01) & (t <= reach) & (s >= 0) & (s <= 1)
        ahead = np.flatnonzero(hit & car[c])
        k = int(ahead[t[ahead].argmin()]) if len(ahead) else None
        if best:        # an end just behind a street: the link would cross that street
            way, a1, a2 = best[3] - p, a - p, a + d - p
            s1, s2 = (way[0] * v[:, 1] - way[1] * v[:, 0] for v in (a1, a2))
            e1, e2 = (d[:, 0] * v[:, 1] - d[:, 1] * v[:, 0] for v in (a1, a1 - way))
            other = (own[c, 0] != own[best[1], 0]) & (own[c, 0] != w)
            if (car[c] & other & (s1 * s2 < 0) & (e1 * e2 < 0)).any():
                best = None
        if best and (k is None or best[0] <= t[k] + 1.0):
            gap.gap, g, r, gap.place, gap.angle = best
            gap.kind = "end"
            gap.target = int(own[g, 0]), int(own[g, 1]), 0.0 if ways[own[g, 0]][2][own[g, 1]] == r else 1.0
        elif k is not None:
            g = int(c[k])
            gap.gap, gap.place = float(t[k]), p + u * float(t[k])
            gap.angle = float(np.degrees(np.arcsin(min(1.0, abs(den[k]) / ln[k]))))
            gap.kind = "street"
            gap.target = int(own[g, 0]), int(own[g, 1]), float(s[k])
        else:
            continue
        gap.path = bool((hit & ~car[c] & (t < gap.gap)).any())
        refs = ways[gap.target[0]][2]
        goals = {refs[gap.target[1]], refs[gap.target[1] + 1]}
        if closed[g]:
            gap.why = "closed"
        elif gap.kind == "street" and gap.angle < GRAZE:
            gap.why = "beside"
        else:
            gap.around = _within(graph, node, goals, AROUND_M)
            if gap.around is not None:
                gap.why = "around"
        out.append(gap)
    return out
