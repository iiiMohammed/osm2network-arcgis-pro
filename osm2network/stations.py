"""Metro, train, tram and bus stations in an OSM file, as points that a route can end at.

People reach a station through its entrances. A station node often lies on the platform,
possibly underground, so the OSM wiki asks for entrances "so routers won't bring people to an
overground location of an underground station"
(https://wiki.openstreetmap.org/wiki/Metro_Mapping). A station with mapped entrances is
therefore reached at the entrances, and one without them at its own point.

Tags read:
- railway=station and railway=halt, as a node or an area; station=* gives the type and a station
  without it is a train station (https://wiki.openstreetmap.org/wiki/Tag:railway%3Dstation)
- railway=subway_entrance and railway=train_station_entrance
- railway=tram_stop, highway=bus_stop and amenity=bus_station

No ArcGIS dependency, so it can be tested anywhere.
"""
import numpy as np

from .edges import _reader, haversine

__all__ = ["Place", "TYPES", "FIELDS", "read_stations", "facilities_needed", "nearest_per_station"]

TYPES = ("Metro", "Train", "Light rail and tram", "Bus")
METRO, TRAIN, LIGHT, BUS = TYPES
# https://wiki.openstreetmap.org/wiki/Key:station
_STATION = {"subway": METRO, "train": TRAIN, "light_rail": LIGHT, "monorail": LIGHT, "tram": LIGHT, "funicular": LIGHT}
_ENTRANCE = {"subway_entrance": (METRO, LIGHT), "train_station_entrance": (TRAIN, LIGHT)}
# An entrance outside every stop_area relation belongs to the nearest station within this
# distance, as in the metro validator that the OSM wiki links to (MAX_DISTANCE_TO_ENTRANCES,
# https://github.com/mapsme/subways/blob/master/subway_structure.py).
MAX_ENTRANCE_M = 300.0
# A metro station outside every stop_area relation is a part of a station that has one within this
# distance. In Riyadh (OSM of 2026-12-20) many entrance buildings are tagged railway=station:
# all lie within 200 m of the real station, and two real stations are at least 450 m apart.
MAX_PART_M = 200.0
_CLOSED = ("disused", "abandoned")

# (name, arcpy field type, length, alias)
FIELDS = [
    ("osm_type", "TEXT", 8, "OSM element (node or way)"),
    ("osm_id", "DOUBLE", None, "OSM id"),
    ("kind", "TEXT", 16, "Kind (station, entrance or stop)"),
    ("types", "TEXT", 64, "Types (Metro, Train, Light rail and tram, Bus)"),
    ("access_pt", "SHORT", None, "Routes end here"),
    ("station", "TEXT", 32, "Station key (OSM element and id)"),
    ("name", "TEXT", 255, "Station name"),
    ("name_ar", "TEXT", 255, "Station name (Arabic)"),
    ("name_en", "TEXT", 255, "Station name (English)"),
    ("ref", "TEXT", 64, "Reference of the station, entrance or stop"),
    ("link", "TEXT", 16, "How the entrance was linked (stop_area or distance)"),
    ("station_m", "DOUBLE", None, "Distance from the entrance to the station (m)"),
    ("wheelchair", "TEXT", 16, "Wheelchair access"),
    ("network", "TEXT", 255, "Network"),
    ("operator", "TEXT", 255, "Operator"),
]
FIELD_NAMES = [f[0] for f in FIELDS]


class Place(object):
    """A station, an entrance or a stop. Entrances take the name of their station."""
    __slots__ = ("osm_type", "osm_id", "lon", "lat", "kind", "types", "tags", "owner", "link", "station_m", "access_pt")

    def __init__(self, osm_type, osm_id, lon, lat, kind, types, tags):
        self.osm_type, self.osm_id, self.lon, self.lat = osm_type, osm_id, lon, lat
        self.kind, self.types, self.tags = kind, types, tags
        self.owner = self.link = self.station_m = None
        self.access_pt = True

    @property
    def key(self):
        """Identifies the station: the same for all entrances of one station."""
        p = self.owner or self
        return "%s/%d" % (p.osm_type, p.osm_id)

    @property
    def values(self):
        """Attribute values in FIELD_NAMES order."""
        named = (self.owner or self).tags
        out = [self.osm_type, float(self.osm_id), self.kind, "; ".join(self.types), int(self.access_pt), self.key,
               named.get("name"), named.get("name:ar"), named.get("name:en"), self.tags.get("ref"), self.link,
               self.station_m, self.tags.get("wheelchair"), named.get("network"), named.get("operator")]
        return tuple(v[:size] if isinstance(v, str) and size else v
                     for v, (_, _, size, _) in zip(out, FIELDS))


