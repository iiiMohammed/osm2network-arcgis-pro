"""Parking places from an OSM file and from the user's own layer, as points that a car can reach and leave on foot.

Tags read (https://wiki.openstreetmap.org/wiki/Tag:amenity%3Dparking):
- amenity=parking as an area (way or multipolygon) or as a node, with parking, access, fee, capacity and park_ride
- amenity=parking_entrance, the way into an underground or multi-storey car park

A route cannot end inside an area, and its middle can be nearer to a street behind a wall than to its own
entrance. So each place gets the point where routes end: on a road inside the area, else at its mapped
entrance, else on the nearest road. The road must be open to cars and to people on foot, because the trip
goes on from there on foot.

No ArcGIS dependency, so it can be tested anywhere.
"""
import math

import numpy as np

from . import edges as E, rules
from .merge import CELL, _Index
from .stations import _center

__all__ = ["Lot", "FIELDS", "FIELD_NAMES", "read_parking", "combine", "find_access", "read_roads", "close_places",
           "best_places"]

# A place farther than this from every road is not used. A choice of this tool, not of OSM.
REACH_M = 50.0
ENTRANCE_M = 5.0    # an entrance this close to the edge of an area belongs to it
SAME_M = 30.0       # a point of the user and a point of OSM this close are the same place
STEP_M = 2.0
OFF_ROAD_M = 500.0
# Not open to the public (https://wiki.openstreetmap.org/wiki/Key:access). access=customers stays: people who
# visit the place are its customers.
CLOSED = {"private", "no", "permit", "employees", "residents", "delivery", "military", "agricultural", "forestry"}

# (name, arcpy field type, length, alias)
FIELDS = [
    ("parking", "TEXT", 40, "Parking key (source and id)"),
    ("source", "TEXT", 8, "Source (yours or OSM)"),
    ("name", "TEXT", 255, "Name"),
    ("name_ar", "TEXT", 255, "Name (Arabic)"),
    ("name_en", "TEXT", 255, "Name (English)"),
    ("kind", "TEXT", 32, "Kind (surface, underground, multi-storey, ...)"),
    ("access", "TEXT", 32, "Who may park"),
    ("fee", "TEXT", 64, "Fee"),
    ("capacity", "LONG", None, "Parking spaces"),
    ("park_ride", "TEXT", 32, "Park and ride"),
    ("usable", "SHORT", None, "Routes can end here"),
    ("reached", "TEXT", 16, "Where the point is (inside, entrance, road or nothing near)"),
    ("gap_m", "DOUBLE", None, "Distance from the place to the point (m)"),
]
FIELD_NAMES = [f[0] for f in FIELDS]


