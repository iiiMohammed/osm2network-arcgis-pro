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

from . import gaps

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
TOUCH_M = 0.01
SAME_M = gaps.NODE_M    # an end may point this far beside the street that it pointed at
FACING = np.cos(np.radians(gaps.FACING))
CHUNK = 20000           # rows that are joined at a time
TILE_M = 1000.0


class _Cells:
    """Rows by the cell [(i, j)] that they lie in."""

    def __init__(self, cells):
        key = cells[:, 0] * (1 << 32) + cells[:, 1]
        self.order = np.argsort(key, kind="stable")
        self.key = key[self.order]

    def pairs(self, cells, reach):
        """Pairs (a, b): a of the given cells and b of the rows here, whose cells differ by at most reach in both directions."""
        left, right = [], []
        for i in range(-reach, reach + 1):
            base = (cells[:, 0] + i) * (1 << 32) + cells[:, 1]
            lo, hi = np.searchsorted(self.key, base - reach), np.searchsorted(self.key, base + reach, side="right")
            n = hi - lo
            left.append(np.repeat(np.arange(len(cells)), n))
            right.append(self.order[np.repeat(lo - np.r_[0, np.cumsum(n)[:-1]], n) + np.arange(n.sum())])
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
    p, g = _Cells(np.floor((a + b) / 2 / cell).astype(np.int64)).pairs(np.floor(points / cell).astype(np.int64), 2)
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


def _solve(terms, size):
    """The displacements that fit best, from the rows of a least squares problem.

    terms: [(ask, weight, [(vertex, factors x and y)])]: the sum of factor * displacement over the vertices of a row is to
    be what it asks for. Conjugate gradients on the normal equations. A few rows weigh far more than the others, so each
    step is scaled by the 2 x 2 block of its vertex.
    """
    right, one, two, blocks = np.zeros((size, 2)), [], [], []
    for ask, weight, parts in terms:
        for v, f in parts:
            for j in (0, 1):
                right[:, j] += np.bincount(v, weight * ask * f[:, j], size)
            for to, g in parts:
                one.append(v)
                two.append(to)
                blocks.append(np.column_stack([weight * f[:, i] * g[:, j] for i in (0, 1) for j in (0, 1)]))
    # one block per pair of vertices, however many places lie between them
    key, at = np.unique(np.concatenate(one).astype(np.int64) * size + np.concatenate(two), return_inverse=True)
    blocks = np.concatenate(blocks)
    blocks = np.column_stack([np.bincount(at, blocks[:, j], len(key)) for j in range(4)])
    one, two = key // size, key % size
    own = np.zeros((size, 4))
    k = one == two
    own[one[k]] = blocks[k]
    own[:, 0] += WEAK
    own[:, 3] += WEAK
    det = own[:, 0] * own[:, 3] - own[:, 1] ** 2

    def scaled(r):
        return np.column_stack([own[:, 3] * r[:, 0] - own[:, 1] * r[:, 1],
                                own[:, 0] * r[:, 1] - own[:, 1] * r[:, 0]]) / det[:, None]

    def times(q):
        x, y = q[two].T
        return WEAK * q + np.column_stack([np.bincount(one, blocks[:, j] * x + blocks[:, j + 1] * y, size) for j in (0, 2)])

    d, r = np.zeros((size, 2)), right
    z = scaled(r)
    q, now = z, float((r * z).sum())
    for _ in range(3000):
        if now < 1e-9 * size + 1e-7:
            break
        t = times(q)
        step = now / float((q * t).sum())
        d += step * q
        r = r - step * t
        z = scaled(r)
        then = float((r * z).sum())
        q, now = z + then / now * q, then
    return d


