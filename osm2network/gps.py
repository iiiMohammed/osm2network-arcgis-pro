"""Compare the streets of an OSM file with drives recorded by GPS, and propose repairs.

Drives come from GPX files, from a point layer of the user or from Mapillary (https://www.mapillary.com/developer/api-documentation):
the vector tiles "mly1_public" hold the original GPS position and time of every image. The tiles
"mly1_computed_public" are map-matched, so they would not be independent evidence.

What a drive can prove, and what it cannot:
  a street was driven in this direction  -> the street exists and is open that way
  a street was never driven              -> nothing
  a street was driven in one direction   -> nothing about the other direction
Every proposal therefore needs two drives or more. One Mapillary user on one day is one drive, and so is one
day of the user's own tracks (of one vehicle, where the layer names it), however many recordings it has. A
day begins after a pause of three hours, so a drive across midnight stays one. A street that is added gets
only the directions that were driven.

numpy only, no ArcGIS dependency.
"""
import bisect
from collections import Counter, defaultdict
from datetime import datetime, timezone
import heapq
import http.client
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np

from . import edges as E, osmwrite, pbf, rules
from .merge import _Index

__all__ = ["Track", "Repair", "read_gpx", "read_points", "read_mapillary", "tiles_of", "bounds", "area", "check",
           "apply_repairs", "REVERSE", "LINK", "STREET"]

OWN, MAPILLARY = "own", "Mapillary"
REVERSE, LINK, STREET = "wrong direction", "missing link", "missing street"

SNAP_M = 18.0           # a drive this close to a street, in its direction, is on it
ANGLE = 30.0
OFF_M = 20.0            # farther than this from every street: not on a mapped one
CAR_MS = 7.0            # 25 km/h in a tenth of the steps: a car, not a walk or a bicycle
MOTOR_MS = 11.0         # 40 km/h in a twentieth of the steps: more than most bicycles reach
MIN_STEPS = 10
SLOW_S = 120.0          # slower than that for this long: it may be a walk, so it says nothing
TRIP_S = 1800.0         # a pause this long ends a trip: the next one may be by bicycle
REST_S = 3 * 3600.0     # a pause this long ends a day
STRAIGHT_M = 60.0       # between points farther apart the car may have turned: no evidence off the streets
STEP_M, PIECE_M = 8.0, 20.0
GAP_S, GAP_M, MAX_MS = 30.0, 150.0, 60.0    # a recording is cut here
DRIVES = 2              # drives that a proposal needs, unless the user asks for more
SIDE_M = 8.0            # a wrong direction: the drives must lie on the street, not on one beside it
ASIDE_M = 3.0           # drives farther to one side may be on a carriageway that is not in the file
SAME_M = 12.0           # drives this close and parallel are on the same missing street
STREET_M = 60.0         # shortest missing street
BESIDE_M, AROUND_M = 100.0, 1000.0      # the edge: no street within the first, and those within the second on one side
JOIN_M = 30.0           # the end of a missing street joins a street up to this far
GAIN = 1.1              # a missing street is of use when the way along the streets is longer by this
LINK_M = 40.0           # longest missing link
TOUCH_M = 10.0          # the end of a repair that the user has moved joins a street up to this far
TOO_SHORT = 0.1         # two nodes this close are one
WELD_M = 3.0            # an existing point this close is the junction
AREA_M = 40.0           # roadworks this close are named in the note
ROADWORKS = "roadworks in OSM"
REACH_M = 50.0          # a drive that goes on along the joined street does so within this distance
FERRY_M = 150.0         # ferry lines are drawn roughly
SLOW = "slow, maybe by bicycle or on foot"
FERRY = "a ferry in OSM"
RAIL = "a railway or busway in OSM"
OTHERS = "some vehicles may go against it in OSM"
CROSSES = "crosses a main road or railway, maybe over or under it"
CROSSES_STREET = "crosses another street, maybe over or under it"
STUCK = "ends beside a street that too few drives went on to"
PORTAL = "passes the end of a bridge or tunnel, maybe over or under it"
CARRIAGEWAY = "maybe driven on another carriageway that is not in OSM"
EDITED = "street edited in OSM since the drives"
EDITED_BESIDE = "a street beside it or at its end was edited in OSM since the drives"
SHUT = "a street that is closed to cars"
PARK = "inside a car park"
BESIDE = "beside the street that it would join"
CLOSED = "the street goes on, closed to cars"
NO_GAIN = "existing streets are as short"
BEYOND = "beyond the streets of the file, maybe outside its area"
FEW = "too few drives in each direction"
ONE_PERSON = "all drives are of one Mapillary user"
STREETS = set(rules.OSRM_SPEEDS) | {"road", "track", "busway", "pedestrian"}
RAILS = {"tram", "light_rail", "rail", "subway", "narrow_gauge", "monorail"}
TRACKS = {"bus_guideway", "raceway", "corridor"}
MAIN = {c + link for c in ("motorway", "trunk", "primary", "secondary") for link in ("", "_link")}
NO_NEW_JUNCTION = {"motorway", "motorway_link", "trunk", "trunk_link"}

TILES = "https://tiles.mapillary.com/maps/vtp/mly1_public/2/14/%d/%d"
ZOOM = 14
MAX_TILES = 5000        # a tenth of the documented limit of 50,000 requests per day


class Track(object):
    """One recording. driver tells drivers apart (None: not known) and is never written; points: [(seconds, lon, lat)] by time."""
    __slots__ = ("source", "driver", "points")

    def __init__(self, source, driver, points):
        self.source, self.driver, self.points = source, driver, points


class Repair(object):
    """A proposal. coords run in the driven direction."""
    __slots__ = ("kind", "source", "coords", "osm_id", "name", "drives", "back", "against", "last", "joins", "note",
                 "beside")

    def __init__(self, kind, source, coords, **kw):
        self.kind, self.source, self.coords = kind, source, coords
        for k in self.__slots__[3:]:
            setattr(self, k, kw.get(k))

    @property
    def sure(self):
        """Nothing speaks against applying it."""
        return not self.note and (self.kind == REVERSE or bool(self.joins))


# --- recordings ----------------------------------------------------------------------------------

def read_gpx(paths, since=None, log=print):
    """Tracks of GPX files. Points without a time say nothing about speed or direction and are left out."""
    out, lost = [], 0
    for path in paths:
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, LookupError) as e:       # LookupError: an unknown encoding
            raise ValueError("%s is not a GPX file (%s)" % (os.path.basename(path), e)) from None
        for seg in root.iter():
            if seg.tag.rsplit("}", 1)[-1] != "trkseg":
                continue
            points = {}
            for p in seg:
                text = next((c.text for c in p if c.tag.rsplit("}", 1)[-1] == "time" and c.text), None)
                try:
                    when = _iso(text)
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    t = when.timestamp()
                    if since is None or t >= since:
                        points[t] = (t, float(p.get("lon")), float(p.get("lat")))
                except (AttributeError, TypeError, ValueError):
                    lost += 1
            if len(points) > 1:
                out.append(Track(OWN, None, [points[t] for t in sorted(points)]))
    if lost:
        log("%d track points have no usable time and were left out" % lost)
    return out


def _iso(text):
    """datetime of an ISO 8601 text. Python before 3.11 reads fractions of 3 or 6 digits only."""
    text = re.sub(r"[.,](\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), text.strip().replace("Z", "+00:00"))
    return datetime.fromisoformat(text)


def _seconds(value):
    """Seconds since 1970 of a field value: a date, a text (ISO 8601, or 2026:01:31 08:00:00 as cameras write it) or
    a number of seconds or milliseconds. Without a time zone it is read as UTC."""
    if isinstance(value, str):
        text = value.strip()
        if re.match(r"\d{4}:\d\d:\d\d ", text):
            text = text[:10].replace(":", "-") + text[10:]
        try:
            value = float(text)     # first, because 13 digits can also be read as a compact date
        except ValueError:
            value = _iso(text)
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
    value = float(value)
    return value / 1000.0 if value > 1e11 else value


def read_points(rows, since=None, log=print):
    """Tracks of the user's own points. rows: (time, lon, lat, trip, vehicle); trip and vehicle may be None."""
    recordings, lost, read, days, same = defaultdict(dict), 0, 0, 0, 0
    now = time.time()
    for when, lon, lat, trip, vehicle in rows:
        read += 1
        try:
            t, lon, lat = _seconds(when), float(lon), float(lat)
        except (TypeError, ValueError, OverflowError):
            lost += 1
            continue
        if not 1e8 < t <= now + 86400:
            lost += 1
            continue
        days += t % 86400 == 0
        if isinstance(vehicle, str):
            vehicle = vehicle.strip() or None       # shapefiles hold an empty text instead of no value
        if since is None or t >= since:
            same += t in recordings[trip, vehicle]
            recordings[trip, vehicle][t] = (t, lon, lat)
    if read and lost == read:
        raise ValueError("No track point has a usable time. Choose a field with the date and the time of day.")
    if days > 1 and days == read - lost:
        raise ValueError("The time field has dates without a time of day, so the direction of the drives is not known. "
                         "Shapefiles do not keep the time: use a geodatabase or a text field.")
    if lost:
        log("%d track points have no usable time or place and were left out" % lost)
    if same:
        log("%d track points have the time of another point of the same trip and were left out. Times need seconds, and "
            "vehicles that drive at the same time need a trip or vehicle field" % same)
    return [Track(OWN, vehicle, [p[t] for t in sorted(p)]) for (_, vehicle), p in recordings.items() if len(p) > 1]


def _tile(lon, lat):
    n, r = 2 ** ZOOM, math.radians(max(-85.0, min(85.0, lat)))
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(r)) / math.pi) / 2 * n


def _lonlat(x, y):
    n = 2 ** ZOOM
    return x / n * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))


def _tile_ranges(box):
    (x0, y0), (x1, y1) = _tile(box[0], box[3]), _tile(box[2], box[1])
    return range(int(x0), int(x1) + 1), range(int(y0), int(y1) + 1)


def tiles_of(box):
    """Tiles (x, y) of (west, south, east, north)."""
    xs, ys = _tile_ranges(box)
    return [(x, y) for x in xs for y in ys]


def _value(buf):
    for fn, _, v in pbf._fields(buf):
        if fn == 1:
            return bytes(v).decode("utf-8", "replace")
        if fn == 6:
            return pbf._zz(v)
        if fn in (4, 5, 7):
            return v
    return None


