"""Merge a user's own street lines into OSM ways before the network is built.

The merge works on ways and nodes, not on finished edges. OSM ways keep their ids, so
turn restrictions, barriers and signals still apply; every later step (splitting, speeds,
largest connected network) then treats a user street like any other street. User ways and
the nodes made here get negative ids.

A user line is compared with OSM piece by piece:
  same street  -> OSM geometry is kept, the user's names and speed limit replace OSM's
  new street   -> the piece is added and connected to OSM
Nothing in OSM is deleted. numpy only, no ArcGIS dependency.
"""
import heapq
import math
import re
from collections import Counter, defaultdict

import numpy as np

from . import rules

CAR = set(rules.OSRM_SPEEDS)
NO_NEW_JUNCTION = {"motorway", "motorway_link", "trunk"}   # never open a new junction on these
TAKEN = ("name", "name:ar", "name:en", "maxspeed")   # user values that replace OSM's on a known street
CELL = 30.0
OVERHANG = 3.0   # metres a point may lie past the end of a segment and still be beside it


class Options(object):
    match_m = None      # a user street this close and parallel to an OSM street is the same street;
    #                     None: measured from the data (see _spread), 6 to 15 m
    divided_m = 25.0    # one user line between the two sides of a divided OSM road, up to this far
    angle = 30.0        # degrees
    noise_m = 25.0      # a shorter difference beside a parallel OSM street is drawing noise
    min_new_m = 8.0     # a shorter piece is never added on its own
    step_m = 5.0        # sampling along lines
    snap_m = 3.0        # a loose user line end this close to OSM is connected
    report_m = 25.0     # a loose end this close is reported as a possible missing link
    weld_m = 0.5        # user vertices this close are one junction
    links = False       # add short links the user's data has and OSM lacks; otherwise only suggest them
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
        cells = defaultdict(list)
        lo = np.floor(np.minimum(segs[:, :2], segs[:, 2:]) / CELL).astype(int)
        hi = np.floor(np.maximum(segs[:, :2], segs[:, 2:]) / CELL).astype(int)
        for k, (a, b, c, d) in enumerate(np.hstack([lo, hi]).tolist()):
            n = max(c - a, d - b)
            if n > 3:   # long diagonal: walk along it instead of filling its box
                x1, y1, x2, y2 = segs[k]
                m = 2 * n + 1
                got = {(int((x1 + (x2 - x1) * i / m) // CELL) + p, int((y1 + (y2 - y1) * i / m) // CELL) + q)
                       for i in range(m + 1) for p in (-1, 0, 1) for q in (-1, 0, 1)}
            else:
                got = [(i, j) for i in range(a, c + 1) for j in range(b, d + 1)]
            for c_ in got:
                cells[c_].append(k)
        self.cells = {c: np.array(v) for c, v in cells.items()}
        d = segs[:, 2:] - segs[:, :2]
        self.len = np.hypot(d[:, 0], d[:, 1])
        self.dir = d / np.maximum(self.len, 1e-9)[:, None]

    def around(self, i, j, r=1):
        got = [self.cells[c] for c in ((i + a, j + b) for a in range(-r, r + 1) for b in range(-r, r + 1))
               if c in self.cells]
        return np.unique(np.concatenate(got)) if got else np.empty(0, int)

    def nearest(self, pts, maxd, dirs=None, angle=30.0, ok=None):
        """Per point: (segment or -1, distance, position 0..1 along it)."""
        n = len(pts)
        seg, dist, pos = np.full(n, -1), np.full(n, np.inf), np.zeros(n)
        groups = defaultdict(list)
        for k, c in enumerate(np.floor(pts / CELL).astype(int).tolist()):
            groups[tuple(c)].append(k)
        r = int(math.ceil(maxd / CELL))
        cos = math.cos(math.radians(angle))
        for (i, j), ks in groups.items():
            cand = self.around(i, j, r)
            if ok is not None and len(cand):
                cand = cand[ok[cand]]
            if not len(cand):
                continue
            p = pts[ks][:, None, :]
            a, u, ln = self.s[cand, :2], self.dir[cand], self.len[cand]
            along = ((p - a) * u).sum(2)
            t = np.clip(along, 0, ln)
            d = np.hypot(*np.moveaxis(p - (a + u * t[..., None]), 2, 0))
            if dirs is not None:   # beside the segment, not past its end: that would hide a gap
                d = np.where(np.abs(along - t) <= OVERHANG, d, np.inf)
            if dirs is not None:
                d = np.where(np.abs(dirs[ks] @ u.T) >= cos, d, np.inf)
            b = d.argmin(1)
            rows = np.arange(len(ks))
            good = d[rows, b] <= maxd
            kk = np.array(ks)[good]
            seg[kk], dist[kk] = cand[b[good]], d[rows, b][good]
            pos[kk] = t[rows, b][good] / np.maximum(ln[b[good]], 1e-9)
        return seg, dist, pos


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
        m = seg >= 0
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


def _spread(samples, dirs, index, ok):
    """Matching distance from the data: 3 robust standard deviations of the offset, 6 to 15 m."""
    seg, dist, _ = index.nearest(samples, 15.0, dirs, 20.0, ok)
    d = dist[seg >= 0]
    return float(np.clip(3 * 1.4826 * np.median(d), 6.0, 15.0)) if len(d) >= 50 else 15.0


def _match(s, u, way, index, ok, flow, opt, maxd=None, taken=None):
    """Matched OSM segment per sample, or -1. way: car direction of the user line (FT, TF or B).

    taken: OSM segments matched by the user's own one-way lines. With it, a line between the
    two sides of a divided road can stand for both, unless the user draws the sides as well.
    """
    sign = {"FT": 1, "TF": -1}.get(way, 0)
    best, dist = np.full(len(s), -1), np.full(len(s), np.inf)
    # a one-way user street never matches an OSM street that runs one-way against it
    for f in (0, 1, -1):
        seg, d, _ = index.nearest(s, maxd or opt.match_m, u, opt.angle, ok & (flow == f))
        good = seg >= 0
        if f and sign:
            good[good] = (index.dir[seg[good]] * u[good]).sum(1) * f * sign > 0
        good &= d < dist
        best[good], dist[good] = seg[good], d[good]
    left = np.flatnonzero(best < 0)
    if taken is not None and not sign and len(left):
        # one centreline for a divided road: opposite one-way sides to the left and right
        side = {}
        for n in (1, -1):
            nrm = np.column_stack([-u[left, 1], u[left, 0]]) * n
            q = s[left] + nrm * opt.divided_m / 2
            seg, d, _ = index.nearest(q, opt.divided_m / 2, u[left], opt.angle, ok & (flow != 0))
            along = np.where(seg >= 0, (index.dir[seg] * u[left]).sum(1) * flow[seg], 0)
            side[n] = seg, along
        both = (side[1][0] >= 0) & (side[-1][0] >= 0) & (side[1][1] * side[-1][1] < 0)
        both &= ~(taken[side[1][0]] | taken[side[-1][0]])
        best[left[both]] = side[1][0][both]
    return best


def _cross(p1, p2, s):
    """Positions (t on p1-p2, u on segment) of proper crossings with segments s."""
    r, q = p2 - p1, s[:, 2:] - s[:, :2]
    den = r[0] * q[:, 1] - r[1] * q[:, 0]
    w = s[:, :2] - p1
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[:, 0] * q[:, 1] - w[:, 1] * q[:, 0]) / den
        u = (w[:, 0] * r[1] - w[:, 1] * r[0]) / den
    return t, u, (den != 0) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)