def displace(at, vid, roads, read, holds=(), ties=(), taken=None, had=None):
    """Metres to move each vertex: (displacements, lines that asked to move).

    at: the vertices in metres; vid: per line its vertices; roads: per line "street", "service", "path" or None for
    a line that stays (a bridge, a path); read: function of a box (x1, y1, x2, y2) that returns the areas [rings] in it.
    holds: [(vertex, (x, y))], a vertex that must not move in this direction, so that it only slides along the street that
    it ends on. ties: [(vertex, a, b, share)], a vertex that moves with this place between the vertices a and b.
    taken: function of (points, directions), the metres to the nearest other street that runs there in this direction.
    had: a dictionary that keeps the strips for the next call with nearly the same vertices.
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
    known = np.zeros(len(p), bool)
    if had:
        k = np.flatnonzero(had["count"] == count)       # per street, so that one more place elsewhere does not matter
        first_had = np.r_[0, np.cumsum(had["count"])]
        new = np.isin(own, k)
        old = np.concatenate([np.arange(first_had[i], first_had[i + 1]) for i in k] + [np.zeros(0, int)]).astype(int)
        same = (np.abs(had["p"][old] - p[new]).max(1) < 0.02) & had["done"][old]
        known[new] = same
        strip[known] = had["strip"][old[same]]
    if had is not None:
        had.update(count=count, p=p, strip=strip, done=may | known)
    order = np.lexsort(tile.T)
    order = order[(may & ~known)[order]]       # nothing is read around streets that stay
    for k in np.split(order, np.flatnonzero((np.diff(tile[order], axis=0) != 0).any(1)) + 1) if len(order) else ():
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
    terms = [(np.where(go[own], np.nan_to_num(line), 0.0), weight,
              [(before, across * (1 - share)[:, None]), (after, across * share[:, None])])]
    for axis in np.eye(2):
        one = np.tile(axis, (len(links), 1))
        terms.append((0.0, stiff, [(links[:, 0], one), (links[:, 1], -one)]))
        terms.append((0.0, np.ones(len(still)), [(still, np.tile(axis, (len(still), 1)))]))
        if len(ties):
            v, a, b, t = (np.array(c) for c in zip(*ties))
            one = np.tile(axis, (len(v), 1))
            terms.append((0.0, np.full(len(v), FIRM), [(v, one), (a, -one * (1 - t)[:, None]), (b, -one * t[:, None])]))
    if len(holds):
        v, way = np.array([h[0] for h in holds]), np.array([h[1] for h in holds], float)
        terms.append((0.0, np.full(len(v), FIRM), [(v, way)]))
    return _solve(terms, len(at)), {pieces[i][0] for i in np.flatnonzero(go).tolist()}


def _shared(p, u, across, line, half, own, s, vs, cars, taken=None):
    """Take the new place from the streets that would share their strip with another street."""
    k = np.flatnonzero(~np.isnan(line))
    if not len(k):
        return
    new = p[k] + across[k] * line[k][:, None]
    far = np.minimum(half + DEEP_M, BESIDE_M)       # the other street may lie on the plots as well
    # two parts of one road are near each other only around the vertex that they share: there, no part is beside the other
    count, gap = np.bincount(own, minlength=len(vs)), _spacing(s, own, len(vs))
    first, last = np.array([v[0] for v in vs]), np.array([v[-1] for v in vs])
    to_end = (count * gap)[own] - s
    beside = np.zeros(len(p), bool)
    cells = _Cells(np.floor(p / BESIDE_M).astype(np.int64))
    for low in range(0, len(k), CHUNK):         # in parts, to bound the memory
        part = slice(low, low + CHUNK)
        i, j = cells.pairs(np.floor(new[part] / BESIDE_M).astype(np.int64), 1)
        i += low
        near = np.hypot(*(new[i] - p[j]).T) <= far[k[i]]
        i, j = i[near], j[near]
        near = (own[k[i]] != own[j]) & cars[j] & (np.abs((u[k[i]] * u[j]).sum(1)) > 0.94)
        i, j = k[i[near]], j[near]
        apart = np.ones(len(i), bool)
        for end_i, way_i in ((first, s), (last, to_end)):
            for end_j, way_j in ((first, s), (last, to_end)):
                apart &= (end_i[own[i]] != end_j[own[j]]) | (way_i[i] + way_j[j] > BESIDE_M + STEP_M)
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
    line = line.astype(np.int64)        # numpy before 2.0 has 32-bit integers on Windows: too small for the keys
    b, d, _, _ = _parts(after, before)
    x, y, street = others[:, :2], others[:, 2:], np.concatenate([line, -1 - np.asarray(other, int)])
    new = np.diff(line, prepend=-1) != 0
    tip = np.concatenate([np.column_stack([new, np.r_[new[1:], True]]), tips])
    m = np.flatnonzero(np.isin(line, list(mine)))

    low = int(street.min())
    wide_key = int(street.max()) - low + 2

    def meetings(a, c):
        """(line, street, metres along the line, metres apart, metres from an end of one to the other)"""
        i, j, apart, ends = _touching(a[m], c[m], tip[m], np.concatenate([a, x]), np.concatenate([c, y]), tip, wide)
        i = m[i]
        keep = line[i] != street[j]
        return line[i][keep], street[j][keep], place[i][keep], apart[keep], ends[keep]

    def again(one, two, any_other):
        """Pairs (i, j) of meetings of the same line with the same street at nearly the same place."""
        keys = []
        for n, to, *_ in (one, two):
            to = to - low + 1
            keys.append(n * wide_key + (np.where(to < 1 - low, 0, to) if any_other else to))    # 0: any of the others
        order = np.lexsort((two[2], keys[1]))
        # the places along each line in a row, each line far from the next
        far = 4 * AGAIN_M + max(one[2].max(initial=0), two[2].max(initial=0))
        names, code = np.unique(np.concatenate(keys), return_inverse=True)
        at = code * far + np.concatenate([one[2], two[2]])
        first, second = at[:len(one[2])], at[len(one[2]):][order]
        lo, hi = np.searchsorted(second, first - AGAIN_M), np.searchsorted(second, first + AGAIN_M, side="right")
        i = np.repeat(np.arange(len(first)), hi - lo)
        return i, order[np.repeat(lo - np.r_[0, np.cumsum(hi - lo)[:-1]], hi - lo) + np.arange(len(i))]

    was, now = meetings(a, c), meetings(b, d)
    joined_was, joined_now = ((v[3] <= TOUCH_M) | (v[4] <= close) for v in (was, now))
    i, j = again(was, now, True)
    kept, held = np.zeros(len(was[0]), bool), np.zeros(len(was[0]), bool)
    kept[i[joined_now[j]]] = True
    # an end that stops short of a street may be joined to it across the gap, which must not grow
    held[i[now[3][j] <= was[4][i] + 1]] = True
    lost = joined_was & ~kept | (was[4] <= wide) & ~joined_was & ~held
    i, _ = again(now, was, False)
    known = np.zeros(len(now[0]), bool)
    known[i] = True
    out = set()
    for met, bad in ((was, lost), (now, joined_now & ~known)):
        out |= set(met[0][bad].tolist()) | (set(met[1][bad].tolist()) & mine)
    return out


def lost_sight(before, after, mine, others, other, tips, cars, close, wide):
    """The lines whose move turns a dead end away from the street straight ahead of it: a set of line numbers.

    A dead end that stops at most wide short of a street, and points at it, can be joined to it (see gaps.py). cars: per
    line whether it is a street; others: streets only. The rest is the same as in lost_or_new.
    """
    if not mine:
        return set()
    cars = np.asarray(cars, bool)
    a, c, line, _ = _parts(before)
    b, d, _, _ = _parts(after, before)
    x, y, street = others[:, :2], others[:, 2:], np.concatenate([line, -1 - np.asarray(other, int)])
    new = np.diff(line, prepend=-1) != 0
    k, z = np.nonzero(np.column_stack([new, np.r_[new[1:], True]]) & cars[line][:, None])
    car, moved = np.concatenate([cars[line], np.ones(len(x), bool)]), np.isin(street, list(mine))

    def around(a, c):
        """The segments near each end: (end, segment, metres)."""
        p, q, r = np.where(z, c[k].T, a[k].T).T, np.concatenate([a, x]), np.concatenate([c, y])
        cell = 2 * BESIDE_M
        i, j = _Cells(np.floor((q + r) / 2 / cell).astype(np.int64)).pairs(np.floor(p / cell).astype(np.int64), 1)
        keep = (street[j] != line[k[i]]) & car[j]
        i, j = i[keep], j[keep]
        far = _away(p[i], q[j], r[j])
        near = far <= wide
        return i[near], j[near], far[near], p, q, r

    def ahead(lines, i, j, p, q, r, slack=0.0):
        """Per end the segment of the first street straight ahead, or -1, and the place there.

        slack: metres that the end may point beside the last point of a street.
        """
        u = np.zeros((len(k), 2))
        for e in np.unique(i).tolist():
            u[e] = _heading(lines[line[k[e]]], z[e])
        u = u[i]
        v, w = q[j] - p[i], r[j] - q[j]
        den = u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]
        more = slack / np.maximum(np.hypot(*w.T), 1e-9)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (v[:, 0] * w[:, 1] - v[:, 1] * w[:, 0]) / den
            at = (v[:, 0] * u[:, 1] - v[:, 1] * u[:, 0]) / den
        t = np.where((den != 0) & (t > 0.01) & (t <= wide) & (at >= -more) & (at <= 1 + more), t, np.inf)
        # another dead end that points back is as good
        for end, to, back in ((0, q[j], q[j] - r[j]), (1, r[j], r[j] - q[j])):
            way = to - p[i]
            size = np.hypot(*way.T)
            back = back / np.maximum(np.hypot(*back.T), 1e-9)[:, None]
            ok = tip[j, end] & (size <= wide) & ((way * u).sum(1) >= FACING * size) & (-(back * u).sum(1) >= FACING)
            t = np.where(ok, np.minimum(t, size), t)
        order = np.lexsort((t, i))
        first = order[np.r_[True, np.diff(i[order]) != 0]] if len(order) else order
        first = first[np.isfinite(t[first])]
        target, place = np.full(len(k), -1), np.full((len(k), 2), np.nan)
        target[i[first]] = j[first]
        place[i[first]] = p[i[first]] + u[first] * t[first][:, None]
        return target, place

    i, j, far, p, q, r = around(a, c)
    dead = np.ones(len(k), bool)
    dead[i[far <= close]] = False
    tip = np.zeros((len(line), 2), bool)
    tip[k[dead], z[dead]] = True
    tip = np.concatenate([tip, tips])
    # only where the end or a street near it moves
    ask = np.bincount(i, moved[j], len(k)) > 0
    ask = dead & (ask | moved[k])
    keep = ask[i]
    # two halves drawn in one line point exactly at each other's last point
    target, _ = ahead(before, i[keep], j[keep], p, q, r, 0.1)
    seen = target >= 0
    if not seen.any():
        return set()
    goal = street[target]
    i, j, far, p, q, r = around(b, d)
    keep = seen[i]
    i, j, far = i[keep], j[keep], far[keep]
    _, place = ahead(after, i, j, p, q, r)
    same = street[j] == goal[i]
    kept = np.zeros(len(k), bool)
    kept[i[same & (far <= close)]] = True
    kept[i[same & (_away(place[i], q[j], r[j]) <= SAME_M)]] = True      # nan where it points at nothing
    gone = seen & ~kept
    return (set(line[k[gone]].tolist()) | set(goal[gone].tolist())) & mine


def cut_walls(walls, lines):
    """The parts (x1, y1, x2, y2, kind) of some 20 m of what a street cannot cross, only those near one of the lines."""
    d = walls[:, 2:4] - walls[:, :2]
    many = np.maximum(np.ceil(np.hypot(*d.T) / BESIDE_M), 1).astype(int)
    at = np.repeat(np.arange(len(walls)), many)
    k = (np.arange(len(at)) - np.repeat(np.cumsum(many) - many, many)) / many[at]
    a = walls[at, :2] + d[at] * k[:, None]
    out = np.column_stack([a, a + d[at] / many[at][:, None], walls[at, 4]])
    p, q, _, _ = _parts(lines)
    cell, wide = 2 * (BESIDE_M + FAR_M), 1 << 32
    near = np.floor((p + q) / 2 / cell).astype(np.int64)
    near = np.unique(np.concatenate([(near[:, 0] + i) * wide + near[:, 1] + j for i in (-1, 0, 1) for j in (-1, 0, 1)]))
    own = np.floor((out[:, :2] + out[:, 2:4]) / 2 / cell).astype(np.int64)
    return out[np.isin(own[:, 0] * wide + own[:, 1], near)]


def into_walls(before, after, mine, walls):
    """The lines whose move takes them across a building, water, wall or railway that they did not cross before.

    before, after, mine: as in lost_or_new; walls: from cut_walls. A crossing is not new when the line had one of the same
    kind at nearly the same place.
    """
    if not mine or not len(walls):
        return set()
    names = sorted(mine)
    before, after = [before[n] for n in names], [after[n] for n in names]
    a, c, line, place = _parts(before)
    b, d, _, _ = _parts(after, before)
    x, y, known = walls[:, :2], walls[:, 2:4], walls[:, 4].astype(int)
    cell = 2 * BESIDE_M
    to = _Cells(np.floor((x + y) / 2 / cell).astype(np.int64))

    def crossings(p, q):
        found = []
        for low in range(0, len(p), CHUNK):
            i, j = to.pairs(np.floor((p[low:low + CHUNK] + q[low:low + CHUNK]) / 2 / cell).astype(np.int64), 1)
            i += low
            on = _cross(p[i], q[i], x[j], y[j])
            found += zip(line[i[on]].tolist(), known[j[on]].tolist(), place[i[on]].tolist())
        return found

    was = defaultdict(list)
    for n, kind, at in crossings(a, c):
        was[n, kind].append(at)
    now = crossings(b, d)
    count = Counter((n, kind) for n, kind, _ in now)
    return {names[n] for n, kind, at in now if count[n, kind] > len(was.get((n, kind), ()))
            or min(abs(at - z) for z in was[n, kind]) > BESIDE_M}


def _side(p, q, r):
    """On which side of the line p-q the points r lie."""
    return (q[:, 0] - p[:, 0]) * (r[:, 1] - p[:, 1]) - (q[:, 1] - p[:, 1]) * (r[:, 0] - p[:, 0])


def _cross(p, q, r, s):
    """Do the segments p-q and r-s cross? A point on the other line counts for one of its two sides."""
    return ((_side(p, q, r) < 0) != (_side(p, q, s) < 0)) & ((_side(r, s, p) < 0) != (_side(r, s, q) < 0))


def _heading(q, last):
    """The direction of a line at its first or last point, away from the line."""
    return gaps.heading(q if last else q[::-1])


def _away(p, q, r):
    """The distance of the points p from the segments q-r."""
    w = r - q
    t = np.clip(((p - q) * w).sum(1) / np.maximum((w * w).sum(1), 1e-12), 0, 1)
    return np.hypot(*(p - q - w * t[:, None]).T)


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
    """The segments a-b and c-d within reach of each other: (i, j, metres apart, metres from an end of one to the other).

    end, tip: which of the two points of each segment are ends.
    """
    cell, found = 2 * BESIDE_M, [(np.zeros(0, int), np.zeros(0, int), np.zeros(0), np.zeros(0))]
    to = _Cells(np.floor((c + d) / 2 / cell).astype(np.int64))

    for low in range(0, len(a), CHUNK):
        i, j = to.pairs(np.floor((a[low:low + CHUNK] + b[low:low + CHUNK]) / 2 / cell).astype(np.int64), 1)
        i += low
        p, q, r, s = a[i], b[i], c[j], d[j]
        apart = np.where((_side(p, q, r) * _side(p, q, s) < 0) & (_side(r, s, p) * _side(r, s, q) < 0), 0.0, np.inf)
        ends = np.full(len(i), np.inf)
        for one, two, three, is_end in ((p, r, s, end[i, 0]), (q, r, s, end[i, 1]), (r, p, q, tip[j, 0]), (s, p, q, tip[j, 1])):
            far = _away(one, two, three)
            apart = np.minimum(apart, far)
            ends = np.where(is_end, np.minimum(ends, far), ends)
        near = apart <= reach
        found.append((i[near], j[near], apart[near], ends[near]))
    return tuple(np.concatenate(v) for v in zip(*found))
