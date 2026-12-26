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
    best = back = last = None
    trail = []

    def finish():
        if best is None:
            return
        k = int(best.argmax())
        for i, states, came in reversed(trail):
            out[i] = cand[states[k]]
            k = int(came[k]) if came is not None else 0
        trail.clear()

    for i in range(len(points)):
        states = np.flatnonzero(good[i])
        if not len(states):
            finish()
            best = None
            continue
        if len(states) > STATES:
            states = states[np.argsort(d[i, states], kind="stable")[:STATES]]
        here = -0.5 * (d[i, states] / sigma) ** 2
        if best is None:
            best, back = here, None
        else:
            step = float(np.hypot(*(points[i] - points[i - 1])))
            a, b = last[:, None], states[None, :]
            ta, tb = t[i - 1, last][:, None], t[i, states][None, :]
            sa, sb = np.sign(turn[i - 1, last])[:, None], np.sign(turn[i, states])[None, :]
            pa, pb = o[last] + v[last] * t[i - 1, last][:, None], o[states] + v[states] * t[i, states][:, None]
            straight = np.hypot(*np.moveaxis(pa[:, None] - pb[None], 2, 0))
            # through the node in front of the first street into the second one from behind
            ahead = np.where(sa > 0, nodes[cand[a], 1], nodes[cand[a], 0])
            behind = np.where(sb > 0, nodes[cand[b], 0], nodes[cand[b], 1])
            through = np.where(sa > 0, ln[a] - ta, ta) + np.where(sb > 0, tb, ln[b] - tb)
            same, joined = a == b, ahead == behind
            way = np.where(same, np.abs(tb - ta), np.where(joined, through, straight))
            cost = -0.5 * ((way - step) / sigma) ** 2 + np.where(same | joined, 0.0, APART)
            cost += np.where(same & ((tb - ta) * sb < -0.5), BACK, 0.0)
            total = best[:, None] + cost
            back = total.argmax(0)
            best = total.max(0) + here
        last = states
        trail.append((i, states, back))
    finish()
    return out