def _bridge(tags):
    return (tags.get("bridge", "no") != "no" or tags.get("tunnel", "no") != "no"
            or tags.get("layer", "0") not in ("0", ""))


def merge(ways, ids, lons, lats, user, options=None, log=print):
    """Return (ways, ids, lons, lats, report).

    ways, ids, lons, lats: from edges.read_osm(..., extra_tags=("bridge", "tunnel", "layer")).
    user: [(coords [(lon, lat), ...], tags)] with OSM-style tags (highway, name, oneway, maxspeed, ...).
    """
    opt = Options(**vars(options)) if options else Options()
    rep = {"user_lines": len(user), "same": 0, "new": 0, "same_km": 0.0, "new_km": 0.0, "renamed": 0, "speeds": 0,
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
    land = np.array(["highway" in ways[w][1] for w in own.tolist()])       # not a ferry
    foot = land & np.array([bool(rules.modes(ways[w][1])[1]) for w in own.tolist()])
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
    pool = [car if t.get("highway", "residential") in CAR else foot & ~car for _, t in user]
    join = [car if t.get("highway", "residential") in CAR else foot for _, t in user]
    alls, dirs = [], []
    for q in lines:
        _, s, u, _ = _sample(q, opt.step_m)
        alls.append(s)
        dirs.append(u)
    if opt.align and lines:
        sh = _shift(np.concatenate(alls), np.concatenate(dirs), index, opt, car)
        rep["shift_m"] = [round(float(v), 2) for v in sh]
        lines = [q + sh for q in lines]
        alls = [q + sh for q in alls]
    if opt.match_m is None:
        opt.match_m = _spread(np.concatenate(alls), np.concatenate(dirs), index, car) if lines else 15.0
    rep["match_m"] = round(opt.match_m, 1)
    lines = _t_vertices(lines, opt.weld_m)
    vid = _weld(lines, opt.weld_m)

    # --- classify every user line piece by piece
    pieces, doubt, matched_at, votes = [], [], set(), defaultdict(Counter)
    parts, taken = [_sample(q, opt.step_m) for q in lines], np.zeros(len(segs), bool)
    direct = [_match(s, u, rules.oneway(user[n][1]), index, pool[n], flow, opt)
              for n, (_, s, u, _) in enumerate(parts)]
    for n, seg in enumerate(direct):
        if rules.oneway(user[n][1]) != "B":
            taken[seg[seg >= 0]] = True
    for n in range(len(lines)):
        at, s, u, cum = parts[n]
        seg = direct[n]
        if (seg < 0).any():
            seg = _match(s, u, rules.oneway(user[n][1]), index, pool[n], flow, opt, taken=taken)
            if ((seg >= 0) & (direct[n] < 0)).mean() > 0.5:
                rep["issues"].append(("read as the centreline of a divided road", n, None, s[len(s) // 2]))
        w = cum[-1] / len(at)
        flags = seg >= 0
        if not flags.all():
            wide = _match(s, u, rules.oneway(user[n][1]), index, pool[n], flow, opt, 15.0, taken) >= 0
            for a, b, same in _runs(flags.tolist()):
                if not same and (b - a) * w < opt.noise_m and wide[a:b].mean() > 0.5:
                    flags[a:b] = True
                    if a == 0 and b == len(at):
                        doubt.append(n)
        if flags.all() and n not in doubt[-1:]:
            doubt.append(n)
        runs = _smooth(flags.tolist(), cum[-1], opt.min_new_m)
        for a, b, same in runs:
            lo, hi = (0.0 if a == 0 else a * w), (cum[-1] if b == len(at) else b * w)
            inside = np.flatnonzero((cum >= lo - 1e-6) & (cum <= hi + 1e-6))
            if same:
                rep["same"] += 1
                rep["same_km"] += (hi - lo) / 1000
                matched_at.update(vid[n][k] for k in inside.tolist())
                for g in seg[a:b][seg[a:b] >= 0].tolist():
                    votes[g][n] += 1
            else:
                pieces.append((n, lo, hi, cum))
    # --- connect new pieces
    new_nodes, ins = [], defaultdict(list)       # ins: way -> [(ref index + t, node id)]
    weld_node, on_way = {}, defaultdict(list)

    def make(p):
        new_nodes.append(p)
        return -len(new_nodes)

    def attach(g, t):
        """The node of OSM segment g at position t: an existing end or a new node on the line."""
        p = segs[g, :2] + t * (segs[g, 2:] - segs[g, :2])
        ln = index.len[g]
        if t * ln < 1.0:
            return int(ids[sp[g, 0]])
        if (1 - t) * ln < 1.0:
            return int(ids[sp[g, 1]])
        for q, node in on_way[g]:
            if np.hypot(*(q - p)) < 1.0:
                return node
        node = make(p)
        on_way[g].append((p, node))
        ins[int(own[g])].append((a_pos[g] + t, node))
        return node

    def junction(p, maxd, ok):
        """OSM node to join at p: a street junction close by, else the nearest place on a street."""
        g, d, t = index.nearest(p[None], maxd, ok=ok)
        if g[0] < 0:
            return None
        if not joinable[g[0]]:
            other, d2, t2 = index.nearest(p[None], min(maxd, d[0] + 5.0), ok=ok & joinable)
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

    # dead ends of OSM streets: a new street may be what they were waiting for
    count = np.bincount(sp[land].ravel(), minlength=len(ids))
    loose = np.unique(sp[car & joinable])
    loose = loose[count[loose] == 1]
    loose_xy = node_xy[loose]

    added = []
    degree = Counter(v for vs in vid for v in (vs[0], vs[-1]))
    for n, lo, hi, cum in pieces:
        q, vs = lines[n], vid[n]
        tags = dict(user[n][1])
        tags.setdefault("highway", "residential")
        mid = np.flatnonzero((cum > lo + 1e-6) & (cum < hi - 1e-6)).tolist()
        # (position, point, user vertex or None)
        path = [(lo, _at(q, cum, lo), vs[0] if lo == 0 else None)]
        path += [(cum[k], q[k], vs[k]) for k in mid]
        path += [(hi, _at(q, cum, hi), vs[-1] if hi == cum[-1] else None)]
        over = _bridge(tags)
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
        ends = {}
        for side, item in ((0, path[0]), (1, path[-1])):
            v = item[2]
            tied = v is None or v in matched_at     # the user's own data joins a known street here
            if tied:
                # stop at the first street crossed near the end: a centreline ends in the
                # median of a divided road, and must not open that median
                near = [] if over else [
                    c for c in cuts if join[n][c[1]] and joinable[c[1]]
                    and (c[0] - lo if side == 0 else hi - c[0]) <= 15.0]
                if near:
                    c = max(near) if side == 0 else min(near)
                    if (hi - lo) > 30.0:
                        p = segs[c[1], :2] + c[2] * (segs[c[1], 2:] - segs[c[1], :2])
                        node = junction(p, 1.0, join[n])
                        ends[side] = (c[0], node)
                        continue
                ends[side] = (item[0], junction(item[1], opt.divided_m, join[n]))
            elif degree[v] < 2:
                g, d, t = index.nearest(item[1][None], opt.report_m, ok=join[n])
                if g[0] >= 0 and d[0] <= opt.snap_m:
                    ends[side] = (item[0], junction(item[1], opt.snap_m, join[n]))
                elif g[0] >= 0:
                    rep["issues"].append(("near miss", n, round(float(d[0]), 1), item[1]))
        lo2 = ends[0][0] if 0 in ends else lo
        hi2 = ends[1][0] if 1 in ends else hi
        stops = [(pos, p, v, None) for pos, p, v in path if lo2 < pos < hi2]
        for pos, g, uu in cuts:
            if not lo2 + 1 < pos < hi2 - 1:
                continue
            o = ways[own[g]][1]
            if over or _bridge(o):
                rep["issues"].append(("passes over or under", n, int(ways[own[g]][0]), None))
            elif o.get("highway") in NO_NEW_JUNCTION:
                rep["issues"].append(("crosses a highway, not joined", n, int(ways[own[g]][0]), None))
            else:
                stops.append((pos, None, None, attach(g, uu)))
        if not over and tags["highway"] in CAR and tags["highway"] not in NO_NEW_JUNCTION and len(loose):
            line = np.array([p for _, p, _ in path])
            box = ((loose_xy >= line.min(0) - opt.report_m) & (loose_xy <= line.max(0) + opt.report_m)).all(1)
            for k in np.flatnonzero(box).tolist():
                d, pos = _project(loose_xy[k], path)
                node = int(ids[loose[k]])
                if d > opt.report_m or node in (e[1] for e in ends.values()):
                    continue
                if d <= opt.snap_m and lo2 < pos < hi2:
                    stops.append((pos, None, None, node))
                else:
                    rep["issues"].append(("OSM street ends near your street", n, round(d, 1), loose_xy[k]))
        stops.sort(key=lambda r: r[0])

        def user_node(p, v):
            if v is None:
                return make(p)
            if v not in weld_node:
                weld_node[v] = make(p)
            return weld_node[v]

        first = ends[0][1] if 0 in ends else None
        last = ends[1][1] if 1 in ends else None
        for side, node in ((0, first), (1, last)):
            if side in ends and node is None:
                rep["issues"].append(("end not connected", n, None, path[0 if side == 0 else -1][1]))
        refs = [first if first is not None else user_node(path[0][1], path[0][2])]
        for _, p, v, node in stops:
            if node is None and v in matched_at:
                node = junction(p, opt.divided_m, join[n])      # a side street of a known street
            refs.append(node if node is not None else user_node(p, v))
        refs.append(last if last is not None else user_node(path[-1][1], path[-1][2]))
        refs = [r for k, r in enumerate(refs) if k == 0 or r != refs[k - 1]]
        if len(refs) >= 2:
            added.append((-(len(added) + 1), tags, refs))
            rep["new_ways"].append(n)
            rep["new"] += 1
            rep["new_km"] += (hi - lo) / 1000

    out = _apply_names(ways, own, a_pos, index.len, votes, user, ins, rep)
    out += added
    out += _missing_links(out, doubt, lines, user, ids, node_xy, new_nodes, len(added), opt, rep)
    if new_nodes:
        p = np.array(new_nodes)[::-1]
        ids = np.concatenate([np.arange(-len(p), 0), ids])
        lons = np.concatenate([p[:, 0] / kx + lon0, lons])
        lats = np.concatenate([p[:, 1] / ky + lat0, lats])
    rep["issues"] = [(k, n, v, None if p is None else (p[0] / kx + lon0, p[1] / ky + lat0))
                     for k, n, v, p in rep["issues"]]
    log("user lines: %d, same street %.1f km, new %.1f km in %d pieces, renamed %d ways, to review %d"
        % (len(user), rep["same_km"], rep["new_km"], rep["new"], rep["renamed"], len(rep["issues"])))
    return out, ids, lons, lats, rep


def _missing_links(ways, doubt, lines, user, ids, node_xy, new_nodes, count, opt, rep):
    """Network test of user streets that lie on an OSM street: can traffic really pass?

    A gap of a few metres or a missing link beside a parallel street cannot be seen from
    distances alone. If the network joins the two ends by a path of about the same length,
    the street is the same. If not, it is reported. With options.links a gap up to noise_m
    is also closed, but only where OSM joins the ends in neither direction: a link beside a
    one-way street would open it against the traffic.
    """
    def at(r):
        return new_nodes[-r - 1] if r < 0 else node_xy[np.searchsorted(ids, r)]

    graph, where, grid = defaultdict(list), {}, defaultdict(list)
    for _, tags, refs in ways:
        if not rules.modes(tags)[0]:
            continue
        o = rules.oneway(tags)
        for r in refs:
            if r not in where and (r < 0 or ids[min(np.searchsorted(ids, r), len(ids) - 1)] == r):
                where[r] = at(r)
                grid[tuple(np.floor(where[r] / CELL).astype(int).tolist())].append(r)
        for a, b in zip(refs, refs[1:]):
            if a in where and b in where:
                d = float(np.hypot(*(where[a] - where[b])))
                if o != "TF":
                    graph[a].append((b, d))
                if o != "FT":
                    graph[b].append((a, d))

    def node(p):
        i, j = np.floor(p / CELL).astype(int).tolist()
        c = [(float(np.hypot(*(where[r] - p))), r) for a in (-1, 0, 1) for b in (-1, 0, 1)
             for r in grid.get((i + a, j + b), ())]
        d, r = min(c, default=(1e9, None))
        return r if d <= opt.match_m else None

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

    out = []
    for n in doubt:
        q, tags = lines[n], user[n][1]
        if not rules.modes(dict(tags, highway=tags.get("highway", "residential")))[0]:
            continue
        ln = float(np.hypot(*np.diff(q, axis=0).T).sum())
        a, b = node(q[0]), node(q[-1])
        if a is None or b is None or a == b:
            continue
        o, limit = rules.oneway(tags), 1.3 * ln + 4 * opt.match_m
        need = ([(a, b)] if o != "TF" else []) + ([(b, a)] if o != "FT" else [])
        lost = [p for p in need if not reach(p[0], p[1], limit)]
        if not lost:
            continue
        if len(need) == 2 and len(lost) == 1:
            rep["issues"].append(("one-way in OSM, two-way in your data", n, round(ln), q[len(q) // 2]))
            continue
        blocked = reach(a, b, limit) or reach(b, a, limit)
        if not opt.links or blocked or ln > opt.noise_m:
            rep["issues"].append(("joined in your data, not in OSM", n, round(ln), q[len(q) // 2]))
            continue
        t = dict(tags)
        t.setdefault("highway", "residential")
        out.append((-(count + len(out) + 1), t, [a, b]))
        d = float(np.hypot(*(where[a] - where[b])))
        for u, v in need:
            graph[u].append((v, d))
        rep["new_ways"].append(n)
        rep["new"] += 1
        rep["new_km"] += ln / 1000
    return out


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


def _t_vertices(lines, tol):
    if not lines:
        return lines
    segs = np.vstack([np.hstack([q[:-1], q[1:]]) for q in lines])
    owner = np.concatenate([np.full(len(q) - 1, n) for n, q in enumerate(lines)])
    first = np.concatenate([np.arange(len(q) - 1) for q in lines])
    index = _Index(segs)
    extra = defaultdict(list)
    for n, q in enumerate(lines):
        for p in (q[0], q[-1]):
            c = index.around(*np.floor(p / CELL).astype(int).tolist())
            c = c[owner[c] != n]
            if not len(c):
                continue
            t = np.clip(((p - segs[c, :2]) * index.dir[c]).sum(1), 0, index.len[c])
            d = np.hypot(*(p - segs[c, :2] - index.dir[c] * t[:, None]).T)
            for g, tt in zip(c[d <= tol].tolist(), t[d <= tol].tolist()):
                if tol < tt < index.len[g] - tol:
                    extra[int(owner[g])].append((int(first[g]), tt, p))
    out = []
    for n, q in enumerate(lines):
        rows = [(k, 0.0, p) for k, p in enumerate(q)] + extra.get(n, [])
        rows.sort(key=lambda r: r[:2])
        out.append(np.array([r[2] for r in rows]))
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


def _apply_names(ways, own, a_pos, seg_len, votes, user, ins, rep):
    """New nodes and user values on OSM ways. A way is cut where a value changes; all parts keep its id.

    Names and speed limits come from the user. A different street class or direction is only
    reported: taking it over could close or open a street by mistake.
    """
    by_way, differs = defaultdict(dict), {}
    for g, c in votes.items():
        n = c.most_common(1)[0][0]
        mine = user[n][1]
        got = tuple((k, mine[k]) for k in TAKEN if mine.get(k))
        if got:
            weight = Counter()
            for m, v in c.items():
                weight[tuple((k, user[m][1][k]) for k in TAKEN if user[m][1].get(k))] += v
            by_way[int(own[g])][int(a_pos[g])] = weight.most_common(1)[0]
        theirs = ways[own[g]][1]
        if mine.get("highway") and mine["highway"] != theirs.get("highway"):
            differs.setdefault(("class differs", n), int(ways[own[g]][0]))
        if mine.get("oneway") and rules.oneway(mine) == "B" and rules.oneway(theirs) != "B":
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
            out.append((wid, _taken_over(tags, dict(values or ()), rep), part))
    return out


def _taken_over(tags, new, rep):
    out = dict(tags)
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
    return out if out != tags else tags
