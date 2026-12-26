"""Merge a user's own street lines into OSM ways before the network is built.

The merge works on ways and nodes, not on finished edges. OSM ways keep their ids, so
turn restrictions, barriers and signals still apply; every later step (splitting, speeds,
largest connected network) then treats a user street like any other street. User ways and
the nodes made here get negative ids.

A user line is compared with OSM piece by piece:
  same street  -> OSM geometry is kept, the user's names and speed limit replace OSM's
  closed       -> OSM has only a way for walking or cycling there: nothing is added, the place is listed
  new street   -> the piece is added and connected to OSM
Nothing in OSM is deleted. numpy only, no ArcGIS dependency.
"""
import heapq
import math
import re
from collections import Counter, defaultdict

import numpy as np

from . import confidence, edges as E, gaps, meets as _meets, obstacles as _obstacles, osmwrite, parcels as _parcels
from . import pathmatch, rules, shift

CAR = set(rules.OSRM_SPEEDS)
MAJOR = {"motorway", "trunk", "primary"}
SIDE_M = 8.0        # the known part of a street ends this close to the side of the divided road that it meets
SHARP = 30.0        # degrees: a turn this sharp that the user did not draw is a fault of the merge
NO_NEW_JUNCTION = {"motorway", "motorway_link", "trunk"}   # never open a new junction on these
TAKEN = ("name", "name:ar", "name:en", "maxspeed", rules.SPEED_TAG)   # user values that replace OSM's on a known street
CELL = 30.0
PAIRS = 1000000      # points with segments compared at once
SQUARES = 20000      # squares of the index looked up at once
# what to look at first: 1 routes may be wrong, 2 the two sources disagree, 3 for information
PRIORITY = {"new streets not connected": 1, "end not connected": 1, "near miss": 1, "joined in your data, not in OSM": 1,
            "OSM street ends near your street": 1, "passes over or under": 3, "class differs": 3,
            "ends in the median, joined to one side": 3, "crosses a highway, not joined": 3,
            "read as the centreline of a divided road": 3}
BIG = {"motorway", "trunk", "primary", "secondary"}
LOCAL = {"residential", "living_street", "service", "unclassified"}
WAY_TAGS = ("bridge", "tunnel", "layer", "footway", "path")    # what merge() reads besides rules.TAGS
WALKED = {"footway", "cycleway", "path", "steps", "bridleway"}
MOVED_M = 1.0               # a street that shift.py moves farther than this is a review point
MOVE_TURNS = 8              # merges at most to find the streets whose move changes no junction
ONTO_M = 10.0               # a street does not move onto this much more of an OSM street
PASSAGE_EDGE_M = 50.0       # parcels for walking are looked for up to this far around the streets
OVERHANG = 3.0   # metres a point may lie past the end of a segment and still be beside it


class Options(object):
    match_m = None      # a user street this close and parallel to an OSM street is the same street;
    #                     None: measured from the data (see _spread), 6 to 15 m
    divided_m = 25.0    # one user line between the two sides of a divided OSM road, up to this far
    divided_major_m = 35.0      # the same for motorways, trunk and primary roads
    angle = 30.0        # degrees
    noise_m = 25.0      # a shorter difference beside a parallel OSM street is drawing noise
    walked_m = 2.5      # a street this close along a pedestrian street is that street
    closed_m = 30.0     # a shorter part of a line is not closed to cars because of a way right there
    min_new_m = 8.0     # a shorter piece is never added on its own
    step_m = 5.0        # sampling along lines
    snap_m = 3.0        # a loose user line end this close to OSM is connected
    landing_m = 15.0    # the end of a footbridge or crossing joins the nearest walkable way up to this far
    path_m = 5.0        # the same for the loose end of any other path
    report_m = 25.0     # a loose end this close is reported as a possible missing link
    join_m = 10.0       # a loose end that points at a street this close can be joined to it: "needed" joins it
    join = "needed"     # only where the network needs it (see gaps.py), "all" always, "none" never
    weld_m = 0.5        # user vertices this close are one junction
    links = None        # True: add short links the user's data has and OSM lacks; False: only suggest them;
    #                     None: add them when the layer is drawn accurately (3 deviations within 6 m)
    whole = True        # match a line as one path where it could follow more than one street
    paths = True        # a roughly drawn street is the same if OSM has the same path beside it
    sure = 0.5          # a match less likely than this gives OSM neither a name nor a speed and is reported
    names = "user"      # "user": the user's names replace OSM's; "osm": they only fill empty ones
    bend = True         # then remove an offset that changes slowly over the layer (rubbersheeting)
    shift = False       # move new streets that overlap building plots or sidewalks into the free strip (see shift.py)
    align = True        # remove a constant shift of the whole user layer first

    def __init__(self, **kw):
        for k, v in kw.items():
            if not hasattr(type(self), k):
                raise TypeError("unknown option " + k)
            setattr(self, k, v)


