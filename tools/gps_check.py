"""Compare the drive times of the car speed profiles with real drives (GPX tracks). No ArcGIS needed.

  python tools/gps_check.py --osm city.osm.pbf tracks/*.gpx [--window-km 1.2] [--json out.json]

Each track is cut into windows of the same driven length. A window counts when the network's
own route between its ends is as long as the drive (within 5%), so both took the same roads. The
time along that route, with turn, signal and gate delays, is then compared with the drive, stops
included. Tracks need a time on every point, at most a few seconds apart.

See docs/quality-and-benchmark.md. GPS tracks are personal data: do not commit them.
"""
import argparse
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
import heapq
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from osm2network import edges as E  # noqa: E402
from osm2network import rules as R  # noqa: E402
from osm2network import template as T  # noqa: E402

METERS_PER_DEG = math.pi * 6371008.8 / 180
SNAP_M, SNAP_DEG = 18.0, 30.0   # a point is on a road this close, driven in this direction
SAMPLE_M = 10.0                 # spacing of the points that represent the roads
MAX_GAP_S, MAX_GAP_M = 5.0, 250.0
SAME_ROUTE = 0.05               # largest difference in length between drive and route
MAX_STOP_S = 300.0              # a longer standstill is parking, not traffic
WALK_MS = 1.4
_IDX = {n: i for i, n in enumerate(E.FIELD_NAMES)}
_DELAY = [f[0] for f in E.BARRIER_FIELDS].index("junction_s")
_CAR_OK = [f[0] for f in E.BARRIER_FIELDS].index("car_ok")


def _heading(a, b):
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1]))


def _bend(a, b):
    """Change of direction in degrees: positive to the right, negative to the left."""
    return (b - a + 180) % 360 - 180


def _turn_seconds(side):
    # the delay of a direction is the same for every road class
    return {row[0]: row[4] for row in T.turn_delays_for(side)}


