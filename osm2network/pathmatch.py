"""Which OSM street does a whole user line follow, and how sure is that?

follow() looks at the line as one path instead of point by point. It is the hidden Markov model of
Newson and Krumm (2009), with the two additions of Leuven Map Matching that suit drawn lines: a step
between streets that do not touch is allowed but costs, and so does turning back. See NOTICE for the
projects behind the ideas. The code here is our own. numpy only, no ArcGIS dependency.
"""
import math

import numpy as np

STATES = 5                      # streets compared at each point
APART = BACK = math.log(0.5)    # a step to a street that does not touch, and a step back


def follow(points, dirs, cand, segs, seg_dir, seg_len, nodes, allowed, maxd, angle, sigma):
    """The segment per point that together make the most likely path, or -1 where none is near.

    points, dirs: samples along the line and its direction there. cand: the segments to choose from.
    segs, seg_dir, seg_len, nodes: all segments (x1, y1, x2, y2), unit vectors, lengths and end nodes.
    allowed: per candidate the signs (with, against) in which the line may run along it.
    sigma: standard deviation of the drawing error in metres.
    """
    o, v, ln = segs[cand, :2], seg_dir[cand], seg_len[cand]
    dx, dy = points[:, :1] - o[:, 0], points[:, 1:] - o[:, 1]
    along = dx * v[:, 0] + dy * v[:, 1]
    t = np.clip(along, 0, ln)
    d = np.hypot(dx - v[:, 0] * t, dy - v[:, 1] * t)
    turn = dirs @ v.T
    good = (d <= maxd) & (np.abs(turn) >= math.cos(math.radians(angle))) & (np.abs(along - t) <= 3.0)
    good &= np.where(turn > 0, allowed[:, 0], allowed[:, 1])
    out = np.full(len(points), -1)
    # the states of each point: up to STATES candidates, the nearest ones
    row, col = np.nonzero(good)
    many = np.bincount(row, minlength=len(points))
    states, k = np.zeros((len(points), STATES), int), np.arange(len(row)) - (np.cumsum(many) - many)[row]
    few = many[row] <= STATES
    states[row[few], k[few]] = col[few]
    for i in np.flatnonzero(many > STATES).tolist():
        every = np.flatnonzero(good[i])
        states[i] = every[np.argsort(d[i, every], kind="stable")[:STATES]]
    many = np.minimum(many, STATES)
    line = np.arange(len(points))[:, None]
    here = -0.5 * (d[line, states] / sigma) ** 2
    # the cost of every step from a state of one point to a state of the next, for all points at once
    i = np.flatnonzero((many[1:] > 0) & (many[:-1] > 0)) + 1
    step = np.hypot(*(points[i] - points[i - 1]).T)[:, None, None]
    last, now = states[i - 1], states[i]
    t1, t2, s1, s2 = t[i[:, None] - 1, last], t[i[:, None], now], turn[i[:, None] - 1, last], np.sign(turn[i[:, None], now])
    a, b, ta, tb, sa, sb = last[:, :, None], now[:, None], t1[:, :, None], t2[:, None], s1[:, :, None], s2[:, None]
    pa, pb = o[last] + v[last] * t1[:, :, None], o[now] + v[now] * t2[:, :, None]
    straight = np.hypot(*(pa[:, :, None, k] - pb[:, None, :, k] for k in (0, 1)))
    # through the node in front of the first street into the second one from behind
    ahead = np.where(sa > 0, nodes[cand[a], 1], nodes[cand[a], 0])
    behind = np.where(sb > 0, nodes[cand[b], 0], nodes[cand[b], 1])
    through = np.where(sa > 0, ln[a] - ta, ta) + np.where(sb > 0, tb, ln[b] - tb)
    same, joined = a == b, ahead == behind
    way = np.where(same, np.abs(tb - ta), np.where(joined, through, straight))
    cost = -0.5 * ((way - step) / sigma) ** 2 + np.where(same | joined, 0.0, APART)
    cost += np.where(same & ((tb - ta) * sb < -0.5), BACK, 0.0)
    costs = dict(zip(i.tolist(), cost.tolist()))
    # plain numbers from here on: a handful of states per point
    best, trail = None, []

    def finish():
        if best is None:
            return
        k = best.index(max(best))
        for i, came in reversed(trail):
            out[i] = cand[states[i, k]]
            k = came[k] if came is not None else 0
        trail.clear()

    for i, (n, near) in enumerate(zip(many.tolist(), here.tolist())):
        if not n:
            finish()
            best = None
            continue
        if best is None:
            best, back = near[:n], None
        else:
            back, total = [], []
            for b in range(n):
                sums = [x + c[b] for x, c in zip(best, costs[i])]
                top = max(sums)
                back.append(sums.index(top))
                total.append(top + near[b])
            best = total
        trail.append((i, back))
    finish()
    return out