class _Index(object):
    """Grid index of line segments (x1, y1, x2, y2) in metres."""

    def __init__(self, segs):
        self.s = segs
        lo = np.floor(np.minimum(segs[:, :2], segs[:, 2:]) / CELL).astype(np.int64)
        hi = np.floor(np.maximum(segs[:, :2], segs[:, 2:]) / CELL).astype(np.int64)
        size = hi - lo + 1
        far = size.max(1) > 4
        many = np.where(far, 0, size[:, 0] * size[:, 1])
        g = np.repeat(np.arange(len(segs)), many)
        k = np.arange(len(g)) - np.repeat(np.cumsum(many) - many, many)
        i, j = lo[g, 0] + k // size[g, 1], lo[g, 1] + k % size[g, 1]
        # a long diagonal: walk along it instead of filling its box
        long = np.flatnonzero(far)
        m = 2 * size[long].max(1) - 1
        which, n = np.repeat(long, m + 1), np.repeat(m, m + 1)
        k = np.arange(len(which)) - np.repeat(np.cumsum(m + 1) - (m + 1), m + 1)
        p, q = (((segs[which, c] + (segs[which, c + 2] - segs[which, c]) * k / n) // CELL).astype(np.int64) for c in (0, 1))
        new = np.flatnonzero(np.r_[True, (which[1:] != which[:-1]) | (p[1:] != p[:-1]) | (q[1:] != q[:-1])][:len(which)])
        beside = np.arange(-1, 2)
        g = np.r_[g, np.repeat(which[new], 9)]
        i = np.r_[i, (p[new, None] + np.repeat(beside, 3)).ravel()]
        j = np.r_[j, (q[new, None] + np.tile(beside, 3)).ravel()]
        # the segments of all squares in one row, and where each square starts in it
        self.low = np.array([i.min(), j.min()]) if len(g) else np.zeros(2, np.int64)
        self.wide = int(j.max()) - int(self.low[1]) + 1 if len(g) else 1
        code = (i - self.low[0]) * self.wide + j - self.low[1]
        order = np.lexsort((g, code))
        code, g = code[order], g[order]
        once = np.flatnonzero(np.r_[True, (code[1:] != code[:-1]) | (g[1:] != g[:-1])]) if len(g) else order
        code, self.row = code[once], g[once].astype(int)
        begin = np.flatnonzero(np.r_[True, code[1:] != code[:-1]]) if len(code) else np.zeros(0, int)
        self.code, self.begin = code[begin], np.r_[begin, len(code)]
        ij = np.column_stack([self.code // self.wide, self.code % self.wide]) + self.low
        ends = self.begin.tolist()
        self.cells = {(i, j): self.row[a:b] for (i, j), a, b in zip(ij.tolist(), ends, ends[1:])}
        self.near = {}
        d = segs[:, 2:] - segs[:, :2]
        self.len = np.hypot(d[:, 0], d[:, 1])
        self.dir = d / np.maximum(self.len, 1e-9)[:, None]

    def offset(self, pts, seg):
        """Distance of each point from the line through its segment."""
        d = pts - self.s[seg, :2]
        return np.abs(d[:, 0] * self.dir[seg, 1] - d[:, 1] * self.dir[seg, 0])

    def around(self, i, j, r=1):
        hit = self.near.get((i, j, r))
        if hit is None:
            hit = self.near[(i, j, r)] = self._around(i, j, r)
        return hit

    def _around(self, i, j, r):
        got = [self.cells[c] for c in ((i + a, j + b) for a in range(-r, r + 1) for b in range(-r, r + 1))
               if c in self.cells]
        return np.unique(np.concatenate(got)) if got else np.empty(0, int)

    def _around_all(self, squares, r):
        """around() of many squares [(i, j)]: those not asked before are looked up together."""
        new = [c for c in squares if (*c, r) not in self.near]
        for lo in range(0, len(new) if len(new) > 8 else 0, SQUARES):
            part = np.array(new[lo:lo + SQUARES], np.int64) - self.low
            step = np.arange(-r, r + 1)
            i, j = part[:, :1] + np.repeat(step, len(step)), part[:, 1:] + np.tile(step, len(step))
            code = np.where((j >= 0) & (j < self.wide), i * self.wide + j, -1)
            at = np.minimum(np.searchsorted(self.code, code), max(len(self.code) - 1, 0))
            square, side = np.nonzero(self.code[at] == code if len(self.code) else np.zeros(code.shape, bool))
            at = at[square, side]
            many = self.begin[at + 1] - self.begin[at]
            row = np.arange(int(many.sum())) + np.repeat(self.begin[at] - (np.cumsum(many) - many), many)
            # a segment lies in several squares: each once, in order
            key = np.unique(np.repeat(square, many).astype(np.int64) * len(self.s) + self.row[row])
            ends = np.searchsorted(key, np.arange(len(part) + 1, dtype=np.int64) * len(self.s)).tolist()
            hit = (key % max(len(self.s), 1)).astype(int)
            for (i, j), a, b in zip(new[lo:lo + SQUARES], ends, ends[1:]):
                self.near[i, j, r] = hit[a:b]
        return [self.around(i, j, r) for i, j in squares]

    def pairs(self, pts, r=1, ok=None):
        """Every point with every segment (of those that are ok) in the squares around it, up to about PAIRS pairs at a time.

        Yields (points, segments): the pairs of one point stand together, its segments in order.
        """
        n = len(pts)
        if not n:
            return
        at = np.floor(pts / CELL).astype(np.int64)
        order = np.argsort(at[:, 0] * (1 << 32) + at[:, 1], kind="stable")
        at = at[order]
        first = np.flatnonzero(np.r_[True, (at[1:] != at[:-1]).any(1)])
        cands = self._around_all(list(map(tuple, at[first].tolist())), r)
        sizes, every = np.array([len(c) for c in cands], np.int64), np.concatenate(cands)
        if ok is not None:
            square = np.repeat(np.arange(len(cands)), sizes)[ok[every]]
            sizes, every = np.bincount(square, minlength=len(cands)), every[ok[every]]
        start = np.cumsum(sizes) - sizes
        total, lo = np.cumsum(sizes * np.diff(np.r_[first, n])), 0
        while lo < len(first):      # whole squares, to bound the memory
            hi = max(lo + 1, int(np.searchsorted(total, (total[lo - 1] if lo else 0) + PAIRS, "right")))
            ks = order[first[lo]:first[hi] if hi < len(first) else n]
            square = np.repeat(np.arange(hi - lo), np.diff(np.r_[first[lo:hi], first[lo] + len(ks)]))
            many = sizes[lo:hi][square]
            row = np.arange(int(many.sum())) + np.repeat(start[lo:hi][square] - (np.cumsum(many) - many), many)
            if len(row):
                yield np.repeat(ks, many), every[row]
            lo = hi

    def nearest(self, pts, maxd, dirs=None, angle=30.0, ok=None):
        """Per point: (segment or -1, distance, position 0..1 along it)."""
        n = len(pts)
        seg, dist, pos = np.full(n, -1), np.full(n, np.inf), np.zeros(n)
        if not n:
            return seg, dist, pos
        cos = math.cos(math.radians(angle))
        for k, g in self.pairs(pts, int(math.ceil(maxd / CELL)), ok):
            self._nearest(pts, maxd, dirs, cos, k, g, seg, dist, pos)
        return seg, dist, pos

    def _nearest(self, pts, maxd, dirs, cos, k, g, seg, dist, pos):
        """nearest() of the points k, from their pairs with the segments g."""
        def only(keep, *arrays):
            keep = np.flatnonzero(keep)
            return [x[keep] for x in arrays]

        ux, uy = self.dir[g, 0], self.dir[g, 1]
        if dirs is not None:
            g, k, ux, uy = only(np.abs(dirs[k, 0] * ux + dirs[k, 1] * uy) >= cos, g, k, ux, uy)
        dx, dy = pts[k, 0] - self.s[g, 0], pts[k, 1] - self.s[g, 1]
        along = dx * ux + dy * uy
        t = np.minimum(np.maximum(along, 0), self.len[g])
        dx, dy = dx - ux * t, dy - uy * t
        d = dx * dx + dy * dy
        near = d <= (maxd + 0.001) ** 2
        if dirs is not None:   # beside the segment, not past its end: that would hide a gap
            near &= np.abs(along - t) <= OVERHANG
        g, k, t, dx, dy, d = only(near, g, k, t, dx, dy, d)
        if not len(k):
            return
        # the nearest segment of each point, the first one of equals; hypot is slow, so only for the closest
        first = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
        least = np.repeat(np.minimum.reduceat(d, first), np.diff(np.r_[first, len(k)]))
        g, k, t, dx, dy = only(d <= least * (1 + 1e-9) + 1e-18, g, k, t, dx, dy)
        d = np.hypot(dx, dy)
        order = np.lexsort((d, k))      # stable
        best = order[np.r_[True, k[order][1:] != k[order][:-1]]]
        best = best[d[best] <= maxd]
        k, g = k[best], g[best]
        seg[k], dist[k] = g, d[best]
        pos[k] = t[best] / np.maximum(self.len[g], 1e-9)


def norm_name(s):
    """Spelling-neutral street name: Arabic letter variants, marks and generic words removed."""
    s = re.sub(r"[\u064b-\u0652\u0640]", "", (s or "").lower())
    s = re.sub("[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(w for w in s.split() if w not in {"شارع", "طريق", "street", "st", "road", "rd"})


def _sample(xy, step):
    d = np.hypot(*np.diff(xy, axis=0).T)
    cum = np.concatenate([[0], np.cumsum(d)])
    n = max(1, int(round(cum[-1] / step)))
    at = (np.arange(n) + 0.5) * cum[-1] / n

    def place(at):
        return np.column_stack([np.interp(at, cum, xy[:, 0]), np.interp(at, cum, xy[:, 1])])

    # direction over 15 m, so short noisy segments do not turn it
    u = place(np.minimum(at + 7.5, cum[-1])) - place(np.maximum(at - 7.5, 0))
    return at, place(at), u / np.maximum(np.hypot(*u.T), 1e-9)[:, None], cum


def _samples(lines, step):
    """_sample() of many lines at once, with exactly the same numbers."""
    if not lines:
        return []
    size = np.array([len(q) for q in lines], np.int64)
    xy, end = np.concatenate(lines), np.cumsum(size)
    begin = end - size
    d = np.hypot(*np.diff(xy, axis=0).T)
    cum = np.zeros(len(xy))
    for a, b in zip(begin.tolist(), end.tolist()):
        np.cumsum(d[a:b - 1], out=cum[a + 1:b])
    long = cum[end - 1]
    many = np.array([max(1, int(round(v / step))) for v in long.tolist()], np.int64)
    stop = np.cumsum(many)
    line = np.repeat(np.arange(len(lines)), many)
    at = (np.arange(len(line)) - (stop - many)[line] + 0.5) * long[line] / many[line]
    base = np.cumsum(long + 10.0) - long        # the lines one after the other, to find all positions in one search
    knots, first, last = cum + np.repeat(base, size), begin[line], end[line] - 1

    def place(at):
        k = np.clip(np.searchsorted(knots, at + base[line], "right") - 1, first, last)
        while True:     # base costs the last digits: step to the vertex just before the position
            down, up = cum[k] > at, (k < last) & (cum[np.minimum(k + 1, last)] <= at)
            if not (down | up).any():
                break
            k += up.astype(np.int64) - down
        e = np.minimum(k + 1, last)
        with np.errstate(divide="ignore", invalid="ignore"):
            part = (xy[e] - xy[k]) / (cum[e] - cum[k])[:, None] * (at - cum[k])[:, None] + xy[k]
        return np.where(((k == last) | (cum[k] == at))[:, None], xy[k], part)

    u = place(np.minimum(at + 7.5, long[line])) - place(np.maximum(at - 7.5, 0))
    s, u = place(at), u / np.maximum(np.hypot(*u.T), 1e-9)[:, None]
    return [(at[a:b], s[a:b], u[a:b], cum[c:e]) for a, b, c, e in
            zip((stop - many).tolist(), stop.tolist(), begin.tolist(), end.tolist())]


def _runs(flags):
    out, a = [], 0
    for i in range(1, len(flags) + 1):
        if i == len(flags) or flags[i] != flags[a]:
            out.append([a, i, flags[a]])
            a = i
    return out


def _smooth(flags, length, min_m):
    """Flip runs shorter than min_m, shortest first."""
    flags = list(flags)
    w = length / len(flags)
    while True:
        runs = _runs(flags)
        if len(runs) == 1:
            return runs
        a, b, v = min(runs, key=lambda r: r[1] - r[0])
        if (b - a) * w >= min_m:
            return runs
        flags[a:b] = [not v] * (b - a)


def _shift(samples, dirs, index, opt, ok):
    """Constant offset (dx, dy) of the user layer, from offsets across matched streets."""
    total = np.zeros(2)
    for _ in range(3):
        seg, dist, pos = index.nearest(samples + total, 15.0, dirs, opt.angle, ok)
        m = (seg >= 0)
        if m.sum() < 50:
            return np.zeros(2)
        u = index.dir[seg[m]]
        nrm = np.column_stack([-u[:, 1], u[:, 0]])
        r = ((index.s[seg[m], :2] - samples[m] - total) * nrm).sum(1)
        keep = np.abs(r - np.median(r)) < 15.0
        w = 1.0 / np.maximum(1.0, np.abs(r[keep]))   # damp wrong matches
        a = nrm[keep]
        g = (a * w[:, None]).T @ a
        if np.linalg.cond(g) > 50:   # all streets parallel: the shift is not determined
            return np.zeros(2)
        step = np.linalg.solve(g, (a * w[:, None]).T @ r[keep])
        total += step
        if np.hypot(*step) < 0.05:
            break
    return total


def _local_shift(samples, dirs, line, index, opt, ok):
    """Offsets of the user layer that change slowly from place to place, as a function of position.

    Old surveys and traced maps are often bent by some metres. This is the idea of rubbersheeting:
    every grid point takes the offset that fits the matched streets around it best, near ones first,
    and stays at zero where nothing matches. It is fitted on half of the lines first and used only
    when the other half comes clearly closer to OSM as well; otherwise the result is None.
    """
    def distance(at, use):
        seg, dist, _ = index.nearest(samples[use] + (at(samples[use]) if at else 0), 15.0, dirs[use], 20.0, ok)
        d = dist[(seg >= 0)]
        return (float(np.median(d)), float(np.percentile(d, 80))) if len(d) >= 100 else (0.0, 0.0)

    half = line % 2 == 0
    before = distance(None, ~half)
    if before[0] < 0.7 or not half.any():
        return None
    after = distance(_fit_bend(samples[half], dirs[half], index, ok), ~half)
    if after[0] > 0.7 * before[0] or after[1] > 0.85 * before[1]:
        return None
    return _fit_bend(samples, dirs, index, ok)


def _fit_bend(samples, dirs, index, ok):
    """Offset field on an 80 m grid, by weighted least squares over the offsets across the streets."""
    grid, reach = 80.0, 2                      # weights fall off over about 100 m
    lo = np.floor(samples.min(0) / grid) - reach - 1
    shape = (np.ceil(samples.max(0) / grid) - lo).astype(int) + reach + 2
    field = np.zeros((shape[0] * shape[1], 2))

    def at(p):
        q = p / grid - lo
        i = np.clip(np.floor(q).astype(int), 0, shape - 2)
        f = np.clip(q - i, 0, 1)
        k = i[:, 0] * shape[1] + i[:, 1]
        return (field[k] * ((1 - f[:, 0]) * (1 - f[:, 1]))[:, None] + field[k + 1] * ((1 - f[:, 0]) * f[:, 1])[:, None]
                + field[k + shape[1]] * (f[:, 0] * (1 - f[:, 1]))[:, None]
                + field[k + shape[1] + 1] * (f[:, 0] * f[:, 1])[:, None])

    for _ in range(4):
        moved = samples + at(samples)
        seg, _, _ = index.nearest(moved, 15.0, dirs, 20.0, ok)
        m = (seg >= 0)
        if not m.any():
            break           # nothing to fit, and the next round would look at the same places
        v = index.dir[seg[m]]
        nrm = np.column_stack([-v[:, 1], v[:, 0]])
        r = ((index.s[seg[m], :2] - moved[m]) * nrm).sum(1)
        w = 1.0 / np.maximum(1.0, np.abs(r))
        cell = np.floor(samples[m] / grid - lo + 0.5).astype(int)
        across = nrm[:, 0] ** 2, nrm[:, 0] * nrm[:, 1], nrm[:, 1] ** 2, nrm[:, 0] * r, nrm[:, 1] * r
        # only the grid points near a sample: the towns of a region have much empty land between them
        steps = range(-reach, reach + 1)
        middle, which = np.unique(cell[:, 0] * shape[1] + cell[:, 1], return_inverse=True)
        near = np.concatenate([middle + i * shape[1] + j for i in steps for j in steps])
        used = np.unique(near)
        places = iter(np.searchsorted(used, near).reshape(-1, len(middle)))
        # one pair of arrays for all sums: making new ones takes longer than adding
        sums, k, v = np.zeros((5, len(used))), np.r_[np.arange(len(used)), which.ravel()], np.zeros(len(used) + len(cell))
        dx2, dy2 = ([((cell[:, c] + i + lo[c]) * grid - samples[m, c]) ** 2 for i in steps] for c in (0, 1))
        for i in steps:
            for j in steps:
                g = w * np.exp(-(dx2[i + reach] + dy2[j + reach]) / (2 * 80.0 ** 2))
                k[len(used):] = next(places)[which.ravel()]
                for to, val in zip(sums, across):
                    v[:len(used)] = to          # the sums so far first: bincount adds in this order
                    np.multiply(g, val, out=v[len(used):])
                    to[:] = np.bincount(k, v, len(used))
        a11, a12, a22, b1, b2 = sums
        a11, a22 = a11 + 2.0, a22 + 2.0        # too few streets, or all parallel: hardly any move
        det = a11 * a22 - a12 ** 2
        field[used] += np.column_stack([(a22 * b1 - a12 * b2) / det, (a11 * b2 - a12 * b1) / det])
    size = np.hypot(*field.T)
    field *= np.minimum(1.0, 10.0 / np.maximum(size, 1e-9))[:, None]
    return at


def _spread(samples, dirs, index, ok):
    """How far the user's streets lie from OSM's: (3 robust standard deviations, 90th percentile) in metres.

    The first is the estimator of Newson and Krumm (2009) for map matching. The second sees the badly
    drawn streets that a median hides.
    """
    seg, dist, _ = index.nearest(samples, 15.0, dirs, 20.0, ok)
    d = dist[(seg >= 0)]
    return (float(3 * 1.4826 * np.median(d)), float(np.percentile(d, 90))) if len(d) >= 50 else (15.0, 15.0)


def _match(s, u, sign, index, ok, flow, opt, maxd=None):
    """Matched OSM segment per sample, or -1. sign: car direction of its user line (1, -1 or 0 for both)."""
    best, dist = np.full(len(s), -1), np.full(len(s), np.inf)
    # a one-way user street never matches an OSM street that runs one-way against it
    for f in (0, 1, -1):
        seg, d, _ = index.nearest(s, maxd or opt.match_m, u, opt.angle, ok & (flow == f))
        good = (seg >= 0) & (d < dist)
        if f:
            good &= (sign == 0) | ((index.dir[seg] * u).sum(1) * f * sign > 0)
        best[good], dist[good] = seg[good], d[good]
    return best


def _whole_lines(match, s, u, start, sign, street, index, ok, flow, nodes, own, sigma, opt):
    """Match again, as one path, the lines that could follow more than one street (see pathmatch.py).

    Changes match in place. Only points that have a match get another one: this chooses between streets and
    never decides whether a street is new.
    """
    for n in np.flatnonzero(street).tolist():
        a, b = start[n], start[n + 1]
        got = match[a:b]
        if len(set(own[got[got >= 0]].tolist())) < 2:
            continue        # one OSM way all along, or none
        cells = set(map(tuple, np.floor(s[a:b] / CELL).astype(int).tolist()))
        cand = np.unique(np.concatenate([index.around(i, j) for i, j in cells]))
        cand = cand[ok[cand]]
        f, g = flow[cand], sign[n]
        # a one-way user street never matches an OSM street that runs one-way against it
        allowed = np.column_stack([(f == 0) | (g == 0) | (f * g > 0), (f == 0) | (g == 0) | (f * g < 0)])
        new = pathmatch.follow(s[a:b], u[a:b], cand, index.s, index.dir, index.len, nodes, allowed,
                               opt.match_m, opt.angle, min(sigma, 5.0))
        both = (got >= 0) & (new >= 0)
        got[both] = new[both]


class _Paths(object):
    """Is a user street the same as an OSM street, although pieces of it point elsewhere?

    A roughly drawn line turns too much for the piece by piece test. This asks the question
    for the whole piece: does OSM have a path of about the same length between its two ends,
    beside the line all the way, in its direction, and not already the match of another user
    line? The last condition keeps the missing side of a divided road a new street.
    """

    def __init__(self, index, sp, flow, direct, step):
        self.index, self.sp, self.flow = index, sp, flow
        self.seen = Counter()       # (segment) -> metres of user lines that match it
        self.mine = defaultdict(Counter)
        for n, seg in enumerate(direct):
            for g, c in Counter(seg[seg >= 0].tolist()).items():
                self.seen[g] += c * step
                self.mine[n][g] = c * step

    def find(self, n, s, a, b, length, way, ok, match_m):
        """OSM segment beside each sample s of user line n between points a and b, or None."""
        far = max(match_m, min(15.0, 2 * match_m))
        pts = np.vstack([a, s, b])
        cand = [self.index.around(i, j) for i, j in set(map(tuple, np.floor(pts / CELL).astype(int).tolist()))]
        cand = np.unique(np.concatenate(cand))
        cand = cand[ok[cand]]
        if not len(cand):
            return None
        o, u, ln = self.index.s[cand, :2], self.index.dir[cand], self.index.len[cand]

        def place(p):       # position on and distance to every candidate, per point
            dx, dy = p[:, :1] - o[:, 0], p[:, 1:] - o[:, 1]
            t = np.clip(dx * u[:, 0] + dy * u[:, 1], 0, ln)
            return t, np.hypot(dx - u[:, 0] * t, dy - u[:, 1] * t)

        t, d = place(pts)
        # the street must stay beside the line: both ends of a segment near the line, or cut off by its ends
        near = d.min(0) <= far
        graph = defaultdict(list)
        sign = {"FT": (1,), "TF": (-1,)}.get(way, (1, -1))
        best = None
        for k in np.flatnonzero(near).tolist():
            x, y = self.sp[cand[k]].tolist()
            f = self.flow[cand[k]]
            if f >= 0:
                graph[x].append((y, float(ln[k]), k))
            if f <= 0:
                graph[y].append((x, float(ln[k]), k))
        slack = 0.3 * length + match_m
        starts = np.flatnonzero(d[0] <= far).tolist()
        stops = np.flatnonzero(d[-1] <= far).tolist()
        mine = b - a
        size = float(np.hypot(*mine))
        # where the nearest places to both ends lie; a link between two streets is not one of them,
        # so the way from one end to the other must point the same way
        first, last = o + u * t[0][:, None], o + u * t[-1][:, None]

        def same_way(g, h):
            other = last[h] - first[g]
            return size <= 0.5 * length or mine @ other >= 0.3 * size * max(float(np.hypot(*other)), 1e-9)

        for sg in sign:
            i, j = (0, -1) if sg > 0 else (-1, 0)
            src, dst = (starts, stops) if sg > 0 else (stops, starts)
            goal = defaultdict(list)
            for k in dst:
                x, y = self.sp[cand[k]].tolist()
                f = self.flow[cand[k]]
                if f >= 0:
                    goal[x].append((float(t[j, k]), k, float(d[j, k])))
                if f <= 0:
                    goal[y].append((float(ln[k] - t[j, k]), k, float(d[j, k])))
            for k in src:
                f = self.flow[cand[k]]
                x, y = self.sp[cand[k]].tolist()
                if k in dst:
                    run = float(t[j, k] - t[i, k])
                    if ((run > 0 and f >= 0) or (run < 0 and f <= 0)) and same_way(k, k):
                        best = self._better(best, abs(run), float(d[i, k] + d[j, k]), [k], length, slack)
                heap = []
                if f >= 0:
                    heap.append((float(ln[k] - t[i, k]), y, (k,)))
                if f <= 0:
                    heap.append((float(t[i, k]), x, (k,)))
                heapq.heapify(heap)
                done = set()
                while heap:
                    c, v, path = heapq.heappop(heap)
                    if v in done or c > length + slack:
                        continue
                    done.add(v)
                    for rest, g, dd in goal.get(v, ()):
                        if g not in path and same_way(*((k, g) if sg > 0 else (g, k))):
                            best = self._better(best, c + rest, float(d[i, k]) + dd, path + (g,), length, slack)
                    for w, m, g in graph[v]:
                        if w not in done:
                            heapq.heappush(heap, (c + m, w, path + (g,)))
        if best is None:
            return None
        ks = np.array(best[1])
        dist = d[1:-1][:, ks]
        if dist.min(1).mean() > match_m or dist.min(1).max() > far:
            return None
        got = cand[ks[dist.argmin(1)]]
        count = Counter(got.tolist())
        total = sum(count.values())
        other = sum(c for g, c in count.items()
                    if self.seen[g] - self.mine[n][g] > 0.5 * self.index.len[g])
        if other > 0.5 * total:
            return None
        step = length / len(s)
        for g, c in count.items():
            self.seen[g] += c * step
            self.mine[n][g] += c * step
        return got

    @staticmethod
    def _better(best, run, off, path, length, slack):
        if abs(run - length) > slack or run < 0.5 * length:
            return best
        cost = abs(run - length) + off
        return (cost, path) if best is None or cost < best[0] else best


def _roads(lines, vid, user):
    """The road of each user line, as a number: pieces of one class and name that go on from each other straight ahead."""
    up, ends = list(range(len(lines))), defaultdict(list)

    def top(n):
        while up[n] != n:
            up[n] = n = up[up[n]]
        return n

    what = [(t.get("highway"), norm_name(t.get("name"))) for _, t in user]
    for n, (q, vs) in enumerate(zip(lines, vid)):
        if len(q) < 2 or vs[0] == vs[-1]:
            continue
        for v, p in ((vs[0], q), (vs[-1], q[::-1])):
            far = np.flatnonzero(np.hypot(*(p - p[0]).T) >= 15.0)       # a drawing may wriggle at its end
            out = p[far[0] if len(far) else -1] - p[0]
            ends[v].append((n, out / max(float(np.hypot(*out)), 1e-9)))
    for here in ends.values():
        # the straightest pairs first, each end once
        pairs = sorted((float(a @ b), m, n) for i, (m, a) in enumerate(here) for n, b in here[i + 1:]
                       if m != n and what[m] == what[n] and a @ b < -0.7)
        used = set()
        for _, m, n in pairs:
            if m not in used and n not in used:
                used |= {m, n}
                up[top(m)] = top(n)
    return [top(n) for n in range(len(lines))]


def _sides(s, u, index, ok, flow, taken, opt):
    """One centreline for a divided road: opposite one-way sides to the left and right of each sample."""
    one, two = np.full(len(s), -1), np.full(len(s), -1)
    both = np.zeros(len(s), bool)
    for reach, use in ((opt.divided_m, ok), (opt.divided_major_m, ok & index.major)):
        k, a, x = np.flatnonzero(~both), None, None     # the points that may still have two sides: fewer in every step
        for n in (1, -1):
            q = s[k] + np.column_stack([-u[k, 1], u[k, 0]]) * n * reach / 2
            seg, _, _ = index.nearest(q, reach / 2, u[k], opt.angle, use & (flow != 0))
            # the search looks in the middle of its reach: is there one of that kind nearer to the line?
            close, _, _ = index.nearest((s[k] + q) / 2, reach / 4, u[k], opt.angle, use & (flow != 0))
            seg = np.where((close >= 0) & ((seg < 0) | (index.kind[close] == index.kind[seg])), close, seg)
            on = seg >= 0
            k, seg = k[on], seg[on]
            way = (index.dir[seg] * u[k]).sum(1) * flow[seg]
            if n == 1:
                a, x = seg, way
        a, b, x, y = a[on], seg, x[on], way
        # in the middle: a line on one of the two sides, or beside both, is not their centreline
        da, db = index.offset(s[k], a), index.offset(s[k], b)
        near = np.minimum(da, db)
        good = (x * y < 0) & ~(taken[a] | taken[b])
        good &= (near >= 0.25 * (da + db)) & (index.kind[a] == index.kind[b]) & (index.kind[a] > 0)
        k, a, b, near = k[good], a[good], b[good], near[good]
        _, d0, _ = index.nearest(s[k], reach, u[k], opt.angle, use)
        good = d0 >= 0.6 * near                 # and no other street runs between them
        k = k[good]
        one[k], two[k], both[k] = a[good], b[good], True
    return one, two, both


def _cross(p1, p2, s):
    """Positions (t on p1-p2, u on segment) of proper crossings with segments s."""
    r, q = p2 - p1, s[:, 2:] - s[:, :2]
    den = r[0] * q[:, 1] - r[1] * q[:, 0]
    w = s[:, :2] - p1
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[:, 0] * q[:, 1] - w[:, 1] * q[:, 0]) / den
        u = (w[:, 0] * r[1] - w[:, 1] * r[0]) / den
    return t, u, (den != 0) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)


ON_STREET_M = 2.0       # a step this close to a street lies on it
ONE_PLACE_M = 10.0      # two nodes this close, where a line only crosses or touches a street, are one place


def _bridge(tags):
    return (tags.get("bridge", "no") != "no" or tags.get("tunnel", "no") != "no"
            or tags.get("layer", "0") not in ("0", ""))


def _drives(tags):
    """May a car use this street? access=no and the like close it."""
    return tags.get("highway") in CAR and rules.modes(tags)[0]


def _crossing(tags):
    """A mapped way over a street: footway=crossing, and the same for cycle paths and paths (OSM wiki)."""
    return "crossing" in (tags.get("footway"), tags.get("cycleway"), tags.get("path"))


def merge(ways, ids, lons, lats, user, options=None, log=print, obstacles=None, parcels=None, sidewalks=None):
    """Return (ways, ids, lons, lats, report).

    ways, ids, lons, lats: from edges.read_osm(..., extra_tags=WAY_TAGS).
    user: [(coords [(lon, lat), ...], tags)] with OSM-style tags (highway, name, oneway, maxspeed, ...).
    obstacles: function of [(lon, lat)] that returns what lies near these places (see obstacles.read), or None.
    parcels: parcels.Parcels with the user's land parcels, or None.
    sidewalks: parcels.Parcels with the user's sidewalks, whose use is None, or None. Only read with options.shift.
    """
    keep = [n for n, (c, _) in enumerate(user) if _usable(c)]
    data = ways, ids, lons, lats, [user[n] for n in keep], options
    areas = [(source, use) for source, use in ((parcels, "plot"), (sidewalks, None)) if source is not None]
    if options and options.shift and areas:
        out = _merge_moved(*data, log, obstacles, parcels, areas)
    else:
        out = _merge(*data, log, obstacles, parcels)
    rep = out[4]
    rep["user_lines"], rep["unusable"] = len(user), len(user) - len(keep)
    rep["new_ways"] = [keep[n] for n in rep["new_ways"]]
    rep["issues"] = [(k, None if n is None else keep[n], v, p) for k, n, v, p in rep["issues"]]
    rep["confidence"] = {keep[n]: p for n, p in rep["confidence"].items()}
    rep["links"] = [(None if link[0] is None else keep[link[0]],) + link[1:] for link in rep["links"]]
    if rep["unusable"]:
        log("left out %d user lines without a usable shape" % rep["unusable"])
    return out


def _usable(coords):
    """False for an empty shape, a line without length or one with coordinates outside the world."""
    c = np.asarray(coords, float)
    return bool(c.ndim == 2 and len(c) > 1 and np.isfinite(c).all() and (np.abs(c[:, 0]) <= 180).all()
                and (np.abs(c[:, 1]) <= 90).all() and np.ptp(c, axis=0).max() > 1e-7)


def _merge_moved(ways, ids, lons, lats, user, options, log, obstacles, parcels, areas):
    """The merge with streets moved off plots and sidewalks, in which the same streets meet as without the move.

    Whether a move joins, cuts or drops a street shows only in the finished network. So this merges once without the
    move and once with it, keeps the streets around each difference where they were, and merges again until none is left.
    """
    def is_car(tags):
        return tags.get("highway") in CAR

    def network(out):
        return _meets.Network(*out[:4], out[4]["new_ways"], is_car, float(np.median(lats)))

    move, before = _Move(areas), None
    for turn in range(MOVE_TURNS):
        lines = []
        out = _merge(ways, ids, lons, lats, user, options, lines.append, obstacles, parcels, move)
        left = []
        if not move.moved:
            break
        if before is None:
            before = network(_merge(ways, ids, lons, lats, user, options, lambda text: None, obstacles, parcels))
        after = network(out)
        left = _meets.changed(before, after)
        stay = set()
        for streets, _ in left:
            here = {-1 - w for w in streets if w < 0}
            # the streets themselves, else those that meet them, and more of them the longer this takes
            near = here | {-1 - w for pair in after.pairs if any(-1 - n in pair for n in here) for w in pair if w < 0}
            free = move.moved - move.stay
            stay |= (here & free if turn < 2 else set()) or near & free
        if not stay:
            break
        log("moving streets: %d would change a junction and stay" % len(stay))
        move.stay |= stay
    for text in lines:
        log(text)
    for streets, place in left:
        n = min(-1 - w for w in streets if w < 0)
        if place is None:
            place = user[n][0][0]
        else:
            place = place[0] / after.kx, place[1] / after.ky
        out[4]["issues"].append(("junction changed by the move", n, None, tuple(map(float, place))))
    return out


class _Move(object):
    """What a merge that moves streets keeps for the next one. moved and stay: numbers of the user's lines."""

    def __init__(self, areas):
        self.areas, self.strips = areas, [{} for _ in areas]
        self.stay, self.moved, self.looked = set(), set(), set()
        self.walls = [np.zeros((0, 5))]


def _merge(ways, ids, lons, lats, user, options, log, obstacles=None, parcels=None, move=None):
    opt = Options(**vars(options)) if options else Options()
    rep = {"user_lines": len(user), "same": 0, "new": 0, "same_km": 0.0, "new_km": 0.0, "renamed": 0, "speeds": 0,
           "driving_speeds": 0,
           "closed_km": 0.0,
           "issues": [], "new_ways": []}
    lat0, lon0 = float(np.median(lats)), float(np.median(lons))
    kx, ky = 111320.0 * math.cos(math.radians(lat0)), 110574.0

    def xy(lon, lat):
        return np.column_stack([(np.asarray(lon) - lon0) * kx, (np.asarray(lat) - lat0) * ky])

    node_xy = xy(lons, lats)
    # --- OSM segments
    seg_l, own, a_pos = [], [], []
    for w, (_, _, refs) in enumerate(ways):
        p = np.searchsorted(ids, refs)
        p[p >= len(ids)] = 0
        good = ids[p] == np.asarray(refs)
        for k in np.flatnonzero(good[:-1] & good[1:]).tolist():
            seg_l.append((p[k], p[k + 1]))
            own.append(w)
            a_pos.append(k)
    sp, own, a_pos = np.array(seg_l), np.array(own), np.array(a_pos)
    segs = np.hstack([node_xy[sp[:, 0]], node_xy[sp[:, 1]]])
    index = _Index(segs)
    car = np.array([ways[w][1].get("highway") in CAR for w in own.tolist()])
    index.major = np.array([ways[w][1].get("highway") in MAJOR for w in own.tolist()])
    kinds = sorted(k for k in CAR if not k.endswith("_link"))      # 0: a ramp or not a street
    index.kind = np.array([kinds.index(k) + 1 if k in kinds else 0
                           for k in (ways[w][1].get("highway") for w in own.tolist())])
    land = np.array(["highway" in ways[w][1] for w in own.tolist()])       # not a ferry
    foot = land & np.array([bool(rules.modes(ways[w][1])[1]) for w in own.tolist()])
    square = np.array([ways[w][1].get("highway") == "pedestrian" for w in own.tolist()])
    walked = np.array([ways[w][1].get("highway") in WALKED and ways[w][1].get("footway") != "sidewalk"
                       for w in own.tolist()])
    # places where a new street may join: not on a bridge, in a tunnel or on a motorway or trunk
    # road. Their ends still count when an ordinary street shares the node.
    joinable = land & np.array([not _bridge(ways[w][1]) and ways[w][1].get("highway") not in NO_NEW_JUNCTION
                                for w in own.tolist()])
    flow = np.array([{"FT": 1, "TF": -1}.get(rules.oneway(ways[w][1]), 0) for w in own.tolist()])
    use = Counter()
    for _, tags, refs in ways:
        if tags.get("highway") in CAR:
            use.update(refs)
            use.update((refs[0], refs[-1]))

    # --- user lines: weld vertices, add a vertex where an end touches another user line
    lines = [xy(*np.array(c, float).T) for c, _ in user]
    # streets are compared with streets; footbridges, crossings and paths with walking ways
    # and a footbridge or a crossing only with others of its kind, not with the pavement below or beside it
    deck = np.array([_bridge(ways[w][1]) for w in own.tolist()])
    zebra = np.array([_crossing(ways[w][1]) for w in own.tolist()])
    kinds_of = car, foot & ~car & ~deck, foot & ~car & deck, foot & ~car & zebra
    kind = [0 if t.get("highway", "residential") in CAR else 2 if _bridge(t) else 3 if _crossing(t) else 1
            for _, t in user]
    pool = [kinds_of[k] for k in kind]
    join = [car if t.get("highway", "residential") in CAR else foot for _, t in user]
    alls, dirs = [], []
    for _, s, u, _ in _samples(lines, opt.step_m):
        alls.append(s)
        dirs.append(u)
    # A line between the two sides of a divided road is no evidence of an error in the drawing.
    clear = [np.full(len(q), p is car) for q, p in zip(alls, pool)]
    pts, dirs_all, clear = (np.concatenate(v) if lines else np.zeros(0) for v in (alls, dirs, clear))
    if lines:
        clear &= ~_sides(pts, dirs_all, index, car, flow, np.zeros(len(segs), bool), opt)[2]
    spread, worst = 15.0, 15.0
    if clear.any():
        line = np.repeat(np.arange(len(alls)), [len(q) for q in alls])[clear]
        pts, dirs_all = pts[clear], dirs_all[clear]
        if opt.align:
            sh = _shift(pts, dirs_all, index, opt, car)
            rep["shift_m"] = [round(float(v), 2) for v in sh]
            pts, lines, alls = pts + sh, [q + sh for q in lines], [q + sh for q in alls]
            bend = _local_shift(pts, dirs_all, line, index, opt, car) if opt.bend else None
            rep["bent"] = bend is not None
            if bend:
                pts, lines, alls = pts + bend(pts), [q + bend(q) for q in lines], [q + bend(q) for q in alls]
        spread, worst = _spread(pts, dirs_all, index, car)
    rep["offset_m"] = [round(spread / (3 * 1.4826), 1), round(worst, 1)]       # median and 90th percentile
    if opt.match_m is None:
        opt.match_m = min(max(spread, 1.5 * worst, 6.0), 15.0)
    if opt.links is None:
        opt.links = spread <= 6.0
    rep["match_m"] = round(opt.match_m, 1)
    directions = _direction_agreement(alls, dirs, user, index, car & (flow != 0), flow)
    unknown = [not t.get("oneway") for _, t in user]      # direction not given; a motorway still implies one
    user = [(c, dict(t, oneway="no") if x and t.get("junction") != "roundabout" else t) for (c, t), x in zip(user, unknown)]
    if directions is not None:
        rep["direction_agreement"] = round(directions, 2)
        if directions < 0.8:        # one-way values that contradict OSM this often are not usable
            user = [(c, dict(t, oneway="no")) for c, t in user]      # also overrides one-way by class (motorway)
            rep["direction_ignored"], unknown = True, [True] * len(user)
    lines, twice = _drop_twice(lines, [rules.oneway(t) for _, t in user], [p is car for p in pool], opt)
    rep["drawn_twice"], rep["drawn_twice_km"] = len(twice), 0.0
    for n in twice:
        rep["drawn_twice_km"] += float(np.hypot(*np.diff(lines[n], axis=0).T).sum()) / 1000
    # dead ends of OSM streets: a new street may be what they were waiting for
    count = np.bincount(sp[land].ravel(), minlength=len(ids))
    loose = np.unique(sp[car])          # the end of a bridge or a ramp as well: a street may go on there
    loose = loose[count[loose] == 1]
    if move:
        lines = _off_plots(lines, user, move, twice, index, sp, own, car, join, loose, node_xy, (lon0, lat0, kx, ky), opt, rep,
                           obstacles)
    lines = _t_vertices(lines, opt.weld_m)
    vid = _weld(lines, opt.weld_m)

    loose_at = defaultdict(list)
    for k, p in zip(loose.tolist(), node_xy[loose].tolist()):
        loose_at[int(p[0] // opt.snap_m), int(p[1] // opt.snap_m)].append(k)

    beyond = {int(k): index.dir[g] * (1 if j else -1) for g in np.flatnonzero(car & ~joinable).tolist()
              for j, k in enumerate(sp[g]) if count[k] == 1}     # where a bridge or a motorway stops: its way on

    def dead_end(p, line=None):
        """The nearest dead end of OSM within snap_m of p and its distance, or (None, inf).

        line: the points of the new street up to p. It may go on from a bridge or a motorway, but not meet its
        end from the side.
        """
        i, j = int(p[0] // opt.snap_m), int(p[1] // opt.snap_m)
        near = [(float(np.hypot(*(node_xy[k] - p))), k) for a in (-1, 0, 1) for b in (-1, 0, 1)
                for k in loose_at.get((i + a, j + b), ())
                if line is None or k not in beyond or -(gaps.heading(line) @ beyond[k]) > 0.5]
        d, k = min(near, default=(np.inf, None))
        return (k, d) if d <= opt.snap_m else (None, np.inf)

    # --- classify every user line piece by piece
    pieces, doubt, matched_at, votes = [], [], set(), defaultdict(Counter)
    centre, median = set(), set()       # user lines that stand for both sides of a road; their vertices
    in_median = []                      # the same with the place on its line, before we know whose the two sides are
    sides_at = defaultdict(set)         # such a vertex -> the OSM ways that are the two sides around there
    parts, taken = _samples(lines, opt.step_m), np.zeros(len(segs), bool)
    # all lines at once, streets and walking ways apart: one search per place instead of one per line
    count_of = [len(p[0]) for p in parts]
    start = np.concatenate([[0], np.cumsum(count_of)]).astype(int)
    sign_of = np.array([{"FT": 1, "TF": -1}.get(rules.oneway(t), 0) for _, t in user], int)
    none = [np.zeros((0, 2))]
    all_s, all_u = np.concatenate([p[1] for p in parts] + none), np.concatenate([p[2] for p in parts] + none)
    line_of = np.repeat(np.arange(len(lines)), np.array(count_of, int))
    kind = np.array(kind, int)
    street = kind == 0

    def match(rows, maxd=None):
        got = np.full(len(all_s), -1)
        for number, ok in enumerate(kinds_of):
            k = rows[kind[line_of[rows]] == number]
            if len(k):
                got[k] = _match(all_s[k], all_u[k], sign_of[line_of[k]], index, ok, flow, opt, maxd)
        return got

    first_match = match(np.arange(len(all_s)))
    if opt.whole:
        _whole_lines(first_match, all_s, all_u, start, sign_of, street, index, car, flow, sp, own,
                     max(spread, 3.0) / 3, opt)
    direct = [first_match[a:b].copy() for a, b in zip(start[:-1], start[1:])]
    taken[first_match[(first_match >= 0) & (sign_of[line_of] != 0)]] = True
    # a line between the two sides of a divided road stands for both, unless the user draws the sides as well
    all_left, all_right = np.full(len(all_s), -1), np.full(len(all_s), -1)
    all_two = np.zeros(len(all_s), bool)
    k = np.flatnonzero(street[line_of] & (sign_of[line_of] == 0))
    if len(k):
        all_left[k], all_right[k], all_two[k] = _sides(all_s[k], all_u[k], index, car, flow, taken, opt)
    second = np.where((first_match < 0) & all_two, all_left, first_match)
    rough = np.unique(line_of[second < 0])
    wide_match = match(np.flatnonzero(np.isin(line_of, rough)), 15.0)
    paths = _Paths(index, sp, flow, direct, opt.step_m)
    meets = defaultdict(dict)       # user vertex -> {user line: OSM segments it follows there}
    followed = np.full(len(all_s), -1)      # the OSM segment that each point of a known street follows
    open_at = np.zeros(len(all_s), bool)    # the points of known streets that are open to cars
    shut_ends = set()       # (user line, position) where a new street meets a part that OSM closes to cars

    # for the points without a match, all at once: a street right under them, and a way for walking or cycling only
    against_at, square_at, walked_at = (np.full(len(all_s), -1) for _ in range(3))
    vague = clear.any() and worst > opt.walked_m
    k = np.flatnonzero(street[line_of] & (second < 0))
    against_at[k] = index.nearest(all_s[k], min(max(1.5, worst), opt.walked_m), all_u[k], opt.angle, car & ~taken)[0]
    square_at[k] = index.nearest(all_s[k], min(worst, opt.match_m) if vague else opt.walked_m, all_u[k], opt.angle, square)[0]
    walked_at[k] = index.nearest(all_s[k], 1.0, all_u[k], opt.angle, walked)[0]

    def opposed(n, a, b, w):
        """The OSM street right under the samples a to b of a line that runs the other way, unless a line of the user has it too.

        Returns it per sample and the runs [a, b, on it or not]: the rest of the line may be a new street.
        """
        none = None, [[0, b - a, False]]
        if pool[n] is not car:
            return none
        g = against_at[start[n] + a:start[n] + b]
        runs = _smooth((g >= 0).tolist(), len(g) * w, opt.min_new_m)
        # a short stretch may only cross the street or touch it
        runs = _runs([on and ((b - a) * w >= opt.closed_m or (g >= 0).mean() > 0.8) for a, b, on in runs for _ in range(b - a)])
        return (g, runs) if any(on for _, _, on in runs) else none

    def shut(n, a, b, w):
        """The runs (from, to) of the samples a to b of a line where a street follows an OSM way for walking or cycling only."""
        if pool[n] is not car:
            return []
        near = square_at[start[n] + a:start[n] + b] >= 0
        if not vague and user[n][1].get("highway", "residential") in LOCAL:
            # right on top: a cycle path beside a new street is further off, and in a rough layer who knows
            near = near | (walked_at[start[n] + a:start[n] + b] >= 0)
        # a short part of a longer line may only cross the way or touch it
        return [(a, b) for a, b, on in _smooth(near.tolist(), len(near) * w, min(10.0, len(near) * w))
                if on and ((b - a) * w >= opt.closed_m or b - a > 0.5 * len(parts[n][0]))]

    for n in range(len(lines)):
        if n in twice:
            continue
        at, s, u, cum = parts[n]
        span = slice(start[n], start[n + 1])
        seg = second[span].copy()
        w = cum[-1] / len(at)
        left, right, two = all_left[span], all_right[span], all_two[span]
        if two.any():
            if two.mean() > 0.5:
                centre.add(n)
                names = {norm_name(ways[own[g]][1].get("name")) for g in left[two].tolist() + right[two].tolist()}
                if (direct[n][two] < 0).mean() > 0.5 and names != {norm_name(user[n][1].get("name"))} - {""}:
                    rep["issues"].append(("read as the centreline of a divided road", n, None, s[len(s) // 2]))
        flags, closed = seg >= 0, np.zeros(len(at), bool)
        if not flags.all():
            wide = (wide_match[span] >= 0) | two
            for a, b, same in _runs(flags.tolist()):
                if not same and (b - a) * w < opt.noise_m and wide[a:b].mean() > 0.5:
                    flags[a:b] = True
            for a, b, same in _runs(flags.tolist()):
                if same or not opt.paths or ((b - a) * w < opt.min_new_m and b - a < len(at)):
                    continue
                got = paths.find(n, s[a:b], _at(lines[n], cum, a * w), _at(lines[n], cum, b * w), (b - a) * w,
                                 rules.oneway(user[n][1]), pool[n], opt.match_m)
                if got is None and (a > 0 or b < len(at)):
                    # the rest of a line that is a known street before or after: it only strays from it
                    got = paths.find(n, s[a:b], _at(lines[n], cum, a * w), _at(lines[n], cum, b * w), (b - a) * w,
                                     rules.oneway(user[n][1]), pool[n],
                                     min(12.0 + 4 * worst, 20.0) if a > 0 and b < len(at) else 12.0)
                if got is None and worst > 4.0 and opt.match_m < 10.0 and pool[n] is car:
                    # some streets of this layer are far off: look further, but not for a local street beside
                    # a bigger road, and find() refuses a street that another user line already follows
                    got = paths.find(n, s[a:b], _at(lines[n], cum, a * w), _at(lines[n], cum, b * w), (b - a) * w,
                                     rules.oneway(user[n][1]), pool[n], 10.0)
                    if got is not None:
                        big = np.mean([ways[own[g]][1].get("highway") in BIG for g in got.tolist()]) > 0.5
                        if big and user[n][1].get("highway", "residential") in LOCAL:
                            got = None
                        else:
                            rep["issues"].append(("far from the OSM street, taken as the same", n, None, s[(a + b) // 2]))
                if got is None and n in centre:
                    beside, _, _ = index.nearest(s[a:b], opt.divided_m, u[a:b], opt.angle, car & (flow != 0))
                    if (beside >= 0).mean() > 0.8:
                        got = beside
                if got is not None:
                    seg[a:b], flags[a:b] = got, True
                    continue
                against, runs = opposed(n, a, b, w)
                for c, d, on in runs:
                    if on:
                        seg[a + c:a + d], flags[a + c:a + d] = against[c:d], True
                        rep["issues"].append(("opposite direction in OSM", n, None, s[a + (c + d) // 2]))
                        continue
                    for i, j in shut(n, a + c, a + d, w):
                        flags[a + c + i:a + c + j] = closed[a + c + i:a + c + j] = True
                        rep["issues"].append(("closed to cars in OSM", n, None, s[a + c + (i + j) // 2]))
        for k, v in enumerate(vid[n]):
            i = min(int(cum[k] / w), len(at) - 1)
            here = seg[max(0, i - 2):i + 3]
            meets[v].setdefault(n, []).extend(set(here[here >= 0].tolist()))
        runs = _smooth(flags.tolist(), cum[-1], opt.min_new_m)
        for k, (a, b, same) in enumerate(runs):
            # a new street that runs beside another street just before its own junction is new up to there
            if same and len(runs) > 1 and k in (0, len(runs) - 1) and (b - a) * w < opt.noise_m:
                p, g = lines[n][0 if k == 0 else -1], int(seg[(a + b) // 2])
                r, d = dead_end(p)
                if r is not None and (g < 0 or r not in sp[g] and d + 1.0 < float(index.offset(p[None], [g])[0])):
                    runs[k][2] = False
        runs = _runs([same for a, b, same in runs for _ in range(b - a)])
        if len(runs) == 1 and runs[0][2] and not closed.any():
            doubt.append(n)
        for a, b, same in runs:
            lo, hi = (0.0 if a == 0 else a * w), (cum[-1] if b == len(at) else b * w)
            inside = np.flatnonzero((cum >= lo - 1e-6) & (cum <= hi + 1e-6))
            if same:
                known = float((~closed[a:b]).sum()) * w / 1000
                rep["same"] += known > 0
                rep["same_km"] += known
                rep["closed_km"] += float(closed[a:b].sum()) * w / 1000
                shut_ends.update((n, pos) for pos, k in ((lo, a), (hi, b - 1)) if closed[k])
                matched_at.update(vid[n][k] for k in inside.tolist() if not closed[min(int(cum[k] / w), len(at) - 1)])
                if two[a:b].any():
                    for k in inside.tolist():
                        i, far = min(int(cum[k] / w), len(at) - 1), int(2 * opt.divided_major_m / w) + 1
                        if two[i]:
                            at0 = span.start + i
                            in_median.append((vid[n][k], at0, slice(max(span.start, at0 - far), min(at0 + far + 1, span.stop))))
                open_at[start[n] + a:start[n] + b] = ~closed[a:b]
                followed[start[n] + a:start[n] + b] = np.where(two[a:b] | closed[a:b], -1, seg[a:b])
                for k in range(a, b):
                    for g in ((left[k], right[k]) if two[k] else (seg[k],)):
                        if g >= 0:
                            votes[int(g)][n] += 1
            else:
                pieces.append((n, lo, hi, cum))
    # a one-way street is a side of one divided road, so the centreline is always on the same hand of it. A diagonal between
    # two divided roads has the side of each beside it, on the other hand than their own centrelines: it stands for no road
    read = np.flatnonzero(all_two & open_at)
    hands = []
    for g in (all_left[read], all_right[read]):
        rel = all_s[read] - segs[g, :2]
        hands.append((own[g], index.dir[g, 0] * rel[:, 1] > index.dir[g, 1] * rel[:, 0]))
    hand = Counter(p for w, h in hands for p in zip(w.tolist(), h.tolist()))
    between = np.zeros(len(all_s), bool)
    for w, h in hands:
        between[read[[hand[p] < hand[p[0], not p[1]] for p in zip(w.tolist(), h.tolist())]]] = True
    all_two &= ~between
    for v, i, around in in_median:
        if all_two[i]:
            median.add(v)
            # only as far as the line stays in this road: a short diagonal comes to the median of the next one
            cut = np.flatnonzero(~all_two[around]) + around.start
            around = slice(max(cut[cut < i], default=around.start), min(cut[cut > i], default=around.stop))
            sides_at[v].update(own[np.r_[all_left[around][all_two[around]], all_right[around][all_two[around]]]].tolist())
    # a street that ends just beside a known street of the user belongs to it, as it does where they share a vertex
    touched = set()
    degree = Counter(v for vs in vid for v in (vs[0], vs[-1]))
    tips = [(n, k) for n, lo, hi, cum in pieces for k, at in ((0, lo == 0), (-1, hi == cum[-1]))
            if at and pool[n] is car and degree[vid[n][k]] == 1 and vid[n][k] not in matched_at]
    on = np.flatnonzero(open_at & street[line_of] & ~(deck[followed] & (followed >= 0)))      # no street ends on a bridge
    for (n, k), i in zip(tips, _touched([lines[n][k] for n, k in tips], [n for n, _ in tips], all_s[on], all_u[on],
                                        line_of[on], opt)):
        if i >= 0:
            v, i = vid[n][k], on[i]
            matched_at.add(v)
            touched.add(v)
            if all_two[i]:
                median.add(v)
                sides_at[v].update(own[[all_left[i], all_right[i]]].tolist())
            else:
                meets[v][int(line_of[i])] = [int(followed[i])] if followed[i] >= 0 else []
    # --- connect new pieces
    spot, halves_at = {v: q[k] for q, vs in zip(lines, vid) for k, v in enumerate(vs)}, {}
    road_of = _roads(lines, vid, user)
    new_nodes, ins = [], defaultdict(list)       # ins: way -> [(ref index + t, node id)]
    weld_node, on_way = {}, defaultdict(list)
    close = 1.0 if worst < 1.0 else opt.snap_m      # places this close on an OSM street are one junction

    def make(p):
        new_nodes.append(p)
        return -len(new_nodes)

    def user_node(p, v):
        if v is None:
            return make(p)
        if v not in weld_node:
            weld_node[v] = make(p)
        return weld_node[v]

    def attach(g, t):
        """The node of OSM segment g at position t: an existing end or a new node on the line."""
        p = segs[g, :2] + t * (segs[g, 2:] - segs[g, :2])
        ln = index.len[g]
        if t * ln < min(close, ln / 2):
            return int(ids[sp[g, 0]])
        if (1 - t) * ln < min(close, ln / 2):
            return int(ids[sp[g, 1]])
        for q, node in on_way[g]:
            if np.hypot(*(q - p)) < close:
                return node
        node = make(p)
        on_way[g].append((p, node))
        ins[int(own[g])].append((a_pos[g] + t, node))
        return node

    open_to = {}        # id of car or foot -> the same without the streets that get no new junction

    def junction(p, maxd, ok):
        """OSM node to join at p: a street junction close by, else the nearest place on a street."""
        g, d, t = index.nearest(p[None], maxd, ok=ok)
        if g[0] < 0:
            return None
        if not joinable[g[0]]:
            if id(ok) not in open_to:
                open_to[id(ok)] = ok & joinable
            other, d2, t2 = index.nearest(p[None], min(maxd, d[0] + 5.0), ok=open_to[id(ok)])
            if other[0] < 0:
                return None      # the street that is really here must not get a junction
            g, d, t = other, d2, t2
        cand = index.around(*np.floor(p / CELL).astype(int).tolist())
        cand = cand[ok[cand] & joinable[cand]]
        ends = np.unique(sp[cand])
        ends = ends[[use[int(i)] >= 2 for i in ids[ends]]]
        if len(ends):
            dd = np.hypot(*(node_xy[ends] - p).T)
            if dd.min() <= min(maxd, d[0] + 8.0):
                return int(ids[ends[dd.argmin()]])
        return attach(int(g[0]), float(t[0]))

    def blocks(spots):
        """between(p, q, walk=False): what a car or a walker cannot cross from p to q near these places, or None."""
        places = [(float(p[0] / kx + lon0), float(p[1] / ky + lat0)) for p in spots]
        lines, land_of, line_box, land_box = [], [], None, None
        if places and obstacles is not None:
            lines = [((x1 - lon0) * kx, (y1 - lat0) * ky, (x2 - lon0) * kx, (y2 - lat0) * ky, what)
                     for x1, y1, x2, y2, what in obstacles(places)]
            xy4 = np.array([line[:4] for line in lines], float).reshape(-1, 4)
            line_box = np.minimum(xy4[:, :2], xy4[:, 2:]), np.maximum(xy4[:, :2], xy4[:, 2:])
        if places and parcels is not None:
            land_of = [([metres(ring) for ring in rings], use) for rings, use in parcels.near(places)]
            land_box = tuple(np.array([side(rings[0], axis=0) for rings, _ in land_of]).reshape(-1, 2)
                             for side in (np.min, np.max))

        def touching(items, box, p, q):
            """The items whose box touches the way from p to q: a city has a million of them."""
            if not items:
                return []
            low, high = np.minimum(p, q), np.maximum(p, q)
            return [items[k] for k in np.flatnonzero(((box[0] <= high) & (box[1] >= low)).all(1)).tolist()]

        def between(p, q, walk=False):
            what = _obstacles.between(p, q, touching(lines, line_box, p, q))
            return what + " in between" if what else _parcels.between(p, q, touching(land_of, land_box, p, q), walk)
        return between

    def metres(ring):
        return (np.asarray(ring, float) - (lon0, lat0)) * (kx, ky)

    ground = foot & ~deck
    ends_of_walks = defaultdict(list)       # by square of 1 m
    for k in np.unique(sp[foot & ~car]).tolist():
        ends_of_walks[math.floor(node_xy[k, 0]), math.floor(node_xy[k, 1])].append(k)

    def landing(p, maxd, free=None, sure=False, n=None):
        """OSM node where a footbridge or a path meets the ways that people walk on, streets included.

        free(p, q): what lies in between, or None. An end is not joined across it, unless it is sure that the
        street n has a way on there: a footbridge must land somewhere.
        """
        i, j = math.floor(p[0]), math.floor(p[1])
        close_by = sorted(k for a in (-1, 0, 1) for b in (-1, 0, 1) for k in ends_of_walks.get((i + a, j + b), ()))
        if close_by:
            d = np.hypot(*(node_xy[close_by] - p).T)
            if d.min() <= 1.0:
                return int(ids[close_by[d.argmin()]])
        ok, first = ground, None
        while True:         # the nearest way that nothing keeps apart from it
            g, _, t = index.nearest(p[None], maxd, ok=ok)
            if g[0] < 0:
                if first and sure:
                    rep["issues"].append(("joined although something is in between", n, None, p))
                    return attach(*first)
                return None
            first = first or (int(g[0]), float(t[0]))
            if not free or not free(p, segs[g[0], :2] + t[0] * (segs[g[0], 2:] - segs[g[0], :2]), True):
                return attach(int(g[0]), float(t[0]))
            ok = ok.copy()
            ok[g[0]] = False

    # the street that ends there: which way it points and whether it is a driveway. Not a bridge: a new
    # street that passes its end may lie below it
    loose = np.unique(sp[car & joinable])
    loose = loose[count[loose] == 1]
    loose_xy = node_xy[loose]
    by_x = np.argsort(loose_xy[:, 0], kind="stable")
    loose_x = loose_xy[by_x, 0]
    at_end = {int(k): g for g in np.flatnonzero(car & joinable).tolist() for k in sp[g] if count[k] == 1}
    points = {}
    for k in loose.tolist():
        g = at_end[k]
        points[k] = index.dir[g] * (1 if sp[g, 1] == k else -1), ways[own[g]][1]["highway"] == "service"

    added, closed_off, piece_of = [], set(), {}
    meet, stuck = _meetings(lines, vid, user, twice, pieces, matched_at, degree, pool, car, opt, rep)
    for n, lo, hi, cum in pieces:       # a new street that starts where an OSM street stops
        if pool[n] is car:
            level = not _bridge(user[n][1]) and user[n][1].get("highway") not in NO_NEW_JUNCTION
            for k, at in ((0, lo == 0), (-1, hi == cum[-1])):
                r = dead_end(lines[n][k], lines[n][::1 if k else -1])[0] if at and vid[n][k] not in matched_at else None
                if r is not None:
                    weld_node.setdefault(vid[n][k], int(ids[r]))
                elif at and level and degree[vid[n][k]] > 1 and vid[n][k] not in matched_at and vid[n][k] not in weld_node:
                    # several new streets meet on an OSM street that is not in the user's data
                    node = junction(lines[n][k], close, join[n])
                    if node is not None:
                        weld_node[vid[n][k]] = node
    walk_ends = [lines[n][k] for n, lo, hi, cum in pieces for k, at in ((0, lo == 0), (-1, hi == cum[-1]))
                 if kind[n] and at and degree[vid[n][k]] < 2 and vid[n][k] not in matched_at]
    across = blocks(walk_ends)
    used = Counter(v for vs in vid for v in vs)         # other streets that end or cross at a vertex use it too
    used.update(key for _, key in stuck.values())
    used.update(2 * [r[2] for row in meet.values() for r in row])

    def place(node):
        return new_nodes[-node - 1] if node < 0 else node_xy[np.searchsorted(ids, node)]

    def followed_at(v):
        """The OSM segments that the user's known streets follow at user vertex v."""
        return {h for hs in meets.get(v, {}).values() for h in hs}

    def other_half(v):
        """The OSM ways that are the other side of the one-way street that the user's line follows at vertex v.

        That is the nearest one that runs against it, and beyond the line where the line is clearly beside that street:
        not a side of the next road, which another line of the user stands for.
        """
        if v is None:
            return set()
        if v not in halves_at:
            p, best = spot[v], set()
            near = index.around(*np.floor(p / CELL).astype(int).tolist(), 2)
            near = near[car[near] & (flow[near] != 0)] if len(near) else near
            t = np.clip(((p - segs[near, :2]) * index.dir[near]).sum(1), 0, index.len[near])
            to = segs[near, :2] + index.dir[near] * t[:, None] - p
            road = {road_of[n] for n, hs in meets.get(v, {}).items() if hs}
            others = [sum(c for n, c in votes.get(g, {}).items() if road_of[n] not in road) for g in near.tolist()]
            free = np.array(others) * opt.step_m <= 0.5 * index.len[near]
            for h in (h for h in followed_at(v) if flow[h]):
                a, (here,) = ways[own[h]][1], to[near == h] if (near == h).any() else np.zeros((1, 2))
                against = free & ((index.dir[near] * flow[near][:, None]) @ (index.dir[h] * flow[h]) < -0.8)
                same = np.array([ways[own[g]][1]["highway"] == a["highway"] and
                                 norm_name(ways[own[g]][1].get("name")) == norm_name(a.get("name")) for g in near.tolist()], bool)
                far = np.where(against & (np.hypot(*to.T) <= opt.divided_major_m), np.hypot(*(to - here).T), np.inf)
                beyond = np.where((to @ here <= 0) | (np.hypot(*here) < 3.0), far, np.inf)
                far = np.where(same, beyond if np.isfinite(beyond).any() else far, np.inf)
                against &= same
                if np.isfinite(far).any():
                    g = near[far.argmin()]
                    touch = set(sp[own == own[g]].ravel().tolist())     # and the ways that go on from it
                    best |= {int(own[k]) for k in near[against].tolist() if own[k] == own[g] or touch & set(sp[k].tolist())}
            halves_at[v] = best
        return halves_at[v]

    def half(g, v):
        """Is OSM street g one side of a divided road that the user drew as one line, with v on that line?"""
        if not flow[g] or v is None:
            return False
        if v in median:
            return True
        if sum(c for n, c in votes.get(g, {}).items() if n not in centre) * opt.step_m > 0.5 * index.len[g]:
            return False        # the user has this side as well
        return own[g] in other_half(v)

    def on_the_way(g, v):
        """Does a street that ends at v, on a road the user's line follows, cross OSM street g before it gets there?

        A one-way street against that road is no such street: it may be the near side of a divided road, where the
        street ends, unless the street stops just beside the road and another line of the user stands for g.
        """
        goal = followed_at(v)
        if v in median or not goal or half(g, v) or own[g] in {own[h] for h in goal}:
            return False
        if v in touched and sum(c for n, c in votes.get(g, {}).items() if n not in centre) * opt.step_m > 0.5 * index.len[g]:
            return True
        return not any(flow[g] * flow[h] * (index.dir[g] @ index.dir[h]) < -0.8 for h in goal)

    def near_side(found, v):
        """The side that a street comes to first, of one-way streets it crosses, from place v on the one line outwards.

        The others are service roads and ramps beside the road, or sides of the next road. Both sides are crossed when
        the line lies beyond the far one.
        """
        return next((g for g in found[::-1] if own[g] in sides_at.get(v, ())), found[0])

    def crossed_sides(a, p, v):
        """The one-way streets between a and p, a place v on the user's one line, from p outwards."""
        c = np.unique(np.concatenate([index.around(*np.floor(q / CELL).astype(int).tolist()) for q in (a, p)])).astype(int)
        t, _, ok = _cross(a, p, segs[c])
        return [g for _, g in sorted(zip(t[ok].tolist(), c[ok].tolist()), reverse=True) if land[g] and half(g, v)]

    def reaches(seg, g, p):
        """Do cars get from OSM segment seg near p to the road of segment g within the width of a divided road?"""
        near = index.around(*np.floor(p / CELL).astype(int).tolist(), 2)
        links = defaultdict(list)       # node -> [(neighbour, metres)]
        for h in (h for h in near[car[near]].tolist() if _drives(ways[own[h]][1])):
            for a, b in (sp[h], sp[h][::-1]):
                links[int(a)].append((int(b), float(index.len[h])))
        goal = set(sp[own == own[g]].ravel().tolist())
        off = np.hypot(*(segs[seg].reshape(2, 2) - p).T) - SIDE_M      # its other end may be far from here
        seen, heap = set(), [(max(d, 0.0), int(k)) for d, k in zip(off.tolist(), sp[seg]) if d <= opt.divided_m]
        while heap:
            d, k = heapq.heappop(heap)
            if k in goal:
                return True
            if k not in seen:
                seen.add(k)
                for to, size in links.get(k, ()):
                    if to not in seen and d + size <= opt.divided_m:
                        heapq.heappush(heap, (d + size, to))
        return False

    def known_at(n, pos):
        """The OSM segment that user line n follows nearest to a position, or -1."""
        row = followed[start[n]:start[n + 1]]
        on = np.flatnonzero(row >= 0)
        return int(row[on[np.abs(parts[n][0][on] - pos).argmin()]]) if len(on) else -1

    def straight(a, g):
        """The node straight ahead of point a on the road of segment g: cars drive against a link that runs along it."""
        h, d, w = index.nearest(a[None], opt.divided_m, ok=own == own[g])
        if h[0] < 0 or not joinable[h[0]]:
            return None
        way = segs[h[0], :2] + w[0] * (segs[h[0], 2:] - segs[h[0], :2]) - a
        if d[0] > 1.0 and abs(way @ index.dir[h[0]]) > 0.87 * d[0]:     # it is beyond the end of that road
            return None
        return attach(int(h[0]), float(w[0]))

    def last_metres(n, pos, p, g):
        """What to do between OSM street g, one side of a divided road, and the known part of user line n up to pos.

        Nothing (None) when that street reaches the road, else the two nodes to link, or () if they must not be linked.
        """
        known = known_at(n, pos)
        if known < 0:
            return ()
        if reaches(known, g, p):
            return None
        _, _, t = index.nearest(p[None], SIDE_M, ok=np.arange(len(segs)) == g)
        place = segs[g, :2] + t[0] * (segs[g, 2:] - segs[g, :2])
        k, _, u = index.nearest(place[None], opt.divided_m, ok=own == own[known])
        if k[0] < 0 or not joinable[k[0]] or not joinable[g]:
            return ()
        there = straight(segs[k[0], :2] + u[0] * (segs[k[0], 2:] - segs[k[0], :2]), g)
        return (attach(int(k[0]), float(u[0])), there) if there is not None else ()

    def skipped(node, p, n, v):
        """OSM nodes where the way from the end of a known street to p, on its new part, crosses other streets.

        No node when it goes to v on the user's one line for a divided road and crosses a side of it: that opens the median.
        """
        a = place(node)
        c = index.around(*np.floor(a / CELL).astype(int).tolist())
        c = c[join[n][c] & joinable[c]] if len(c) else c
        if not len(c) or math.dist(a, p) > 15.0:
            return []
        t, u, ok = _cross(a, p, segs[c])
        found = [f for f in sorted(zip(t[ok].tolist(), c[ok].tolist(), u[ok].tolist())) if node not in ways[own[f[1]]][2]]
        return [] if any(half(g, v) for _, g, _ in found) else [attach(g, uu) for _, g, uu in found]

    for piece, (n, lo, hi, cum) in enumerate(pieces):
        q, vs, seen = lines[n], vid[n], len(rep["issues"])
        tags = dict(user[n][1])
        tags.setdefault("highway", "residential")
        mid = np.flatnonzero((cum > lo + 1e-6) & (cum < hi - 1e-6)).tolist()
        # (position, point, user vertex or None)
        path = [(lo, _at(q, cum, lo), vs[0] if lo == 0 else None)]
        path += [(cum[k], q[k], vs[k]) for k in mid]
        path += [(hi, _at(q, cum, hi), vs[-1] if hi == cum[-1] else None)]
        over = _bridge(tags)
        if not over and not kind[n] and hi - lo <= 2 * opt.divided_major_m and (path[0][2] is None) != (path[-1][2] is None):
            # the end of a known street: is it only the way from the side of a divided road to the user's one line?
            (pos, stop, _), (_, end, v) = path[::1 if path[0][2] is None else -1][::len(path) - 1]
            along = (end - stop) / max(float(np.hypot(*(end - stop))), 1e-9)
            g = int(index.nearest(stop[None], SIDE_M, np.array([[-along[1], along[0]]]), 70.0, car & (flow != 0))[0][0])
            if g >= 0:      # another new street that joins before the road is reached needs this piece
                side = segs[g, :2] + np.clip((stop - segs[g, :2]) @ index.dir[g], 0, index.len[g]) * index.dir[g]
                inner = [q[k] for k in mid if used[vs[k]] > 1] + [r[1] for r in meet[piece]]
                if any(0 < (p - stop) @ along < (side - stop) @ along for p in inner):
                    g = -1
                found = crossed_sides(stop, end, v) if g >= 0 and v in matched_at else []
                ahead = near_side(found, v) if found else g
                if own[ahead] != own[g] and own[g] not in sides_at.get(v, ()) and not reaches(known_at(n, pos), ahead, stop):
                    g = -1      # a service road: the road is still ahead
            if v in matched_at and g >= 0 and half(g, v):
                link = last_metres(n, pos, stop, g)
                if link and math.dist(place(link[0]), place(link[1])) <= 0.05:
                    link = ()           # two nodes of OSM at one place: a street between them would have no length
                rep["issues"].append(("end not connected" if link == () else "ends in the median, joined to one side",
                                      n, None, stop))
                # OSM draws that street, but not its last metres to the road
                if link:
                    piece_of[-(len(added) + 1)] = piece
                    added.append((-(len(added) + 1), tags, list(link if path[0][2] is None else link[::-1])))
                    rep["new_ways"].append(n)
                    rep["new"] += 1
                    rep["new_km"] += (hi - lo) / 1000
                continue
        if unknown[n] and tags["highway"] in CAR and rules.oneway(tags) == "B":
            other = _other_side(parts[n], lo, hi, tags, ways, own, index, car & (flow != 0), flow, opt)
            if other:
                tags["oneway"] = other
                rep["issues"].append(("direction taken from the other side of the road", n, None, _at(q, cum, (lo + hi) / 2)))
        # crossings with OSM
        cuts = []
        for k in range(len(path) - 1):
            p1, p2 = path[k][1], path[k + 1][1]
            a, b = np.floor(np.minimum(p1, p2) / CELL).astype(int), np.floor(np.maximum(p1, p2) / CELL).astype(int)
            cs = [index.cells[(i, j)] for i in range(a[0], b[0] + 1) for j in range(a[1], b[1] + 1)
                  if (i, j) in index.cells]
            if not cs:
                continue
            c = np.unique(np.concatenate(cs))
            t, u, ok = _cross(p1, p2, segs[c])
            for g, tt, uu in zip(c[ok].tolist(), t[ok].tolist(), u[ok].tolist()):
                if not land[g]:
                    continue
                cuts.append((path[k][0] + tt * (path[k + 1][0] - path[k][0]), g, uu))
        cuts.sort()
        ends, missed, sided = {}, {0: [], 1: []}, None
        for side, item in ((0, path[0]), (1, path[-1])):
            v = item[2]
            if v is None and (n, item[0]) in shut_ends:
                closed_off.add((piece, side))
                continue        # the rest of this street is for walking or cycling: it ends here
            tied = v is None or v in matched_at     # the user's own data joins a known street here
            if kind[n]:
                if (piece, side) in stuck:
                    ends[side] = (item[0], user_node(*stuck[piece, side]))
                elif tied or degree[v] < 2:
                    node = landing(item[1], opt.path_m if kind[n] == 1 and not tied else opt.landing_m,
                                   None if tied else across, kind[n] > 1, n)
                    if node is not None:
                        ends[side] = (item[0], node)
                    elif tied or kind[n] > 1:
                        rep["issues"].append(("end not connected", n, None, item[1]))
                    else:                           # a path may end anywhere
                        g, d, _ = index.nearest(item[1][None], opt.report_m, ok=ground)
                        if g[0] >= 0:
                            rep["issues"].append(("near miss", n, round(float(d[0]), 1), item[1]))
                continue
            stop = None
            if v is not None and v not in median and join[n] is car:
                # where the user's own streets meet, the direction does not matter
                stop = dead_end(item[1], None if tied else q[::1 if side else -1])[0]
            if stop is not None:                    # the OSM street that the user's street goes on with
                ends[side] = (item[0], int(ids[stop]))
            elif tied:
                halves = {c[1] for c in cuts if half(c[1], v)}
                # stop at the first street crossed near the end: a centreline ends in the
                # median of a divided road, and must not open that median
                near = [] if over else [
                    c for c in cuts if join[n][c[1]] and joinable[c[1]]
                    and (c[0] - lo if side == 0 else hi - c[0]) <=
                    (2 * opt.divided_major_m if c[1] in halves else 15.0)       # twice the width: it may come at a slant
                    and not (v is not None and on_the_way(c[1], v))]
                if v is None and near:      # it goes on from its known part, which may have reached a street just before
                    c = min(near) if side == 0 else max(near)
                    near = [c] if abs(c[0] - item[0]) < index.nearest(item[1][None], SIDE_M, ok=join[n] & joinable)[1][0] else []
                    g = known_at(n, item[0])
                    if near and g >= 0 and join[n] is car and own[g] != own[c[1]] and not reaches(g, c[1], item[1]):
                        near = []       # it has not: that street is crossed on the way from the end of the known part
                # a service road before the divided road is crossed on the way to its side
                facing = sorted((c for c in near if c[1] in halves), reverse=side == 1)
                if near:
                    goal = {own[h] for h in followed_at(v)}     # the street that the user's line follows there
                    # but not over a one-way street that may be the near side of a divided road
                    if other_half(v) or not any(
                            own[g] not in goal and flow[g] * flow[h] * (index.dir[g] @ index.dir[h]) < -0.8
                            for _, g, _ in near for h in followed_at(v)):
                        near = [c for c in near if own[c[1]] in goal] or near
                    c = max(near) if side == 0 else min(near)
                    if facing:
                        g = near_side([c[1] for c in facing], v)
                        c = next(c for c in facing if c[1] == g)
                    # a short line may be the link between the two sides itself: then it crosses nothing before its end.
                    # The end of a known street is no such link
                    if (hi - lo) > 30.0 or c[1] in halves and path[side - 1][2] is None or (
                            v in median or c[1] in halves) and (hi - c[0] if side == 0 else c[0] - lo) > 5.0:
                        p = segs[c[1], :2] + c[2] * (segs[c[1], 2:] - segs[c[1], :2])
                        node = junction(p, 1.0, join[n])
                        ends[side] = (c[0], node)
                        if c[1] in halves:
                            sided = side, c[1]
                            rep["issues"].append(("ends in the median, joined to one side", n, None, p))
                        continue
                reach = opt.divided_major_m if v in median else opt.divided_m
                ends[side] = (item[0], junction(item[1], reach, join[n]))
                if v is None and not over and ends[side][1] is not None:
                    missed[side] = skipped(ends[side][1], item[1], n, path[side - 1][2])
            elif degree[v] < 2:
                g, d, t = index.nearest(item[1][None], opt.report_m, ok=join[n])
                if g[0] >= 0 and d[0] <= opt.snap_m:
                    ends[side] = (item[0], junction(item[1], opt.snap_m, join[n]))
                elif (piece, side) in stuck:
                    ends[side] = (item[0], user_node(*stuck[piece, side]))
                elif g[0] >= 0:
                    rep["issues"].append(("near miss", n, round(float(d[0]), 1), item[1]))
        lo2 = ends[0][0] if 0 in ends else lo
        hi2 = ends[1][0] if 1 in ends else hi
        stops = [(pos, p, v, None) for pos, p, v in path + meet[piece] if lo2 < pos < hi2]
        for pos, g, uu in cuts:
            if not lo2 + (path[0][2] is not None) < pos < hi2 - (path[-1][2] is not None):
                continue        # so close to an end of the line it is that end, not a crossing
            o = ways[own[g]][1]
            if kind[n] and (over or _bridge(o) or o.get("highway") in NO_NEW_JUNCTION):
                continue        # people get to the other side, and the road below or beside them stays as it is
            if over or _bridge(o):
                rep["issues"].append(("passes over or under", n, int(ways[own[g]][0]), None))
            elif o.get("highway") in NO_NEW_JUNCTION:
                rep["issues"].append(("crosses a highway, not joined", n, int(ways[own[g]][0]), None))
            else:
                stops.append((pos, None, None, attach(g, uu)))
        if not over and tags["highway"] in CAR and tags["highway"] not in NO_NEW_JUNCTION and len(loose):
            line = np.array([p for _, p, _ in path])
            low, high = line.min(0) - opt.report_m, line.max(0) + opt.report_m
            box = by_x[np.searchsorted(loose_x, low[0]):np.searchsorted(loose_x, high[0], "right")]
            for k in np.sort(box[(loose_xy[box, 1] >= low[1]) & (loose_xy[box, 1] <= high[1])]).tolist():
                d, pos = _project(loose_xy[k], path)
                to = _at(q, cum, pos) - loose_xy[k]
                way_out, driveway = points[int(loose[k])]
                if d > opt.snap_m and (driveway or to @ way_out < 0.7 * d):
                    continue        # it ends beside the street, not on its way to it
                node = int(ids[loose[k]])
                if d > opt.report_m or node in (e[1] for e in ends.values()):
                    continue
                if d <= opt.snap_m and lo2 < pos < hi2:
                    stops.append((pos, None, None, node))
                elif d <= opt.snap_m:       # at the end, where only user streets meet
                    side = 0 if pos <= lo2 else 1
                    if side not in ends and path[0 if side == 0 else -1][2] is not None:
                        weld_node.setdefault(path[0 if side == 0 else -1][2], node)
                else:
                    rep["issues"].append(("OSM street ends near your street", n, round(d, 1), loose_xy[k]))
        stops.sort(key=lambda r: r[0])

        first = ends[0][1] if 0 in ends else None
        last = ends[1][1] if 1 in ends else None
        for side, node in ((0, first), (1, last)):
            if side in ends and node is None:
                rep["issues"].append(("end not connected", n, None, path[0 if side == 0 else -1][1]))
        # (position, point of the user, node or None for a point that only gives the street its shape, user vertex)
        row = [(lo2, path[0][1], first if first is not None else user_node(path[0][1], path[0][2]), None)]
        row += [(lo2, path[0][1], node, None) for node in missed[0]]
        for pos, p, v, node in stops:
            if node is None and v in matched_at:
                reach = opt.divided_major_m if v in median else opt.divided_m
                node = junction(p, reach, join[n])      # a side street of a known street
                met = [r[0] for r in row if r[2] == node] + ([hi2] if node == last else []) if node is not None else []
                if any(abs(pos - m) <= 5.0 + 1.5 * math.dist(p, _at(q, cum, m)) for m in met):
                    continue        # the street goes through there already: not back to it, unless it is drawn as a loop
            if node is None and (used[v] != 1 or v in weld_node):
                node = user_node(p, v)
            row.append((pos, _at(q, cum, pos) if p is None else p, node, v))
        row += [(hi2, path[-1][1], node, None) for node in missed[1][::-1]]
        row.append((hi2, path[-1][1], last if last is not None else user_node(path[-1][1], path[-1][2]), None))
        if first is not None and first == last and math.dist(row[0][1], row[-1][1]) > opt.weld_m and (
                hi2 - lo2 > sum(math.dist(r[1], place(first)) for r in (row[0], row[-1]))
                or any(r[2] is not None for r in row[1:-1])):
            # an open line, longer than the move of its ends or joined by other streets: each end joins the street there
            g, _, t = index.nearest(np.array([row[0][1], row[-1][1]]), opt.divided_m, ok=join[n] & joinable)
            if (g >= 0).all():
                a, b = attach(int(g[0]), float(t[0])), attach(int(g[1]), float(t[1]))
                if a != b:
                    row = [(*row[0][:2], a, None), *row[1:-1], (*row[-1][:2], b, None)]
        row = _untangle(row, place)
        if sided and len(row) == 2 and hi - lo <= 2 * opt.divided_major_m and None not in (row[0][2], row[1][2]):
            side, g = sided
            a, b = place(row[1 - side][2]), place(row[side][2])
            on = abs((b - a) @ index.dir[g])
            if on > 0.87 * math.dist(a, b) and math.sqrt(max((b - a) @ (b - a) - on * on, 0.0)) <= opt.divided_m:
                # the known street ends beside that place, and near the road
                node = straight(a, g)
                if node is None:
                    rep["issues"].append(("end not connected", n, None, a))
                    continue
                row[side] = (*row[side][:2], node, None)
        fixed = [place(r[2]) for r in row if r[2] is not None]      # no second node for the shape at such a place
        row = [r for r in row if r[2] is not None or all(math.dist(r[1], at) > 0.05 for at in fixed)]
        refs = [user_node(p, v) if node is None else node for _, p, node, v in row]
        refs = [r for k, r in enumerate(refs) if k == 0 or r != refs[k - 1]]
        if len(refs) >= 2:
            piece_of[-(len(added) + 1)] = piece
            added.append((-(len(added) + 1), tags, refs))
            rep["new_ways"].append(n)
            rep["new"] += 1
            rep["new_km"] += (hi - lo) / 1000
        elif sided:         # both ends at one place: nothing is added, so do not say that it was joined
            said = "ends in the median, joined to one side"
            rep["issues"][seen:] = [("end not connected", *i[1:]) if i[0] == said else i for i in rep["issues"][seen:]]

    pairs = _confidence(followed, first_match, all_s, all_u, line_of, user, ways, own, index, car, max(spread, 3.0) / 3,
                        opt.step_m)
    weak = _weak(pairs, parts, opt, rep)
    silent = centre | {n for n, u in enumerate(unknown) if u}       # their direction is not the user's word
    _one_way_ahead(added, ways, own, sp, ids, index, car, flow, node_xy, new_nodes, unknown, rep)
    out = _apply_names(ways, own, a_pos, index.len, votes, user, ins, silent, opt.names, weak, rep)
    _side_links(ways, own, sp, taken, flow, index, votes, ids, node_xy, rep)
    added, piece_of = _off_one_ways(added, piece_of, out, lines, ids, place, opt, rep)
    out += added
    doubt = [n for n in doubt if n not in centre]
    out += _missing_links(out, doubt, lines, user, ids, node_xy, new_nodes, weld_node, len(added),
                          _Corners(vid, meets, segs, index, spread, sp, flow), car, unknown, opt, rep)
    _join_gaps(out, {(w, side) for w, k in piece_of.items() for side in (0, 1) if (k, side) in closed_off},
               ids, node_xy, new_nodes, opt, rep, blocks)
    _check_intact(ways, out)
    if parcels is not None:
        every = np.vstack([node_xy] + [np.reshape(p, (1, 2)) for p in new_nodes])
        low, high = every.min(0) - PASSAGE_EDGE_M, every.max(0) + PASSAGE_EDGE_M
        _passages(out, parcels, tuple(float(v) for x, y in (low, high) for v in (x / kx + lon0, y / ky + lat0)), metres,
                  ids, node_xy, new_nodes, rep)
    _islands(out, rep, new_nodes)
    if new_nodes:
        p = np.array(new_nodes)[::-1]
        ids = np.concatenate([np.arange(-len(p), 0), ids])
        lons = np.concatenate([p[:, 0] / kx + lon0, lons])
        lats = np.concatenate([p[:, 1] / ky + lat0, lats])
    rep["issues"] = [(k, n, v, None if p is None else (p[0] / kx + lon0, p[1] / ky + lat0))
                     for k, n, v, p in rep["issues"]]
    rep["links"] = [link[:4] + tuple((float(p[0] / kx + lon0), float(p[1] / ky + lat0)) for p in link[4:])
                    for link in rep["links"]]
    rep["issues"].sort(key=lambda i: PRIORITY.get(i[0], 2))
    log("user lines: %d, same street %.1f km, new %.1f km in %d pieces, closed to cars in OSM %.1f km, "
        "renamed %d ways, to review %d"
        % (len(user), rep["same_km"], rep["new_km"], rep["new"], rep["closed_km"], rep["renamed"],
           len(rep["issues"])))
    return out, ids, lons, lats, rep


class _Corners(object):
    """Which OSM node is a user junction? The one on the OSM streets that the user's streets there follow.

    Distance alone picks a wrong node in a rough drawing; the streets that meet at the junction do not.
    """

    def __init__(self, vid, meets, segs, index, spread, sp, flow):
        self.vid, self.meets, self.segs, self.index, self.sp, self.flow = vid, meets, segs, index, sp, flow
        self.sigma = min(max(spread / 3, 1.0), 5.0)

    def best(self, ends, points, nodes, node_xy):
        """The node per end (user line, 0 or -1) at a point, or None, and the votes of the other streets there.

        nodes: the ids to choose from, within 15 m; the first of equals. node_xy: where they are.
        """
        got = [(None, 0)] * len(ends)
        if not len(nodes):
            return got
        cell = np.floor(node_xy / CELL).astype(np.int64)
        code = cell[:, 0] * (1 << 32) + cell[:, 1]
        order = np.argsort(code, kind="stable")
        code, around = code[order], np.array([(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)])
        for lo in range(0, len(ends), SQUARES):
            some, p = ends[lo:lo + SQUARES], points[lo:lo + SQUARES]
            at = np.floor(p / CELL).astype(np.int64)
            want = (at[:, :1] + around[:, 0]) * (1 << 32) + at[:, 1:] + around[:, 1]
            begin = np.searchsorted(code, want).ravel()
            many = np.searchsorted(code, want, "right").ravel() - begin
            r = order[np.arange(int(many.sum())) + np.repeat(begin - (np.cumsum(many) - many), many)]
            e = np.repeat(np.repeat(np.arange(len(some)), len(around)), many)
            keep = np.hypot(*(node_xy[r] - p[e]).T) <= 15.0
            r, e = r[keep], e[keep]
            if not len(r):
                continue
            # the segments that each user line follows at each end
            segs, line, own, count = [], [], [], []
            for n, k in some:
                size = len(segs)
                for m, gs in self.meets.get(self.vid[n][k], {}).items():
                    segs += gs
                    line += [len(own)] * len(gs)
                    own.append(m == n)
                count.append(len(segs) - size)
            count, line, segs, own = np.array(count), np.array(line, np.int64), np.array(segs, int), np.array(own, bool)
            votes = np.zeros((2, len(r)), int)
            if len(segs):
                many = count[e]
                pair = np.repeat(np.arange(len(r)), many)
                row = np.arange(len(pair)) + np.repeat((np.cumsum(count) - count)[e] - (np.cumsum(many) - many), many)
                q, g = node_xy[r[pair]], segs[row]
                t = np.clip(((q - self.segs[g, :2]) * self.index.dir[g]).sum(1), 0, self.index.len[g])
                on = np.hypot(*(q - self.segs[g, :2] - self.index.dir[g] * t[:, None]).T) < 0.5
                hit = np.unique(pair[on].astype(np.int64) * len(own) + line[row[on]])     # a line votes once
                pair, mine = hit // len(own), own[hit % len(own)]
                votes = [np.bincount(pair[mine == same], minlength=len(r)) for same in (False, True)]
            score = votes[0] + 0.5 * votes[1] - 0.5 * ((node_xy[r] - p[e]) ** 2).sum(1) / self.sigma ** 2
            top = np.lexsort((-score, e))
            top = top[np.r_[True, e[top][1:] != e[top][:-1]]]
            for i, k, v in zip(e[top].tolist(), r[top].tolist(), votes[0][top].tolist()):
                got[lo + i] = nodes[k], v
        return got


def _flat(rows, ids, node_xy, new_nodes):
    """The node ids of many ways in one array, with their places, whether they are known, and the row of each."""
    flat = np.fromiter((r for refs in rows for r in refs), np.int64)
    way = np.repeat(np.arange(len(rows)), np.array([len(refs) for refs in rows], int))
    k = np.minimum(np.searchsorted(ids, flat), len(ids) - 1)
    known, xy = (flat < 0) | (ids[k] == flat), node_xy[k]
    if new_nodes:
        xy[flat < 0] = np.array(new_nodes)[-flat[flat < 0] - 1]
    return flat, xy, known, way


def _missing_links(ways, doubt, lines, user, ids, node_xy, new_nodes, weld_node, count, corners, car, unknown, opt, rep):
    """Network test of user streets that lie on an OSM street: can traffic really pass?

    A gap of a few metres or a missing link beside a parallel street cannot be seen from
    distances alone. If the network joins the two ends by a path of about the same length,
    the street is the same. If not, it is reported. With options.links a gap up to noise_m
    is also closed, but only where OSM joins the ends in neither direction: a link beside a
    one-way street would open it against the traffic.
    """
    def at(r):
        return new_nodes[-r - 1] if r < 0 else node_xy[np.searchsorted(ids, r)]

    graph, beside, drives, one = defaultdict(list), defaultdict(set), [], []
    for _, tags, refs in ways:
        if "highway" in tags:       # closed to cars or not: a street that goes on is not a dead end
            for a, b in zip(refs, refs[1:]):
                beside[a].add(b)
                beside[b].add(a)
        if rules.modes(tags)[0]:
            drives.append(refs)
            one.append(rules.oneway(tags))
    flat, spots, known, way = _flat(drives, ids, node_xy, new_nodes)
    row = np.sort(np.unique(flat, return_index=True)[1])      # each node once, in the order of the ways
    row = row[known[row]]
    nodes, nodes_xy = flat[row].tolist(), spots[row]
    where = dict(zip(nodes, nodes_xy))
    k = np.flatnonzero(known[:-1] & known[1:] & (way[:-1] == way[1:])) if len(flat) else np.zeros(0, int)
    size = np.hypot(*(spots[k] - spots[k + 1]).T)
    for a, b, d, w in zip(flat[k].tolist(), flat[k + 1].tolist(), size.tolist(), way[k].tolist()):
        if one[w] != "TF":
            graph[a].append((b, d))
        if one[w] != "FT":
            graph[b].append((a, d))

    def nodes_at(ends):
        """{end: node} for ends (user line, 0 or -1 for its first or last vertex) and whether that is certain.

        (None, True): OSM has nothing there, neither a node nor a street.
        """
        got, look, far = {}, [], 3 * corners.sigma
        for n, k in ends:
            v = corners.vid[n][k]
            if weld_node.get(v) in where:
                got[n, k] = weld_node[v], True
            else:
                look.append((n, k))
        if not look:
            return got
        points, lost = np.array([lines[n][k] for n, k in look]), []
        for i, (end, (r, votes)) in enumerate(zip(look, corners.best(look, points, nodes, nodes_xy))):
            d = 99.0 if r is None else float(np.hypot(*(where[r] - points[i])))
            got[end] = r, bool(votes) or d < 1.0
            if d > far:
                lost.append(i)
        if lost:
            for i, g in zip(lost, corners.index.nearest(points[lost], far, ok=car)[0].tolist()):
                if g < 0:
                    got[look[i]] = None, True
        return got

    def reach(a, b, limit):
        dist, heap = {a: 0.0}, [(0.0, a)]
        while heap:
            c, u = heapq.heappop(heap)
            if u == b:
                return True
            if c > dist[u]:
                continue
            for v, w in graph[u]:
                if c + w <= limit and c + w < dist.get(v, 1e18):
                    dist[v] = c + w
                    heapq.heappush(heap, (c + w, v))
        return False

    def runs_through(n, i, j, limit):
        """Do the OSM streets that line n follows at its ends i and j lead from one to the other?"""
        got = []
        for k in (i, j):
            gs = set(corners.meets.get(corners.vid[n][k], {}).get(n, ()))
            got.append((gs, {int(r) for g in gs for r in ids[corners.sp[g]]}))
        (g1, r1), (g2, r2) = got
        far = {(k, r): float(np.hypot(*(at(r) - lines[n][k]))) for k, rs in ((i, r1), (j, r2)) for r in rs}
        return bool(g1 & g2) or any(
            x != y and reach(x, y, limit - far[i, x] - far[j, y]) for x in r1 for y in r2)

    # a detour this much longer than the user's line is still the same street, from the drawing error
    slack = 4 * max(corners.sigma, 1.0) if opt.links else 4 * opt.match_m
    out, chain = [], []

    def add(n, a, b, ln):
        t = dict(user[n][1])
        t.setdefault("highway", "residential")
        out.append((-(count + len(out) + 1), t, [a, b]))
        d, o = float(np.hypot(*(where[a] - where[b]))), rules.oneway(t)
        if o != "TF":
            graph[a].append((b, d))
        if o != "FT":
            graph[b].append((a, d))
        rep["new_ways"].append(n)
        rep["new"] += 1
        rep["new_km"] += ln / 1000

    doubt = [n for n in doubt if rules.modes(dict(user[n][1], highway=user[n][1].get("highway", "residential")))[0]]
    node = nodes_at([(n, k) for n in doubt for k in (0, -1)])
    for n in doubt:
        q, tags = lines[n], user[n][1]
        ln = float(np.hypot(*np.diff(q, axis=0).T).sum())
        (a, sure_a), (b, sure_b) = node[n, 0], node[n, -1]
        if opt.links and ((a is None and sure_a) or (b is None and sure_b)):
            chain.append((n, a if sure_a else None, b if sure_b else None, sure_a and sure_b, ln))
            continue
        if a is None or b is None or a == b:
            continue
        o, limit = rules.oneway(tags), 1.3 * ln + slack
        need = ([(a, b)] if o != "TF" else []) + ([(b, a)] if o != "FT" else [])
        lost = [p for p in need if not reach(p[0], p[1], limit)]
        if not lost:
            continue
        if len(need) == 2 and len(lost) == 1:
            if not unknown[n]:
                rep["issues"].append(("one-way in OSM, two-way in your data", n, round(ln), q[len(q) // 2]))
            continue
        blocked = reach(a, b, limit) or reach(b, a, limit)
        # longer than drawing noise: only where an OSM street stops at one of the ends
        stops = any(len(beside[r]) == 1 for r in (a, b))
        straight = ln <= 1.1 * float(np.hypot(*(q[-1] - q[0])))
        if not opt.links or blocked or (ln > opt.noise_m and not (stops and straight)) or not (sure_a and sure_b)\
                or abs(np.hypot(*(where[a] - where[b])) - np.hypot(*(q[-1] - q[0]))) > opt.match_m:
            if ln > opt.noise_m and all(runs_through(n, *((0, -1) if p == (a, b) else (-1, 0)), limit) for p in lost):
                continue        # not the right nodes: the OSM streets beside both ends are joined
            sides = [g for k in (0, -1) for gs in corners.meets.get(corners.vid[n][k], {}).values() for g in gs]
            divided = any(corners.flow[g] for g in sides)
            rep["issues"].append(("not joined across a one-way or divided OSM road" if divided else
                                  "joined in your data, not in OSM", n, round(ln), q[len(q) // 2]))
            continue
        add(n, a, b, ln)
    # several short lines in a row that OSM lacks: added when they join places the network does not join
    up = {}

    def top(v):
        while up.setdefault(v, v) != v:
            v = up[v]
        return v

    vid, groups = corners.vid, defaultdict(list)
    for n, a, b, _, _ in chain:
        if a is None and b is None:
            up[top(vid[n][0])] = top(vid[n][-1])
    for item in chain:
        n, a, b = item[:3]
        groups[top(vid[n][0] if a is None else vid[n][-1])].append(item)
    for items in groups.values():
        ends = sorted({r for i in items for r in i[1:3] if r is not None})
        ln = sum(i[4] for i in items)
        limit = 1.3 * ln + slack
        apart = [(a, b) for a in ends for b in ends if a < b and not reach(a, b, limit) and not reach(b, a, limit)]
        if not apart or not all(i[3] for i in items) or ln > 2 * opt.noise_m:
            if apart:
                n = items[0][0]
                rep["issues"].append(("joined in your data, not in OSM", n, round(ln), lines[n][0]))
            continue
        for n, a, b, _, size in items:
            pair = []
            for r, k in ((a, 0), (b, -1)):
                if r is None:
                    v = vid[n][k]
                    if v not in weld_node:
                        new_nodes.append(lines[n][k])
                        weld_node[v] = -len(new_nodes)
                    r = weld_node[v]
                    where[r] = at(r)
                pair.append(r)
            if pair[0] != pair[1]:
                add(n, pair[0], pair[1], size)
    return out


def _foot(p, line):
    """(distance from point p to a line of points, nearest place on the line)."""
    a, d = line[:-1], np.diff(line, axis=0)
    t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    feet = a + d * t[:, None]
    off = np.hypot(*(feet - p).T)
    k = int(off.argmin())
    return float(off[k]), feet[k]


def _off(p, line):
    """Distance from point p to a line of points."""
    return _foot(p, line)[0]


def _off_one_ways(added, piece_of, ways, lines, ids, place, opt, rep):
    """Take the steps out of the new streets that lie on a one-way OSM street and allow the other direction too.

    An end that moves to a junction, or a line that joins or crosses a street at a slant, leaves such a step of a few
    metres. Two nodes so close are one place: the one goes where no other street joins. If streets join at both, the step
    stays, because leaving it out would cut a way through. A longer step along the street is left out, as a review point:
    the one-way street already joins its two ends, in the direction that is allowed. A street that the user drew beside the
    one-way street, such as the other side of the road, keeps its steps. Returns the new streets, with new ids, and their
    pieces.
    """
    def has(node):
        k = int(np.searchsorted(ids, node))
        return node < 0 or k < len(ids) and ids[k] == node

    ahead, ends = defaultdict(set), set()       # node -> the next nodes on one-way streets; nodes with such a street behind
    for _, tags, refs in ways:
        way = rules.oneway(tags) if _drives(tags) else "B"
        if way != "B":
            for a, b in zip(refs, refs[1:]):
                if not (has(a) and has(b)):
                    continue        # an extract may leave out nodes
                ahead[a if way == "FT" else b].add(b if way == "FT" else a)
                ends.add(b if way == "FT" else a)

    def runs(step):
        """Does a one-way street go from the first to the last node of this step of a new street, on the step itself?"""
        if step[0] not in ahead or step[-1] not in ends:
            return False
        line, street = np.array([place(r) for r in step]), [step[0]]
        while street[-1] != step[-1]:
            near = [n for n in ahead.get(street[-1], ()) if n not in street and _off(place(n), line) <= ON_STREET_M]
            if not near:
                return False
            street.append(step[-1] if step[-1] in near else min(near, key=lambda n: math.dist(place(n), place(street[-1]))))
        street = np.array([place(r) for r in street])
        return all(_off(p, street) <= ON_STREET_M for p in line)

    def drawn(step, n):
        """How far beside this step the user's line runs along it, or None if it runs across it or only touches it."""
        a, b = place(step[0]), place(step[-1])
        (off_a, foot_a), (off_b, foot_b) = _foot(a, lines[n]), _foot(b, lines[n])
        size, there = math.dist(a, b), math.dist(foot_a, foot_b)
        same_way = abs(float((b - a) @ (foot_b - foot_a))) >= 0.94 * size * there       # up to 20 degrees
        return (off_a + off_b) / 2 if same_way and there >= 0.5 * size else None

    kept, pieces, new_lines = [], {}, []
    used, nodes = Counter(r for _, _, refs in added for r in refs), Counter(r for _, _, refs in ways for r in set(refs))
    for (w, tags, refs), n in zip(added, rep["new_ways"]):
        parts, way = [refs], rules.oneway(tags)
        if tags["highway"] in CAR:
            # the steps between places where other streets join; the other points only give the street its shape
            at = [k for k, r in enumerate(refs) if r in nodes or used[r] > 1 or k in (0, len(refs) - 1)]
            parts = [refs[:1]]
            for a, b in zip(at, at[1:]):
                step, now = parts[-1][-1:] + refs[a + 1:b + 1], parts[-1]
                through = len(now) > 1 and b < at[-1]
                d = sum(math.dist(place(p), place(q)) for p, q in zip(step, step[1:]))
                # a longer one-way street of the user is the other side of a road, drawn close by
                on = step[0] != step[-1] and (way == "B" or d <= opt.noise_m) and (
                    way != "FT" and runs(step) or way != "TF" and runs(step[::-1]))
                beside = drawn(step, n) if on else None
                if on and (beside is None or beside <= ON_STREET_M):
                    first, last = (used[r] > 1 or nodes[r] > 1 for r in (step[0], step[-1]))
                    if d <= ONE_PLACE_M and not (first and last):       # one place: the node stays where other streets join
                        if last:
                            now[-1] = step[-1]
                        elif not first and not through and len(now) == 1:
                            now[0] = step[-1]       # nothing joins there: it begins where the line leaves the street
                        rep["new_km"] -= d / 1000
                        continue
                    if d > ONE_PLACE_M and not (beside is None and (through or first and last)):
                        rep["new_km"] -= d / 1000
                        rep["issues"].append(("opposite direction in OSM", n, None, (place(step[0]) + place(step[-1])) / 2))
                        parts.append(step[-1:])
                        continue
                parts[-1] = now + step[1:]      # a street would lose its junction
        parts = [[r for k, r in enumerate(p) if k == 0 or r != p[k - 1]] for p in parts]
        parts = [p for p in parts if len(p) > 1]
        if not parts and ("opposite direction in OSM", n) not in [i[:2] for i in rep["issues"]]:
            rep["issues"].append(("opposite direction in OSM", n, None, (place(refs[0]) + place(refs[-1])) / 2))
        rep["new"] += len(parts) - 1
        for p in parts:
            kept.append((-(len(kept) + 1), tags, p))
            new_lines.append(n)
            if w in piece_of:
                pieces[kept[-1][0]] = piece_of[w]
    rep["new_ways"], rep["new_km"] = new_lines, max(rep["new_km"], 0.0)
    return kept, pieces


def _one_way_ahead(added, ways, own, sp, ids, index, car, flow, node_xy, new_nodes, unknown, rep):
    """List the new two-way streets that go straight on from the end of a one-way OSM street.

    The user's layer does not say their direction, and the one-way street hints at one. It is only a hint, so
    the street stays two-way. Where an OSM street goes straight on too, the new one is a side street.
    """
    at_node = defaultdict(list)
    for g in np.flatnonzero(car).tolist():
        for k in (0, 1):
            at_node[int(sp[g, k])].append((g, index.dir[g] * (1 - 2 * k)))      # direction away from the node
    straight = math.cos(math.radians(30.0))
    for (_, tags, refs), n in zip(added, rep["new_ways"]):
        if not unknown[n] or tags["highway"] not in CAR or rules.oneway(tags) != "B":
            continue
        for node, following in ((refs[0], refs[1]), (refs[-1], refs[-2])):
            if node < 0:
                continue        # in the middle of an OSM street
            k = int(np.searchsorted(ids, node))
            to = new_nodes[-following - 1] if following < 0 else node_xy[np.searchsorted(ids, following)]
            u = (to - node_xy[k]) / max(float(np.hypot(*(to - node_xy[k]))), 1e-9)
            behind = [g for g, away in at_node[k] if flow[g] and -(away @ u) > straight]
            if behind and not any(away @ u > straight for _, away in at_node[k]):
                rep["issues"].append(("goes on from a one-way street, no direction given", n,
                                      int(ways[own[behind[0]]][0]), node_xy[k]))
                break


def _untangle(row, place):
    """A new street without the loops and sharp turns that come from moving it to a junction.

    row: [(position on the user's line, point there, node or None, ...)]. A point without a node only gives
    the street its shape, so it may go. place(node): where the node is.
    """
    row = list(row)
    at = [np.asarray(r[1] if r[2] is None else place(r[2]), float) for r in row]

    def turn(a, b, c):
        u, w = a - b, c - b
        size = np.hypot(*u) * np.hypot(*w)
        return math.degrees(math.acos(max(-1.0, min(1.0, float(u @ w) / size)))) if size > 1e-6 else 0.0

    def excess():
        """The points to take out next, as a range, or None."""
        for i in range(len(row) - 1):       # back at the same junction after no more than the move itself
            j = next(k for k in range(i + 1, len(row)) if row[k][2] is not None or k == len(row) - 1)
            if row[i][2] is not None and row[i][2] == row[j][2]:
                moved = sum(float(np.hypot(*(row[k][1] - at[k]))) for k in (i, j))
                if row[j][0] - row[i][0] <= moved:
                    return i + 1, j + 1
        for k in range(1, len(row) - 1):    # a point that the moved junction has passed
            if row[k][2] is None:
                now = turn(*at[k - 1:k + 2])
                if now < SHARP and turn(*(r[1] for r in row[k - 1:k + 2])) > now + 10.0:
                    return k, k + 1
        return None

    while len(row) > 2:
        cut = excess()
        if cut is None:
            break
        del row[cut[0]:cut[1]], at[cut[0]:cut[1]]
    return row


def _touched(tips, own, s, u, line_of, opt):
    """Per street end: the nearest point of another line that passes within snap_m, or -1.

    s, u, line_of: points along the known streets, their directions and their lines.
    """
    got = np.full(len(tips), -1)
    if not len(tips) or not len(s):
        return got
    size = 2 * opt.step_m
    cell = np.floor(s / size).astype(np.int64)
    order = np.argsort(cell[:, 0] * (1 << 32) + cell[:, 1], kind="stable")
    keys = (cell[:, 0] * (1 << 32) + cell[:, 1])[order]
    for r, (p, n) in enumerate(zip(tips, own)):
        i, j = np.floor(np.asarray(p) / size).astype(np.int64).tolist()
        near = np.concatenate([order[slice(*np.searchsorted(keys, [(a << 32) + j - 1, (a << 32) + j + 2]))]
                               for a in (i - 1, i, i + 1)])
        near = near[line_of[near] != n]
        d = np.asarray(p) - s[near]
        aside, along = np.abs(d[:, 0] * u[near, 1] - d[:, 1] * u[near, 0]), np.abs((d * u[near]).sum(1))
        near = np.where((aside <= opt.snap_m) & (along <= opt.step_m), near, -1)
        if (near >= 0).any():
            got[r] = near[np.where(near >= 0, aside, np.inf).argmin()]
    return got


def _project(p, path):
    """Distance of p from a path [(position, point, ...)] and the position of the nearest place."""
    a = np.array([r[1] for r in path])
    d = np.diff(a, axis=0)
    t = np.clip(((p - a[:-1]) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    e = np.hypot(*(p - a[:-1] - d * t[:, None]).T)
    k = int(e.argmin())
    return float(e[k]), path[k][0] + float(t[k]) * (path[k + 1][0] - path[k][0])


def _at(q, cum, d):
    k = min(max(int(np.searchsorted(cum, d, side="right")) - 1, 0), len(q) - 2)
    return q[k] + (q[k + 1] - q[k]) * (d - cum[k]) / max(cum[k + 1] - cum[k], 1e-9)


def _off_plots(lines, user, move, twice, index, sp, own, car, join, loose, node_xy, origin, opt, rep, obstacles=None):
    """Move the user's new streets into the free strip between building plots, then between sidewalks (see shift.py).

    move: a _Move; twice: lines that are not used; join: per line the OSM segments that it may meet;
    loose: the dead ends of OSM; obstacles: see merge. Bridges, tunnels and paths stay, and streets that OSM has.
    This comes after the layer was brought to OSM: that finds an error that many streets share, and needs all of them
    where they were drawn.
    """
    rep["shifted"], move.moved = 0, set()
    used = [n for n in range(len(lines)) if n not in twice]
    if not used:
        return lines
    lon0, lat0, kx, ky = origin
    out = list(lines)
    lines = _t_vertices([lines[n] for n in used], opt.weld_m)
    places = [_sample(q, opt.step_m)[1:3] for q in lines]
    s, u = (np.concatenate(v) for v in zip(*places))
    g = index.nearest(s, opt.match_m, ok=car)[0]
    known = (g >= 0) & (np.abs((index.dir[g] * u).sum(1)) > 0.94)
    known = np.bincount(np.repeat(np.arange(len(lines)), [len(p) for p, _ in places]), known) > [0.5 * len(p) for p, _ in places]
    kinds = [None if on or _bridge(user[n][1]) else user[n][1].get("highway", "residential") for on, n in zip(known, used)]
    roads = [None if k is None else "path" if k not in CAR else "service" if k == "service" else "street" for k in kinds]
    roads = [None if n in move.stay else k for n, k in zip(used, roads)]
    vid = _weld(lines, opt.weld_m)
    at = np.zeros((1 + max(max(vs) for vs in vid), 2))
    for q, vs in zip(lines, vid):
        at[vs] = q
    holds = _held(lines, vid, index, [join[n] for n in used], node_xy[loose], opt)
    ties = _tied(lines, vid, opt)

    def taken(points, way):
        return index.nearest(points, shift.BESIDE_M, way, 20.0, car)[1]

    def _on(q):
        """How many metres of a line run on an OSM street."""
        _, p, way, cum = _sample(q, opt.step_m)
        return float((index.nearest(p, opt.match_m, way, 20.0, car)[0] >= 0).mean() * cum[-1])

    readers = []
    for (source, use), had in zip(move.areas, move.strips):
        def read(box, source=source, use=use):
            west, south, east, north = box
            found = source.areas((west / kx + lon0, south / ky + lat0, east / kx + lon0, north / ky + lat0), use)
            return [[(np.asarray(ring, float) - (lon0, lat0)) * (kx, ky) for ring in rings] for rings in found]

        readers.append((read, had))
    reach = np.zeros(len(car), bool)
    for ok in {id(join[n]): join[n] for n in used}.values():        # a few arrays that all lines share
        reach |= ok
    reach = np.flatnonzero(reach)
    # only the OSM streets around the user's lines, in pieces that are not longer than those of the lines
    at_end = np.isin(sp[reach], loose)
    many = np.maximum(np.ceil(index.len[reach] / shift.BESIDE_M), 1).astype(int)
    k = np.repeat(np.arange(len(reach)), many)
    part = np.arange(len(k)) - np.repeat(np.cumsum(many) - many, many)
    way = (index.s[reach, 2:] - index.s[reach, :2])[k] / many[k][:, None]
    start = index.s[reach, :2][k] + way * part[:, None]
    tips = np.column_stack([at_end[k, 0] & (part == 0), at_end[k, 1] & (part == many[k] - 1)])
    low, high = at.min(0) - 100, at.max(0) + 100
    near = ((start >= low) & (start <= high)).all(1)
    others = np.hstack([start, start + way])[near], own[reach][k][near], tips[near]
    drives = [user[n][1].get("highway", "residential") in CAR for n in used]
    streets = car[reach][k][near]
    def look(numbers):
        """Read what OSM has around these lines that a street cannot cross: rows (x1, y1, x2, y2, kind)."""
        spots = np.concatenate([_sample(lines[k], _obstacles.AROUND_M / 2)[1] for k in sorted(numbers)])
        cells = np.unique(np.floor(spots / _obstacles.AROUND_M).astype(int), axis=0, return_index=True)[1]
        found = obstacles([(float(x / kx + lon0), float(y / ky + lat0)) for x, y in spots[cells]])
        if found:
            q = (np.array([row[:4] for row in found], float) - (lon0, lat0) * 2) * ((kx, ky) * 2)
            rows = np.column_stack([q, [_obstacles.KINDS.index(row[4]) for row in found]])
            move.walls.append(shift.cut_walls(rows, [lines[k] for k in numbers]))

    while True:
        moved, asked = np.zeros_like(at), set()
        for read, had in readers:
            d, on = shift.displace(at + moved, vid, roads, read, holds, ties, taken, had)
            moved += d
            asked |= on
        mine = {k for k, vs in enumerate(vid) if np.abs(moved[vs]).max() > 0.1}
        # a street that would lose a junction, or get one that is not there, stays, and the others are tried again
        new = [q + moved[vs] for q, vs in zip(lines, vid)]
        wrong = shift.lost_or_new(lines, new, mine, *others, opt.snap_m, opt.join_m)
        wrong |= shift.lost_sight(lines, new, mine, *(v[streets] for v in others), drives, opt.snap_m, opt.join_m)
        # nor onto an OSM street that it was not on: the merge would take the two for the same street
        wrong |= {k for k in mine if drives[k] and _on(new[k]) - _on(lines[k]) >= ONTO_M}
        wrong |= {k for k in mine if np.hypot(*moved[vid[k]].T).max() > shift.FAR_M}
        streets_moved = {k for k in mine if drives[k]}
        if obstacles is not None and streets_moved - move.looked:
            look(streets_moved - move.looked)
            move.looked |= streets_moved
        wrong |= shift.into_walls(lines, new, streets_moved, np.concatenate(move.walls))
        if not wrong:
            break
        free = {k for k in mine if roads[k] in shift.MOVES}
        if not free:
            return out
        stay = wrong & free
        while not stay:         # it only moved because others pull at it
            touched = {v for k in wrong for v in vid[k]}
            touched |= {v for tie in ties if touched & set(tie[:3]) for v in tie[:3]}
            more = {k for k in mine if touched & set(vid[k])} - wrong
            stay = more & free if more else free
            wrong |= more
        for k in stay:
            roads[k] = None
            move.stay.add(used[k])
    for k, (n, q, vs) in enumerate(zip(used, lines, vid)):
        d = moved[vs]
        if not d.any():
            continue
        out[n] = q + d
        if np.abs(d).max() > 0.1:
            move.moved.add(n)
        # how far a street moved to its side; the end of a side street that only got longer or shorter is no news
        far = np.hypot(*d.T)
        if k not in asked:
            way = np.diff(q, axis=0)
            way = np.column_stack([-way[:, 1], way[:, 0]]) / np.maximum(np.hypot(*way.T), 1e-9)[:, None]
            aside = np.abs((d[:-1] * way).sum(1)), np.abs((d[1:] * way).sum(1))
            far = np.maximum(np.r_[aside[0], 0], np.r_[0, aside[1]])
        if far.max() >= MOVED_M:
            i = int(far.argmax())
            rep["shifted"] += 1
            rep["issues"].append(("moved off plots or sidewalks", n, round(float(far[i]), 1), out[n][i]))
    return out


def _held(lines, vid, index, join, loose, opt):
    """[(vertex, direction)]: how the ends of the user's lines may not move, so that they stay on the OSM street they meet.

    An end slides along the street. One that goes on from an OSM street stays where it is.
    """
    out = []
    use = Counter(v for vs in vid for v in {vs[0], vs[-1]})
    for q, vs, ok in zip(lines, vid, join):
        for k, to in ((0, q[0] - q[1]), (-1, q[-1] - q[-2])):
            p, to = q[k][None], to / max(float(np.hypot(*to)), 1e-9)
            if len(loose) and np.hypot(*(loose - p).T).min() <= opt.snap_m:
                out += [(vs[k], (1.0, 0.0)), (vs[k], (0.0, 1.0))]
                continue
            c = index.around(*np.floor(p[0] / CELL).astype(int).tolist())
            c = c[ok[c]]
            if not len(c):
                continue
            t = np.clip(((p - index.s[c, :2]) * index.dir[c]).sum(1), 0, index.len[c])
            d = np.hypot(*(p - index.s[c, :2] - index.dir[c] * t[:, None]).T)
            cross = np.abs((index.dir[c] * to).sum(1)) < 0.94
            near = d <= (opt.join_m if use[vs[k]] == 1 else opt.snap_m)
            if (near & cross).any():
                g = index.dir[c[np.where(near & cross, d, np.inf).argmin()]]
                out.append((vs[k], (-g[1], g[0])))
            elif (d <= opt.snap_m).any():
                out += [(vs[k], (1.0, 0.0)), (vs[k], (0.0, 1.0))]
    return out


def _tied(lines, vid, opt):
    """[(vertex, a, b, share)]: ends that stop just beside another line of the user, and the place there."""
    index = _Index(np.vstack([np.hstack([q[:-1], q[1:]]) for q in lines]))
    owner = np.concatenate([np.full(len(q) - 1, n) for n, q in enumerate(lines)])
    pairs = np.concatenate([np.column_stack([vs[:-1], vs[1:]]) for vs in vid])
    use = Counter(v for vs in vid for v in set(vs))
    out = []
    for n, (q, vs) in enumerate(zip(lines, vid)):
        for k in (0, -1):
            if use[vs[k]] > 1:
                continue
            c = index.around(*np.floor(q[k] / CELL).astype(int).tolist())
            c = c[owner[c] != n]
            if not len(c):
                continue
            t = np.clip(((q[k] - index.s[c, :2]) * index.dir[c]).sum(1), 0, index.len[c])
            d = np.hypot(*(q[k] - index.s[c, :2] - index.dir[c] * t[:, None]).T)
            i = int(d.argmin())
            if d[i] <= opt.snap_m:
                out.append((vs[k], *pairs[c[i]].tolist(), float(t[i] / max(index.len[c[i]], 1e-9))))
    return out


def _t_vertices(lines, tol):
    if not lines:
        return lines
    segs = np.vstack([np.hstack([q[:-1], q[1:]]) for q in lines])
    owner = np.concatenate([np.full(len(q) - 1, n) for n, q in enumerate(lines)])
    first = np.concatenate([np.arange(len(q) - 1) for q in lines])
    index = _Index(segs)
    extra = defaultdict(list)
    tips, got = np.array([q[k] for q in lines for k in (0, -1)]), []
    for k, g in index.pairs(tips):
        keep = np.flatnonzero(owner[g] != k // 2)
        k, g = k[keep], g[keep]
        t = np.clip(((tips[k] - segs[g, :2]) * index.dir[g]).sum(1), 0, index.len[g])
        d = np.hypot(*(tips[k] - segs[g, :2] - index.dir[g] * t[:, None]).T)
        got += zip(*(v[(d <= tol) & (tol < t) & (t < index.len[g] - tol)].tolist() for v in (k, g, t)))
    for k, g, t in sorted(got):
        extra[int(owner[g])].append((int(first[g]), t, tips[k]))
    out = list(lines)
    for n, more in extra.items():
        rows = [(k, 0.0, p) for k, p in enumerate(lines[n])] + more
        rows.sort(key=lambda r: r[:2])
        out[n] = np.array([r[2] for r in rows])
    return out


def _weld(lines, tol):
    grid, reps, out = defaultdict(list), [], []
    for q in lines:
        row = []
        for p in q:
            i, j = int(p[0] // tol), int(p[1] // tol)
            hit = next((k for a in (-1, 0, 1) for b in (-1, 0, 1) for k in grid[(i + a, j + b)]
                        if np.hypot(*(reps[k] - p)) <= tol), None)
            if hit is None:
                hit = len(reps)
                reps.append(p)
                grid[(i, j)].append(hit)
            row.append(hit)
        out.append(row)
    return out


def _meetings(lines, vid, user, twice, pieces, matched_at, degree, pool, car, opt, rep):
    """Places where new streets meet although the layer has no common vertex there.

    Returns {piece: [(position, point, vertex key)]} and {(piece, side): (point, vertex key)}, the second
    for loose ends that stop just short of another new street. Many layers draw a street as one line and
    leave its junctions out. In such a layer a crossing is a junction. In a layer that does have a vertex
    at its junctions, a crossing without one passes over or under and is only reported.
    """
    meet, stuck = defaultdict(list), {}
    use = [n for n in range(len(lines)) if n not in twice and pool[n] is car]
    if not pieces or not use:
        return meet, stuck
    segs = np.vstack([np.hstack([lines[n][:-1], lines[n][1:]]) for n in use])
    owner = np.concatenate([np.full(len(lines[n]) - 1, n) for n in use])
    first = np.concatenate([np.arange(len(lines[n]) - 1) for n in use])
    index = _Index(segs)
    cums = {n: np.concatenate([[0], np.cumsum(np.hypot(*np.diff(lines[n], axis=0).T))]) for n in use}
    of = defaultdict(list)
    for k, (n, lo, hi, _) in enumerate(pieces):
        of[n].append((k, lo, hi))

    # crossings, each found once: square by square, all pairs
    found = set()
    many = np.diff(index.begin)
    for size in np.unique(many[many > 1]).tolist():         # squares with equally many segments together
        i, j = np.triu_indices(size, 1)
        begin, step = index.begin[:-1][many == size], max(1, PAIRS // len(i))
        for lo in range(0, len(begin), step):
            c = index.row[begin[lo:lo + step, None] + np.arange(size)]
            a, b = c[:, i].ravel(), c[:, j].ravel()
            keep = np.flatnonzero(owner[a] != owner[b])
            a, b = a[keep], b[keep]
            r, q, w = segs[a, 2:] - segs[a, :2], segs[b, 2:] - segs[b, :2], segs[b, :2] - segs[a, :2]
            den = r[:, 0] * q[:, 1] - r[:, 1] * q[:, 0]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (w[:, 0] * q[:, 1] - w[:, 1] * q[:, 0]) / den
                u = (w[:, 0] * r[:, 1] - w[:, 1] * r[:, 0]) / den
            ok = (den != 0) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
            found.update(zip(a[ok].tolist(), b[ok].tolist(), t[ok].tolist(), u[ok].tolist()))

    def vertex(n, pos):
        """The vertex of line n within 1 m of a position, or None."""
        k = int(np.abs(cums[n] - pos).argmin())
        return vid[n][k] if abs(cums[n][k] - pos) <= 1.0 else None

    def piece_at(n, pos):
        return next((k for k, lo, hi in of.get(n, ()) if lo <= pos <= hi), None)

    def put(k, n, pos, p, key):
        if vertex(n, pos) != key and not any(key == r[2] for r in meet[k]):
            meet[k].append((pos, p, key))

    arms = Counter()
    for n in use:
        arms.update(vid[n][1:-1] * 2 + [vid[n][0], vid[n][-1]])
    common = sum(c >= 4 for c in arms.values())
    bare, crossings = 0, []
    for a, b, t, u in sorted(found):
        n, m = int(owner[a]), int(owner[b])
        x, y = cums[n][first[a]] + t * index.len[a], cums[m][first[b]] + u * index.len[b]
        v, w = vertex(n, x), vertex(m, y)
        if v is not None and v == w:
            continue
        over = any(_bridge(user[k][1]) or user[k][1].get("highway") in NO_NEW_JUNCTION for k in (n, m))
        tip = any(min(z, cums[k][-1] - z) <= opt.snap_m for k, z in ((n, x), (m, y)))
        bare += not over and not tip
        k, h = piece_at(n, x), piece_at(m, y)
        if k is not None and h is not None:
            crossings.append((k, h, n, m, x, y, v, w, over, tip, segs[a, :2] + t * (segs[a, 2:] - segs[a, :2])))
    drawn = bare <= 0.1 * (bare + common) and common >= 10       # the layer marks its junctions
    for c, (k, h, n, m, x, y, v, w, over, tip, p) in enumerate(crossings):
        if over or (drawn and not tip):
            rep["issues"].append(("passes over or under", n, None, p))
            continue
        key = v if v is not None else w if w is not None else ("x", c)
        if key in matched_at:
            continue
        put(k, n, x, p, key)
        put(h, m, y, p, key)
        rep["crossings_joined"] = rep.get("crossings_joined", 0) + 1

    # loose ends just short of another new street
    for k, (n, lo, hi, cum) in enumerate(pieces):
        if pool[n] is not car or _bridge(user[n][1]):
            continue
        for side, at, i in ((0, lo == 0, 0), (1, hi == cum[-1], -1)):
            v, p = vid[n][i], lines[n][i]
            if not at or degree[v] >= 2 or arms[v] >= 2 or v in matched_at:
                continue
            c = index.around(*np.floor(p / CELL).astype(int).tolist())
            c = c[owner[c] != n]
            if not len(c):
                continue
            t = np.clip(((p - segs[c, :2]) * index.dir[c]).sum(1), 0, index.len[c])
            d = np.hypot(*(p - segs[c, :2] - index.dir[c] * t[:, None]).T)
            g = int(d.argmin())
            if d[g] > opt.snap_m:
                continue
            m = int(owner[c[g]])
            y = cums[m][first[c[g]]] + t[g]
            h, w = piece_at(m, y), vertex(m, y)
            if h is None or w in matched_at or _bridge(user[m][1]):
                continue
            q = segs[c[g], :2] + index.dir[c[g]] * t[g]
            key = w if w is not None else ("e", k, side)
            put(h, m, y, q, key)
            stuck[k, side] = (q, key)
    return meet, stuck


def _direction_agreement(samples, dirs, user, index, ok, flow):
    """Share of the user's one-way streets that run like the OSM one-way street beside them, or None."""
    good = seen = 0
    ways = [rules.oneway(tags) for _, tags in user]
    use = [n for n, way in enumerate(ways) if way != "B"]
    if not use:
        return None
    segs = index.nearest(np.concatenate([samples[n] for n in use]), 10.0, np.concatenate([dirs[n] for n in use]), 20.0, ok)[0]
    end = np.cumsum([len(samples[n]) for n in use]).tolist()
    for n, a, b in zip(use, [0] + end, end):
        way, u, seg = ways[n], dirs[n], segs[a:b]
        m = seg >= 0
        if m.mean() > 0.5:
            seen += 1
            along = (index.dir[seg[m]] * u[m]).sum(1) * flow[seg[m]] * (1 if way == "FT" else -1)
            good += np.median(along) > 0
    return good / seen if seen >= 30 else None


def _beside_others(parts, segs, owner, index, sign, kind, tol):
    """Could each line lie on other lines all along? A quick look at all lines at once, a little too generous."""
    s, u = (np.concatenate([p[i] for p in parts]) for i in (1, 2))
    count = np.array([len(p[0]) for p in parts])
    line, on = np.repeat(np.arange(len(parts)), count), np.zeros(len(s), bool)
    for k, g in index.pairs(s, max(1, math.ceil((tol + 0.001) / CELL))):
        n, o = line[k], owner[g]
        keep = np.flatnonzero((o != n) & (kind[o] == kind[n]) & ((sign[o] == 0) | (sign[n] != 0)))
        k, g, both = k[keep], g[keep], sign[n[keep]] * sign[o[keep]]
        same = (u[k] * index.dir[g]).sum(1)
        keep = np.flatnonzero(np.where(both != 0, same * both, np.abs(same)) >= 0.939)
        k, g = k[keep], g[keep]
        to = s[k] - segs[g, :2]
        t = (to * index.dir[g]).sum(1)
        d = np.hypot(*(to - index.dir[g] * np.clip(t, 0, index.len[g])[:, None]).T)
        on[k[(d <= tol + 0.001) & (t >= -0.501) & (t <= index.len[g] + 0.501)]] = True
    return np.bincount(line, on, len(parts)) >= 0.899 * count


def _drop_twice(lines, way, street, opt):
    """Find lines that lie on another user line (same street drawn twice), shortest first.

    Ends of other lines that touch a dropped line move to the line that stays, so nothing is cut off.
    """
    if not lines:
        return lines, set()
    segs = np.vstack([np.hstack([q[:-1], q[1:]]) for q in lines])
    owner = np.concatenate([np.full(len(q) - 1, n) for n, q in enumerate(lines)])
    index, tol = _Index(segs), opt.snap_m
    size = [float(np.hypot(*np.diff(q, axis=0).T).sum()) for q in lines]
    sign = np.array([{"FT": 1, "TF": -1}.get(w, 0) for w in way])
    kind, alive, twice = np.array(street), np.ones(len(lines), bool), {}
    parts = _samples(lines, opt.step_m)
    maybe = _beside_others(parts, segs, owner, index, sign, kind, tol)
    for n in (n for n in np.argsort(size, kind="stable").tolist() if maybe[n]):
        _, s, u, _ = parts[n]
        near = np.unique(np.concatenate([index.around(i, j) for i, j in
                                         set(map(tuple, np.floor(s / CELL).astype(int).tolist()))]))
        o = owner[near]
        near = near[(o != n) & alive[o] & (kind[o] == kind[n]) & ((sign[o] == 0) | (sign[n] != 0))]
        if not len(near):
            continue
        a, v, ln = segs[near, :2], index.dir[near], index.len[near]
        t = ((s[:, None] - a) * v).sum(2)
        d = np.hypot(*np.moveaxis(s[:, None] - a - v * np.clip(t, 0, ln)[..., None], 2, 0))
        same = u @ v.T
        both = sign[n] * sign[owner[near]]          # two one-way lines are the same only in the same direction
        same = np.where(both != 0, same * both, np.abs(same))
        beside = (d <= tol) & (same >= 0.94) & (t >= -0.5) & (t <= ln + 0.5)
        if beside.any(1).mean() >= 0.9:
            alive[n] = False
            twice[n] = near[beside.any(0)]
    if twice:
        lines = list(lines)
        gone = np.isin(owner, list(twice))
        tips = np.array([q[k] for q in lines for k in (0, -1)])
        touch = set()
        for k, g in index.pairs(tips):
            k, g = k[gone[g]], g[gone[g]]
            t = np.clip(((tips[k] - segs[g, :2]) * index.dir[g]).sum(1), 0, index.len[g])
            d = np.hypot(*(tips[k] - segs[g, :2] - index.dir[g] * t[:, None]).T)
            touch.update((k[d <= opt.weld_m + 0.001] // 2).tolist())
        for n in sorted(touch - set(twice)):
            for k in (0, -1):
                p = lines[n][k]
                c = index.around(*np.floor(p / CELL).astype(int).tolist())
                c = c[gone[c]]
                t = np.clip(((p - segs[c, :2]) * index.dir[c]).sum(1), 0, index.len[c])
                d = np.hypot(*(p - segs[c, :2] - index.dir[c] * t[:, None]).T)
                if not len(d) or d.min() > opt.weld_m:
                    continue
                c = twice[int(owner[c[d.argmin()]])]
                c = c[alive[owner[c]]]
                if not len(c) or n in owner[c]:
                    continue
                t = np.clip(((p - segs[c, :2]) * index.dir[c]).sum(1), 0, index.len[c])
                q = segs[c, :2] + index.dir[c] * t[:, None]
                i = int(np.hypot(*(q - p).T).argmin())
                if np.hypot(*(q[i] - p)) <= 2 * tol:
                    moved = lines[n].copy()
                    moved[k] = q[i]
                    if np.hypot(*np.diff(moved, axis=0).T).sum() > 1.0:     # do not fold a short line up
                        lines[n] = moved
    return lines, set(twice)


def _check_intact(before, after):
    """Stop when an OSM way lost, gained or reordered OSM nodes: turn restrictions and signals hang on them."""
    def osm_nodes(ways):
        got = defaultdict(list)
        for wid, _, refs in ways:
            if wid < 0:
                continue
            part = [r for r in refs if r > 0]
            got[wid] += part[1:] if got[wid] and part and refs[0] > 0 and got[wid][-1] == part[0] else part
        return got

    old, new = osm_nodes(before), osm_nodes(after)
    if old != new:
        bad = [w for w in old if new.get(w) != old[w]]
        raise RuntimeError("the merge changed %d OSM ways, first %s; nothing was merged" % (len(bad), bad[:1]))


def _islands(ways, rep, new_nodes):
    """Report groups of new streets that no car can reach from the OSM network."""
    top = _Groups(ways).top
    count = Counter(top(refs[0]) for _, tags, refs in ways if _drives(tags))
    rep["not_connected"] = 0
    if not count:
        return
    main, groups = count.most_common(1)[0][0], defaultdict(list)
    for wid, tags, refs in ways:
        if wid < 0 and _drives(tags) and top(refs[0]) != main:
            groups[top(refs[0])].append(refs)
    rep["not_connected"] = sum(map(len, groups.values()))
    for refs in groups.values():
        node = next((r for part in refs for r in part if r < 0), None)
        rep["issues"].append(("new streets not connected", None, len(refs), None if node is None else new_nodes[-node - 1]))


def _passages(ways, parcels, box, metres, ids, node_xy, new_nodes, rep):
    """Report parcels for walking that have no way for walking on them, in OSM or in the user's streets."""
    found = [[metres(ring) for ring in rings] for rings in parcels.passages(box)]
    if not found:
        return
    segs = []
    for _, tags, refs in ways:
        if "highway" in tags and rules.modes(tags)[1]:
            at = [new_nodes[-r - 1] if r < 0 else node_xy[k] for r in refs
                  for k in (0 if r < 0 else min(int(np.searchsorted(ids, r)), len(ids) - 1),) if r < 0 or ids[k] == r]
            segs += [(*a, *b) for a, b in zip(at, at[1:]) if a[0] != b[0] or a[1] != b[1]]
    index = _Index(np.array(segs, float).reshape(-1, 4))
    missing = _parcels.without_path(found, lambda points, maxd: index.nearest(points, maxd)[0] >= 0)
    rep["passages"], rep["passages_without_path"] = len(found), len(missing)
    rep["issues"] += [("passage without a path", None, "%d m" % round(long), p) for p, long in missing]


def _other_side(part, lo, hi, tags, ways, own, index, ok, flow, opt):
    """Direction of a new street that is the missing side of a divided road, or None.

    Only when it runs beside a one-way OSM street of the same name that has no opposite side yet.
    """
    at, s, u, _ = part
    inside = (at >= lo) & (at <= hi)
    s, u = s[inside], u[inside]
    name = norm_name(tags.get("name"))
    if not name or (hi - lo) < 30.0:
        return None
    seg, _, pos = index.nearest(s, opt.divided_major_m, u, 20.0, ok)
    m = seg >= 0
    if m.mean() < 0.8 or any(norm_name(ways[own[g]][1].get("name")) != name for g in set(seg[m].tolist())):
        return None
    along = (index.dir[seg[m]] * u[m]).sum(1) * flow[seg[m]]
    if not ((along > 0).all() or (along < 0).all()):
        return None
    # an opposite OSM side beside the OSM street: then this one is something else, such as a frontage road
    g = seg[m]
    p = index.s[g, :2] + index.dir[g] * (pos[m] * index.len[g])[:, None]
    for sign in (1, -1):
        q = p + np.column_stack([-u[m][:, 1], u[m][:, 0]]) * sign * opt.divided_major_m / 2
        h, _, _ = index.nearest(q, opt.divided_major_m / 2 - 1.0, u[m], 20.0, ok)
        f = h >= 0
        if f.any() and (((index.dir[h[f]] * u[m][f]).sum(1) * flow[h[f]] * along[f]) < 0).mean() * f.mean() > 0.2:
            return None
    return "-1" if along[0] > 0 else "yes"


def _confidence(followed, direct, s, u, line_of, user, ways, own, index, car, sigma, step_m):
    """[(user line, OSM way position, points, probability that the line is that street)] for the lines on a street.

    The model is learned from these pairs and, for a sample of the lines, the other streets beside them.
    """
    kinds = [k for k in ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
                         "living_street", "service")]
    names = {}

    def name(tags):
        got = names.get(id(tags))
        if got is None:
            got = names[id(tags)] = {norm_name(tags[k]) for k in ("name", "name:ar", "name:en") if tags.get(k)} - {""}
        return got

    def step(tags):
        k = (tags.get("highway") or "").replace("_link", "")
        return kinds.index(k) if k in kinds else None

    def group(rows, seg, dist):
        """Rows of points as pairs (user line, OSM way) with their levels."""
        pair = np.column_stack([line_of[rows], own[seg]])
        order = np.lexsort((pair[:, 1], pair[:, 0]))
        rows, seg, dist, pair = rows[order], seg[order], dist[order], pair[order]
        first = np.flatnonzero(np.r_[True, (pair[1:] != pair[:-1]).any(1)]) if len(pair) else np.zeros(0, int)
        turn = np.degrees(np.arccos(np.clip(np.abs((u[rows] * index.dir[seg]).sum(1)), 0, 1)))
        return rows, seg, dist, turn, pair, first, np.r_[first[1:], len(rows)] if len(first) else first

    def levels(rows, seg, dist, beside, rival):
        rows, seg, dist, turn, pair, first, last = group(rows, seg, dist)
        out, keys, size = [], [], last - first
        if not len(first):
            return np.zeros((0, len(confidence.SIGNS)), int), keys
        which = np.repeat(np.arange(len(first)), size)

        def median(v):
            v = v[np.lexsort((v, which))]
            return (v[first + (size - 1) // 2] + v[first + size // 2]) / 2

        def share(flags):
            return np.add.reduceat(flags.astype(int), first) / size

        near = rival[rows]
        far = np.searchsorted((sigma, 2 * sigma, 3 * sigma, 5 * sigma), median(dist))
        turned = np.searchsorted((5, 12), median(turn))
        # a line that is far off is not beside the street either: that counts once
        off = np.where(far > 2, -1, np.searchsorted((0.05, 0.3), 1 - share(beside[rows])))
        shared = np.where(share(near == 2) > 0.5, 2, np.where(share(near > 0) > 0.5, 1, 0))
        long = 3 - np.searchsorted((25.0, 80.0, 200.0), size * step_m, "right")
        for (n, w), k, f, t, o, r, m in zip(pair[first].tolist(), size.tolist(), far.tolist(), turned.tolist(), off.tolist(),
                                            shared.tolist(), long.tolist()):
            mine, theirs = user[n][1], ways[w][1]
            x, y = name(mine), name(theirs)
            c, e = step(mine), step(theirs)
            out.append((f, t, o, -1 if not x or not y else 0 if x & y else 2 if x & around(n, w) else 1,
                        -1 if c is None or e is None else min(abs(c - e), 2), r, m))
            keys.append((n, w, k))
        return np.array(out, int).reshape(-1, len(confidence.SIGNS)), keys

    lookup = {}

    def around(n, w):
        """Names of the other streets within 30 m or so of a line."""
        if n not in lookup:
            a, b = np.searchsorted(line_of, [n, n + 1])
            cells = set(map(tuple, np.floor(s[a:b] / CELL).astype(int).tolist()))
            near = {int(own[g]) for i, j in cells for g in index.around(i, j).tolist() if car[g]}
            lookup[n] = near
        return set().union(*(name(ways[k][1]) for k in lookup[n] if k != w))

    rows = np.flatnonzero(followed >= 0)
    if not len(rows):
        return []
    seg = followed[rows]

    def rivals(rows, seg, dist):
        """0: no other line at this place of the street, 1: another one further away, 2: another one closer."""
        t = ((s[rows] - index.s[seg, :2]) * index.dir[seg]).sum(1)
        place = np.column_stack([seg, np.floor(np.clip(t, 0, index.len[seg]) / 10.0).astype(int)])
        _, at = np.unique(place, axis=0, return_inverse=True)
        at = at.ravel()
        order = np.lexsort((dist, at))
        first = order[np.r_[True, at[order][1:] != at[order][:-1]]]
        closest = np.empty(at.max() + 1, int)
        closest[at[first]] = line_of[rows[first]]
        several = np.zeros(at.max() + 1, bool)
        several[at[line_of[rows] != closest[at]]] = True
        out = np.zeros(len(s), int)
        out[rows] = np.where(~several[at], 0, np.where(closest[at] == line_of[rows], 1, 2))
        return out

    dist = index.offset(s[rows], seg)
    beside = direct >= 0
    mine, keys = levels(rows, seg, dist, beside, rivals(rows, seg, dist))
    # the other streets beside a sample of the lines: what a wrong match looks like
    some = np.isin(line_of, np.random.default_rng(1).permutation(np.unique(line_of[rows]))[:3000]) & (followed >= 0)
    k = np.flatnonzero(some)
    others = np.zeros((0, len(confidence.SIGNS)), int)
    pick = []
    for side in (1, -1):        # beside the street, on either side
        q = s[k] + np.column_stack([-u[k][:, 1], u[k][:, 0]]) * side * 17.0
        g, _, _ = index.nearest(q, 15.0, u[k], 30.0, car)
        m = (g >= 0) & (own[g] != own[followed[k]])
        pick.append((k[m], g[m]))
    r, g = (np.concatenate(v) for v in zip(*pick))
    if len(r):
        others, _ = levels(r, g, index.offset(s[r], g), np.ones(len(s), bool), np.where(followed >= 0, 2, 0))
    model = confidence.learn(np.vstack([mine, others]))
    p = confidence.score(mine, model)
    return [key + (q,) for key, q in zip(keys, p.tolist())]


def _weak(pairs, parts, opt, rep):
    """The pairs of _confidence that are not sure enough: (user line, way). Lines that mostly are, are reported."""
    weak, total, low, chance = set(), Counter(), Counter(), Counter()
    for n, w, c, p in pairs:
        total[n] += c
        chance[n] += c * p
        if p < opt.sure:
            weak.add((n, w))
            low[n] += c
    rep["confidence"] = {n: round(chance[n] / c, 3) for n, c in total.items()}
    for n, c in low.items():
        if c > 0.5 * total[n]:
            s, likely = parts[n][1], "%d%%" % round(100 * chance[n] / total[n])
            rep["issues"].append(("unsure match with an OSM street", n, likely, s[len(s) // 2]))
    return weak


def _ways_near(ways, ids, node_xy, new_nodes, spots, reach):
    """Positions of the streets and paths with a part within reach of one of the spots, and of some more."""
    if not spots:
        return []
    look = [w for w, way in enumerate(ways) if "highway" in way[1]]
    flat, xy, known, way = _flat([ways[w][2] for w in look], ids, node_xy, new_nodes)
    k = np.flatnonzero(known[:-1] & known[1:] & (way[:-1] == way[1:]))
    spots, reach = np.array(spots), reach + 1.0
    low = spots.min(0)
    size = max(reach, float((spots.max(0) - low).max()) / 2000)
    at = ((spots - low) // size).astype(int)
    many = np.zeros(at.max(0) + 2, int)         # how many squares with a spot lie before each corner
    many[at[:, 0] + 1, at[:, 1] + 1] = 1
    many = many.cumsum(0).cumsum(1)
    (i, j), (p, q) = (np.clip((v - low) // size + n, 0, np.array(many.shape) - 1).astype(int).T
                      for v, n in ((np.minimum(xy[k], xy[k + 1]) - reach, 0), (np.maximum(xy[k], xy[k + 1]) + reach, 1)))
    hit = many[p, q] - many[i, q] - many[p, j] + many[i, j] > 0
    return [look[w] for w in np.unique(way[k[hit]]).tolist()]


def _join_gaps(ways, closed_off, ids, node_xy, new_nodes, opt, rep, blocks):
    """Join loose ends of new streets to the street straight ahead, where the network needs it (see gaps.py).

    Changes the list of ways in place. A join is made when the end belongs to streets that no car can reach
    otherwise, or to a one-way street, which cannot have a dead end. All other ends may be real dead ends and
    are only suggested, unless options.join says otherwise. rep["links"]: [(user line, metres, joined or not, reason, from, to)].
    """
    rep["links"] = []

    def at(r):
        if r < 0:
            return new_nodes[-r - 1]
        k = int(np.searchsorted(ids, r))
        return node_xy[k] if k < len(ids) and ids[k] == r else None

    def is_car(tags):
        return tags.get("highway") in CAR

    def is_closed(tags):
        return _bridge(tags) or tags.get("highway") in NO_NEW_JUNCTION or not _drives(tags)

    count = Counter()       # a street that goes on as a footpath has a real dead end for cars
    for _, tags, refs in ways:
        if "highway" in tags:
            count.update(refs[1:-1] * 2 + [refs[0], refs[-1]])
    ends = [(w, end) for w, (wid, tags, refs) in enumerate(ways) for end in (0, -1)
            if wid < 0 and _drives(tags) and not _bridge(tags) and count[refs[end]] == 1
            and (wid, 0 if end == 0 else 1) not in closed_off]
    look = _ways_near(ways, ids, node_xy, new_nodes, [at(ways[w][2][end]) for w, end in ends],
                      max(gaps.AROUND_M, 4 * opt.report_m, opt.divided_major_m))
    found = gaps.find(ways, at, ends, opt.report_m, is_car, is_closed, _drives, look)
    groups = _Groups(ways)
    line_of = dict(zip((w[0] for w in ways if w[0] < 0), rep["new_ways"]))
    sides = defaultdict(list)       # node -> the one-way streets there, as (way, direction)
    for w in look:
        _, tags, refs = ways[w]
        flow = {"FT": 1, "TF": -1}.get(rules.oneway(tags), 0) if is_car(tags) else 0
        for a, b in zip(refs, refs[1:]) if flow else ():
            p, q = at(a), at(b)
            if p is not None and q is not None:
                d = (np.array(q) - p) * flow
                d = d / max(float(np.hypot(*d)), 1e-9)
                sides[a].append((w, d))
                sides[b].append((w, d))

    def in_median(g):
        """Does the street cross one side of a divided road just before it stops, and point at the other side?"""
        w, seg, _ = g.target
        far = [d for v, d in sides.get(ways[w][2][seg], ()) if v == w]
        refs, back = ways[g.way][2] if g.end == 0 else ways[g.way][2][::-1], 0.0
        for a, b in zip(refs, refs[1:]) if far else ():
            back += float(np.hypot(*(np.array(at(b)) - at(a))))
            if back + g.gap > opt.divided_major_m:
                break
            if any(v not in (w, g.way) and d @ e < -0.8 for v, d in sides.get(b, ()) for e in far):
                return True
        return False

    def one_way(g):
        return rules.oneway(ways[g.way][1]) != "B"

    # a way round is of no use to a street that cars may only enter, or only leave: it is a trap all the same
    found = [g for g in found if g.why is None or
             g.why == "around" and (one_way(g) or opt.join == "all") and g.target[0] != g.way]
    between = blocks([g.point for g in found if g.gap <= opt.join_m] if opt.join != "none" else [])
    puts, extend, done, used = defaultdict(list), {}, set(), set()
    aims = {g.node: ways[g.target[0]][2][g.target[1] + (g.target[2] > 0.5)] for g in found if g.kind == "end"}
    for g in sorted(found, key=lambda g: (g.gap, g.node)):
        w, seg, t = g.target
        refs = ways[w][2]
        if g.node in done:
            continue        # another end has found this one
        apart = groups.need(g.node, refs[seg])
        if g.node in used and groups.top(g.node) == groups.top(refs[seg]):
            continue        # another street has joined this end since, and cars get there now
        reason = ("not connected otherwise" if apart else
                  "one-way street" if one_way(g) and w != g.way else None)
        wall = "median in between" if in_median(g) else "motorway or trunk road" if \
            ways[g.way][1]["highway"] in ("motorway", "trunk") else between(g.point, g.place) if g.gap <= opt.join_m else None
        reason = wall or reason
        joined = not wall and g.gap <= opt.join_m and (opt.join == "all" or opt.join == "needed" and bool(reason))
        n = line_of.get(ways[g.way][0])
        rep["links"].append((n, g.gap, joined, reason or "may be a dead end", g.point, g.place))
        if not joined:
            continue
        size = float(np.hypot(*(np.array(at(refs[seg + 1])) - at(refs[seg]))))
        if t * size <= gaps.NODE_M and t <= 0.5:
            node = refs[seg]
        elif (1 - t) * size <= gaps.NODE_M:
            node = refs[seg + 1]
        else:       # a loose end on the other side of the street may have got a node there already
            node = next((r for _, r in puts[w] if math.dist(at(r), g.place) <= gaps.NODE_M), None)
            if node is None:
                new_nodes.append(np.array(g.place))
                node = -len(new_nodes)
                puts[w].append((seg + t, node))
        extend[g.way, g.end] = node
        done.add(g.node)
        used.add(node)
        if g.kind == "end" and aims.get(node) == g.node:
            done.add(node)      # the two ends point at each other: one link joins both
        groups.join(g.node, refs[seg])
    for w in {w for w, _ in extend} | set(puts):
        wid, tags, refs = ways[w]
        more, new = sorted(puts.get(w, ())), []
        for k, r in enumerate(refs):
            new.append(r)
            new += [node for pos, node in more if k <= pos < k + 1]
        new = [extend[k] for k in [(w, 0)] if k in extend] + new + [extend[k] for k in [(w, -1)] if k in extend]
        ways[w] = wid, tags, new
    # the first look only measured distances; say what became of these ends
    ends = {(round(float(p[0]), 2), round(float(p[1]), 2)) for _, _, joined, _, p, _ in rep["links"] if joined}
    rep["issues"] = [i for i in rep["issues"] if i[0] != "near miss" or
                     (round(float(i[3][0]), 2), round(float(i[3][1]), 2)) not in ends]
    met = {(round(float(q[0]), 2), round(float(q[1]), 2)) for _, _, joined, _, _, q in rep["links"] if joined}
    rep["issues"] = [i for i in rep["issues"] if i[0] != "OSM street ends near your street" or
                     (round(float(i[3][0]), 2), round(float(i[3][1]), 2)) not in met]
    seen = {(round(float(i[3][0]), 2), round(float(i[3][1]), 2)) for i in rep["issues"] if i[0] == "near miss"}
    for n, gap, joined, _, p, _ in rep["links"]:
        if joined:
            rep["issues"].append(("loose end joined to the street ahead", n, round(gap, 1), p))
        elif (round(float(p[0]), 2), round(float(p[1]), 2)) not in seen:
            rep["issues"].append(("near miss", n, round(gap, 1), p))


class _Groups(object):
    """Which streets hang together for cars, directions apart."""

    def __init__(self, ways):
        self.up, self.new, size = {}, set(), Counter()
        for wid, tags, refs in ways:
            if _drives(tags):
                for r in refs[1:]:
                    self.join(r, refs[0])
                if wid < 0:
                    self.new.add(refs[0])
                else:
                    size[refs[0]] += len(refs)
        total = Counter()
        for r, n in size.items():
            total[self.top(r)] += n
        self.new = {self.top(r) for r in self.new}
        self.main = max(total, key=total.get, default=None)     # a place in the largest network of OSM

    def top(self, r):
        up = self.up
        while up.setdefault(r, r) != r:
            up[r] = up[up[r]]
            r = up[r]
        return r

    def join(self, a, b):
        a, b = self.top(a), self.top(b)
        if a != b:
            self.up[a] = b
            if a in self.new:
                self.new.add(b)

    def need(self, a, b):
        """Would a link from a to b let cars reach new streets that they cannot reach now?"""
        a, b = self.top(a), self.top(b)
        return a != b and (a != self.top(self.main) or b in self.new)


def _side_links(ways, own, sp, taken, flow, index, votes, ids, node_xy, rep):
    """Report short OSM streets, such as U-turns, between two sides of a road that the user draws without them."""
    on = defaultdict(set)
    for g in np.flatnonzero(taken & (flow != 0)).tolist():
        for k in sp[g].tolist():
            on[int(ids[k])].add(g)
    length = np.bincount(own, index.len, len(ways))
    drawn = {int(own[g]) for g in votes}
    for w, (wid, tags, refs) in enumerate(ways):
        if tags.get("highway") not in CAR or w in drawn or length[w] > 60.0 or refs[0] == refs[-1]:
            continue
        a, b = on.get(refs[0], ()), on.get(refs[-1], ())
        if any((index.dir[g] * index.dir[h]).sum() * flow[g] * flow[h] < -0.7 for g in a for h in b):
            rep["issues"].append(("joins two sides in OSM, not in your data", None, int(wid),
                                  node_xy[np.searchsorted(ids, refs[0])]))


def _apply_names(ways, own, a_pos, seg_len, votes, user, ins, quiet, names, weak, rep):
    """New nodes and user values on OSM ways. A way is cut where a value changes; all parts keep its id.

    Names and speed limits come from the user. A different street class or direction is only
    reported: taking it over could close or open a street by mistake. weak: (user line, way) that are not
    sure enough to take anything over.
    """
    def ramp(tags):
        return (tags.get("highway") or "").endswith("_link")

    by_way, differs = defaultdict(dict), {}
    for g, c in votes.items():
        c = Counter({n: v for n, v in c.items() if (n, int(own[g])) not in weak})
        if not c:
            continue
        n = c.most_common(1)[0][0]
        mine = user[n][1]
        if ramp(ways[own[g]][1]) != ramp(mine) and mine.get("highway"):
            continue        # the values of a road do not belong on the ramp beside it
        got = tuple((k, mine[k]) for k in TAKEN if mine.get(k))
        if got:
            weight = Counter()
            for m, v in c.items():
                weight[tuple((k, user[m][1][k]) for k in TAKEN if user[m][1].get(k))] += v
            by_way[int(own[g])][int(a_pos[g])] = weight.most_common(1)[0]
        theirs = ways[own[g]][1]
        if mine.get("highway") and mine["highway"] != theirs.get("highway") and not (
                mine["highway"] in WALKED and theirs.get("highway") in WALKED):
            differs.setdefault(("class differs", n), int(ways[own[g]][0]))
        if n not in quiet and mine.get("oneway") and rules.oneway(mine) == "B" and rules.oneway(theirs) != "B":
            differs.setdefault(("one-way in OSM, two-way in your data", n), int(ways[own[g]][0]))
        if rules.oneway(mine) != "B" and rules.oneway(theirs) == "B":
            differs.setdefault(("two-way in OSM, one-way in your data", n), int(ways[own[g]][0]))
    rep["issues"] += [(kind, n, wid, None) for (kind, n), wid in differs.items()]
    length = {w: {} for w in by_way}
    for g in np.flatnonzero(np.isin(own, list(by_way))).tolist():
        length[int(own[g])][int(a_pos[g])] = float(seg_len[g])
    out = []
    for w, (wid, tags, refs) in enumerate(ways):
        got = by_way.get(w)
        labels = [None] * (len(refs) - 1)
        if got:
            total = sum(length[w].values())
            seen = sum(length[w].get(k, 0) for k in got)
            weight = Counter()
            for k, (values, _) in got.items():
                weight[values] += length[w].get(k, 0)
            keep = {m for m, v in weight.items() if v >= max(25.0, 0.2 * total) or v >= 0.6 * total}
            got = {k: v for k, v in got.items() if v[0] in keep}
            if seen >= 0.5 * total and got:
                ks = sorted(got)
                labels = [got[min(ks, key=lambda x: abs(x - k))][0] for k in range(len(refs) - 1)]
        extra = sorted(ins.get(w, []))
        for a, b, values in _runs(labels):
            part = []
            for k in range(a, b + 1):
                part.append(refs[k])
                if k < b:
                    part += [node for pos, node in extra if k <= pos < k + 1]
            out.append((wid, _taken_over(tags, dict(values or ()), names, rep), part))
    return out


def _taken_over(tags, new, names, rep):
    out = dict(tags)
    if names == "osm":
        new = {k: v for k, v in new.items() if not k.startswith("name") or not tags.get(k)}
    if new.get("name") and norm_name(new["name"]) != norm_name(tags.get("name")):
        # the old translations belong to the old name
        for k in ("name:ar", "name:en"):
            out.pop(k, None)
        out["name"] = new["name"]
        rep["renamed"] += 1
    for k in ("name:ar", "name:en"):
        if new.get(k):
            out[k] = new[k]
    if new.get("maxspeed") and new["maxspeed"] != tags.get("maxspeed"):
        for k in ("maxspeed:forward", "maxspeed:backward"):
            out.pop(k, None)
        out["maxspeed"] = new["maxspeed"]
        rep["speeds"] += 1
    if new.get(rules.SPEED_TAG) and new[rules.SPEED_TAG] != tags.get(rules.SPEED_TAG):
        out[rules.SPEED_TAG] = new[rules.SPEED_TAG]
        rep["driving_speeds"] += 1
    return out if out != tags else tags


# what each issue means and what to do about it, for the review points
ADVICE = {
    "new streets not connected": "No car can reach this group of new streets. Extend a line to the street it should join.",
    "end not connected": "The street ends on a known street, but no place to join it was found. Check the junction.",
    "ends in the median, joined to one side": "Your line stands for both sides of the road. The street joins the side that it "
                                              "comes from. Is there an opening in the median?",
    "joined although something is in between": "OSM has a wall, building, railway or water between the end of your footbridge or "
                                              "crossing and the nearest way for walking. Check that people get through.",
    "near miss": "The new street ends close to an OSM street. Extend it if the two meet.",
    "loose end joined to the street ahead": "The street stopped short of the one it points at. Check that cars can "
                                            "get through.",
    "OSM street ends near your street": "Extend your street, or the OSM street, if the two meet.",
    "joined in your data, not in OSM": "OSM has a gap where your street goes through. Check it, and fix OSM if you are right.",
    "not joined across a one-way or divided OSM road": "Your street crosses a divided road. Is there an opening in the median?",
    "joins two sides in OSM, not in your data": "OSM has a link between the two sides of the road that you do not have.",
    "one-way in OSM, two-way in your data": "The direction of OSM was kept.",
    "two-way in OSM, one-way in your data": "The direction of OSM was kept.",
    "opposite direction in OSM": "The direction of OSM was kept. Check which of the two is right.",
    "closed to cars in OSM": "OSM has only a way for walking or cycling here, so your street was not added. "
                             "If cars may drive there, correct OSM and run the tool again.",
    "direction taken from the other side of the road": "Your line has no direction. It runs against the side OSM has.",
    "goes on from a one-way street, no direction given": "Your line has no direction, so the new street is two-way. The detail "
                                                         "is the OSM street before it. Is this one one-way too?",
    "far from the OSM street, taken as the same": "No other line of yours is closer to that OSM street. Is it another street?",
    "unsure match with an OSM street": "Is this the same street? Its name and speed were not used. The detail "
                                       "is how likely it is.",
    "class differs": "The class of OSM was kept.",
    "junction changed by the move": "Another street moved off building plots or sidewalks here, and this street now meets other "
                                    "streets than without the move. Check the junction.",
    "moved off plots or sidewalks": "Your street ran over building plots or sidewalks and was moved into the free strip between "
                                    "them. The detail is how many metres. Is the new place right?",
    "passage without a path": "Your parcel is a passage for walking, but no path is mapped on it. Can people walk through? "
                              "Then add it to your streets as a footway, or to OSM.",
    "crosses a highway, not joined": "New streets never open a junction on a motorway or trunk road.",
    "passes over or under": "Crossed without a junction, because one of the two is a bridge or a tunnel.",
    "read as the centreline of a divided road": "One line of yours stands for both sides of the OSM road.",
}


NEAR_KM = 3


def merge_file(source, target, user, options=None, log=print, parcels=None, sidewalks=None):
    """Merge user streets into a copy of an OSM file.

    user: [(coords, tags)] as in merge(), or a function that returns them for the area of the file as
    (west, south, east, north). Streets more than NEAR_KM from every street of the file are left out: a
    layer of a whole country often goes with the file of one city.

    Returns (report, streets, issues): streets are the added ones as
    [(user line, tags, coords)], issues are [(kind, priority, user line or None, detail or None, (lon, lat))].
    """
    ways, ids, lons, lats = E.read_osm(source, log=log, extra_tags=WAY_TAGS)
    if not ways or not len(ids):
        raise ValueError("no routable roads found in " + source)
    if ids.min() < 0 or min(w[0] for w in ways) < 0:
        raise ValueError("%s already holds streets that were added to it. Merge into the original OSM file first, and "
                         "repair the merged file with GPS tracks after that." % source)
    # squares of 1 km with an OSM street within NEAR_KM
    dy = 1 / 110.574
    dx = 1 / (111.32 * math.cos(math.radians(float(np.median(lats)))))
    if callable(user):
        m = NEAR_KM + 1
        user = user((lons.min() - m * dx, lats.min() - m * dy, lons.max() + m * dx, lats.max() + m * dy))
    squares = set(map(tuple, np.unique(np.floor(np.column_stack([lons / dx, lats / dy])).astype(int), axis=0).tolist()))
    around = [(i, j) for i in range(-NEAR_KM, NEAR_KM + 1) for j in range(-NEAR_KM, NEAR_KM + 1)]
    squares = {(a + i, b + j) for a, b in squares for i, j in around}
    near = []
    for n, (c, _) in enumerate(user):
        if not _usable(c) or any((math.floor(p[0] / dx), math.floor(p[1] / dy)) in squares for p in c):
            near.append(n)
    if not near:
        raise ValueError("none of your streets lies in the area of " + source)
    out, i, lo, la, rep = merge(ways, ids, lons, lats, [user[n] for n in near], options, log,
                                lambda places: _obstacles.read(source, places), parcels, sidewalks)
    rep["outside"] = len(user) - len(near)
    osmwrite.write(source, target, ways, out, [(int(n), x, y) for n, x, y in zip(i, lo, la) if n < 0])

    def at(refs):
        k = np.searchsorted(i, refs)
        return list(zip(lo[k].tolist(), la[k].tolist()))

    added = [w for w in out if w[0] < 0]
    rep["links"] = [(None if link[0] is None else near[link[0]],) + link[1:] for link in rep["links"]]
    rep["confidence"] = {near[n]: p for n, p in rep["confidence"].items()}
    streets = [(near[n], tags, at(refs)) for n, (_, tags, refs) in zip(rep["new_ways"], added)]
    place = {}
    for w, _, refs in ways:
        place.setdefault(w, refs[len(refs) // 2])
    issues = []
    for kind, n, detail, p in rep["issues"]:
        if p is None and n is not None:
            c = user[near[n]][0]
            p = c[len(c) // 2]
        elif p is None and detail in place:
            p = at([place[detail]])[0]
        if p is not None:
            issues.append((kind, PRIORITY.get(kind, 2), None if n is None else near[n], detail, (float(p[0]), float(p[1]))))
    return rep, streets, issues