def _images(data, x, y):
    """(properties, lon, lat) of the images of one tile (https://github.com/mapbox/vector-tile-spec, version 2)."""
    for fn, _, layer in pbf._fields(memoryview(data)):
        if fn != 3:
            continue
        name, keys, values, features, extent = "", [], [], [], 4096
        for f, _, v in pbf._fields(layer):
            if f == 1:
                name = bytes(v).decode("utf-8")
            elif f == 2:
                features.append(v)
            elif f == 3:
                keys.append(bytes(v).decode("utf-8"))
            elif f == 4:
                values.append(_value(v))
            elif f == 5:
                extent = v
        if name != "image":
            continue
        for feature in features:
            parts = {f: v for f, _, v in pbf._fields(feature)}
            tags, shape = pbf._packed_uint(parts.get(2, b"")), pbf._packed_uint(parts.get(4, b""))
            if len(shape) >= 3:
                lon, lat = _lonlat(x + pbf._zz(shape[1]) / extent, y + pbf._zz(shape[2]) / extent)
                yield {keys[a]: values[b] for a, b in zip(tags[::2], tags[1::2])}, lon, lat


def _download(x, y, token):
    """One tile, or b"" where there are no images. The token never appears in an error."""
    url = TILES % (x, y) + "?access_token=" + urllib.parse.quote(token, safe="")
    request = urllib.request.Request(url, headers={"User-Agent": "osm2network-arcgis-pro"})
    problem = ""
    for wait in (1, 3, 9, 0):
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (204, 404):
                return b""
            if e.code in (400, 401, 403):
                raise ValueError("Mapillary refused the access token (HTTP %d). Use the client token of your own "
                                 "application from https://www.mapillary.com/dashboard/developers" % e.code) from None
            problem = "HTTP %d" % e.code
        except (OSError, http.client.HTTPException, ValueError) as e:
            problem = type(e).__name__
        time.sleep(wait)
    raise ValueError("Mapillary did not answer (%s). Try again later." % problem)


def read_mapillary(box, token, since=None, log=print, fetch=None, tick=None):
    """Tracks of the images in (west, south, east, north). Nothing is stored; the images are not downloaded."""
    xs, ys = _tile_ranges(box)
    if len(xs) * len(ys) > MAX_TILES:
        raise ValueError("The area needs %d Mapillary tiles; %d is the most for one run. Choose a smaller extent."
                         % (len(xs) * len(ys), MAX_TILES))
    tiles = tiles_of(box)
    fetch = fetch or (lambda x, y: _download(x, y, token))
    recordings, seen = defaultdict(list), set()
    now = time.time()
    for k, (x, y) in enumerate(tiles):
        if tick:
            tick(k, len(tiles))
        tile = fetch(x, y)
        try:
            images = list(_images(tile, x, y))
        except (IndexError, KeyError, TypeError, ValueError):
            raise ValueError("Mapillary sent a tile that cannot be read (%d/%d/%d). Try again later." % (ZOOM, x, y)) from None
        for p, lon, lat in images:
            t = p.get("captured_at")
            t = t / 1000.0 if isinstance(t, (int, float)) else 0
            if p.get("id") in seen or not 1e9 < t <= now + 86400 or (since is not None and t < since):
                continue
            seen.add(p.get("id"))
            recordings[p.get("sequence_id"), p.get("creator_id")].append((t, lon, lat))
    log("Mapillary: %d images in %d recordings" % (len(seen), len(recordings)))
    return [Track(MAPILLARY, who, sorted(points)) for (_, who), points in recordings.items()]


# --- streets ---------------------------------------------------------------------------------------

def bounds(path):
    """(west, south, east, north) that the file says it covers, or None. Roads are cut or bare outside it."""
    if path.lower().endswith(".pbf"):
        kind, data = next(pbf.iter_blocks(path), (None, b""))
        for fn, _, v in pbf._fields(memoryview(data)) if kind == "OSMHeader" else ():
            if fn == 1:
                b = {f: pbf._zz(x) * 1e-9 for f, _, x in pbf._fields(v)}
                return b.get(1, 0.0), b.get(4, 0.0), b.get(2, 0.0), b.get(3, 0.0)
        return None
    boxes = []      # an editor writes one for each area that it loaded
    for _, el in ET.iterparse(path, events=("start",)):
        if el.tag == "bounds" and all(el.get(k) for k in ("minlon", "minlat", "maxlon", "maxlat")):
            boxes.append([float(el.get(k)) for k in ("minlon", "minlat", "maxlon", "maxlat")])
        if el.tag in ("node", "way"):
            break
    if not boxes:
        return None
    w, s, e, n = zip(*boxes)
    return min(w), min(s), max(e), max(n)


def area(path):
    """bounds(), or the extent of the nodes of a file without them."""
    box = bounds(path)
    if box:
        return box
    w, s, e, n = math.inf, math.inf, -math.inf, -math.inf
    for _, lons, lats in E._reader(path).read_nodes(path):
        if len(lons):
            w, s, e, n = min(w, min(lons)), min(s, min(lats)), max(e, max(lons)), max(n, max(lats))
    if w > e:
        raise ValueError("no nodes found in " + path)
    return w, s, e, n


class _Plane(object):
    """Metres around the middle of the points. Farther north or south, east-west distances are off."""

    def __init__(self, lons, lats):
        self.base = np.array([float(np.median(lons)), float(np.median(lats))])
        self.k = np.array([111320.0 * math.cos(math.radians(self.base[1])), 110574.0])

    def xy(self, lonlat):
        return (np.asarray(lonlat, float).reshape(-1, 2) - self.base) * self.k

    def lonlat(self, xy):
        return [tuple(p) for p in (np.asarray(xy, float).reshape(-1, 2) / self.k + self.base).tolist()]


def _unit(d):
    return d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]


def _flat(value):
    """Whether a value of bridge, tunnel or layer means the ground."""
    return value in (None, "", "no", "0", 0)


class _Streets(object):
    """The streets open to cars as directed segments."""

    def __init__(self, path, tracks, log):
        ways, ids, lons, lats = E.read_osm(path, log=log)
        if not ways or not len(ids):
            raise ValueError("no routable roads found in " + path)
        # true to scale where the drives are: a country can reach far north and south of them
        w, s, e, n = bounds(path) or (lons.min(), lats.min(), lons.max(), lats.max())
        inside = [p[1:] for t in tracks for p in t.points if w <= p[1] <= e and s <= p[2] <= n]
        self.plane = _Plane(*zip(*inside)) if inside else _Plane(lons, lats)
        self.box = bounds(path)
        if not self.box:
            # drives beside the outermost street are drives on it
            x, y = OFF_M / self.plane.k
            self.box = lons.min() - x, lats.min() - y, lons.max() + x, lats.max() + y
        ix = {n: i for i, n in enumerate(E.FIELD_NAMES)}
        self.edges = [e for e in E.build_edges(ways, ids, lons, lats)
                      if e.values[ix["car_ok"]] and e.values[ix["highway"]] != "ferry"]
        if not self.edges:
            raise ValueError("no street in %s is open to cars" % path)
        self.others = set()     # ways that some may use against their direction, from _areas()
        self.way = np.array([int(e.values[ix["osm_id"]]) for e in self.edges])
        self.highway = [e.values[ix["highway"]] for e in self.edges]
        self.names = [e.values[ix["name"]] for e in self.edges]
        self.round = np.array([bool(e.values[ix["roundabout"]]) for e in self.edges])
        heights = [[e.values[ix[k]] for k in ("osm_layer", "osm_bridge", "osm_tunnel")] for e in self.edges]
        self.level = [tuple(None if _flat(v) else v for v in height) for height in heights]
        self.one = one = [e.values[ix["oneway"]] for e in self.edges]
        self.oneway = np.array([o in ("FT", "TF") for o in one])
        lines = [self.plane.xy(e.coords) for e in self.edges]
        self.length = np.array([np.hypot(*np.diff(c, axis=0).T).sum() for c in lines])
        self.lines = lines
        self.along = np.concatenate([np.r_[0.0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))[:-1]] for c in lines])
        self.segs = np.concatenate([np.hstack([c[:-1], c[1:]]) for c in lines])
        self.edge = np.repeat(np.arange(len(lines)), [len(c) - 1 for c in lines])
        self.ft = np.array([o in ("FT", "B") for o in one])[self.edge]
        self.tf = np.array([o in ("TF", "B") for o in one])[self.edge]
        self.index = _Index(self.segs)
        roads = defaultdict(int)
        for e in self.edges:
            for n in e.ends:
                roads[n] += 1
        self.after = None   # for way_along()
        self.joinable = np.array([h not in NO_NEW_JUNCTION and not any(v) for h, v in zip(self.highway, self.level)])[self.edge]
        flat = defaultdict(set)
        for k, e in enumerate(self.edges):
            for n, p in zip(e.ends, (lines[k][0], lines[k][-1])):
                flat[n, tuple(p)].add(any(self.level[k]))
        # where a street on the ground goes onto a bridge or into a tunnel
        self.portals = np.array([p for (_, p), kinds in flat.items() if len(kinds) == 2]).reshape(-1, 2)
        self.dead = {}      # node at which a street just ends -> (edge, its place)
        for k, e in enumerate(self.edges):
            for n, p in zip(e.ends, (lines[k][0], lines[k][-1])):
                if roads[n] == 1:
                    self.dead[n] = (k, p)

    def way_along(self, start, end, limit):
        """Whether cars get from one place on the streets to another within limit metres. A place: (segment, part)."""
        if self.after is None:
            self.after = defaultdict(list)
            first = np.flatnonzero(np.r_[True, np.diff(self.edge) > 0])
            for e, k in enumerate(first):
                (a, b), m = self.edges[e].ends, float(self.length[e])
                if self.ft[k]:
                    self.after[a].append((b, m))
                if self.tf[k]:
                    self.after[b].append((a, m))
        (s, p), (t, q) = start, end
        e, g = self.edge[s], self.edge[t]
        size = np.hypot(*(self.segs[[s, t], 2:] - self.segs[[s, t], :2]).T)
        x, y = float(self.along[s] + p * size[0]), float(self.along[t] + q * size[1])
        if e == g and abs(y - x) <= limit and (self.ft[s] if y >= x else self.tf[s]):
            return True
        (a, b), (c, d) = self.edges[e].ends, self.edges[g].ends
        todo = ([(float(self.length[e]) - x, b)] if self.ft[s] else []) + ([(x, a)] if self.tf[s] else [])
        goal = {}
        for n, m, may in ((c, y, self.ft[t]), (d, float(self.length[g]) - y, self.tf[t])):
            if may:
                goal[n] = min(m, goal.get(n, math.inf))
        heapq.heapify(todo)
        done = set()
        while todo:
            m, n = heapq.heappop(todo)
            if m > limit:
                return False
            if n in done:
                continue
            done.add(n)
            if m + goal.get(n, math.inf) <= limit:
                return True
            for other, more in self.after[n]:
                heapq.heappush(todo, (m + more, other))
        return False

    def on(self, points, dirs):
        """Per point the segment of a street that may be driven in this direction, or -1, and its distance."""
        seg, dist = np.full(len(points), -1), np.full(len(points), np.inf)
        quarter = np.floor((np.degrees(np.arctan2(dirs[:, 1], dirs[:, 0])) + 45) / 90).astype(int) % 4
        for q, middle in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
            k = np.flatnonzero(quarter == q)
            if len(k):
                # within 30 degrees of a direction of this quarter, a segment runs the same way as its middle
                same = self.index.dir @ np.array(middle, float) > 0
                got = self.index.nearest(points[k], SNAP_M, dirs[k], ANGLE, np.where(same, self.ft, self.tf))
                seg[k], dist[k] = got[0], got[1]
        return seg, dist