class Network(object):
    """Directed roads of one extract with the times of several speed profiles."""

    def __init__(self, ways, ids, lons, lats, barriers, profiles, side="Right"):
        self.kx = METERS_PER_DEG * math.cos(math.radians(float(np.median(lats))))
        self.profiles = list(profiles)
        built = [E.keep_largest_components(
            E.build_edges(ways, ids, lons, lats, profile=p, barriers=barriers[p]), log=lambda *_: None,
            barriers=barriers[p]) for p in self.profiles]
        E.assign_levels(built[0], barriers=barriers[self.profiles[0]])
        closed = {b.node for b in barriers[self.profiles[0]] if not b.values[_CAR_OK]}
        delay = [{b.node: b.values[_DELAY] or 0.0 for b in barriers[p]} for p in self.profiles]
        turn = _turn_seconds(side)

        self.length, self.seconds, ends, headings, edge_of = [], [], [], [], []
        control = []   # seconds of delay at the end of each arc, per profile
        points, owner, direction, share = [], [], [], []
        roads = defaultdict(int)
        for k, versions in enumerate(zip(*built)):
            e = versions[0]
            if not e.values[_IDX["car_ok"]] or not e.values[_IDX["car_min"]]:
                continue
            # roads meet where both the node and the level match
            nodes = list(zip(e.ends, (e.values[_IDX["f_elev"]], e.values[_IDX["t_elev"]])))
            for n in nodes:
                roads[n] += 1
            seconds = [v.values[_IDX["car_min"]] * 60 for v in versions]
            for code, flip, delay_field in (("FT", False, "ft_delay"), ("TF", True, "tf_delay")):
                if e.values[_IDX["oneway"]] not in (code, "B"):
                    continue
                line = [self.xy(*c) for c in (e.coords[::-1] if flip else e.coords)]
                steps = [math.dist(a, b) for a, b in zip(line, line[1:])]
                total, done, arc = sum(steps), 0.0, len(ends)
                ends.append(nodes[::-1] if flip else nodes)
                control.append([v.values[_IDX[delay_field]] or 0.0 for v in versions])
                headings.append((_heading(*line[:2]), _heading(*line[-2:])))
                edge_of.append(k)
                self.length.append(total)
                self.seconds.append(seconds)
                for a, b, step in zip(line, line[1:], steps):
                    n = int(step // SAMPLE_M) + 1
                    for j in range(n):
                        w = (j + 0.5) / n
                        points.append((a[0] + w * (b[0] - a[0]), a[1] + w * (b[1] - a[1])))
                        owner.append(arc)
                        direction.append(_heading(a, b))
                        share.append((done + w * step) / total)
                    done += step
        self.points, self.owner, self.direction, self.share = points, owner, direction, share
        self.cells = defaultdict(list)
        for i, p in enumerate(points):
            self.cells[self._cell(p)].append(i)

        leaving = defaultdict(list)
        for i, (a, _) in enumerate(ends):
            leaving[a].append(i)
        self.next = [[] for _ in ends]   # arc -> [(next arc, seconds of delay between them per profile)]
        for i, (_, node) in enumerate(ends):
            if node[0] in closed:
                continue
            for j in leaving[node]:
                back = edge_of[i] == edge_of[j]
                if back and roads[node] == 2:   # U-turns at dead ends and intersections only
                    continue
                bend = _bend(headings[i][1], headings[j][0])
                kind = ("Reverse" if back or abs(bend) > 150 else "Straight" if abs(bend) < 30
                        else "Right" if bend > 0 else "Left")
                extra = [turn[kind] + d.get(node[0], 0.0) + c for d, c in zip(delay, control[i])]
                self.next[i].append((j, extra))

    def xy(self, lon, lat):
        return lon * self.kx, lat * METERS_PER_DEG

    @staticmethod
    def _cell(point):
        return int(point[0] // SNAP_M), int(point[1] // SNAP_M)

    def snap(self, point, heading):
        """(road, share of it already driven) or None."""
        best = None
        x, y = self._cell(point)
        for i in (i for cx in (x - 1, x, x + 1) for cy in (y - 1, y, y + 1) for i in self.cells.get((cx, cy), ())):
            away, off = math.dist(self.points[i], point), abs(_bend(self.direction[i], heading))
            if away <= SNAP_M and off < SNAP_DEG:
                score = away + off / 6
                if best is None or score < best[0]:
                    best = score, self.owner[i], self.share[i]
        return best and best[1:]

    def route(self, start, end, limit_s):
        """(meters, [seconds per profile]) of the fastest route of the first profile, or None."""
        (a, a_share), (b, b_share) = start, end
        if a == b and b_share > a_share:   # both on one long road
            part = b_share - a_share
            return self.length[a] * part, [s * part for s in self.seconds[a]]
        if a == b:
            return None
        best, before, done, heap = {a: 0.0}, {}, set(), [(0.0, a)]
        while heap:
            t, i = heapq.heappop(heap)
            if i == b:
                break
            if i in done:
                continue
            done.add(i)
            for j, extra in self.next[i]:
                new = t + self.seconds[j][0] + extra[0]
                if new <= limit_s and new < best.get(j, math.inf):
                    best[j], before[j] = new, (i, extra)
                    heapq.heappush(heap, (new, j))
        else:
            return None
        path, extra = [b], []
        while path[-1] != a:
            i, seconds = before[path[-1]]
            path.append(i)
            extra.append(seconds)
        part = dict.fromkeys(path, 1.0)
        part[a], part[b] = 1 - a_share, b_share
        meters = sum(self.length[i] * part[i] for i in path)
        return meters, [sum(self.seconds[i][k] * part[i] for i in path) + sum(x[k] for x in extra)
                        for k in range(len(self.profiles))]


def read_gpx(path):
    """Yield the tracks of a GPX file as sorted [(seconds, lon, lat), ...], one point per second."""
    def local(tag):
        return tag.rsplit("}", 1)[-1]
    for seg in ET.parse(path).getroot().iter():
        if local(seg.tag) != "trkseg":
            continue
        points = {}
        for p in seg:
            stamp = next((c.text for c in p if local(c.tag) == "time" and c.text), None)
            if stamp:
                t = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00")).timestamp()
                points.setdefault(int(t), (int(t), float(p.get("lon")), float(p.get("lat"))))
        if points:
            yield [points[t] for t in sorted(points)]


def drives(track, net):
    """Split a track at gaps. Yields (seconds, points, driven meters) lists."""
    run = []
    for t, lon, lat in track:
        p = net.xy(lon, lat)
        if run and (t - run[-1][0] > MAX_GAP_S or math.dist(p, run[-1][1]) > MAX_GAP_M):
            yield run
            run = []
        # do not add the jitter of a standing receiver to the distance
        step = math.dist(p, run[-1][1]) if run else 0.0
        run.append((t, p, (run[-1][2] if run else 0.0) + (step if step >= 0.5 else 0.0)))
    if run:
        yield run


def windows(run, net, window_m):
    """Compare each window of a drive. Yields dicts, with "same" False when the route differs."""
    driven = [r[2] for r in run]

    def located(indexes):
        for i in indexes:
            a = max(0, bisect_left(driven, driven[i] - 8) - 1)
            b = min(bisect_left(driven, driven[i] + 8), len(run) - 1)
            if driven[b] - driven[a] > 4:
                road = net.snap(run[i][1], _heading(run[a][1], run[b][1]))
                if road:
                    return i, road
        return None

    i = 0
    while True:
        j = bisect_left(driven, driven[i] + window_m)
        if j >= len(run):
            return
        start, end = located(range(i, min(i + 60, j))), located(range(j, max(j - 60, i), -1))
        i = j
        if not start or not end or end[0] <= start[0]:
            continue
        part = run[start[0]:end[0] + 1]
        seconds, meters = part[-1][0] - part[0][0], part[-1][2] - part[0][2]
        stopped = sum(b[0] - a[0] for a, b in zip(part, part[1:])
                      if (b[2] - a[2]) / (b[0] - a[0]) < WALK_MS)
        found = net.route(start[1], end[1], 1800) if stopped < MAX_STOP_S and meters > 0 else None
        if found:
            yield {"seconds": seconds, "meters": meters, "stopped": stopped, "network": found[1],
                   "same": abs(found[0] / meters - 1) <= SAME_ROUTE}


def summarize(rows, profiles, seed=1):
    """Per profile: network time / driven time with a 95% interval (resampling whole tracks)."""
    used = [r for r in rows if r["same"]]
    out = {"windows": len(used), "skipped": len(rows) - len(used), "tracks": len({r["track"] for r in used}),
           "hours": sum(r["seconds"] for r in used) / 3600, "km": sum(r["meters"] for r in used) / 1000,
           "profiles": {}}
    if not used:
        return out
    real = np.array([r["seconds"] for r in used], float)
    names, track = np.unique([r["track"] for r in used], return_inverse=True)
    n = len(names)
    pick = np.random.default_rng(seed).multinomial(n, np.ones(n) / n, 1000)
    for k, name in enumerate(profiles):
        net = np.array([r["network"][k] for r in used])
        ratio = net / real
        boot = (pick @ np.bincount(track, net)) / (pick @ np.bincount(track, real))
        out["profiles"][name] = {
            "ratio": net.sum() / real.sum(), "low": float(np.percentile(boot, 2.5)),
            "high": float(np.percentile(boot, 97.5)), "median": float(np.median(ratio)),
            "mean_error_pct": float(100 * np.abs(ratio - 1).mean()),
            "within_25_pct": float(100 * (np.abs(ratio - 1) <= 0.25).mean())}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("gpx", nargs="+", help="GPX files with a time on every track point")
    ap.add_argument("--osm", required=True, help=".osm.pbf or .osm extract that covers the drives")
    ap.add_argument("--window-km", type=float, default=1.2)
    ap.add_argument("--driving-side", choices=T.DRIVING_SIDES, default="Right")
    ap.add_argument("--json", help="write the summary as JSON (no positions)")
    a = ap.parse_args(argv)
    if not a.window_km > 0:
        ap.error("--window-km must be positive")

    def quiet(*_):
        pass
    ways, ids, lons, lats = E.read_osm(a.osm, log=quiet)
    if not ways or not len(ids):
        ap.error("no routable roads in " + a.osm)
    profiles = list(R.SPEED_PROFILES)
    barriers = {p: E.read_extras(a.osm, ways, log=quiet, profile=p, nodes=(ids, lons, lats))[0] for p in profiles}
    net = Network(ways, ids, lons, lats, barriers, profiles, a.driving_side)
    rows = []
    for path in a.gpx:
        for n, track in enumerate(read_gpx(path)):
            for run in drives(track, net):
                rows += [dict(w, track="%s#%d" % (path, n)) for w in windows(run, net, a.window_km * 1000)]
    s = summarize(rows, profiles)
    print("%(windows)d windows from %(tracks)d tracks: %(hours).1f h, %(km).0f km "
          "(%(skipped)d skipped, different route)" % s)
    if s["profiles"]:
        print("\n| Profile | Network / driven time | 95% interval | Mean error | Within 25% |\n|---|---|---|---|---|")
    for name, p in s["profiles"].items():
        print("| %s | %.2f | %.2f-%.2f | %.0f%% | %.0f%% |" % (
            name, p["ratio"], p["low"], p["high"], p["mean_error_pct"], p["within_25_pct"]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=1)
    return 0 if s["windows"] else 1


if __name__ == "__main__":
    sys.exit(main())
