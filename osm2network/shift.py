"""Move the user's new streets off building plots and sidewalks, into the middle of the free strip between them.

A new street that runs a few metres inside a row of plots was drawn beside its true place. Across the street, every few
metres, the free strip between the plots of the two sides is measured. Where most of these places agree on one line, the
street asks to move there. Every vertex gets one displacement that all its streets share, so nothing comes apart, and each
street only asks for movement across itself. The displacements are the least squares solution of what the streets ask for
and of the wish that neighbouring vertices move alike.

The end of a street that meets another one that stays only slides along it. A street stays where it is when it is
deeper in a plot than a drawing error explains, when no strip lies between plots on both sides, or when another street
runs in the same strip (the two sides of a divided road). numpy only, no ArcGIS.
"""
from collections import Counter, defaultdict

import numpy as np

MOVES = ("street", "service")
STEP_M = 5.0            # places along a street
REACH_M = 30.0          # plots are looked for up to this far to each side
CAR_M = 3.0             # a narrower strip is no street
DEEP_M = 3.0            # a street deeper in a plot may be right, and the plot wrong
DEEP_SERVICE_M = 2.0    # the same for a service road: many of them really cross a plot
INSIDE = 0.05           # a street with a smaller share of its length on plots is left alone
AGREE_M = 2.0           # three of four places lie this close to the new line
FAR_M = 25.0            # no street moves farther
STIFF = 25.0            # how strongly neighbouring vertices move alike, against one place of a street
FIRM = 1000.0           # the weight of what must stay, against one place of a street
WEAK = 0.001
BESIDE_M = 20.0         # another street is looked for up to this far beside the new place
SHARED_M = 40.0         # a street with this much of its length, or a third of it, beside another one stays
AGAIN_M = 40.0          # a meeting is the same one when it is at most this much farther along the street
TILE_M = 1000.0


def _join(cells_a, cells_b, reach):
    """Pairs (a, b) of rows whose cells [(i, j)] differ by at most reach in both directions."""
    key = cells_b[:, 0] * (1 << 32) + cells_b[:, 1]
    order = np.argsort(key, kind="stable")
    key = key[order]
    left, right = [], []
    for i in range(-reach, reach + 1):
        base = (cells_a[:, 0] + i) * (1 << 32) + cells_a[:, 1]
        lo, hi = np.searchsorted(key, base - reach), np.searchsorted(key, base + reach, side="right")
        n = hi - lo
        left.append(np.repeat(np.arange(len(cells_a)), n))
        right.append(order[np.repeat(lo - np.r_[0, np.cumsum(n)[:-1]], n) + np.arange(n.sum())])
    return np.concatenate(left), np.concatenate(right)


def _edges(areas):
    """(start, end, area) of the edges of polygons [rings], with the inside on their left."""
    start, end, owner = [], [], []
    for k, rings in enumerate(areas):
        for hole, ring in enumerate(rings):
            a = np.asarray(ring, float)
            if len(a) > 1 and (a[0] == a[-1]).all():
                a = a[:-1]
            if len(a) < 3:
                continue
            b = np.roll(a, -1, axis=0)
            o = a[0]
            left = ((a - o)[:, 0] * (b - o)[:, 1] - (a - o)[:, 1] * (b - o)[:, 0]).sum() > 0
            if left == bool(hole):
                a, b = b, a
            start.append(a)
            end.append(b)
            owner.append(np.full(len(a), k))
    if not start:
        return np.zeros((0, 2)), np.zeros((0, 2)), np.zeros(0, int)
    a, b, owner = np.concatenate(start), np.concatenate(end), np.concatenate(owner)
    size = np.hypot(*(b - a).T)
    n = np.maximum(np.ceil(size / REACH_M), 1).astype(int)      # short pieces, so that each lies near its cell
    at, k = np.repeat(np.arange(len(a)), n), np.arange(n.sum()) - np.repeat(np.r_[0, np.cumsum(n)[:-1]], n)
    d = ((b - a) / n[:, None])[at]
    return a[at] + d * k[:, None], a[at] + d * (k + 1)[:, None], owner[at]


