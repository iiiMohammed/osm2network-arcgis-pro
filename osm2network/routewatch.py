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
           "locate", "locate_broken"]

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
        """Minutes that a part of the stretch must lose to count as the cause: a third of the smallest loss
        of a slower trip. The time of the other trips says little about the cause.

        Where every trip is broken, only a part without a route explains it.
        """
        if all(c.kind == BROKEN for c in self.members):
            return math.inf
        lost = [c.minutes for c in self.members if c.kind == SLOWER]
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

    Roads that were not edited keep their exact points, so only the others are measured. A point that both routes pass
    equally often, as on a way out and back, is matched pass by pass.
    """
    (ox, oy, _), (nx, ny, _) = old, new
    keys = [[(round(a * 2), round(b * 2)) for a, b in zip(x.tolist(), y.tolist())] for x, y in ((ox, oy), (nx, ny))]
    counts = [Counter(k) for k in keys]
    where = {}
    for j, k in enumerate(keys[1]):
        where.setdefault(k, deque()).append(j)
    pairs, loose = [], []
    for i, k in enumerate(keys[0]):
        if counts[0][k] == counts[1][k]:
            pairs.append((i, float(where[k].popleft())))
        elif counts[0][k] == 1:
            loose.append(i)
    if loose:
        dist, pos = _nearest(ox[loose], oy[loose], nx, ny)
        pairs += [(i, float(p)) for i, d, p in zip(loose, dist, pos) if d <= MATCH_M]
    return _rising(sorted(pairs))


def _apart(line, along, a, b, other, aside):
    """The meters of a line between the distances a and b that are more than MATCH_M from the other line.

    aside: how far the two ends of the stretch are from the other line anyway.
    """
    count = 1 + int(np.clip((b - a) / MATCH_M, 1, 200))
    at = np.linspace(a, b, count)
    dist = _nearest(np.interp(at, along, line[0]), np.interp(at, along, line[1]), *other[:2])[0]
    return float((dist > MATCH_M + np.linspace(*aside, count)).mean() * (b - a))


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
    enough = abs(minutes) >= min_minutes and abs(minutes) >= min_percent / 100.0 * before[-1][2]
    if min(len(before), len(after)) < 2:        # a route that starts and ends at one place
        if max(shift) > END_SHIFT_M:
            return Change(MOVED, before, after, minutes, [before[0 if shift[0] >= shift[1] else -1]])
        return Change(SLOWER if minutes > 0 else FASTER, before, after, minutes) if enough else None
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
    other = np.abs(long_new - long_old)     # meters of each stretch that run on another road
    other[0] -= shift[0]        # an end can snap further along its road
    other[-1] -= shift[1]
    for k in np.flatnonzero((np.diff(i) > 1) | (np.ceil(j[1:]) - np.floor(j[:-1]) > 1)):    # points without a match
        aside = shift[0] if k == 0 else 0.0, shift[1] if k == len(other) - 1 else 0.0       # or beside it
        a, b = np.interp(j[[k, k + 1]], index, s_new)
        other[k] = max(other[k], _apart(new, s_new, a, b, old, aside),
                       _apart(old, s_old, *s_old[i[[k, k + 1]].astype(int)], new, aside))

    spot = None
    if enough:
        kind = SLOWER if minutes > 0 else FASTER
        sign = 1 if minutes > 0 else -1
        a, b = _shortest(sign * gained, np.maximum(long_old, long_new), MAIN_SHARE * abs(minutes))
    # ends that moved explain the change, unless the roads between them gained or lost most of the time
    moved = {end: k for end, k in ((0, 0), (-1, len(gained) - 1)) if shift[end] > END_SHIFT_M}
    if moved and (not enough or sign * sum(gained[k] for k in set(moved.values())) >= abs(minutes) / 2):
        end = max(moved, key=lambda e: (sign * gained[moved[e]] if enough else 0.0, shift[e]))
        kind, a, b = MOVED, moved[end], moved[end]
        spot = [tuple(before[end])]
    elif not enough:
        other[other <= MATCH_M] = 0.0
        if not other.any() or other.sum() < min_percent / 100.0 * s_old[-1]:
            return None
        kind = OTHER
        a = b = int(other.argmax())
    return Change(kind, _cut(before, i[a], i[b + 1]), _cut(after, j[a], j[b + 1]), minutes, spot)


def _positions(line, count, first=0, last=None):
    """count + 1 positions spread evenly along a route, or along the part between two positions."""
    x, y, _ = _meters(line, line[0])
    s = _along(x, y)
    index = np.arange(len(s))
    start, end = np.interp([first, len(s) - 1 if last is None else last], index, s)
    return np.interp(np.linspace(start, end, count + 1), s, index).tolist()


def _steps(line, count):
    """The points at those positions."""
    return [_cut(line, p, p)[0] for p in _positions(line, count)]


def _parts(line):
    """The parts of a line between two points, the same in both directions; the point itself when there is only one."""
    at = [_cell(p) for p in line]
    return [tuple(sorted(pair)) for pair in zip(at, at[1:])] or [(cell,) for cell in at]


def _run(line, shared, top):
    """The unbroken piece of a line around the part top whose parts are all shared."""
    parts = _parts(line)
    first = last = parts.index(top)
    while first and parts[first - 1] in shared:
        first -= 1
    while last + 1 < len(parts) and parts[last + 1] in shared:
        last += 1
    return line[first:last + 2]


def group(changes):
    """The places that explain the changes, those with the most trips first; sets the place number of every change.

    Trips that changed for one reason share the road where it happened. So the piece of road that most of the
    changed stretches use is taken as a place, then the same is done with the trips that are left. Trips that only
    cross each other share no road. It is a lead, not a proof.
    """
    left, places = [], []
    for c in changes:
        # a new road is on the new route; a closed, slower or missing one is on the old route
        spots = {"old": [] if c.kind == FASTER else c.spot, "new": c.after if c.kind in (FASTER, OTHER) else []}
        left.append((c, spots, {(side, part) for side, line in spots.items() for part in _parts(line)}))
    while left:
        counts = Counter(part for _, _, parts in left for part in parts)
        top = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
        members = [m for m in left if top in m[2]]
        common = {part for side, part in set.intersection(*(m[2] for m in members)) if side == top[0]}
        line = _run(members[0][1][top[0]], common, top[1])     # they can share another road further on
        places.append(Place(line, [c for c, _, _ in members], top[0] == "old"))
        left = [m for m in left if top not in m[2]]
    places.sort(key=lambda p: -len(p.members))
    for number, place in enumerate(places, 1):
        for c in place.members:
            c.place = number
    return places


def _cell(p):
    return round(p[0], 5), round(p[1], 5)


def _lost_run(parts, limit):
    """(first, last) index of the neighbouring parts that make up the lost road, or None.

    parts: [(minutes now, minutes on the old route)] of short trips along a stretch, see locate() for minutes.
    The trip that loses the most holds the cause. On a closed road, a trip whose ends move to different ends of the
    road has no route or takes the detour, and one whose ends move to the same end has no length. Trips like these
    beside the cause belong to the road, as do trips that lose half as much as the worst one or half of their old time,
    but not trips on roads that are just a bit slower.
    """
    if all(now is None for now, _ in parts):
        return None         # they tell nothing about the place
    lost = [math.inf if now is None else now - old for now, old in parts]       # nan where the ends moved together
    top = max((k for k, v in enumerate(lost) if v >= max(limit, 1e-9)), key=lambda k: lost[k], default=None)
    if top is None:
        return None

    def belongs(k):
        return 0 <= k < len(parts) and (math.isnan(lost[k]) or lost[k] >= max(0.1, min(lost[top], parts[k][1]) / 2.0))
    first = last = top
    while belongs(first - 1):
        first -= 1
    while belongs(last + 1):
        last += 1
    return first, last


def _search(stretches, solve, rounds):
    """[(first, last) position or None] of the part of each stretch that the new network lost.

    Short trips along a stretch, each over two steps so that a cause at the end of one lies inside the next, are
    solved on the new network and compared with the old route. Of two lost roads the first counts.
    stretches: [(old route, minutes that a part must lose at least)].
    """
    spans = [(0, len(line) - 1) for line, _ in stretches]
    found = [None] * len(stretches)
    open_ones = [n for n, (line, _) in enumerate(stretches) if len(line) > 1]
    for _ in range(rounds):
        trips = []
        for n in open_ones:
            at = _positions(stretches[n][0], LEGS, *spans[n])
            for span in zip(at, at[2:]):
                part = _cut(stretches[n][0], *span)
                if part[0][:2] != part[-1][:2]:
                    trips.append((n, span, part))
        if not trips:
            break
        answers = {n: [] for n in open_ones}
        for (n, span, part), minutes in zip(trips, solve([(part[0][:2], part[-1][:2]) for _, _, part in trips])):
            answers[n].append((span, (minutes, part[-1][2] - part[0][2])))
        open_ones = []
        for n, asked in answers.items():
            run = _lost_run([part for _, part in asked], stretches[n][1])
            if run:
                spans[n] = found[n] = asked[run[0]][0][0], asked[run[1]][0][1]
                open_ones.append(n)
    return found


def locate_broken(changes, solve, rounds=2, batch=10, most=200):
    """Set the spot of each broken trip to the part of its old route that is lost. Do this before group().

    Trips that are broken for different reasons can cross each other where nothing is wrong. The spot keeps the
    points of the old route on both sides of the lost part, so trips over one closed road still share them. Other
    trips over a part that was found are not searched again. solve: see locate().
    Returns the broken trips without a spot: at most `most` are searched, and a search can find nothing. Leave them out
    of group(), which would put them on a busy road where nothing is wrong.
    """
    left, asked, unknown = [c for c in changes if c.kind == BROKEN], 0, []
    while left and asked < most:
        now, left = left[:batch], left[batch:]
        asked += len(now)
        spots = []
        for c, span in zip(now, _search([(c.before, math.inf) for c in now], solve, rounds)):
            if span:
                c.spot = c.before[math.floor(span[0]):math.ceil(span[1]) + 1]
                spots.append(c.spot)
            else:
                unknown.append(c)
        rest = []
        for c in left:
            spot = next((s for s in spots if _passes(c.before, s)), None)
            if spot:
                c.spot = spot
            else:
                rest.append(c)
        left = rest
    return unknown + left


def _passes(line, part):
    """Whether a route goes along all points of a part, in its direction and with nothing between them."""
    at, want = [_cell(p) for p in line], [_cell(p) for p in part]
    return any(at[k:k + len(want)] == want for k, cell in enumerate(at) if cell == want[0])


def locate(places, solve, rounds=2, most=50):
    """Shorten the stretch of each place on an old route to the part that the new network lost.

    solve: takes [(from, to)] as (lon, lat) pairs and gives the minutes of each: None without a route, and nan when both
    ends moved to one place, as on a road that is gone.
    """
    old = [p for p in places[:most] if p.old]
    for place, span in zip(old, _search([(p.line, p.least) for p in old], solve, rounds)):
        if span:
            place.line = _cut(place.line, *span)
