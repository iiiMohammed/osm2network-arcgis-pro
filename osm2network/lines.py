"""Metro, train, tram and bus lines in an OSM file, with their stops in travel order.

A line is a type=route relation. Under version 2 of the public transport scheme each direction
has its own relation, its stops and ways are listed in travel order, and a type=route_master
relation groups the directions (https://wiki.openstreetmap.org/wiki/Buses). Relations of the
older scheme are read the same way, as far as they list stops.

There are no times: OSM has the course of a line, not its timetable.

No ArcGIS dependency, so it can be tested anywhere.
"""
import numpy as np

from .edges import _reader, haversine
from .stations import BUS, LIGHT, METRO, TRAIN, TYPES, _center, read_places

__all__ = ["Line", "Stop", "LINE_FIELDS", "STOP_FIELDS", "read_lines", "order_stops"]

# route=railway is the track itself, not a passenger service
# (https://wiki.openstreetmap.org/wiki/Tag:route%3Drailway), so it is not read.
_ROUTE = {"subway": METRO, "train": TRAIN, "light_rail": LIGHT, "tram": LIGHT, "monorail": LIGHT,
          "funicular": LIGHT, "bus": BUS, "trolleybus": BUS}
# A stop outside the stop_area relation of a station belongs to the nearest station of its type
# within this distance. Two metro stations of Riyadh are at least 450 m apart.
MAX_STATION_M = 200.0

# (name, arcpy field type, length, alias)
LINE_FIELDS = [
    ("line_id", "DOUBLE", None, "OSM relation id of this direction"),
    ("master_id", "DOUBLE", None, "OSM id of the relation that groups the directions"),
    ("type", "TEXT", 32, "Type (Metro, Train, Light rail and tram or Bus)"),
    ("ref", "TEXT", 64, "Line number"),
    ("name", "TEXT", 255, "Name"),
    ("name_ar", "TEXT", 255, "Name (Arabic)"),
    ("name_en", "TEXT", 255, "Name (English)"),
    ("from_stop", "TEXT", 255, "First stop"),
    ("to_stop", "TEXT", 255, "Last stop"),
    ("stops", "SHORT", None, "Number of stops"),
    ("ways_missing", "SHORT", None, "Ways of the line that are not in the file"),
    ("stops_missing", "SHORT", None, "Stops of the line that are not in the file"),
    ("colour", "TEXT", 32, "Colour"),
    ("network", "TEXT", 255, "Network"),
    ("operator", "TEXT", 255, "Operator"),
]
STOP_FIELDS = [
    ("line_id", "DOUBLE", None, "OSM relation id of the line"),
    ("stop_order", "SHORT", None, "Order along the line (1 = first)"),
    ("type", "TEXT", 32, "Type (Metro, Train, Light rail and tram or Bus)"),
    ("ref", "TEXT", 64, "Line number"),
    ("station", "TEXT", 32, "Station or stop key, as in the stations layer"),
    ("name", "TEXT", 255, "Stop name"),
    ("name_ar", "TEXT", 255, "Stop name (Arabic)"),
    ("name_en", "TEXT", 255, "Stop name (English)"),
    ("can_board", "SHORT", None, "Passengers can get on"),
    ("can_alight", "SHORT", None, "Passengers can get off"),
    ("osm_type", "TEXT", 8, "OSM element (node or way)"),
    ("osm_id", "DOUBLE", None, "OSM id"),
]


def _fit(values, fields):
    return tuple(v[:size] if isinstance(v, str) and size else v for v, (_, _, size, _) in zip(values, fields))


class Stop(object):
    """One stop of one line."""
    __slots__ = ("osm_type", "osm_id", "role", "lon", "lat", "tags", "station")

    def __init__(self, osm_type, osm_id, role, lon, lat, tags):
        self.osm_type, self.osm_id, self.role = osm_type, osm_id, role
        self.lon, self.lat, self.tags = lon, lat, tags
        self.station = None  # Place

    @property
    def key(self):
        return self.station.key if self.station else "%s/%d" % (self.osm_type, self.osm_id)

    def name(self, tag="name"):
        """The stop's own name, or else the name of its station."""
        return self.tags.get(tag) or (self.station.tags.get(tag) if self.station else None)


