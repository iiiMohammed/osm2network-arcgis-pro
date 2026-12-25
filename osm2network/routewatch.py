"""Fixed test trips: what changed in their routes after a network was updated, and where.

A route is a list of (lon, lat, minutes from the start), as Network Analyst gives with
RouteShapeType.TrueShapeWithMeasures. Two routes of one trip are laid over each other. The time gained or lost
between the places they share shows where the trip changed, on a detour as well as on the same road at another speed.
The idea of fixed trips that are solved again after every edit, with the dropped and the new part of each changed
route and one notice for all the trips that changed together, comes from RouteQA2 for OpenStreetMap in Germany
(https://community.openstreetmap.org/t/150151). No code of it is used.

The limits below are choices of this tool, not values from a standard.
No ArcGIS dependency, so it can be tested anywhere.
"""
import math
import random
from bisect import bisect_right
from collections import Counter, deque

import numpy as np

from .edges import haversine
from .odbench import DEFAULT_BANDS

__all__ = ["BROKEN", "MOVED", "SLOWER", "FASTER", "OTHER", "Change", "Place", "pick_trips", "compare", "group",
           "locate"]

BROKEN, MOVED, SLOWER, FASTER, OTHER = "Broken", "End moved", "Slower", "Faster", "Other way"
MATCH_M = 10.0          # two routes are at the same place when they are this close
END_SHIFT_M = 50.0      # a trip that now starts or ends this far away is at another street
LEGS = 20               # a stretch is searched for the cause in this many steps
MAIN_SHARE = 0.8        # the place of a change is the shortest stretch with this share of the time gained or lost


class Change(object):
    """What happened to one trip. before and after hold the stretch that changed as [(lon, lat, minutes)]."""

    def __init__(self, kind, before, after, minutes=None, spot=None):
        self.kind, self.before, self.after = kind, before, after
        self.minutes = minutes      # after minus before, None when there is no route any more
        self.spot = spot or before  # where on the old route to look for the cause
        self.place = None           # number of the place, set by group()


class Place(object):
    """A place that explains the change of one or more trips. line is the stretch they all share."""

    def __init__(self, line, members, old=True):
        self.line, self.members, self.old = line, members, old      # old: the line is on the old route

    @property
    def least(self):
        """Minutes that a part of the stretch must lose to count as the cause: a third of the smallest loss."""
        lost = [c.minutes for c in self.members if c.minutes and c.minutes > 0]
        return max(0.1, min(lost) / 3.0) if lost else 0.1

    @property
    def meters(self):
        """Length of the stretch."""
        return float(_along(*_meters(self.line, self.line[0])[:2])[-1])

    @property
    def point(self):
        """The middle of the stretch, as (lon, lat)."""
        return _steps(self.line, 2)[1][:2] if len(self.line) > 1 else self.line[0][:2]


def pick_trips(points, count, seed=1, bands=DEFAULT_BANDS):
    """Pairs of indexes of points [(lon, lat)], spread evenly over the distance bands (km) that the area can fill."""
    rng = random.Random(seed)
    if len(points) < 2:
        return []
    quota = [count // len(bands) + (k < count % len(bands)) for k in range(len(bands))]
    picked, spare, seen = [[] for _ in bands], [], set()
    for _ in range(200 * count):
        if all(len(p) >= q for p, q in zip(picked, quota)):
            break
        pair = a, b = rng.randrange(len(points)), rng.randrange(len(points))
        if a == b or pair in seen:
            continue
        seen.add(pair)
        km = haversine(*points[a], *points[b]) / 1000.0
        band = next((k for k, (low, high) in enumerate(bands) if low <= km < high), None)
        if band is not None and len(picked[band]) < quota[band]:
            picked[band].append(pair)
        elif km >= bands[0][0]:
            spare.append(pair)
    out = [pair for band in picked for pair in band]
    return out + spare[:count - len(out)]


def tidy(line):
    """A route without points that repeat the one before; the later time counts, as it holds the turn."""
    out = []
    for p in line:
        if out and out[-1][:2] == p[:2]:
            out[-1] = p
        else:
            out.append(p)
    return out


def _meters(line, origin):
    """x, y in meters around origin, and the minutes, of a route."""
    p = np.asarray(line, float)
    x = (p[:, 0] - origin[0]) * 111320.0 * math.cos(math.radians(origin[1]))
    y = (p[:, 1] - origin[1]) * 110574.0
    return x, y, p[:, 2]


def _along(x, y):
    return np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])