def _areas(path, net):
    """What explains a drive without a street: segments of roads that are being built, of streets that are closed to
    cars, of ferries and of rails, rings of car parks, and the ends of streets where a way closed to cars goes on."""
    rd = E._reader(path)
    works, shut, ferries, rails, parks, closed, open_to = [], [], [], [], [], set(), set(net.way.tolist())

    def keep(t):
        return t.get("highway") in ("construction", "proposed") or t.get("amenity") == "parking" or (
            "highway" in t and t.get("construction") not in (None, "no", "minor"))

    def rail(t):
        return (t.get("railway") in RAILS and _flat(t.get("tunnel"))) or t.get("highway") in TRACKS or (
            t.get("route") == "shuttle_train" or t.get("aeroway") in ("runway", "taxiway"))
    ways = []
    for w in rd.read_ways(path, lambda t: "highway" in t or t.get("route") == "ferry" or keep(t) or rail(t)):
        if w[0] in open_to and _others_against(w[1]):
            net.others.add(w[0])
        if w[0] not in open_to and "highway" in w[1]:
            closed.update(n for n in w[2] if n in net.dead)
        if keep(w[1]) or w[1].get("route") == "ferry" or rail(w[1]) or (w[0] not in open_to and w[1].get("highway") in STREETS):
            ways.append(w)
    ways += [(0, {"amenity": "parking"}, ring) for ring in _parking_rings(path, rd)]
    at = {}
    for ids, lons, lats in rd.read_nodes(path, {r for w in ways for r in w[2]}) if ways else ():
        at.update(zip(ids, zip(lons, lats)))
    for _, tags, refs in ways:
        c = [at[r] for r in refs if r in at]
        if len(c) > 1:
            c = net.plane.xy(c)
            if tags.get("amenity") == "parking":
                if len(c) > 3:
                    parks.append(c)
            else:
                kind = works if keep(tags) else ferries if tags.get("route") == "ferry" else rails if rail(tags) else shut
                kind.append(np.hstack([c[:-1], c[1:]]))
    return [_Index(np.concatenate(x)) if x else None for x in (works, shut, ferries, rails)] + [parks, closed]


def _raw_ways(path):
    """(id, node ids or their packed bytes, seconds of the last edit or None) of all ways, also of those without tags."""
    if not path.lower().endswith(".pbf"):
        for _, el in ET.iterparse(path, events=("end",)):
            if el.tag == "way":
                try:
                    when = _iso(el.get("timestamp") or "")
                    when = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
                except ValueError:
                    when = None
                yield int(el.get("id")), [int(n.get("ref")) for n in el.iter("nd")], when
            if el.tag in ("way", "node", "relation"):
                el.clear()
        return
    for data in pbf._primitive_blocks(path):
        unit, groups = 1000, []
        for fn, _, v in pbf._fields(memoryview(data)):
            if fn == 2:
                groups.append(v)
            elif fn == 18:
                unit = v
        for group in groups:
            for fn, _, v in pbf._fields(group):
                if fn == 3:
                    way = {f: x for f, _, x in pbf._fields(v) if f in (1, 4, 8)}
                    when = {f: x for f, _, x in pbf._fields(way.get(4, b""))}.get(2)
                    yield pbf.signed(way.get(1, 0)), way.get(8, b""), when * unit / 1000.0 if when else None


def _edited(path, wanted):
    """{way id: seconds of its last edit} of the wanted ways. Many files have no edit times."""
    return {wid: when for wid, _, when in _raw_ways(path) if when and wid in wanted} if wanted else {}


def _parking_rings(path, rd):
    """Closed lists of node ids around the car parks that are mapped as multipolygon relations."""
    parts = [[ref for kind, ref, role in members if kind == "way" and role in ("outer", "")]
             for _, _, members in rd.read_relations(path, lambda t: t.get("amenity") == "parking")]
    wanted = {ref for part in parts for ref in part}
    if not wanted:
        return []
    refs = {wid: pbf._packed_sint_delta(r) if not isinstance(r, list) else r
            for wid, r, _ in _raw_ways(path) if wid in wanted}
    rings = []
    for part in parts:
        left = [list(refs[ref]) for ref in part if refs.get(ref)]
        while left:
            ring = left.pop()
            while ring[0] != ring[-1]:
                k = next((k for k, r in enumerate(left) if ring[-1] in (r[0], r[-1])), None)
                if k is None:
                    break
                r = left.pop(k)
                ring += r[1:] if r[0] == ring[-1] else r[-2::-1]
            if ring[0] == ring[-1]:
                rings.append(ring)
    return rings


def _inside(points, ring):
    (x1, y1), (x2, y2) = ring[:-1].T, ring[1:].T
    x, y = points[:, :1], points[:, 1:]
    cut = (y1 > y) != (y2 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        return (cut & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)).sum(1) % 2 == 1


# --- drives ------------------------------------------------------------------------------------------

class _Steps(object):
    """The steps of all drives by car: arrays with one row per piece of up to PIECE_M."""

    def __init__(self, tracks, plane, box):
        a, b, run, drive, step, fast, kept = [], [], [], [], [], [], []
        self.drives, self.kept, runs = {}, 0, 0
        w, s, e, n = box
        for track in tracks:
            if len(track.points) < 2:
                continue
            pts = np.array(track.points, float)
            xy, t = plane.xy(pts[:, 1:]), pts[:, 0]
            inside = (pts[:, 1] >= w) & (pts[:, 1] <= e) & (pts[:, 2] >= s) & (pts[:, 2] <= n)
            pieces, speeds, last = [], [], None
            for k in range(len(pts)):
                if k:
                    dt, d = t[k] - t[k - 1], math.dist(xy[k], xy[k - 1])
                    if dt > GAP_S or d > GAP_M or d > MAX_MS * max(dt, 0.5) or not inside[k]:
                        last = None
                if not inside[k]:
                    continue
                if last is None:
                    last = k
                    runs += 1
                elif math.dist(xy[k], xy[last]) >= STEP_M:
                    pieces.append((last, k, runs))
                    speeds.append(math.dist(xy[k], xy[last]) / max(t[k] - t[last], 0.1))
                    last = k
            car = False
            for trip, speed in _trips(pieces, speeds, t):
                if len(speed) < MIN_STEPS or np.percentile(speed, 90) < CAR_MS:
                    continue
                car = True
                motor = np.percentile(speed, 95) >= MOTOR_MS
                for (i, j, _), new in zip(*_without_walks(trip, speed, t)):
                    runs += new
                    kept.append((track, xy[i], xy[j], runs, t[i], t[j], motor))
            self.kept += car
        for (_, p, q, r, t0, t1, motor), key in zip(kept, _days(kept)):
            d = self.drives.setdefault(key, len(self.drives))
            m = int(math.ceil(math.dist(p, q) / PIECE_M))
            for k in range(m):
                a.append(p + (q - p) * k / m)
                b.append(p + (q - p) * (k + 1) / m)
                run.append(r)
                drive.append(d)
                step.append(math.dist(p, q))
                fast.append(motor and math.dist(p, q) >= CAR_MS * (t1 - t0))
        self.step, self.fast = np.array(step, float), np.array(fast, bool)
        self.a, self.b = np.array(a).reshape(-1, 2), np.array(b).reshape(-1, 2)
        self.run, self.drive = np.array(run, int), np.array(drive, int)
        self.mid, self.dir = (self.a + self.b) / 2, _unit(self.b - self.a)
        self.len = np.hypot(*(self.b - self.a).T)
        self.at = np.cumsum(self.len)       # metres driven until then
        self.day = np.array([k[2] for k in self.drives], int)
        self.own = np.array([k[0] == OWN for k in self.drives], bool)
        self.driver = [k[1] for k in self.drives]

    def one_person(self, drives):
        """Whether all of these Mapillary drives are of one user, who may repeat one mistake."""
        return len({self.driver[d] for d in drives}) == 1 and not self.own[list(drives)].any()


def _trips(pieces, speeds, t):
    """The pieces and speeds of each trip of a recording, which may be by car or not."""
    trips, last = [], None
    for piece, speed in zip(pieces, speeds):
        i, j, _ = piece
        if last is None or t[i] - last > TRIP_S or t[j] - t[i] > TRIP_S:
            trips.append(([], []))
        last = t[j]
        if t[j] - t[i] <= TRIP_S:
            trips[-1][0].append(piece)
            trips[-1][1].append(speed)
    return trips


def _without_walks(pieces, speeds, t):
    """(pieces, whether each starts a new run) without the long slow stretches, for example on foot after parking."""
    out, new, run, k = [], [], None, 0
    while k < len(pieces):
        end = k
        while end < len(pieces) and speeds[end] < CAR_MS:
            end += 1
        if end > k and sum(t[j] - t[i] for i, j, _ in pieces[k:end]) > SLOW_S:
            k, run = end, None
            continue
        for piece in pieces[k:max(end, k + 1)]:
            out.append(piece)
            new.append(piece[2] != run)
            run = piece[2]
        k = max(end, k + 1)
    return out, new