class Line(object):
    """One direction of a line."""
    __slots__ = ("osm_id", "type", "tags", "master", "stops", "parts", "ways_missing", "stops_missing")

    def __init__(self, osm_id, kind, tags):
        self.osm_id, self.type, self.tags = osm_id, kind, tags
        self.master, self.stops, self.parts = None, [], []
        self.ways_missing = self.stops_missing = 0

    @property
    def ref(self):
        return self.tags.get("ref") or (self.master[1].get("ref") if self.master else None)

    @property
    def values(self):
        """Attribute values in LINE_FIELDS order."""
        t = self.tags
        master = self.master[1] if self.master else {}
        # the first stop of a cut line is not where it starts
        ends = [self.stops[k].name() if self.stops and not self.stops_missing else None for k in (0, -1)]
        return _fit([float(self.osm_id), float(self.master[0]) if self.master else None, self.type, self.ref,
                     t.get("name") or master.get("name"), t.get("name:ar"), t.get("name:en"),
                     ends[0] or t.get("from"), ends[1] or t.get("to"), len(self.stops), self.ways_missing,
                     self.stops_missing, t.get("colour") or master.get("colour"),
                     t.get("network") or master.get("network"), t.get("operator") or master.get("operator")],
                    LINE_FIELDS)

    @property
    def stop_values(self):
        """[(stop, attribute values in STOP_FIELDS order)]"""
        return [(s, _fit([float(self.osm_id), k, self.type, self.ref, s.key, s.name(), s.name("name:ar"),
                          s.name("name:en"), int(not s.role.endswith("_exit_only")),
                          int(not s.role.endswith("_entry_only")), s.osm_type, float(s.osm_id)], STOP_FIELDS))
                for k, s in enumerate(self.stops, 1)]


def _stop_members(members, kind):
    """The members that are stops, in order.

    A stop can be listed as its stopping point (role stop), its platform (role platform) or both.
    The fuller list is used. When they are equal it is the platforms for buses, as the wiki
    prefers them there, and the stopping points otherwise.
    """
    stops = [m for m in members if m[2].startswith("stop") and m[0] == "node"]
    platforms = [m for m in members if m[2].startswith("platform") and m[0] != "relation"]
    first, second = (platforms, stops) if kind == BUS else (stops, platforms)
    return first if len(first) >= len(second) else second


def _join(parts):
    """Join lists of node ids that follow each other, turning each way in the travel direction."""
    out = []
    for k, refs in enumerate(parts):
        if out and refs[0] != out[-1][-1] and refs[-1] == out[-1][-1]:
            refs = refs[::-1]
        elif not out and k + 1 < len(parts) and refs[-1] not in (parts[k + 1][0], parts[k + 1][-1]) \
                and refs[0] in (parts[k + 1][0], parts[k + 1][-1]):
            refs = refs[::-1]
        if out and refs[0] == out[-1][-1]:
            out[-1].extend(refs[1:])
        else:
            out.append(list(refs))
    return out


def _link_stops(lines, stations, areas):
    """Give each stop its station: from a stop_area relation, or else the nearest one of its type."""
    by_key = {(s.osm_type, s.osm_id): s for s in stations}
    related = {}
    for _, _, members in areas:
        found = [by_key[m[:2]] for m in members if m[:2] in by_key]
        for m in members:
            if found:
                related.setdefault(m[:2], []).extend(found)
    for line in lines:
        fits = [s for s in stations if line.type in s.types]
        for stop in line.stops:
            key = (stop.osm_type, stop.osm_id)
            if key in by_key:
                stop.station = by_key[key]
                continue
            choices, limit = [s for s in related.get(key, ()) if line.type in s.types], None
            if not choices and line.type != BUS:  # a bus stop near a bus station is a stop of its own
                choices, limit = [s for s in fits if abs(s.lat - stop.lat) < 0.01], MAX_STATION_M
            near = min(((haversine(stop.lon, stop.lat, s.lon, s.lat), s.key, s) for s in choices), default=None)
            if near and (limit is None or near[0] <= limit):
                stop.station = near[2]