def _nearest(px, py, x, y, block=256):
    """(distance, position) of the nearest place on a line for each point; position 2.5 is half way on segment 2."""
    dx, dy = np.diff(x), np.diff(y)
    size = np.maximum(dx * dx + dy * dy, 1e-12)
    dist, pos = np.empty(len(px)), np.empty(len(px))
    for s in range(0, len(px), block):
        qx, qy = px[s:s + block, None], py[s:s + block, None]
        f = np.clip(((qx - x[:-1]) * dx + (qy - y[:-1]) * dy) / size, 0.0, 1.0)
        d2 = (qx - x[:-1] - f * dx) ** 2 + (qy - y[:-1] - f * dy) ** 2
        k = d2.argmin(axis=1)
        rows = np.arange(len(k))
        dist[s:s + block], pos[s:s + block] = np.sqrt(d2[rows, k]), k + f[rows, k]
    return dist, pos


def _rising(pairs):
    """The longest part of pairs (sorted by the first value) whose second values never go down."""
    ends, at, back = [], [], [None] * len(pairs)
    for k, (_, v) in enumerate(pairs):
        n = bisect_right(ends, v)
        back[k] = at[n - 1] if n else None
        ends[n:n + 1], at[n:n + 1] = [v], [k]
    out, k = [], at[-1] if at else None
    while k is not None:
        out.append(pairs[k])
        k = back[k]
    return out[::-1]


def _shared(old, new):
    """[(position on old, position on new)] of the places both routes pass, in travel order.

    Roads that were not edited keep their exact points, so only the others are measured.
    """
    (ox, oy, _), (nx, ny, _) = old, new
    keys = [[(round(a * 2), round(b * 2)) for a, b in zip(x.tolist(), y.tolist())] for x, y in ((ox, oy), (nx, ny))]
    counts = [Counter(k) for k in keys]
    where = {k: j for j, k in enumerate(keys[1])}
    pairs, loose = [], []
    for i, k in enumerate(keys[0]):
        if counts[0][k] == 1 and counts[1][k] == 1:
            pairs.append((i, float(where[k])))
        elif counts[0][k] == 1:
            loose.append(i)
    if loose:
        dist, pos = _nearest(ox[loose], oy[loose], nx, ny)
        pairs += [(i, float(p)) for i, d, p in zip(loose, dist, pos) if d <= MATCH_M]
    return _rising(sorted(pairs))


def _shortest(jumps, sizes, wanted):
    """(first, last) of the shortest run of jumps that add up to wanted (above 0)."""
    total, length = np.concatenate([[0.0], np.cumsum(jumps)]), np.concatenate([[0.0], np.cumsum(sizes)])
    best, found, queue = None, (0, len(jumps) - 1), deque()
    for k in range(len(total)):
        while queue and total[k] - total[queue[0]] >= wanted:
            s = queue.popleft()
            if best is None or length[k] - length[s] < best:
                best, found = length[k] - length[s], (s, k - 1)
        while queue and total[queue[-1]] >= total[k]:
            queue.pop()
        queue.append(k)
    return found


def _cut(line, a, b):
    """The points of a route between two positions."""
    def at(p):
        k = min(int(p), len(line) - 2)
        f = p - k
        return tuple(line[k][c] + f * (line[k + 1][c] - line[k][c]) for c in (0, 1, 2))

    if b <= a:
        return [at(a)]
    out = [at(a)] + [tuple(line[k]) for k in range(math.floor(a) + 1, math.ceil(b))] + [at(b)]
    return [p for k, p in enumerate(out) if not k or p[:2] != out[k - 1][:2]]