def _classify(tags):
    """(kind, types) of an OSM element, or None when it is not a station, entrance or stop."""
    if any(tags.get(k) == "yes" for k in _CLOSED):
        return None
    railway = tags.get("railway")
    if railway in ("station", "halt"):
        found = {_STATION.get(v.strip()) for v in tags.get("station", "").split(";")}
        if not found - {None}:  # Riyadh has metro stations with station=subway and train=yes
            found |= {t for k, t in _STATION.items() if tags.get(k) == "yes"}
        if tags.get("bus") == "yes" or tags.get("amenity") == "bus_station":
            found.add(BUS)
        if not found - {None, BUS}:
            found.add(TRAIN)
        return "station", tuple(t for t in TYPES if t in found)
    if railway in _ENTRANCE:
        return None if tags.get("entrance") == "exit" else ("entrance", _ENTRANCE[railway][:1])
    if railway == "tram_stop":
        return "stop", (LIGHT,)
    if tags.get("amenity") == "bus_station":
        return "station", (BUS,)
    if tags.get("highway") == "bus_stop":
        return "stop", (BUS,)
    return None


def _center(ring):
    """Centroid of a closed ring, or the mean of its points when it has no area."""
    p = np.asarray(ring, float)
    base = p[0]
    q = p - base  # small numbers: the area of a building in degrees is about 1e-7
    x, y = q[:, 0], q[:, 1]
    c = x[:-1] * y[1:] - x[1:] * y[:-1]
    if (ring[0] != ring[-1]) or abs(c.sum()) < 1e-14:
        return tuple(p.mean(axis=0))
    return tuple(base + ((q[:-1] + q[1:]) * c[:, None]).sum(axis=0) / (3 * c.sum()))


def _inside(lon, lat, ring):
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _read_places(path, rd):
    """(places from nodes, [(place, ring)] from ways)."""
    def keep(tags):
        return _classify(tags) is not None

    nodes = [Place("node", nid, lon, lat, *_classify(tags), tags)
             for nid, lon, lat, tags in rd.read_tagged_nodes(path, keep)]
    ways = [w for w in rd.read_ways(path, keep) if w[2] and _classify(w[1])[0] != "entrance"]
    wanted = {r for _, _, refs in ways for r in refs}
    at = {}
    if wanted:
        for ids, lons, lats in rd.read_nodes(path, wanted):
            at.update(zip(ids, zip(lons, lats)))
    areas = []
    for wid, tags, refs in ways:
        ring = [at[r] for r in refs if r in at]
        if ring:
            areas.append((Place("way", wid, *_center(ring), *_classify(tags), tags), ring))
    return nodes, areas


def _drop_repeated(nodes, areas):
    """Leave out station areas that hold a station node; the node gets the tags it lacks.

    The wiki asks to map a station as a node or as an area, not both, but both are common.
    """
    kept = []
    for place, ring in areas:
        twins = [n for n in nodes if n.kind == place.kind == "station"
                 and (n.types == (BUS,)) == (place.types == (BUS,)) and _inside(n.lon, n.lat, ring)]
        for n in twins:
            for k in ("name", "name:ar", "name:en", "network", "operator", "wheelchair"):
                if k in place.tags:
                    n.tags.setdefault(k, place.tags[k])
        if not twins:
            kept.append(place)
    return kept


def _drop_parts(stations, relations):
    """Leave out metro stations that are only a part, such as an entrance building, of another one.

    A metro station's stop_area relation has "one and only one" station object
    (https://wiki.openstreetmap.org/wiki/Metro_Mapping), and entrances are mapped apart from it. So
    another metro station object right beside it, outside every relation, is taken as a part of it.
    """
    members = {m[:2] for _, _, found in relations for m in found}
    metro = [s for s in stations if METRO in s.types]
    whole = [s for s in metro if (s.osm_type, s.osm_id) in members]
    parts = {s.key for s in metro if (s.osm_type, s.osm_id) not in members and any(
        abs(w.lat - s.lat) < 0.01 and haversine(s.lon, s.lat, w.lon, w.lat) <= MAX_PART_M for w in whole)}
    return [s for s in stations if s.key not in parts]