def _days(kept):
    """(source, driver, day) of each piece (track, start, end, run, start time, end time, motor)."""
    # tracks without a vehicle may be the same drives as those with one, so their days must agree
    alike = any(track.source == OWN and track.driver is None for track, *_ in kept)

    def person(track):
        return track.source, None if track.source == OWN and alike else track.driver
    times = defaultdict(list)
    for track, _, _, _, t0, t1, _ in kept:
        times[person(track)].append((t0, t1))
    begins = {}
    for who, spans in times.items():
        spans.sort()
        begins[who], last = [], -math.inf
        for t0, t1 in spans:
            if t0 - last > REST_S:
                begins[who].append(t0)
            last = max(last, t1)
    keys = []
    for track, _, _, _, t0, _, _ in kept:
        begin = begins[person(track)]
        begin = begin[bisect.bisect_right(begin, t0) - 1]
        keys.append((track.source, track.driver, int(begin // 86400 + (t0 - begin) // 86400)))
    unknown = {day for source, driver, day in keys if source == OWN and driver is None}
    return [(source, None if source == OWN and day in unknown else driver, day) for source, driver, day in keys]


def _date(day):
    return datetime.fromtimestamp(int(day) * 86400, timezone.utc).replace(tzinfo=None)


def check(path, tracks, log=print, least=DRIVES):
    """Compare drives with the streets of an OSM file.

    least: the number of drives that a proposal needs, 2 or more.
    Returns (streets, repairs, report). streets: one dict per piece of street between junctions with evidence.
    """
    net = _Streets(path, tracks, log)
    st = _Steps(tracks, net.plane, net.box)
    report = {"recordings": len(tracks), "by_car": st.kept, "drives": len(st.drives), "km": float(st.len.sum() / 1000)}
    if not len(st.a):
        return [], [], report
    seg, dist = net.on(st.mid, st.dir)
    against = np.full(len(seg), -1)
    rest = np.flatnonzero(seg < 0)
    got = net.index.nearest(st.mid[rest], SNAP_M, st.dir[rest], ANGLE)
    against[rest], dist[rest] = got[0], np.where(got[0] >= 0, got[1], np.inf)
    part = np.zeros(len(seg))
    part[rest] = got[2]
    off = np.flatnonzero((seg < 0) & (against < 0))
    far = np.zeros(len(seg), bool)
    far[off] = net.index.nearest(st.mid[off], OFF_M)[0] < 0
    total = max(float(st.len.sum()), 1e-9)
    report.update(with_pct=100 * float(st.len[seg >= 0].sum()) / total,
                  against_pct=100 * float(st.len[against >= 0].sum()) / total,
                  off_pct=100 * float(st.len[far].sum()) / total)
    ways = _by_edge(net, st, seg), _by_edge(net, st, against)
    streets = _evidence(net, st, *ways)
    report["street_km"] = float(net.length.sum() / 1000)
    report["driven_km"] = float(sum(net.length[r["edge"]] for r in streets) / 1000)
    works, shut, ferries, rails, parks, closed = _areas(path, net)
    repairs = []
    # your own drives first: a proposal needs enough drives of one source, because the sources have different terms
    for source, mine in ((OWN, st.own), (MAPILLARY, ~st.own)):
        if mine.any():
            repairs += _directions(net, st, ways, against, part, dist, mine, source, repairs, works, shut, least)
            repairs += _links(net, st, seg, dist, mine, source, repairs, works, shut, ferries, rails, parks, closed, least)
            on = np.where(seg >= 0, seg, against)
            repairs += _missing(net, st, on, dist, far, mine, source, repairs, works, shut, ferries, rails, parks, least)
    edited = _edited(path, {r.osm_id for r in repairs if r.osm_id is not None}.union(*(r.beside or () for r in repairs)))
    for r in repairs:
        last = r.last.replace(tzinfo=timezone.utc).timestamp() + 86400
        if not r.note and edited.get(r.osm_id, 0) > last:
            r.note = EDITED
        elif not r.note and any(edited.get(w, 0) > last for w in r.beside or ()):
            r.note = EDITED_BESIDE      # the drives may have followed its old line
    report["repairs"] = len(repairs)
    return streets, repairs, report


def _by_edge(net, st, seg):
    """{edge: {drive: metres}} of the drives that followed a good part of the edge."""
    k = np.flatnonzero(seg >= 0)
    out = defaultdict(dict)
    if len(k):
        key = net.edge[seg[k]] * (len(st.drives) + 1) + st.drive[k]
        got, where = np.unique(key, return_inverse=True)
        for c, m in zip(got.tolist(), np.bincount(where, st.len[k]).tolist()):
            e, d = divmod(c, len(st.drives) + 1)
            if m >= min(20.0, net.length[e] / 2):
                out[e][d] = m
    return out


def _evidence(net, st, good, bad):
    rows = []
    for e in sorted(set(good) | set(bad)):
        f, b = good.get(e, {}), bad.get(e, {})
        both = set(f) | set(b)
        status = "confirmed" if not b else "driven against its direction" if not f else "driven in both directions"
        rows.append({"edge": e, "osm_id": int(net.way[e]), "highway": net.highway[e], "name": net.names[e], "status": status,
                     "drives": len(f), "against": len(b), "own": sum(bool(st.own[d]) for d in both),
                     "mapillary": sum(not st.own[d] for d in both), "last": _date(max(st.day[d] for d in both)),
                     "coords": net.edges[e].coords})
    return rows


def _directions(net, st, ways, against, part, dist, mine, source, known, works, shut, least):
    """One-way streets that were driven only against their direction, since the first of these drives."""
    done = {r.osm_id for r in known if r.kind == REVERSE}
    good, bad = ways
    of_way = defaultdict(list)
    for e in range(len(net.edges)):
        of_way[net.way[e]].append(e)
    side, spots, dirs, quick = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(set)
    aside = defaultdict(lambda: defaultdict(list))      # way -> drive -> metres to the left of the drive
    cells = defaultdict(set)        # (edge, 25 m of it) -> drives
    for k in np.flatnonzero(against >= 0):
        s = against[k]
        e, d = int(net.edge[s]), int(st.drive[k])
        if mine[d]:
            side[net.way[e]].append(dist[k])
            spots[net.way[e]].append(st.mid[k])
            spot = net.along[s] + part[k] * net.index.len[s]        # the middle of a step that may be longer than a cell
            dirs[net.way[e]].append(st.dir[k])
            off = net.index.s[s, :2] - st.mid[k]
            ahead = net.index.dir[s] * (1 if net.index.dir[s] @ st.dir[k] > 0 else -1)     # steadier than the heading of a step
            aside[net.way[e]][d].append(ahead[0] * off[1] - ahead[1] * off[0])
            for c in range(int(max(0.0, spot - st.len[k] / 2) // 25), int((spot + st.len[k] / 2) // 25) + 1):
                cells[e, c].add(d)
            if st.fast[k]:
                quick[net.way[e]].add(d)
    covered = defaultdict(float)
    for (e, c), who in cells.items():
        if len(who) >= least:
            covered[net.way[e]] += max(0.0, min(25.0, net.length[e] - 25 * c))
    out = []
    for w in sorted({net.way[e] for e in bad} & set(side)):
        es = of_way[w]
        drives = {d for e in es for d in bad.get(e, ()) if mine[d]}
        if w in done or len(drives) < least or not net.oneway[es].all() or net.round[es].any():
            continue
        first = min(st.day[d] for d in drives)
        if any(st.day[d] >= first for e in es for d in good.get(e, ())):     # any source may object
            continue
        if covered[w] < max(net.length[es].sum() / 2, STREET_M) or np.median(side[w]) > SIDE_M:
            continue
        note = ONE_PERSON if st.one_person(drives) else None
        if works is not None and (works.nearest(np.array(spots[w]), AREA_M)[0] >= 0).mean() > 0.3:
            note = ROADWORKS
        elif w in net.others:
            note = OTHERS
        elif shut is not None and (shut.nearest(np.array(spots[w]), SNAP_M, np.array(dirs[w]), ANGLE)[0] >= 0).mean() > 0.3:
            note = SHUT
        elif net.highway[es[0]] in MAIN or abs(np.median([np.median(m) for m in aside[w].values()])) > ASIDE_M:
            note = CARRIAGEWAY
        elif len(quick[w] & drives) < least:
            note = SLOW
        for e in es:
            coords = net.edges[e].coords
            coords = coords[::-1] if net.one[e] == "FT" else coords      # as driven
            out.append(Repair(REVERSE, source, coords, osm_id=int(w), name=net.names[e], drives=len(drives), back=0,
                              against=0, last=_date(max(st.day[d] for d in drives)), joins=2, note=note))
    return out


def _others_against(tags):
    """Whether a one-way street is open in the other direction to buses, taxis or others, or at some hours."""
    motor = {"oneway", "busway", "bus", "psv", "taxi", "motorcar", "motor_vehicle", "vehicle", "access"}
    for key, value in tags.items():
        first, *rest = key.split(":")
        if first == "lanes" and "backward" in rest and value != "0" or first in motor and (
                value.startswith("opposite") or {"backward", "forward", "conditional"} & set(rest)
                or first == "oneway" and rest and rest != ["bicycle"] and value not in ("yes", "1", "true")):
            return True
    return False


def _opened(fw, bw, least):
    """The drives of the directions with enough of them, or of both when neither has."""
    a, b = len(set(fw)) >= least, len(set(bw)) >= least
    return (fw if a or not b else type(fw)()), (bw if b or not a else type(bw)())


def _links(net, st, seg, dist, mine, source, known, works, shut, ferries, rails, parks, closed, least):
    """Places where drives go on from a street that just ends onto another street."""
    if not net.dead:
        return []
    ends = np.array([p for _, p in net.dead.values()])
    nodes, owner = list(net.dead), [k for k, _ in net.dead.values()]
    near = _Index(np.hstack([ends - (0.05, 0), ends + (0.05, 0)]))
    found = defaultdict(lambda: (defaultdict(list), defaultdict(list)))
    k = np.flatnonzero((seg >= 0) & mine[st.drive])
    for i, j in zip(k[:-1], k[1:]):
        if st.run[i] != st.run[j]:
            continue
        p, q = net.edge[seg[i]], net.edge[seg[j]]
        if p == q or st.len[i:j + 1].sum() > LINK_M + 2 * PIECE_M or set(net.edges[p].ends) & set(net.edges[q].ends):
            continue
        if net.level[p] != net.level[q] or st.step[i:j + 1].max() > STRAIGHT_M:
            continue
        here = np.vstack([st.mid[i:j + 1], st.b[i:j]])
        for n in {int(x) for x in near.nearest(here, SNAP_M)[0] if x >= 0}:
            for e, other, way_out in ((p, q, 0), (q, p, 1)):
                if owner[n] == e:
                    found[n, other][way_out][int(st.drive[i])].append((i, j))
    out = []
    spots = defaultdict(list)       # dead end -> (place on the other street, distance, street, drives there, drives back)
    for (n, other), (go, come) in found.items():
        spot, gap = _to_line(ends[n], net.lines[other])
        if gap > LINK_M or gap < 0.1 or net.highway[other] in NO_NEW_JUNCTION:
            continue
        if any(net.level[other]) and min(math.dist(spot, p) for p in net.lines[other][[0, -1]]) > WELD_M:
            continue        # no junction in the middle of a bridge or tunnel
        spots[n].append((spot, gap, other, go, come))
    best = {}
    for n, places in spots.items():
        for spot, gap, other, _, _ in places:
            # drives that turn different ways at a junction go on to different streets there
            here = [p for p in places if math.dist(p[0], spot) <= WELD_M]
            go, come = defaultdict(list), defaultdict(list)
            for _, _, _, there, back in here:
                for all_, some in ((go, there), (come, back)):
                    for d, steps in some.items():
                        all_[d] += steps
            score = len(set(go) | set(come)), -gap
            if score[0] >= least and (n not in best or score > best[n][0]):
                best[n] = score, spot, gap, other, {p[2] for p in here}, go, come
    taken = [r.coords for r in known if r.kind == LINK]
    for n, (_, spot, gap, other, streets, go, come) in sorted(best.items()):
        go, come = _opened(go, come, least)
        line = net.plane.lonlat([ends[n], spot] if go else [spot, ends[n]])
        if line in taken or line[::-1] in taken:
            continue
        taken.append(line)      # two streets that end at one gap
        a, b = (go, come) if go else (come, go)
        places = _place(net, owner[n], ends[n]), _place(net, other, spot)
        # a link this short that saves less is within the error of the positions
        gains = {d for who, way in ((go, places), (come, places[::-1]))
                 if who and not net.way_along(*way, gap + STREET_M) for d in who}
        drives = set(a) | set(b)
        enough = max(least, len(drives) / 2)
        note = ONE_PERSON if st.one_person(drives) else None
        middle, along = (ends[n] + spot)[None] / 2, _unit((spot - ends[n])[None])
        if works is not None and works.nearest(np.array([ends[n], spot]), AREA_M)[0].max() >= 0:
            note = ROADWORKS
        elif ferries is not None and ferries.nearest(middle, FERRY_M, along, ANGLE)[0][0] >= 0:
            note = FERRY
        elif rails is not None and (_crossings(ends[n], spot, rails.s) or rails.nearest(middle, SNAP_M, along, ANGLE)[0][0] >= 0):
            note = RAIL
        elif nodes[n] in closed:
            note = CLOSED
        elif shut is not None and shut.nearest(middle, SNAP_M, along, ANGLE)[0][0] >= 0:
            note = SHUT
        elif any(_inside(middle, r)[0] for r in parks):
            note = PARK
        elif max(len(go), len(come)) < least:
            note = FEW
        elif len(gains) < least:
            note = NO_GAIN
        elif _plainly_on(net, st, seg, dist, owner[n], ends[n], drives, go, come) < enough or (
                _close_to(net, st, seg, dist, streets, spot, drives, go, come) < enough):
            note = BESIDE
        elif _meets(net, ends[n], spot, streets | {owner[n]}):
            note = CROSSES_STREET       # apply_repairs() would join them, also when the link lies on a bridge
        elif sum(any(_quick(st, i, -1, ends[n]) and _quick(st, j, 1, ends[n]) for i, j in {**go, **come}[d]
                     + (go[d] if d in go else [])) for d in drives) < least:
            note = SLOW
        out.append(Repair(LINK, source, line, osm_id=int(net.way[owner[n]]), name=net.names[owner[n]], drives=len(a),
                          back=len(b), against=0, last=_date(max(st.day[d] for d in drives)), joins=2, note=note,
                          beside={int(net.way[e]) for e in streets}))
    return out


def _quick(st, k, way, spot):
    """Whether the run was as fast as a car within 120 m of the spot, from step k on (way 1) or up to it (way -1)."""
    run = st.run[k]
    while 0 <= k < len(st.run) and st.run[k] == run and math.dist(st.mid[k], spot) <= 120.0:
        if st.fast[k]:
            return True
        k += way
    return False


def _place(net, edge, spot):
    """(segment, part of it) of the spot on an edge."""
    k = np.flatnonzero(net.edge == edge)
    a, d = net.segs[k, :2], net.segs[k, 2:] - net.segs[k, :2]
    t = np.clip(((spot - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    best = int(np.argmin(np.hypot(*(a + d * t[:, None] - spot).T)))
    return k[best], float(t[best])


def _plainly_on(net, st, seg, dist, edge, end, drives, go, come):
    """Number of drives that were on this street near its end where no other street explains their positions.

    They must have come along it, or gone on: a missing street may run beside its last part.
    """
    near = np.flatnonzero((seg >= 0) & (np.hypot(*(st.mid - end).T) <= 120.0))
    near = near[net.edge[seg[near]] == edge]
    aside = {d: float(np.median(dist[near[st.drive[near] == d]])) for d in set(st.drive[near].tolist())}
    drives = [d for d in drives if any(_along_from(net, st, seg, edge, k, way, aside.get(d, SNAP_M)) for k, way in
                                       [(i, -1) for i, _ in go.get(d, ())] + [(j, 1) for _, j in come.get(d, ())])]
    k = np.flatnonzero(seg >= 0)
    k = k[(net.edge[seg[k]] == edge) & np.isin(st.drive[k], list(drives)) & (np.hypot(*(st.mid[k] - end).T) <= 120.0)]
    k = k[net.index.nearest(st.mid[k], SNAP_M, st.dir[k], ANGLE, ok=net.edge != edge)[0] < 0]
    metres = np.bincount(st.drive[k], st.len[k]) if len(k) else np.zeros(1)
    return int((metres >= min(30.0, net.length[edge] / 2)).sum())


def _along_from(net, st, seg, edge, k, way, aside):
    """Whether a drive that was on this street in step k came to it (way -1) or left it (way 1) by another street of the file,
    or began or ended on it."""
    last, run = k, st.run[k]
    while 0 <= k < len(seg) and st.run[k] == run and abs(st.at[k] - st.at[last]) <= 2 * PIECE_M:
        if seg[k] >= 0:
            if net.edge[seg[k]] == edge:
                last = k
            elif set(net.edges[net.edge[seg[k]]].ends) & set(net.edges[edge].ends):
                return aside <= SIDE_M
        k += way
    return aside <= ASIDE_M and not (0 <= k < len(seg) and st.run[k] == run)


def _close_to(net, st, seg, dist, streets, spot, drives, go, come):
    """Number of drives that were on one of these streets near the spot, and not on another one beside it."""
    k = np.flatnonzero(seg >= 0)
    k = k[np.isin(net.edge[seg[k]], list(streets))]
    away = np.hypot(*(st.mid[k] - spot).T)

    def right_after(j, way):
        there = k[(st.run[k] == st.run[j]) & (way * (st.at[k] - st.at[j]) >= 0) & (abs(st.at[k] - st.at[j]) <= REACH_M)]
        return np.median(dist[there]) <= SIDE_M
    count = 0
    for d in drives:
        there = dist[k[(st.drive[k] == d) & (away <= 120.0)]]
        # a missing street may run beside this one and meet it later
        count += bool(len(there) and np.median(there) <= SIDE_M and any(
            right_after(j, way) for j, way in [(j, 1) for _, j in go.get(d, ())] + [(i, -1) for i, _ in come.get(d, ())]))
    return count


def _crosses(net, line, margin, kinds):
    """Whether the line crosses a street of these kinds on the ground, more than margin metres from its ends."""
    k = _around(net, line, 0.0)
    return any(net.highway[net.edge[k[s]]] in kinds and not any(net.level[net.edge[k[s]]])
               and min(math.dist(a + (b - a) * t, p) for p in line[[0, -1]]) > margin
               for a, b in zip(line, line[1:]) for t, s, _ in _crossings(a, b, net.segs[k]))


def _meets(net, p, q, streets):
    """Whether apply_repairs() would join the link p-q to a street on the ground that does not meet one of these streets."""
    k = _around(net, np.array([p, q]), WELD_M)
    known = {n for e in streets for n in net.edges[e].ends}
    crossed = {net.edge[k[s]] for _, s, _ in _crossings(p, q, net.segs[k], WELD_M)} - set(streets)
    return any(not any(net.level[e]) and not known & set(net.edges[e].ends) for e in crossed)


def _by_portal(net, line):
    """Whether the line passes a place where a street goes onto a bridge or into a tunnel, not counting the ends of the line."""
    return any(_to_line(p, line)[1] <= WELD_M and min(math.dist(p, e) for e in line[[0, -1]]) > TOUCH_M for p in net.portals)


def _around(net, points, metres):
    """The segments in the rectangle around the points."""
    a, b, low, high = net.segs[:, :2], net.segs[:, 2:], points.min(0) - metres, points.max(0) + metres
    return np.flatnonzero(((np.minimum(a, b) <= high) & (np.maximum(a, b) >= low)).all(1))


def _one_way_through(st, part):
    """The stretch cut where the drive turns round and comes back beside its own line."""
    out, start = [], 0
    for k in range(len(part)):
        before = part[start:k]
        back = np.flatnonzero((np.hypot(*(st.mid[before] - st.mid[part[k]]).T) <= OFF_M)
                              & (st.dir[before] @ st.dir[part[k]] < -math.cos(math.radians(ANGLE))))
        if len(back):
            first = start + int(back[-1])
            along = np.cumsum(st.len[part[first:k + 1]])
            turn = first + 1 + int(np.searchsorted(along, along[-1] / 2))
            out.append(part[start:turn])
            start = min(turn, k)
    return out + [part[start:]]


def _to_line(p, line):
    """(nearest point of a line, distance)."""
    a, d = line[:-1], np.diff(line, axis=0)
    t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    c = a + d * t[:, None]
    k = int(np.argmin(np.hypot(*(c - p).T)))
    return c[k], float(math.dist(c[k], p))


def _missing(net, st, on, dist, far, mine, source, known, works, shut, ferries, rails, parks, least):
    """Lines that two drives or more followed away from every street."""
    loose = (on < 0) & mine[st.drive] & (st.step <= STRAIGHT_M)
    # a stretch: steps in a row off the streets
    cut = np.flatnonzero(np.diff(np.r_[False, loose, False].astype(int)))
    stretches = []
    for i, j in zip(cut[::2], cut[1::2]):
        for part in np.split(np.arange(i, j), np.flatnonzero(np.diff(st.run[i:j])) + 1):
            for piece in _one_way_through(st, part):
                m = st.len[piece].sum()
                if m >= STREET_M and st.len[piece][far[piece]].sum() >= 0.6 * m:
                    stretches.append((float(m), piece))
    if not stretches:
        return []
    stretches.sort(key=lambda s: (-s[0], s[1][0]))
    steps = np.concatenate([p for _, p in stretches])
    index = _Index(np.hstack([st.a[steps], st.b[steps]]))
    every = _Index(np.hstack([st.a, st.b]))
    cos = math.cos(math.radians(ANGLE))
    done = [net.plane.xy(r.coords) for r in known if r.kind == STREET]
    out = []
    for _, part in stretches:
        points, dirs = st.mid[part], st.dir[part]
        free = np.ones(len(part), bool)
        for line in done:
            free &= np.array([not _along(p, d, line, cos) for p, d in zip(points, dirs)])
        shift, ahead, back, near = np.zeros(len(part)), [], [], []
        for q, (p, d) in enumerate(zip(points, dirs)):
            hit = index.around(*np.floor(p / 30.0).astype(int).tolist())
            hit = hit[np.abs(index.dir[hit] @ d) >= cos]
            sides, fw, bw, here = {}, set(), set(), []
            if len(hit) and free[q]:
                s = index.s[hit]
                t = np.clip(((p - s[:, :2]) * index.dir[hit]).sum(1), 0, index.len[hit])
                v = s[:, :2] + index.dir[hit] * t[:, None] - p
                m = np.hypot(*v.T)
                for h in np.argsort(-m):
                    if m[h] <= SAME_M:
                        here.append(int(steps[hit[h]]))
                        drive = int(st.drive[here[-1]])
                        sides[drive] = d[0] * v[h, 1] - d[1] * v[h, 0]
                        (fw if index.dir[hit[h]] @ d > 0 else bw).add(drive)
            ahead.append(fw)
            back.append(bw)
            near.append(here)
            shift[q] = np.median(list(sides.values())) if sides else 0.0
        ok = np.array([len(f | b) >= least for f, b in zip(ahead, back)])
        q = _longest(ok, st.len[part])
        if q is None:
            continue
        q = np.arange(*q)
        line = points[q] + np.column_stack([-dirs[q, 1], dirs[q, 0]]) * shift[q, None]
        fw = [d for d in set().union(*(ahead[i] for i in q)) if sum(d in ahead[i] for i in q) >= len(q) / 2]
        bw = [d for d in set().union(*(back[i] for i in q)) if sum(d in back[i] for i in q) >= len(q) / 2]
        if len(set(fw) | set(bw)) < least:
            continue
        used = np.array(sorted({k for i in q for k in near[i]}))
        quick = set(st.drive[used[st.fast[used]]].tolist())
        line, joins, spots, stuck = _join(
            net, line, lambda s, spot, used=used: _reached(net, st, on, dist, every, s, spot, used) >= least)
        line = _simplify(line, 2.0)
        if _length(line) < STREET_M:
            continue
        # a direction counts when enough drives went all along: a part of the street may be one-way
        whole = [bool(who) and _all_along([len(way[i].intersection(who)) >= (1 if joins == 1 else min(least, len(who)))
                                           for i in q], st.len[part[q]]) for who, way in ((fw, ahead), (bw, back))]
        if joins == 1:      # who drives into a dead end must come out
            mixed = bool(fw and bw) and not all(whole)
        else:
            mixed = not any(whole)
            fw, bw = (fw if whole[0] or mixed else []), (bw if whole[1] or mixed else [])
            fw, bw = _opened(fw, bw, least)
        quick &= set(fw) | set(bw)
        note = None
        if works is not None and (works.nearest(points[q], AREA_M)[0] >= 0).mean() > 0.3:
            note = ROADWORKS
        elif shut is not None and (shut.nearest(points[q], SNAP_M, dirs[q], ANGLE)[0] >= 0).mean() > 0.3:
            note = SHUT
        elif ferries is not None and (ferries.nearest(points[q], FERRY_M, dirs[q], ANGLE)[0] >= 0).mean() > 0.3:
            note = FERRY
        elif rails is not None and (rails.nearest(points[q], SNAP_M, dirs[q], ANGLE)[0] >= 0).mean() > 0.3:
            note = RAIL
        elif any(_inside(points[q], r).mean() > 0.5 for r in parks):
            note = PARK
        elif mixed:
            note = "its parts were driven in different directions"
        elif joins != 1 and max(len(fw), len(bw)) < least:
            note = FEW
        elif _beyond(net, points[q]):
            note = BEYOND
        elif not joins:
            note = "not beside a street at either end"
        elif joins == 1 and not (fw and bw and len(set(fw) | set(bw)) >= 3):
            # driven one way only, it would lead no trip anywhere
            note = "only one end meets a street"
        elif joins == 2 and all(net.way_along(*way, GAIN * _length(line))
                                for who, way in ((fw, spots), (bw, spots[::-1])) if who):
            note = NO_GAIN
        elif len(quick) < least:
            note = SLOW
        elif _crosses(net, line, TOUCH_M, MAIN) or (
                rails is not None and any(_crossings(a, b, rails.s) for a, b in zip(line, line[1:]))):
            note = CROSSES
        elif stuck:
            note = STUCK
        elif _by_portal(net, line):
            note = PORTAL
        elif st.one_person(set(fw) | set(bw)):
            note = ONE_PERSON
        beside = net.index.nearest(points[q], STREET_M, dirs[q], ANGLE)[0]
        ids, many = np.unique(net.way[net.edge[beside[beside >= 0]]], return_counts=True)
        done.append(line)
        if not fw:
            line, fw, bw = line[::-1], bw, fw
        out.append(Repair(STREET, source, net.plane.lonlat(line), drives=len(fw), back=len(bw), against=0,
                          last=_date(max(st.day[d] for d in set(fw) | set(bw))), joins=joins, note=note,
                          beside=set(ids[many >= len(q) / 3].tolist())))
    return out


def _along(p, d, line, cos):
    """Whether the line runs beside the point in this direction: it is the same street, not one that crosses."""
    a, v = line[:-1], np.diff(line, axis=0)
    t = np.clip(((p - a) * v).sum(1) / np.maximum((v * v).sum(1), 1e-9), 0, 1)
    return bool(((np.hypot(*(a + v * t[:, None] - p).T) <= SAME_M + 3) & (np.abs(_unit(v) @ d) >= cos)).any())


def _all_along(driven, length):
    """Whether no stretch of more than PIECE_M was left out."""
    hole = 0.0
    for d, m in zip(driven, length):
        hole = 0.0 if d else hole + m
        if hole > PIECE_M:
            return False
    return any(driven)


def _beyond(net, points):
    """Whether a point has all streets around it on one side: past the edge of the extract every street seems to be missing."""
    points = points[net.index.nearest(points, BESIDE_M)[0] < 0]
    if not len(points):
        return False
    segs = net.segs[_around(net, points, AROUND_M)]
    a, d = segs[:, :2], segs[:, 2:] - segs[:, :2]
    m = np.maximum(np.hypot(*d.T), 1e-9)
    for p in points:
        # the ends of the part of each street within the circle
        t, off = ((p - a) * d).sum(1) / m, np.abs((p - a)[:, 0] * d[:, 1] - (p - a)[:, 1] * d[:, 0]) / m
        half = np.sqrt(np.maximum(AROUND_M ** 2 - off ** 2, 0))
        t0, t1 = np.maximum(t - half, 0), np.minimum(t + half, m)
        k = np.flatnonzero((off < AROUND_M) & (t0 <= t1))
        v = np.vstack([a[k] + d[k] * (x[k] / m[k])[:, None] for x in (t0, t1)]) - p
        angles = np.sort(np.arctan2(v[:, 1], v[:, 0]))
        if len(angles) < 3 or np.diff(np.r_[angles, angles[0] + 2 * np.pi]).max() >= np.pi:
            return True
    return False


def _length(line):
    return float(np.hypot(*np.diff(line, axis=0).T).sum())


def _longest(ok, length):
    """Longest part that is ok, across holes of up to 30 m, as (start, end), or None."""
    best, start, hole, end = None, None, 0.0, 0
    for k in range(len(ok) + 1):
        if k < len(ok) and ok[k]:
            start = k if start is None else start
            end, hole = k + 1, 0.0
        elif start is not None:
            hole += length[k] if k < len(ok) else 1e9
            if hole > 30:
                m = length[start:end].sum()
                if best is None or m > best[0]:
                    best = m, start, end
                start, hole = None, 0.0
    return best and best[1:]


def _join(net, line, reached):
    """Lead both ends to the street there, if the drives went on along it.

    Returns the line, the number of joined ends, (segment, part of it) of both, and whether apply_repairs() would join
    an end that no drive went on from.
    """
    seg, dist, pos = net.index.nearest(line[[0, -1]], JOIN_M, ok=net.joinable)
    joins, spots = 0, []
    for s, p in zip(seg, pos):
        spot = net.segs[s, :2] + (net.segs[s, 2:] - net.segs[s, :2]) * p
        spots.append(spot if s >= 0 and reached(s, spot) else None)
    line = line if spots[0] is not None else _short_of(net, line[::-1])[::-1]
    line = line if spots[1] is not None else _short_of(net, line)
    refused = line[[e for e, spot in zip((0, -1), spots) if spot is None]]
    stuck = bool((net.index.nearest(refused, TOUCH_M, ok=net.joinable)[0] >= 0).any())
    if spots[0] is not None and spots[1] is not None and math.dist(*spots) < STREET_M / 2:
        spots[1] = None     # a loop back to the same place
    if spots[0] is not None:
        line, joins = np.vstack([spots[0], line]), joins + 1
    if spots[1] is not None:
        line, joins = np.vstack([line, spots[1]]), joins + 1
    return line, joins, list(zip(seg.tolist(), pos.tolist())), stuck


def _short_of(net, line):
    """The line without its last metres, if apply_repairs() would join its end to a street that no drive went on to."""
    back = np.arange(0.0, min(3 * TOUCH_M, _length(line) / 2))
    at = np.r_[0.0, np.cumsum(np.hypot(*np.diff(line, axis=0).T))]
    points = np.column_stack([np.interp(at[-1] - back, at, line[:, i]) for i in (0, 1)])
    free = np.flatnonzero(net.index.nearest(points, TOUCH_M + 1.0, ok=net.joinable)[0] < 0)
    if not len(free) or not free[0]:
        return line
    return np.vstack([line[at < at[-1] - back[free[0]]], points[free[0]]])


def _reached(net, st, on, dist, every, s, spot, used):
    """Number of drives that went on from the steps used, or came to them, along the street of segment s close to the spot."""
    hit = every.around(*np.floor(spot / 30.0).astype(int).tolist(), 2)
    hit = hit[(on[hit] >= 0) & (np.hypot(*(st.mid[hit] - spot).T) <= REACH_M)]
    e = net.edge[s]
    ends = set(net.edges[e].ends)
    near = defaultdict(list)
    for k in hit:
        # a drive that passed here earlier, before it went round the block, says nothing
        i = np.searchsorted(used, k)
        go_on = any(st.run[j] == st.run[k] and abs(st.at[j] - st.at[k]) <= 2 * REACH_M for j in used[max(i - 1, 0):i + 1])
        if go_on and (net.edge[on[k]] == e or ends & set(net.edges[net.edge[on[k]]].ends)):
            near[int(st.drive[k])].append(dist[k])
    return sum(np.median(m) <= SIDE_M for m in near.values())       # farther off, it is on a street beside this one


def _simplify(line, tolerance):
    """Douglas-Peucker."""
    keep, todo = {0, len(line) - 1}, [(0, len(line) - 1)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        d = [_to_line(p, line[[i, j]])[1] for p in line[i + 1:j]]
        k = int(np.argmax(d))
        if d[k] > tolerance:
            k += i + 1
            keep.add(k)
            todo += [(i, k), (k, j)]
    return line[sorted(keep)]


# --- repairs --------------------------------------------------------------------------------------------

def _turned(repairs, ways, place, plane):
    """Places in ways of the one-way ways that do not yet run as their repairs are drawn, and the ids not found."""
    lines, found, turn, sure = defaultdict(list), set(), set(), {}
    for r in repairs:
        lines[r.osm_id].append(plane.xy(r.coords))
    parts = [k for k, (wid, tags, _) in enumerate(ways) if wid in lines and rules.oneway(tags) in ("FT", "TF")]
    for n in parts:
        wid, tags, refs = ways[n]
        c = place(refs)
        if len(c) < 2:
            continue
        a, d = c[:-1], np.diff(c, axis=0)
        long = np.hypot(*d.T)
        along = np.r_[0.0, np.cumsum(long)]
        for line in lines[wid]:
            spots = []
            ahead = np.flatnonzero(np.hypot(*(line - line[0]).T) >= STEP_M)      # an edited line may have points close together
            for p in line[[0, ahead[0] if len(ahead) else -1]]:
                t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
                off = np.hypot(*(a + d * t[:, None] - p).T)
                k = int(np.argmin(off))
                spots.append((off[k], along[k] + t[k] * long[k]))
            step = spots[1][1] - spots[0][1]
            if refs[0] == refs[-1] and abs(step) > along[-1] / 2:
                step -= math.copysign(along[-1], step)      # over the point where a closed way begins
            if max(s[0] for s in spots) <= WELD_M and abs(step) > 0.1:
                found.add(wid)
                sure[n] = (step > 0) != (rules.oneway(tags) == "FT")
                break
    for n in parts:     # a part of a way that no line touches goes with the others
        wid = ways[n][0]
        if sure.get(n, any(sure[k] for k in parts if ways[k][0] == wid and k in sure)):
            turn.add(n)
    return turn, set(lines) - found


def _turn(tags):
    """The tags of a one-way way that runs the other way. A direction for bicycles is given along the way too."""
    out = dict(tags, oneway="yes" if rules.oneway(tags) == "TF" else "-1")
    bike = {"yes": "-1", "1": "-1", "true": "-1", "-1": "yes", "reverse": "yes"}.get(tags.get("oneway:bicycle"))
    if bike:
        out["oneway:bicycle"] = bike
    return out


def _crossings(p, q, segs, slack=0.0):
    """(part of the line p-q, segment, part of the segment) where the line crosses segments, in the order of the line.

    slack: metres by which either may be too short to touch the other.
    """
    d, a, e = q - p, segs[:, :2], segs[:, 2:] - segs[:, :2]
    det = d[0] * e[:, 1] - d[1] * e[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = ((a[:, 0] - p[0]) * e[:, 1] - (a[:, 1] - p[1]) * e[:, 0]) / det
        u = ((a[:, 0] - p[0]) * d[1] - (a[:, 1] - p[1]) * d[0]) / det
        if slack:
            x, y = slack / max(math.hypot(*d), 1e-9), slack / np.maximum(np.hypot(*e.T), 1e-9)
            hit = np.flatnonzero((det != 0) & (t >= -x) & (t <= 1 + x) & (u >= -y) & (u <= 1 + y))
        else:
            hit = np.flatnonzero((det != 0) & (t > 0) & (t <= 1) & (u >= 0) & (u < 1))
    return sorted((min(1.0, max(0.0, float(t[k]))), int(k), min(1.0, max(0.0, float(u[k])))) for k in hit)


def _close(way, spot):
    """The place in the street of the node this close to the spot, or None."""
    off = np.hypot(*(way[1] - spot).T)
    k = int(np.argmin(off))
    return k if off[k] <= WELD_M else None


def _joined_near(way, spot, s, owner, inserts):
    """Whether the new street has a node of the segment s of a street close to the spot."""
    k, a, b = owner[s]
    nodes = {a, b, *(n for _, n in inserts.get((k, a, b), []))}
    return any(n in nodes and math.dist(p, spot) <= TOUCH_M for n, p in zip(way[0], way[1]))


def _put(way, spot, node):
    """Add a node to a new street."""
    a, d = way[1][:-1], np.diff(way[1], axis=0)
    t = np.clip(((spot - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    k = int(np.argmin(np.hypot(*(a + d * t[:, None] - spot).T))) + 1
    way[0].insert(k, node)
    way[1] = np.insert(way[1], k, spot, axis=0)


def _one_node_per_place(made, inserts, new):
    """Use one node where two in a row of a new street lie at one place, because a piece without a length is no road."""
    same = {}

    def find(n):
        while n in same:
            n = same[n]
        return n
    for refs, places, *_ in made:
        for a, b, p, q in zip(refs, refs[1:], places, places[1:]):
            a, b = find(a), find(b)
            if a != b and math.dist(p, q) < TOO_SHORT and (a in new or b in new):
                same.update({a: b} if a in new else {b: a})
    for way in made:
        refs = [find(n) for n in way[0]]
        keep = [k for k in range(len(refs)) if not k or refs[k] != refs[k - 1]]
        way[0][:], way[1] = [refs[k] for k in keep], way[1][keep]
    for points in inserts.values():
        points[:] = [(t, find(n)) for t, n in points]


def _weave(made, nodes, new_ids, plane):
    """Join the new streets [refs, places, whether each end meets no street, ends] where they end on or cross each other."""
    def add(spot):
        nodes.append((new_ids[0],) + plane.lonlat(spot)[0])
        new_ids[0] -= 1
        return nodes[-1][0]
    for way in made:
        for e in (0, -1):
            near = [(gap, k, spot) for k, m in enumerate(made) if way[2][e] and m is not way
                    for spot, gap in [_to_line(way[1][e], m[1])] if gap <= TOUCH_M]
            if not near:
                continue
            _, k, spot = min(near, key=lambda x: x[:2])
            m = made[k]
            at = _close(m, spot)
            if at is None:
                node = add(spot)
                _put(m, spot, node)
            else:
                node, spot = m[0][at], m[1][at]
            if node in way[0]:
                continue
            way[0][e], way[1][e], way[2][e] = node, spot, False
            m[2] = [loose and m[0][end] != node for loose, end in zip(m[2], (0, -1))]
    for i, way in enumerate(made):
        for m in made[:i]:
            hits = [p + (q - p) * t for p, q in zip(way[1], way[1][1:])
                    for t, _, _ in _crossings(p, q, np.hstack([m[1][:-1], m[1][1:]]), WELD_M)]
            for spot in hits:
                if any(math.dist(spot, p) <= TOUCH_M for r, p in zip(way[0], way[1]) if r in m[0]):
                    continue        # they meet here already
                here, there = _close(way, spot), _close(m, spot)
                if there is not None:
                    _put(way, m[1][there], m[0][there])
                elif here is not None:
                    _put(m, way[1][here], way[0][here])
                else:
                    node = add(spot)
                    _put(way, spot, node)
                    _put(m, spot, node)


def apply_repairs(source, target, repairs, highway="residential", log=print, warn=None):
    """Write a copy of an OSM file with the repairs. Returns {kind: number}.

    A street is turned with its oneway tag, so that it runs as its repair is drawn. A missing street or link becomes
    a new way that shares a node with the streets at its ends and with those that it crosses on the ground,
    also with the other new ones. It is one-way when it was driven in one direction only.
    warn: told about repairs that change nothing and ends that meet no street.
    """
    warn = warn or log
    ways, ids, lons, lats = E.read_osm(source, log=log)
    if not ways or not len(ids):
        raise ValueError("no routable roads found in " + source)
    # true to scale where the repairs are, as in check()
    near = [p for r in repairs for p in r.coords]
    plane = _Plane(*zip(*near)) if near else _Plane(lons, lats)

    def place(refs):
        refs = np.asarray(refs)
        pos = np.minimum(np.searchsorted(ids, refs), len(ids) - 1)
        pos = pos[ids[pos] == refs]
        return plane.xy(np.column_stack([lons[pos], lats[pos]]))
    count = defaultdict(int)
    wrong = [r for r in repairs if r.kind == REVERSE]
    turn, strange = _turned(wrong, ways, place, plane)
    turned = {ways[n][0] for n in turn}
    if turned:
        count[REVERSE] = len(turned)
    if strange:
        warn("%d streets were not turned: the file has no one-way street with this id at this place" % len(strange))
    same = len({r.osm_id for r in wrong}) - len(turned) - len(strange)
    if same:
        warn("%d streets already run in the driven direction" % same)
    after = []
    for n, (wid, tags, refs) in enumerate(ways):
        after.append((wid, _turn(tags) if n in turn else tags, list(refs)))
    new = [r for r in repairs if r.kind in (LINK, STREET)]
    if len(new) + len(wrong) < len(repairs):
        warn("%d proposals are of an unknown kind and were left out" % (len(repairs) - len(new) - len(wrong)))
    nodes = []
    if new:
        # ids below every id of the file, also of buildings and other things that are no streets
        rd = E._reader(source)
        new_ids = [min(0, min((min(i) for i, _, _ in rd.read_nodes(source) if len(i)), default=0)) - 1]
        next_way = min(0, min((w[0] for w in _raw_ways(source)), default=0)) - 1
        segs, owner, plain, tip = [], [], [], []
        shared = Counter(n for w in after for n in set(w[2]))
        for k, (_, tags, way_refs) in enumerate(after):
            if tags.get("highway") not in rules.OSRM_SPEEDS or not rules.modes(tags)[0]:
                continue
            refs = np.array(way_refs)
            pos = np.minimum(np.searchsorted(ids, refs), len(ids) - 1)
            here = ids[pos] == refs
            c = plane.xy(np.column_stack([lons[pos], lats[pos]]))
            free = tags["highway"] not in NO_NEW_JUNCTION and all(_flat(tags.get(t)) for t in ("bridge", "tunnel", "layer"))
            for i in np.flatnonzero(here[:-1] & here[1:]):
                segs.append(np.r_[c[i], c[i + 1]])
                owner.append((k, int(refs[i]), int(refs[i + 1])))
                plain.append(free)
                # check() also ends links at the existing junctions of a bridge or tunnel
                old = tags["highway"] not in NO_NEW_JUNCTION
                tip.append((i == 0 or old and shared[way_refs[i]] > 1,
                            i == len(refs) - 2 or old and shared[way_refs[i + 1]] > 1))
        if not segs:
            raise ValueError("no street in %s is open to cars" % source)
        segs, plain = np.array(segs), np.array(plain)
        index = _Index(segs)
        inserts = defaultdict(list)     # (way, first node, second node) -> [(position, new node)]
        there = short = 0

        def new_node(p):
            nodes.append((new_ids[0],) + plane.lonlat(p)[0])
            new_ids[0] -= 1
            return nodes[-1][0], p

        def junction(s, where, added):
            """(node, place) of a junction on a street. An existing point this close is the junction."""
            k, a, b = owner[s]
            got = [(0.0, a), (1.0, b)] + inserts.get((k, a, b), [])
            off, at, node = min((abs(where - t) * index.len[s], t, n) for t, n in got)
            p, d = index.s[s, :2], index.s[s, 2:] - index.s[s, :2]
            if off <= WELD_M:
                return node, p + d * at
            node, spot = new_node(p + d * where)
            inserts[k, a, b].append((where, node))
            added.append((k, a, b))
            return node, spot

        def past_end(joined, spot, s):
            """Whether this crossing is the junction of an end of the line, or lies behind it on the same street."""
            return any(math.dist(spot, end) <= TOUCH_M and (owner[s][0] == way or node in after[owner[s][0]][2])
                       for end, way, node in joined)

        def missed(way):
            """(segment, part of it) of a street that the new one crosses without a junction, or None."""
            for p, q in zip(way[1], way[1][1:]):
                for t, s, u in _crossings(p, q, segs):
                    spot = p + (q - p) * t
                    if plain[s] and not past_end(way[3], spot, s) and not _joined_near(way, spot, s, owner, inserts):
                        return s, u
            return None
        between = defaultdict(list)     # (first node, last node) -> places of the streets between them
        for _, tags, refs in after:
            if tags.get("highway") in rules.OSRM_SPEEDS and len(refs) > 1:
                between[min(refs[0], refs[-1]), max(refs[0], refs[-1])].append(refs)
        new_kind = {}   # id of a new way -> kind of its repair
        made = []       # [refs, their places, whether each end meets no street, (end, way that it joins, existing node there)]
        for r in new:
            line = plane.xy(r.coords)
            if _length(line) < TOO_SHORT:
                short += 1
                continue
            points = np.concatenate([p + (q - p) * np.linspace(0, 1, 2 + int(math.dist(p, q) / 5))[:, None]
                                     for p, q in zip(line, line[1:])])
            dirs = np.concatenate([np.repeat(_unit((q - p)[None]), 2 + int(math.dist(p, q) / 5), 0)
                                   for p, q in zip(line, line[1:])])
            seg, dist, pos = index.nearest(points, WELD_M, dirs, ANGLE)
            beyond = ((pos <= 0) | (pos >= 1)) & (dist > 0.5)       # past the end of a street is not on it
            tiny = _length(line) < 2 * WELD_M       # lies close to the streets that it joins
            if not tiny and (((seg >= 0) & ~beyond).mean() > 0.9 or any(
                    np.mean([_to_line(p, m[1])[1] <= WELD_M for p in points]) > 0.9 for m in made)):
                there += 1
                continue
            # a junction needs a street on the ground that is no motorway or trunk road, or an existing end or junction
            seg, dist, pos = index.nearest(line[[0, -1]], 1.5)
            wide = index.nearest(line[[0, -1]], TOUCH_M, ok=plain)
            for e, (s, where) in enumerate(zip(seg, pos)):
                at_tip = s >= 0 and ((tip[s][0] and where * index.len[s] <= WELD_M)
                                     or (tip[s][1] and (1 - where) * index.len[s] <= WELD_M))
                if s < 0 or not (plain[s] or at_tip):
                    seg[e], pos[e] = wide[0][e], wide[2][e]
            # the street as places on streets (segment, part) and free places, with a junction where it crosses a street
            course = [(int(seg[0]), float(pos[0])) if seg[0] >= 0 else line[0]]
            joined = [(end, owner[s][0], owner[s][1] if where * index.len[s] <= WELD_M else
                       owner[s][2] if (1 - where) * index.len[s] <= WELD_M else None)
                      for end, s, where in zip(line[[0, -1]], seg, pos) if s >= 0]
            for j, (p, q) in enumerate(zip(line, line[1:])):
                hits = [(p + (q - p) * t, s, u) for t, s, u in _crossings(p, q, segs, WELD_M) if plain[s]]
                # an end that reaches a little past its junction crosses the same street once more
                hits = [h for h in hits if not past_end(joined, h[0], h[1])]
                course += [(s, u) for _, s, u in hits]
                if j < len(line) - 2 and not any(math.dist(spot, q) <= WELD_M for spot, _, _ in hits):
                    course.append(q)
            course.append((int(seg[1]), float(pos[1])) if seg[1] >= 0 else line[-1])
            begun, added = len(nodes), []
            refs, places = [], []
            for p in course:
                node, spot = junction(*p, added) if isinstance(p, tuple) else new_node(p)
                if not refs or refs[-1] != node:
                    refs.append(node)
                    places.append(spot)
            made.append([refs, np.array(places), [bool(s < 0) for s in seg], joined])
            twin = len(refs) > 1 and any(
                len(c) > 1 and np.mean([_to_line(p, c)[1] <= TOUCH_M for p in points]) > 0.9
                for c in map(place, between.get((min(refs[0], refs[-1]), max(refs[0], refs[-1])), ())))
            twin = twin or tiny and any({refs[0], refs[-1]} == {m[0][0], m[0][-1]} for m in made[:-1])
            if len(refs) < 2 or twin:
                for key in added:
                    inserts[key].pop()
                del nodes[begun:]
                made.pop()
                short, there = short + (not twin), there + twin
                continue
            tags = {"highway": highway, "oneway": "yes" if not r.back else "-1" if r.drives == 0 else "no"}
            if r.name:
                tags["name"] = r.name
            after.append((next_way, tags, refs))
            new_kind[next_way] = r.kind
            next_way -= 1
            count[r.kind] += 1
        _weave(made, nodes, new_ids, plane)
        for way in made:        # junctions move the lines a little, so that they may cross other streets now
            for _ in range(20):
                found = missed(way)
                if not found:
                    break
                node, spot = junction(*found, [])
                _put(way, spot, node)
        _one_node_per_place(made, inserts, {n[0] for n in nodes})
        for m in [m for m in made if len(set(m[0])) < 2]:       # nothing is left of a very short one
            made = [x for x in made if x is not m]
            k = next(k for k, w in enumerate(after) if w[2] is m[0])
            count[new_kind[after[k][0]]] -= 1
            after[k][2].clear()
            short += 1
        used = {r for m in made for r in m[0]}
        unused = {n[0] for n in nodes} - used
        for points in inserts.values():
            points[:] = [p for p in points if p[1] not in unused]
        nodes = [n for n in nodes if n[0] in used]
        open_ends = sum(sum(m[2]) for m in made)
        for (k, a, b), points in inserts.items():
            refs = after[k][2]
            for i in range(len(refs) - 1):
                if refs[i] == a and refs[i + 1] == b:
                    refs[i + 1:i + 1] = [n for _, n in sorted(points)]
                    break
        if short:
            warn("%d missing streets and links are too short to add" % short)
        if there:
            warn("%d missing streets and links are already in the file" % there)
        if open_ends:
            warn("%d ends of new streets meet no street within %g m on the ground. Cars reach a new street only through "
                 "an end that meets one" % (open_ends, TOUCH_M))
    after = [w for w in after if w[0] >= 0 or w[2]]
    osmwrite.write(source, target, ways, after, nodes)
    return dict(count)