def compare(before, after, min_percent=10.0, min_minutes=1.0):
    """The Change of a trip between two routes [(lon, lat, minutes)], or None when nothing worth telling changed.

    A trip is slower or faster when its time differs by at least min_percent and min_minutes. With the same time, it
    goes another way when at least min_percent of the route is new. after is None when there is no route any more.
    """
    before = tidy(before)
    if after is None:
        return Change(BROKEN, [tuple(p) for p in before], [])
    after = tidy(after)
    minutes = after[-1][2] - before[-1][2]
    shift = [haversine(*before[k][:2], *after[k][:2]) for k in (0, -1)]
    if min(len(before), len(after)) < 2:        # a route that starts and ends at one place
        end = 0 if shift[0] >= shift[1] else -1
        return Change(MOVED, before, after, minutes, [before[end]]) if max(shift) > END_SHIFT_M else None
    if abs(minutes) < 1e-3 and len(before) == len(after) and max(shift) < 0.5 and np.allclose(
            np.asarray(before)[:, :2], np.asarray(after)[:, :2], rtol=0, atol=5e-6):
        return None
    old, new = _meters(before, before[0]), _meters(after, before[0])
    s_old, s_new = _along(*old[:2]), _along(*new[:2])
    ends = (0, 0.0), (len(before) - 1, float(len(after) - 1))
    shared = [p for p in _shared(old, new) if ends[0][0] < p[0] < ends[1][0]]
    shared = [ends[0]] + shared + [ends[1]]
    i, j = (np.array(v, float) for v in zip(*shared))
    index = np.arange(len(after))
    gained = np.diff(np.interp(j, index, new[2]) - old[2][i.astype(int)])
    long_old, long_new = np.diff(s_old[i.astype(int)]), np.diff(np.interp(j, index, s_new))
    other = (np.diff(i) > 1) | (np.abs(long_new - long_old) > MATCH_M)

    spot = None
    if max(shift) > END_SHIFT_M:
        spot = [tuple(before[0 if shift[0] >= shift[1] else -1])]
        kind, (a, b) = MOVED, ((0, 0) if shift[0] >= shift[1] else (len(gained) - 1,) * 2)
    elif abs(minutes) >= min_minutes and abs(minutes) >= min_percent / 100.0 * before[-1][2]:
        kind = SLOWER if minutes > 0 else FASTER
        sign = 1 if minutes > 0 else -1
        a, b = _shortest(sign * gained, np.maximum(long_old, long_new), MAIN_SHARE * abs(minutes))
    elif other.any() and np.maximum(long_old, long_new)[other].sum() >= min_percent / 100.0 * s_old[-1]:
        kind = OTHER
        a = b = int(np.where(other, np.maximum(long_old, long_new), -1).argmax())
    else:
        return None
    return Change(kind, _cut(before, i[a], i[b + 1]), _cut(after, j[a], j[b + 1]), minutes, spot)


def _positions(line, count):
    """count + 1 positions spread evenly along a route."""
    x, y, _ = _meters(line, line[0])
    s = _along(x, y)
    return np.interp(np.linspace(0, s[-1], count + 1), s, np.arange(len(s))).tolist()


def _steps(line, count):
    """The points at those positions."""
    return [_cut(line, p, p)[0] for p in _positions(line, count)]


def _run(line, cells, top):
    """The unbroken part of a line around the point top whose points all lie in cells."""
    at = [_cell(p) for p in line]
    first = last = at.index(top)
    while first and at[first - 1] in cells:
        first -= 1
    while last + 1 < len(at) and at[last + 1] in cells:
        last += 1
    return line[first:last + 1]


def group(changes):
    """The places that explain the changes, those with the most trips first; sets the place number of every change.

    Trips that changed for one reason share the road where it happened. So the point that most of the changed
    stretches pass is taken as a place, then the same is done with the trips that are left. It is a lead, not a proof.
    """
    left, places = [], []
    for c in changes:
        # a new road is on the new route; a closed, slower or missing one is on the old route
        spots = {"old": [] if c.kind == FASTER else c.spot, "new": c.after if c.kind in (FASTER, OTHER) else []}
        left.append((c, spots, {(side,) + _cell(p) for side, line in spots.items() for p in line}))
    while left:
        counts = Counter(cell for _, _, cells in left for cell in cells)
        top = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
        members = [m for m in left if top in m[2]]
        common = {cell[1:] for cell in set.intersection(*(cells for _, _, cells in members)) if cell[0] == top[0]}
        line = _run(members[0][1][top[0]], common, top[1:])     # they can share another road further on
        places.append(Place(line, [c for c, _, _ in members], top[0] == "old"))
        left = [m for m in left if top not in m[2]]
    places.sort(key=lambda p: -len(p.members))
    for number, place in enumerate(places, 1):
        for c in place.members:
            c.place = number
    return places


def _cell(p):
    return round(p[0], 5), round(p[1], 5)


def locate(places, solve, rounds=2, most=50):
    """Shorten the stretch of each place on an old route to the part that the new network lost.

    Short trips along the stretch, each over two steps so that a cause at the end of one lies inside the next, are
    solved on the new network. The one that loses the most time against the old route holds the cause.
    solve: takes [(from, to)] as (lon, lat) pairs and gives the minutes of each, None without a route.
    """
    for _ in range(rounds):
        trips = []
        for place in places[:most]:
            if place.old and len(place.line) > 1:
                at = _positions(place.line, LEGS)
                parts = [_cut(place.line, at[k], at[k + 2]) for k in range(LEGS - 1)]
                trips += [(place, part) for part in parts if part[0][:2] != part[-1][:2]]
        if not trips:
            return
        found = {}
        for (place, part), minutes in zip(trips, solve([(part[0][:2], part[-1][:2]) for _, part in trips])):
            lost = float("inf") if minutes is None else minutes - (part[-1][2] - part[0][2])
            if lost >= place.least and lost > found.get(id(place), (0.0,))[0]:
                found[id(place)] = lost, part
        for place in places:
            if id(place) in found:
                place.line = found[id(place)][1]