def _link_entrances(entrances, stations, relations):
    """Give each entrance its station: from a stop_area relation, or else the nearest one.

    Returns the entrances that people can use to enter.
    """
    station_at = {(s.osm_type, s.osm_id): s for s in stations if s.types != (BUS,)}
    related, exit_only = {}, set()
    for _, _, members in relations:
        found = [station_at[m[:2]] for m in members if m[:2] in station_at]
        for kind, ref, role in members:
            if kind == "node" and role == "exit_only":
                exit_only.add(ref)
            elif kind == "node" and found:
                related.setdefault(ref, []).extend(found)
    out = []
    for e in entrances:
        if e.osm_id in exit_only and e.osm_id not in related:
            continue
        choices, link, limit = related.get(e.osm_id), "stop_area", None
        if not choices:
            fits = _ENTRANCE[e.tags["railway"]]
            choices = [s for s in station_at.values() if set(fits) & set(s.types) and abs(s.lat - e.lat) < 0.01]
            link, limit = "distance", MAX_ENTRANCE_M
        near = min(((haversine(e.lon, e.lat, s.lon, s.lat), s.key, s) for s in choices), default=None)
        if near and (limit is None or near[0] <= limit):
            e.station_m, e.owner, e.link, e.types = round(near[0], 1), near[2], link, near[2].types
        out.append(e)
    for e in out:
        if e.owner:
            e.owner.access_pt = False
    return out


def read_places(path, rd, log=lambda *_: None):
    """(places, stations, stop_area relations): every place in the file and the stations that count."""
    nodes, areas = _read_places(path, rd)
    places = nodes + _drop_repeated(nodes, areas)
    relations = ()
    if any(p.kind == "entrance" or p.kind == "station" and p.types != (BUS,) for p in places):
        relations = list(rd.read_relations(path, lambda t: t.get("public_transport") == "stop_area"))
    stations = _drop_parts([p for p in places if p.kind == "station"], relations)
    parts = sum(p.kind == "station" for p in places) - len(stations)
    if parts:
        log("%d metro stations outside every stop_area relation are parts of a station within %d m and are "
            "left out" % (parts, MAX_PART_M))
    return places, stations, relations


def read_stations(path, types=TYPES, log=print):
    """Read the stations, entrances and stops of the given types. Returns a list of Place."""
    unknown = set(types) - set(TYPES)
    if unknown:
        raise ValueError("Unknown station type: " + ", ".join(sorted(unknown)))
    places, whole, relations = read_places(path, _reader(path), log)
    entrances = [p for p in places if p.kind == "entrance"]
    others = whole + [p for p in places if p.kind == "stop"]
    entrances = _link_entrances(entrances, whole, relations)
    found = [p for p in others + entrances if set(p.types) & set(types)]
    for t in types:
        mine = [p for p in found if t in p.types]
        log("%s: %d stations, %d entrances, %d stops" % ((t,) + tuple(
            sum(p.kind == k for p in mine) for k in ("station", "entrance", "stop"))))
    loose = sum(p.kind == "entrance" and p.owner is None for p in found)
    if loose:
        log("%d entrances have no station within %d m in this file; they keep their own reference and no "
            "station name" % (loose, MAX_ENTRANCE_M))
    return found


def facilities_needed(keys, count):
    """How many access points to ask for so that they always include `count` different stations.

    keys has the station key of every access point. The nearest access points may all belong to
    the count - 1 stations with the most entrances; one more is then a new station.
    """
    sizes = {}
    for k in keys:
        sizes[k] = sizes.get(k, 0) + 1
    if not sizes:
        return 0
    return min(len(keys), sum(sorted(sizes.values(), reverse=True)[:count - 1]) + 1)


def nearest_per_station(minutes, station_of, count):
    """[(minutes, point)] of the best point of the `count` nearest stations, nearest first.

    minutes: {point: travel time}. station_of: {point: station key}.
    """
    out, seen = [], set()
    for t, p in sorted((t, p) for p, t in minutes.items()):
        if station_of[p] not in seen and len(out) < count:
            seen.add(station_of[p])
            out.append((t, p))
    return out