def strips(points, across, areas):
    """The free strip nearest to each point, on the line across the street: (from, to), metres to the left.

    nan where there is none, or none with an area on both of its sides within reach.
    """
    out = np.full((len(points), 2), np.nan)
    a, b, owner = _edges(areas)
    if not len(points) or not len(a):
        return out
    cell = REACH_M
    p, g = _join(np.floor(points / cell).astype(np.int64), np.floor((a + b) / 2 / cell).astype(np.int64), 2)
    e, v, n = (b - a)[g], a[g] - points[p], across[p]
    den = n[:, 0] * e[:, 1] - n[:, 1] * e[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (v[:, 0] * e[:, 1] - v[:, 1] * e[:, 0]) / den
        s = (v[:, 0] * n[:, 1] - v[:, 1] * n[:, 0]) / den
    ok = (den != 0) & (s >= 0) & (s < 1) & (np.abs(t) <= REACH_M)
    p, t, enter, owner = p[ok], t[ok], np.where(den[ok] < 0, 1, -1), owner[g[ok]]
    if not len(p):
        return out
    # areas that hold the far end of the line: the first edge on it leads out of them
    k = np.lexsort((t, owner, p))
    first = np.r_[True, (np.diff(p[k]) != 0) | (np.diff(owner[k]) != 0)]
    inside = np.bincount(p[k][first], enter[k][first] < 0, len(points)).astype(int)
    k = np.lexsort((-enter, np.round(t, 3), p))
    p, t, enter = p[k], t[k], enter[k]
    new = np.r_[True, np.diff(p) != 0]
    begin = np.maximum.accumulate(np.where(new, np.arange(len(p)), 0))
    total = np.cumsum(enter)
    count = inside[p] + total - (total[begin] - enter[begin])       # areas over the line after each edge
    free = np.flatnonzero((count[:-1] <= 0) & ~new[1:])
    lo, hi, p = t[free], t[free + 1], p[free]
    wide = hi - lo >= CAR_M
    lo, hi, p = lo[wide], hi[wide], p[wide]
    away = np.maximum(np.maximum(lo, -hi), 0)
    k = np.lexsort((away, p))
    k = k[np.r_[True, np.diff(p[k]) != 0]] if len(k) else k
    out[p[k]] = np.column_stack([lo[k], hi[k]])
    return out


def _pieces(vid):
    """The streets between junctions: [(line, first vertex, last vertex)]."""
    use = Counter(v for vs in vid for v in vs)
    use.update(v for vs in vid for v in (vs[0], vs[-1]))
    out = []
    for n, vs in enumerate(vid):
        cut = [0] + [k for k in range(1, len(vs) - 1) if use[vs[k]] > 1] + [len(vs) - 1]
        out += [(n, a, b) for a, b in zip(cut, cut[1:]) if len(set(vs[a:b + 1])) > 1]
    return out


def _places(at, v):
    """Places every few metres along the vertices v: (points, directions, vertex before, after, share of the way, metres)."""
    p = at[v]
    d = np.diff(p, axis=0)
    size = np.hypot(*d.T)
    c = np.r_[0, np.cumsum(size)]
    n = max(1, int(c[-1] / STEP_M))
    s = (np.arange(n) + 0.5) * c[-1] / n
    k = np.clip(np.searchsorted(c, s, "right") - 1, 0, len(size) - 1)
    u = d[k] / np.maximum(size[k], 1e-9)[:, None]
    return p[k] + u * (s - c[k])[:, None], u, v[k], v[k + 1], (s - c[k]) / np.maximum(size[k], 1e-9), s


def _solve(row, vertex, factor, ask, weight, size):
    """The displacements that fit best: sum(factor * displacement of vertex) of each row is to be what the row asks for.

    Conjugate gradients on the normal equations. A few rows weigh far more than the others, so each step is scaled by the
    2 x 2 block of its vertex.
    """
    w = weight[row]
    block = np.array([[np.bincount(vertex, w * factor[:, i] * factor[:, j], size) for j in (0, 1)] for i in (0, 1)])
    block[0, 0] += WEAK
    block[1, 1] += WEAK
    det = block[0, 0] * block[1, 1] - block[0, 1] ** 2

    def back(r):
        return np.column_stack([np.bincount(vertex, (weight * r)[row] * factor[:, j], size) for j in (0, 1)])

    def scaled(r):
        return np.column_stack([block[1, 1] * r[:, 0] - block[0, 1] * r[:, 1],
                                block[0, 0] * r[:, 1] - block[0, 1] * r[:, 0]]) / det[:, None]

    d = np.zeros((size, 2))
    r = back(ask)
    z = scaled(r)
    q, now = z, float((r * z).sum())
    for _ in range(3000):
        if now < 1e-6:
            break
        t = back(np.bincount(row, (factor * q[vertex]).sum(1), len(ask))) + WEAK * q
        step = now / float((q * t).sum())
        d += step * q
        r = r - step * t
        z = scaled(r)
        then = float((r * z).sum())
        q, now = z + then / now * q, then
    return d


def displace(at, vid, roads, read, holds=(), ties=(), taken=None):
    """Metres to move each vertex: (displacements, lines that asked to move).

    at: the vertices in metres; vid: per line its vertices; roads: per line "street", "service", "path" or None for
    a line that stays (a bridge, a path); read: function of a box (x1, y1, x2, y2) that returns the areas [rings] in it.
    holds: [(vertex, (x, y))], a vertex that must not move in this direction, so that it only slides along the street that
    it ends on. ties: [(vertex, a, b, share)], a vertex that moves with this place between the vertices a and b.
    taken: function of (points, directions), the metres to the nearest other street that runs there in this direction.
    """
    pieces = _pieces(vid)
    nothing = np.zeros_like(at), set()
    if not pieces:
        return nothing
    vs = [np.array(vid[n][a:b + 1]) for n, a, b in pieces]
    vs = [v[np.r_[True, np.diff(v) != 0]] for v in vs]
    rows = [_places(at, v) for v in vs]
    count = np.array([len(r[0]) for r in rows])
    own = np.repeat(np.arange(len(rows)), count)
    p, u, before, after, share, s = (np.concatenate(c) for c in zip(*rows))
    across = np.column_stack([-u[:, 1], u[:, 0]])
    strip = np.full((len(p), 2), np.nan)
    may = np.array([roads[n] in MOVES for n, _, _ in pieces])[own]
    if not may.any():
        return nothing
    tile = np.floor(p / TILE_M).astype(int)
    order = np.lexsort(tile.T)
    order = order[may[order]]       # nothing is read around streets that stay
    for k in np.split(order, np.flatnonzero((np.diff(tile[order], axis=0) != 0).any(1)) + 1):
        x, y = tile[k[0]] * TILE_M
        strip[k] = strips(p[k], across[k], read((x - REACH_M, y - REACH_M, x + TILE_M + REACH_M, y + TILE_M + REACH_M)))
    has = ~np.isnan(strip[:, 0])
    if not has.any():
        return nothing
    middle, half = np.nan_to_num(strip.mean(1)), np.where(has, np.ptp(np.nan_to_num(strip), axis=1) / 2, 8.0)
    depth = np.where(has, np.maximum(np.maximum(strip[:, 0], -strip[:, 1]), 0), 0)
    first = np.r_[0, np.cumsum(count)]
    line = np.full(len(p), np.nan)                  # the new place of the street, metres to the left
    for i in range(len(rows)):
        k = np.arange(first[i], first[i + 1])
        ok = k[has[k]]
        if roads[pieces[i][0]] not in MOVES or len(ok) < 3 or len(ok) < 0.5 * len(k):
            continue
        straight = len(ok) >= 6 and count[i] * STEP_M >= 60
        fit = np.polyval(np.polyfit(s[ok], middle[ok], 1), s[k]) if straight else np.full(len(k), np.median(middle[ok]))
        if np.percentile(np.abs(middle[ok] - fit[ok - k[0]]), 75) < AGREE_M and np.abs(fit).max() < FAR_M:
            line[k] = fit
    cars = np.array([roads[n] != "path" for n, _, _ in pieces])[own]
    _shared(p, u, across, line, half, own, s, vs, cars, taken)
    line[np.isin(own, np.unique(own[np.isnan(line)]))] = np.nan
    state = []
    for i in range(len(rows)):
        k = slice(first[i], first[i + 1])
        inside = depth[k] > 0
        deep = DEEP_SERVICE_M if roads[pieces[i][0]] == "service" else DEEP_M
        if roads[pieces[i][0]] not in MOVES or inside.mean() <= INSIDE:
            state.append("stay")
        else:
            state.append("move" if not np.isnan(line[first[i]]) and np.median(depth[k][inside]) <= deep else "unclear")
    _follow(state, line, first, u, vs, [roads[n] for n, _, _ in pieces])
    go = np.array([x == "move" for x in state])
    if not go.any():
        return nothing
    unclear = np.array([x == "unclear" for x in state])
    weight = np.where(go[own], np.where(has, 1.0, 0.3), np.where(unclear[own], 0.05, 1.0))
    weight[~may] = FIRM
    links = np.concatenate([np.column_stack([v[:-1], v[1:]]) for v in vs])
    stiff = STIFF / np.maximum(np.hypot(*(at[links[:, 0]] - at[links[:, 1]]).T), STEP_M)
    # the parts of the other streets that no moving street touches have no reason to slide along themselves
    busy = np.zeros(len(at), bool)
    for v, x in zip(vs, go.tolist()):
        if x:
            busy[v] = True
    still = np.setdiff1d(np.concatenate([v for v, x in zip(vs, go.tolist()) if not x] + [np.zeros(0, int)]), np.flatnonzero(busy))
    rows = _Rows()
    rows.add(np.where(go[own], np.nan_to_num(line), 0.0), weight, (before, across * (1 - share)[:, None]),
             (after, across * share[:, None]))
    for axis in np.eye(2):
        one = np.tile(axis, (len(links), 1))
        rows.add(np.zeros(len(links)), stiff, (links[:, 0], one), (links[:, 1], -one))
        rows.add(np.zeros(len(still)), np.ones(len(still)), (still, np.tile(axis, (len(still), 1))))
        if len(ties):
            v, a, b, t = (np.array(c) for c in zip(*ties))
            one = np.tile(axis, (len(v), 1))
            rows.add(np.zeros(len(v)), np.full(len(v), FIRM), (v, one), (a, -one * (1 - t)[:, None]), (b, -one * t[:, None]))
    if len(holds):
        v, way = np.array([h[0] for h in holds]), np.array([h[1] for h in holds], float)
        rows.add(np.zeros(len(v)), np.full(len(v), FIRM), (v, way))
    return _solve(*rows.all(), len(at)), {pieces[i][0] for i in np.flatnonzero(go).tolist()}


class _Rows:
    """The rows of a least squares problem."""

    def __init__(self):
        self.size, self.parts = 0, []

    def add(self, ask, weight, *terms):
        """Rows that ask for a sum of terms (vertex, factors x and y)."""
        row = np.arange(self.size, self.size + len(ask))
        self.parts.append((np.tile(row, len(terms)), np.concatenate([v for v, _ in terms]),
                           np.concatenate([f for _, f in terms]), ask, weight))
        self.size += len(ask)

    def all(self):
        return [np.concatenate(c) for c in zip(*self.parts)]


def _shared(p, u, across, line, half, own, s, vs, cars, taken=None):
    """Take the new place from the streets that would share their strip with another street."""
    k = np.flatnonzero(~np.isnan(line))
    if not len(k):
        return
    new = p[k] + across[k] * line[k][:, None]
    far = np.minimum(half + DEEP_M, BESIDE_M)       # the other street may lie on the plots as well
    i, j = _join(np.floor(new / BESIDE_M).astype(np.int64), np.floor(p / BESIDE_M).astype(np.int64), 1)
    near = (own[k[i]] != own[j]) & cars[j] & (np.abs((u[k[i]] * u[j]).sum(1)) > 0.94)
    i, j = i[near], j[near]
    near = np.hypot(*(new[i] - p[j]).T) <= far[k[i]]
    i, j = k[i[near]], j[near]
    # two parts of one road are near each other only around the vertex that they share: there, no part is beside the other
    count, gap = np.bincount(own, minlength=len(vs)), _spacing(s, own, len(vs))
    first, last = np.array([v[0] for v in vs]), np.array([v[-1] for v in vs])
    to_end = (count * gap)[own] - s
    apart = np.ones(len(i), bool)
    for end_i, way_i in ((first, s), (last, to_end)):
        for end_j, way_j in ((first, s), (last, to_end)):
            apart &= (end_i[own[i]] != end_j[own[j]]) | (way_i[i] + way_j[j] > BESIDE_M + STEP_M)
    beside = np.zeros(len(p), bool)
    beside[i[apart]] = True
    if taken is not None:
        beside[k] |= taken(new, u[k]) <= far[k]
    share = np.bincount(own, beside, len(vs))
    line[((share > 0.3 * count) | (share * gap >= SHARED_M))[own]] = np.nan


def _spacing(s, own, size):
    """Per street the metres between its places: the first one lies half of that from the start."""
    out = np.zeros(size)
    first = np.r_[True, np.diff(own) != 0]
    out[own[first]] = 2 * s[first]
    return out


def _follow(state, line, first, u, vs, roads):
    """A street goes on with the part of it that moves, when its own strip says the same."""
    ends = defaultdict(list)
    for i, v in enumerate(vs):
        for z in (0, -1):
            ends[int(v[z])].append((i, first[i] if z == 0 else first[i + 1] - 1))
    todo = [i for i, x in enumerate(state) if x == "move"]
    while todo:
        i = todo.pop()
        for z, here in ((0, first[i]), (-1, first[i + 1] - 1)):
            for j, there in ends[int(vs[i][z])]:
                if state[j] != "stay" or np.isnan(line[there]) or roads[j] == "service":
                    continue
                same = float(u[here] @ u[there])
                if abs(same) >= 0.94 and abs(line[here] - np.sign(same) * line[there]) <= 3.0:
                    state[j] = "move"
                    todo.append(j)


def lost_or_new(before, after, mine, others, other, tips, close, wide):
    """The lines whose move loses a meeting or makes a new one: a set of line numbers.

    before, after: the lines with the same vertices; mine: the numbers of the lines that moved; others: segments
    (x1, y1, x2, y2) that stay, and other: per segment the number of its street; tips: which of their two points are the
    dead end of a street. Two streets meet where they cross or touch, or where one of them ends at most close to the
    other. A meeting is new when they were more than wide apart there.
    """
    a, c, line, place = _parts(before)
    b, d, _, _ = _parts(after, before)
    x, y, street = others[:, :2], others[:, 2:], np.concatenate([line, -1 - np.asarray(other, int)])
    new = np.diff(line, prepend=-1) != 0
    tip = np.concatenate([np.column_stack([new, np.r_[new[1:], True]]), tips])
    m = np.flatnonzero(np.isin(line, list(mine)))

    def meetings(a, c, reach, anywhere=False):
        i, j = _touching(a[m], c[m], tip[m] | anywhere, np.concatenate([a, x]), np.concatenate([c, y]), tip | anywhere, reach)
        i = m[i]
        i, j = i[line[i] != street[j]], j[line[i] != street[j]]
        got = np.unique(np.column_stack([line[i], street[j], place[i]]), axis=0)
        pairs = defaultdict(list)
        for n, to, at in zip(*got[:, :2].astype(int).T.tolist(), got[:, 2].tolist()):
            pairs[n, to].append(at)
            if to < 0:
                pairs[n, None].append(at)       # any street of the others: an end may slide from one to the next
        return pairs

    was, near, now = meetings(a, c, close), meetings(a, c, wide, True), meetings(b, d, close)
    # an end that stops short of a street may be joined to it across the gap, which must not grow too wide for that
    gap, still = meetings(a, c, wide), meetings(b, d, wide, True)
    out = set()
    for one, two, lost in ((was, now, True), (gap, still, True), (now, near, False)):
        for (n, to), places in one.items():
            if to is None:
                continue
            there = np.array(two.get((n, None if lost and to < 0 else to), [np.inf]))
            if any(np.abs(there - p).min() > AGAIN_M for p in places):
                out |= {n, to} if to in mine else {n}
    return out


def _parts(lines, drawn=None):
    """The lines in parts of some 20 m: (starts, ends, line, metres along the line).

    drawn: the lines as they were before a move, which say where to cut.
    """
    start, end, line, place = [np.zeros((0, 2))], [np.zeros((0, 2))], [np.zeros(0, int)], [np.zeros(0)]
    for n, q in enumerate(lines):
        d = np.diff(q, axis=0)
        size = np.hypot(*(d if drawn is None else np.diff(drawn[n], axis=0)).T)
        many = np.maximum(np.ceil(size / BESIDE_M), 1).astype(int)
        at = np.repeat(np.arange(len(d)), many)
        k = (np.arange(len(at)) - np.repeat(np.cumsum(many) - many, many)) / many[at]
        start.append(q[at] + d[at] * k[:, None])
        end.append(q[at] + d[at] * (k + 1 / many[at])[:, None])
        line.append(np.full(len(at), n))
        place.append((np.cumsum(size) - size)[at] + size[at] * (k + 0.5 / many[at]))
    return tuple(np.concatenate(c) for c in (start, end, line, place))


def _touching(a, b, end, c, d, tip, reach):
    """Pairs (i, j) of the segments a-b and c-d that cross or touch, or with an end within reach of the other one.

    end, tip: which of the two points of each segment are ends.
    """
    cell, left, right = 2 * BESIDE_M, [np.zeros(0, int)], [np.zeros(0, int)]
    to = np.floor((c + d) / 2 / cell).astype(np.int64)

    def side(p, q, r):
        return (q[:, 0] - p[:, 0]) * (r[:, 1] - p[:, 1]) - (q[:, 1] - p[:, 1]) * (r[:, 0] - p[:, 0])

    def away(p, q, r):
        """The distance of the points p from the segments q-r."""
        w = r - q
        t = np.clip(((p - q) * w).sum(1) / np.maximum((w * w).sum(1), 1e-12), 0, 1)
        return np.hypot(*(p - q - w * t[:, None]).T)

    for low in range(0, len(a), 20000):
        i, j = _join(np.floor((a[low:low + 20000] + b[low:low + 20000]) / 2 / cell).astype(np.int64), to, 1)
        i += low
        p, q, r, s = a[i], b[i], c[j], d[j]
        near = (side(p, q, r) * side(p, q, s) < 0) & (side(r, s, p) * side(r, s, q) < 0)
        for one, two, three, ends in ((p, r, s, end[i, 0]), (q, r, s, end[i, 1]), (r, p, q, tip[j, 0]), (s, p, q, tip[j, 1])):
            near |= away(one, two, three) <= np.where(ends, reach, 0.01)
        left.append(i[near])
        right.append(j[near])
    return np.concatenate(left), np.concatenate(right)