class Lot(object):
    """A parking place. shape: [(lon, lat), ...], a closed ring for an area and one or more points for the rest."""
    __slots__ = ("key", "source", "shape", "tags", "entrances", "lon", "lat", "reached", "gap_m")

    def __init__(self, key, source, shape, tags):
        self.key, self.source, self.shape, self.tags = key, source, shape, tags
        self.entrances = []
        self.lon, self.lat = _center(shape) if self.is_area else shape[len(shape) // 2]
        self.reached, self.gap_m = "nothing near", None

    @property
    def is_area(self):
        return len(self.shape) > 3 and self.shape[0] == self.shape[-1]

    @property
    def usable(self):
        return self.reached != "nothing near" and self.tags.get("access") not in CLOSED

    @property
    def values(self):
        """Attribute values in FIELD_NAMES order."""
        t = self.tags
        out = (self.key, self.source, t.get("name"), t.get("name:ar"), t.get("name:en"), t.get("parking"),
               t.get("access"), t.get("fee"), _count(t.get("capacity")), t.get("park_ride"), int(self.usable),
               self.reached, self.gap_m)
        return tuple(v[:size] if isinstance(v, str) and size else v for v, (_, _, size, _) in zip(out, FIELDS))


def _count(v):
    """A number of parking spaces, or None."""
    try:
        n = float(str(v).strip())
    except ValueError:
        return None
    return int(n) if 0 < n < 1e6 else None


def _keep(tags):
    return tags.get("amenity") in ("parking", "parking_entrance") and not any(
        tags.get(k) == "yes" for k in ("disused", "abandoned"))


def read_parking(path, log=print):
    """The parking places of an OSM file, as a list of Lot. Entrances without an area are places of their own."""
    rd = E._reader(path)
    points = list(rd.read_tagged_nodes(path, _keep))
    ways = {wid: (tags, refs) for wid, tags, refs in rd.read_ways(path, _keep) if tags["amenity"] == "parking"}
    outer = {}
    for rid, tags, members in rd.read_relations(path, lambda t: t.get("type") == "multipolygon" and _keep(t)):
        for kind, ref, role in members:
            if kind == "way" and role in ("outer", ""):
                outer[ref] = (rid, tags)
    if outer:       # each closed outer ring is an area of its own
        for wid, _, refs in rd.read_ways(path, lambda _: True):
            if wid in outer and len(refs) > 3 and refs[0] == refs[-1]:
                ways[wid] = (outer[wid][1], refs)
    at = {}
    wanted = {r for _, refs in ways.values() for r in refs}
    if wanted:
        for ids, lons, lats in rd.read_nodes(path, wanted):
            at.update(zip(ids, zip(lons, lats)))
    lots = []
    for wid, (tags, refs) in ways.items():
        shape = [at[r] for r in refs if r in at]
        if shape:
            lots.append(Lot("way/%d" % wid, "OSM", shape, tags))
    near = _Near(lots)
    for nid, lon, lat, tags in points:
        spot = Lot("node/%d" % nid, "OSM", [(lon, lat)], tags)
        home = near.find(lon, lat, ENTRANCE_M if tags["amenity"] == "parking_entrance" else 0.0)
        if home is None:
            lots.append(spot)
        elif tags["amenity"] == "parking_entrance":
            home.entrances.append((lon, lat))
    log("%d parking places in OpenStreetMap" % len(lots))
    return lots


def _metres(lat):
    return 111320.0 * math.cos(math.radians(lat)), 110574.0


def _inside(p, ring):
    """Which of the points p (n x 2) lie in the closed ring (m x 2)."""
    x1, y1, x2, y2 = ring[:-1, 0], ring[:-1, 1], ring[1:, 0], ring[1:, 1]
    x, y = p[:, :1], p[:, 1:]
    cut = (y1 > y) != (y2 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        side = x < (x2 - x1) * (y - y1) / (y2 - y1) + x1
    return (cut & side).sum(1) % 2 == 1


def _to_line(p, line):
    """Smallest distance from point p to a line (n x 2), or to its only point."""
    if len(line) == 1:
        return float(np.hypot(*(line[0] - p)))
    a, d = line[:-1], line[1:] - line[:-1]
    t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
    return float(np.hypot(*(a + d * t[:, None] - p).T).min())


class _Near(object):
    """Finds the place that holds a point, or that lies within some metres of it."""
    CELL = 0.002        # degrees, about 200 m

    def __init__(self, lots):
        self.cells = {}
        for lot in lots:
            s = np.array(lot.shape, float)
            (a, b), (c, d) = (np.floor(f(axis=0) / self.CELL).astype(int).tolist() for f in (s.min, s.max))
            for i in range(a - 1, c + 2):
                for j in range(b - 1, d + 2):
                    self.cells.setdefault((i, j), []).append(lot)

    def find(self, lon, lat, reach, points_reach=None):
        """points_reach: the reach to places that are points or lines; the same as to areas when None."""
        k, best = np.array(_metres(lat)), (math.inf, None)
        p = np.zeros(2)
        for lot in self.cells.get((math.floor(lon / self.CELL), math.floor(lat / self.CELL)), ()):
            shape = (np.array(lot.shape, float) - (lon, lat)) * k
            d = 0.0 if lot.is_area and _inside(p[None], shape)[0] else _to_line(p, shape)
            limit = reach if lot.is_area or points_reach is None else points_reach
            if d <= limit and d < best[0]:
                best = (d, lot)
        return best[1]


def combine(mine, osm, log=print):
    """The user's places and the places of OSM that the user does not have.

    Two places are the same when the middle of one lies in the area of the other, or when a point is within
    SAME_M of the other point. The user's shape and values count; OSM fills in what the user does not say.
    """
    near_mine, near_osm = _Near(mine), _Near(osm)
    same = {}
    for lot in mine:
        other = near_osm.find(lot.lon, lot.lat, 0.0, 0.0 if lot.is_area else SAME_M)
        if other is not None:
            same.setdefault(other.key, lot)
    for other in osm:
        if other.key not in same:
            lot = near_mine.find(other.lon, other.lat, 0.0, 0.0 if other.is_area else SAME_M)
            if lot is not None:
                same[other.key] = lot
    rest = []
    for other in osm:
        lot = same.get(other.key)
        if lot is None:
            rest.append(other)
            continue
        for k, v in other.tags.items():
            lot.tags.setdefault(k, v)
        lot.entrances += other.entrances
        if other.tags.get("amenity") == "parking_entrance":
            lot.entrances.append(other.shape[0])
        if other.is_area and not lot.is_area:       # the area shows which roads are its own
            lot.shape = other.shape
    log("%d places of yours, %d of them also in OpenStreetMap; %d more from OpenStreetMap"
        % (len(mine), len({lot.key for lot in same.values()}), len(rest)))
    return mine + rest


def read_roads(path, log=print):
    """[(coords, is a service road)] of the connected roads that cars and people on foot may both use."""
    ways, ids, lons, lats = E.read_osm(path, log=log)
    n = E.FIELD_NAMES
    car, foot, highway = n.index("car_ok"), n.index("foot_ok"), n.index("highway")
    return [(e.coords, e.values[highway] == "service")
            for e in E.keep_largest_components(E.build_edges(ways, ids, lons, lats), log=lambda *_: None)
            if e.values[car] and e.values[foot] and e.values[highway] != "ferry"]


def find_access(lots, roads, log=print):
    """Move each place to the point where routes end. Returns the places, with lon, lat, reached and gap_m set."""
    if not lots:
        return lots
    base = np.array([lots[0].lon, lots[0].lat])
    k = np.array(_metres(float(np.median([lot.lat for lot in lots]))))
    segs, service = [], []
    for coords, serves in roads:
        c = (np.array(coords, float)[:, :2] - base) * k
        segs.append(np.hstack([c[:-1], c[1:]]))
        service += [serves] * (len(c) - 1)
    if not segs:
        return lots
    segs, service = np.concatenate(segs), np.array(service, bool)
    index = _Index(segs)
    for lot in lots:
        shape = (np.array(lot.shape, float) - base) * k
        middle = (np.array([lot.lon, lot.lat]) - base) * k
        got = _within(shape, middle, segs, service, index) if lot.is_area else None
        how = "inside"
        if got is None and lot.entrances:
            got, how = _nearest_road((np.array(lot.entrances, float) - base) * k, segs, index), "entrance"
        if got is None:
            how = "entrance" if lot.tags.get("amenity") == "parking_entrance" else "road"
            got = _nearest_road(_along(shape) if len(shape) > 1 else shape, segs, index)
        if got is None:
            continue
        lot.reached = how
        lot.gap_m = 0.0 if how == "inside" else round(_to_line(got, shape), 1)
        lot.lon, lot.lat = (got / k + base).tolist()
    lost = sum(lot.reached == "nothing near" for lot in lots)
    closed = sum(lot.tags.get("access") in CLOSED for lot in lots)
    log("%d places can be used; %d are not open to the public and %d have no road within %d m"
        % (sum(lot.usable for lot in lots), closed, lost, REACH_M))
    return lots


def _along(line):
    """The line with a point at least every 5 m."""
    out = [line[:1]]
    for a, b in zip(line[:-1], line[1:]):
        n = max(1, int(math.ceil(np.hypot(*(b - a)) / 5.0)))
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.concatenate(out)


def _within(ring, middle, segs, service, index):
    """The point on a road inside the area that is nearest to its middle, a service road first; None without one."""
    lo, hi = (np.floor(f(axis=0) / CELL).astype(int) for f in (ring.min, ring.max))
    cells = [index.cells[c] for c in ((i, j) for i in range(lo[0], hi[0] + 1) for j in range(lo[1], hi[1] + 1))
             if c in index.cells]
    if not cells:
        return None
    cand = np.unique(np.concatenate(cells))
    best = (True, math.inf, None)
    for g in cand.tolist():
        a, b = segs[g, :2], segs[g, 2:]
        n = max(1, int(math.ceil(index.len[g] / STEP_M)))
        p = a + (b - a) * ((np.arange(n) + 0.5) / n)[:, None]
        p = p[_inside(p, ring)]
        if len(p):
            d = np.hypot(*(p - middle).T)
            best = min(best, (not service[g], float(d.min()), p[d.argmin()]), key=lambda r: r[:2])
    return best[2]


def _nearest_road(points, segs, index):
    g, d, t = index.nearest(points, REACH_M)
    if not (g >= 0).any():
        return None
    n = int(np.where(g >= 0, d, np.inf).argmin())
    return segs[g[n], :2] + (segs[g[n], 2:] - segs[g[n], :2]) * t[n]


def close_places(places, goals, minutes):
    """The keys of places {key: (lon, lat)} that are near enough to one of the goals [(lon, lat)] for such a walk.

    Straight distance at walking speed. OFF_ROAD_M is added because routes start and end on the road nearest to a
    point, and the way there takes no time. It saves the solver a search from every parking place of a city.
    """
    keys, reach = list(places), minutes / 60.0 * 1000.0 * max(rules.WALK_SPEED, rules.FERRY_SPEED) + OFF_ROAD_M
    if not keys or not goals:
        return []
    p, keep = np.array([places[k] for k in keys], float), np.zeros(len(keys), bool)
    for lon, lat in goals:
        keep |= np.hypot(*((p - (lon, lat)) * _metres(lat)).T) <= reach
    return [k for k, near in zip(keys, keep) if near]


def best_places(drive, walk, count=1):
    """{(origin, destination): [(total, place, drive, walk)]} with the `count` fastest places of each trip.

    drive: {(origin, place): minutes}. walk: {(place, destination): minutes}.
    """
    by_place = {}
    for (place, destination), minutes in walk.items():
        by_place.setdefault(place, []).append((destination, minutes))
    trips = {}
    for (origin, place), minutes in drive.items():
        for destination, on_foot in by_place.get(place, ()):
            trips.setdefault((origin, destination), []).append((minutes + on_foot, place, minutes, on_foot))
    return {k: sorted(v)[:count] for k, v in sorted(trips.items())}
