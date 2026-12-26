"""Move the user's new streets off building plots and sidewalks, into the middle of the free strip between them.

A new street that runs a few metres inside a row of plots was drawn beside its true place. Across the street, every few
metres, the free strip between the plots of the two sides is measured. Where most of these places agree on one line, the
street asks to move there. Every vertex gets one displacement that all its streets share, so nothing comes apart, and each
street only asks for movement across itself. The displacements are the least squares solution of what the streets ask for
and of the wish that neighbouring vertices move alike.

A street stays where it is when it is deeper in a plot than a drawing error explains, when no strip lies between plots on
both sides, or when another street runs in the same strip (the two sides of a divided road). numpy only, no ArcGIS.
"""
from collections import Counter, defaultdict

import numpy as np

STEP_M = 5.0            # places along a street
REACH_M = 30.0          # plots are looked for up to this far to each side
CAR_M = 3.0             # a narrower strip is no street
DEEP_M = 3.0            # a street deeper in a plot may be right, and the plot wrong
DEEP_SERVICE_M = 2.0    # the same for a service road: many of them really cross a plot
INSIDE = 0.05           # a street with a smaller share of its length on plots is left alone
AGREE_M = 2.0           # three of four places lie this close to the new line
FAR_M = 25.0            # no street moves farther
STIFF = 25.0            # how strongly neighbouring vertices move alike, against one place of a street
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


def _solve(ask, weight, across, before, after, share, links, stiff, size):
    """One displacement per vertex, by conjugate gradients."""
    a, b = links.T
    rest = (1 - share)

    def add(r):
        return np.column_stack([np.bincount(before, r * rest * across[:, j], size)
                                + np.bincount(after, r * share * across[:, j], size) for j in (0, 1)])

    def times(d):
        r = weight * ((rest[:, None] * d[before] + share[:, None] * d[after]) * across).sum(1)
        e = (d[a] - d[b]) * stiff[:, None]
        return add(r) + 0.001 * d + np.column_stack([np.bincount(a, e[:, j], size) - np.bincount(b, e[:, j], size)
                                                     for j in (0, 1)])

    d = np.zeros((size, 2))
    r = add(weight * ask)
    q, now = r.copy(), float((r * r).sum())
    for _ in range(3000):
        if now < 1e-6:
            break
        z = times(q)
        step = now / float((q * z).sum())
        d += step * q
        r -= step * z
        then = float((r * r).sum())
        q, now = r + then / now * q, then
    return d


def displace(at, vid, roads, read):
    """Metres to move each vertex: (displacements, lines that asked to move).

    at: the vertices in metres; vid: per line its vertices; roads: per line "street", "service" or None for a line that
    stays (a bridge, a path); read: function of a box (x1, y1, x2, y2) that returns the areas [rings] in it.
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
    may = np.array([roads[n] is not None for n, _, _ in pieces])[own]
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
        if roads[pieces[i][0]] is None or len(ok) < 3 or len(ok) < 0.5 * len(k):
            continue
        straight = len(ok) >= 6 and count[i] * STEP_M >= 60
        fit = np.polyval(np.polyfit(s[ok], middle[ok], 1), s[k]) if straight else np.full(len(k), np.median(middle[ok]))
        if np.percentile(np.abs(middle[ok] - fit[ok - k[0]]), 75) < AGREE_M and np.abs(fit).max() < FAR_M:
            line[k] = fit
    _shared(p, u, across, line, half, own, vs)
    line[np.isin(own, np.unique(own[np.isnan(line)]))] = np.nan
    state = []
    for i in range(len(rows)):
        k = slice(first[i], first[i + 1])
        inside = depth[k] > 0
        deep = DEEP_SERVICE_M if roads[pieces[i][0]] == "service" else DEEP_M
        if roads[pieces[i][0]] is None or inside.mean() <= INSIDE:
            state.append("stay")
        else:
            state.append("move" if not np.isnan(line[first[i]]) and np.median(depth[k][inside]) <= deep else "unclear")
    _follow(state, line, first, u, vs, [roads[n] for n, _, _ in pieces])
    go = np.array([x == "move" for x in state])
    if not go.any():
        return nothing
    unclear = np.array([x == "unclear" for x in state])
    weight = np.where(go[own], np.where(has, 1.0, 0.3), np.where(unclear[own], 0.05, 1.0))
    links = np.concatenate([np.column_stack([v[:-1], v[1:]]) for v in vs])
    stiff = STIFF / np.maximum(np.hypot(*(at[links[:, 0]] - at[links[:, 1]]).T), STEP_M)
    d = _solve(np.where(go[own], np.nan_to_num(line), 0.0), weight, across, before, after, share, links, stiff, len(at))
    return d, {pieces[i][0] for i in np.flatnonzero(go).tolist()}


def _shared(p, u, across, line, half, own, vs):
    """Take the new place from the streets that would share their strip with another street."""
    k = np.flatnonzero(~np.isnan(line))
    if not len(k):
        return
    new = p[k] + across[k] * line[k][:, None]
    ends = [{int(v[0]), int(v[-1])} for v in vs]
    cell = REACH_M / 2
    i, j = _join(np.floor(new / cell).astype(np.int64), np.floor(p / cell).astype(np.int64), 1)
    near = (own[k[i]] != own[j]) & (np.abs((u[k[i]] * u[j]).sum(1)) > 0.94)
    i, j = i[near], j[near]
    near = np.hypot(*(new[i] - p[j]).T) <= np.minimum(half[k[i]], cell)
    i, j = i[near], j[near]
    met = {(a, b): bool(ends[a] & ends[b]) for a, b in set(zip(own[k[i]].tolist(), own[j].tolist()))}
    other = np.array([not met[c] for c in zip(own[k[i]].tolist(), own[j].tolist())], bool)
    beside = np.zeros(len(p), bool)
    beside[k[i[other]]] = True
    share = np.bincount(own, beside, len(vs)) / np.bincount(own, minlength=len(vs))
    line[share[own] > 0.3] = np.nan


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