def read_lines(path, types=TYPES, log=print):
    """Read the lines of the given types. Returns a list of Line, one per direction."""
    unknown = set(types) - set(TYPES)
    if unknown:
        raise ValueError("Unknown station type: " + ", ".join(sorted(unknown)))
    rd = _reader(path)

    def keep(tags):
        return tags.get("type") == "route_master" or (
            tags.get("type") == "route" and _ROUTE.get(tags.get("route")) in types)

    lines, members_of, masters = [], {}, {}
    for rid, tags, members in rd.read_relations(path, keep):
        if tags["type"] == "route_master":
            masters.update({ref: (rid, tags) for kind, ref, _ in members if kind == "relation"})
        else:
            lines.append(Line(rid, _ROUTE[tags["route"]], tags))
            members_of[rid] = members
    if not lines:
        return []
    stops_of = {n.osm_id: _stop_members(members_of[n.osm_id], n.type) for n in lines}
    way_ids = {n.osm_id: [m[1] for m in members_of[n.osm_id] if m[0] == "way" and not m[2].startswith("platform")]
               for n in lines}
    stop_nodes = {m[1] for s in stops_of.values() for m in s if m[0] == "node"}
    stop_ways = {m[1] for s in stops_of.values() for m in s if m[0] == "way"}
    wanted_ways = {w for ids in way_ids.values() for w in ids} | stop_ways
    ways, way_tags = {}, {}
    for wid, tags, refs in rd.read_ways(path, bool):  # members can have any tag, so filter on the id
        if wid in wanted_ways and refs:
            ways[wid], way_tags[wid] = refs, tags
    at = {}
    for ids, lons, lats in rd.read_nodes(path, stop_nodes | {r for refs in ways.values() for r in refs}):
        at.update(zip(ids, zip(lons, lats)))
    node_tags = {nid: tags for nid, _, _, tags in rd.read_tagged_nodes(path, bool) if nid in stop_nodes}
    for line in lines:
        line.master = masters.get(line.osm_id)
        for kind, ref, role in stops_of[line.osm_id]:
            ring = [at[r] for r in ways.get(ref, ()) if r in at] if kind == "way" else [at[ref]] if ref in at else []
            if not ring:
                line.stops_missing += 1
                continue
            lon, lat = _center(ring) if len(ring) > 1 else ring[0]
            line.stops.append(Stop(kind, ref, role, lon, lat, (way_tags if kind == "way" else node_tags).get(ref, {})))
        present = [ways[w] for w in way_ids[line.osm_id] if w in ways]
        line.ways_missing = len(way_ids[line.osm_id]) - len(present)
        parts = [[at[r] for r in part if r in at] for part in _join(present)]
        line.parts = [p for p in parts if len(p) > 1]
    stations, areas = read_places(path, rd)[1:]
    _link_stops(lines, stations, areas)
    lines = [n for n in lines if n.parts or n.stops]
    for t in types:
        mine = [n for n in lines if n.type == t]
        log("%s: %d lines (one per direction), %d without stops" % (t, len(mine), sum(not n.stops for n in mine)))
    cut = sum(bool(n.ways_missing or n.stops_missing) for n in lines)
    if cut:
        log("%d lines are cut: some of their ways or stops are not in this file" % cut)
    return lines


# Rules for order_stops, measured on Riyadh's official bus data (2024): they give an order that
# agrees with the stop numbers along each street in 98% of 2,256 steps.
OWN_M = 60.0  # a stop belongs to the line it is recorded for when it is this near
SHARED_M = 30.0  # and to another line when it is this near
SHARED_DEGREES = 45.0  # and both lines pass it in about the same direction


def _project(x, y, xy):
    """(distance to the line, distance along it, heading in degrees) of the point of xy nearest to x, y."""
    a, d = xy[:-1], np.diff(xy, axis=0)
    size = np.hypot(d[:, 0], d[:, 1])
    t = np.clip(((x - a[:, 0]) * d[:, 0] + (y - a[:, 1]) * d[:, 1]) / np.maximum(size, 1e-9) ** 2, 0, 1)
    off = np.hypot(a[:, 0] + t * d[:, 0] - x, a[:, 1] + t * d[:, 1] - y)
    k = int(np.argmin(off))
    along = float(size[:k].sum() + t[k] * size[k])
    return float(off[k]), along, float(np.degrees(np.arctan2(d[k, 1], d[k, 0])))


def order_stops(lines, stops):
    """Order stops along lines that were drawn in the direction of travel.

    lines: {line: [(lon, lat), ...]}, one per direction. stops: {stop: (lon, lat, line)}, with the
    line that the stop is recorded for. A stop table often names one line per stop although several
    lines call there; those are found by distance and direction.
    Returns ({line: [(stop, meters along the line, meters to the line)]}, [stops on no line]).
    A line that passes a stop twice gets it once, at the nearest pass.
    """
    if not lines:
        return {}, list(stops)
    lat0 = float(np.mean([p[1] for part in lines.values() for p in part]))
    scale = np.array([np.cos(np.radians(lat0)), 1.0]) * np.radians(1) * 6371008.8
    xy = {k: np.asarray(part, float) * scale for k, part in lines.items() if len(part) > 1}
    box = {k: (v.min(axis=0) - OWN_M, v.max(axis=0) + OWN_M) for k, v in xy.items()}
    out, lost = {k: [] for k in lines}, []
    for stop, (lon, lat, own) in stops.items():
        x, y = np.array([lon, lat]) * scale
        home = _project(x, y, xy[own]) if own in xy else None
        if home is None or home[0] > OWN_M:
            lost.append(stop)
            continue
        out[own].append((stop, home[1], home[0]))
        for k, v in xy.items():
            if k == own or not (box[k][0][0] <= x <= box[k][1][0] and box[k][0][1] <= y <= box[k][1][1]):
                continue
            off, along, heading = _project(x, y, v)
            turn = abs((heading - home[2] + 180) % 360 - 180)
            if off <= SHARED_M and turn <= SHARED_DEGREES:
                out[k].append((stop, along, off))
    for rows in out.values():
        rows.sort(key=lambda r: r[1])
    return out, lost
