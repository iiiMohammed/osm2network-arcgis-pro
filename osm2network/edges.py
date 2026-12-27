"""Turn OSM ways into routable network edges.

An ArcGIS network dataset with end-point connectivity needs every street split
wherever it meets another street. This module reads the ways, splits them at
every shared node, and computes per-mode travel times, without any ArcGIS
dependency (numpy only), so it can be tested anywhere.
"""
import itertools
import math
import os

import numpy as np

from . import density, levels, osmxml, pbf, rules
from . import restrictions as R

__all__ = ["Edge", "Barrier", "Turn", "read_osm", "read_extras", "build_edges", "build_turns",
           "assign_levels", "keep_largest_components", "close_unreached_points",
           "FIELDS", "BARRIER_FIELDS", "TURN_FIELDS", "MAX_TURN_EDGES"]

# (name, arcpy field type, length, alias)
_ACCESS_FIELDS = [
    ("car_access", "TEXT", 255, "Tagged car access"),
    ("foot_access", "TEXT", 255, "Tagged walking access"),
    ("bike_access", "TEXT", 255, "Tagged bicycle access"),
]
ROUTING_FIELDS = [
    ("f_elev", "LONG", None, "From connectivity level"),
    ("t_elev", "LONG", None, "To connectivity level"),
    *_ACCESS_FIELDS,
    ("ft_delay", "DOUBLE", None, "Control delay along the line (s)"),
    ("tf_delay", "DOUBLE", None, "Control delay against the line (s)"),
    ("osm_layer", "TEXT", 255, "OSM layer"),
    ("osm_bridge", "TEXT", 255, "OSM bridge"),
    ("osm_tunnel", "TEXT", 255, "OSM tunnel"),
    ("crossing_min", "DOUBLE", None, "Ferry crossing time on this edge (min)"),
    ("wait_min", "DOUBLE", None, "Ferry wait (min, null if unknown)"),
    ("crossing_src", "TEXT", 8, "Source of ferry crossing time"),
    ("interval_min", "DOUBLE", None, "Ferry service interval (min)"),
    ("ar_source", "TEXT", 8, "Source tag for Arabic directions"),
    ("en_source", "TEXT", 8, "Source tag for English directions"),
    ("from_node", "TEXT", 20, "First OSM node id"),
    ("to_node", "TEXT", 20, "Last OSM node id"),
    ("way_pos", "LONG", None, "Start vertex in way (zero-based)"),
]
FIELDS = [
    ("osm_id", "DOUBLE", None, "OSM way id"),
    ("highway", "TEXT", 32, "Highway class"),
    ("name", "TEXT", 255, "Name"),
    ("ref", "TEXT", 64, "Road number"),
    ("oneway", "TEXT", 2, "Car direction (FT/TF/B)"),
    ("bike_oneway", "TEXT", 2, "Bicycle direction (FT/TF/B)"),
    ("maxspeed_kph", "DOUBLE", None, "Max speed (km/h)"),
    ("car_kph", "DOUBLE", None, "Car speed used (km/h)"),
    ("car_ok", "SHORT", None, "Car allowed"),
    ("foot_ok", "SHORT", None, "Walking allowed"),
    ("bike_ok", "SHORT", None, "Cycling allowed"),
    ("car_prv", "SHORT", None, "Private for cars (avoided)"),
    ("foot_prv", "SHORT", None, "Private for walking (avoided)"),
    ("bike_prv", "SHORT", None, "Private for cycling (avoided)"),
    ("length_m", "DOUBLE", None, "Length (m)"),
    ("car_min", "DOUBLE", None, "Car time (min)"),
    ("walk_min", "DOUBLE", None, "Walk time (min)"),
    ("bike_min", "DOUBLE", None, "Bike time (min)"),
    ("roundabout", "SHORT", None, "Roundabout"),
    ("unpaved", "SHORT", None, "Unpaved"),
    ("toll", "SHORT", None, "Toll road"),
    ("limited", "SHORT", None, "Limited access road"),
    ("name_ar", "TEXT", 255, "Name (Arabic)"),
    ("name_en", "TEXT", 255, "Name (English)"),
    ("lang_ar", "TEXT", 8, "Language of name_ar"),
    ("lang_en", "TEXT", 8, "Language of name_en"),
] + ROUTING_FIELDS
FIELD_NAMES = [f[0] for f in FIELDS]
# fields added after v0.1.0; Update OSM Network Dataset works without them
NEWER_FIELDS = ("car_prv", "foot_prv", "bike_prv", "roundabout", "unpaved", "toll", "limited",
                "name_ar", "name_en", "lang_ar", "lang_en") + tuple(f[0] for f in ROUTING_FIELDS)


class Edge(object):
    __slots__ = ("coords", "values", "ends", "area")

    def __init__(self, coords, values, ends=None):
        self.coords = coords      # [(lon, lat), ...] in WGS84
        self.values = values      # tuple in FIELD_NAMES order
        self.ends = ends          # (first OSM node id, last OSM node id)
        self.area = "rural"       # for the car speed: "rural" or "urban", see build_edges


def _reader(path):
    ext = os.path.basename(path).lower()
    if ext.endswith(".pbf"):
        return pbf
    if ext.endswith(".osm") or ext.endswith(".xml"):
        return osmxml
    raise ValueError("unsupported input (use .osm.pbf or .osm): " + path)


def haversine(lon1, lat1, lon2, lat2):
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))



def read_osm(path, log=print, extra_tags=()):
    """Read routable ways and their node coordinates.

    Returns (ways, node_ids, lons, lats): ways is a list of (id, tags, refs);
    node arrays are sorted by id. Only the keys in rules.TAGS are kept, plus
    any extra_tags (the data-quality report uses name:ar, name:en and lanes).
    """
    rd = _reader(path)
    keep = tuple(rules.TAGS) + tuple(k for k in extra_tags if k not in rules.TAGS)
    ways = []
    for wid, tags, refs in rd.read_ways(path, rules.is_routable):
        ways.append((wid, {k: tags[k] for k in keep if k in tags}, refs))
    log("routable ways: %d" % len(ways))
    if not ways:
        return ways, np.empty(0, np.int64), np.empty(0), np.empty(0)
    needed = np.unique(np.fromiter((r for _, _, refs in ways for r in refs), dtype=np.int64))
    ids_l, lon_l, lat_l = [], [], []
    for ids, lons, lats in rd.read_nodes(path):
        a = np.asarray(ids, dtype=np.int64)
        # membership by binary search in the sorted ids: np.isin rebuilds its
        # lookup of `needed` on every block, which took most of the read time
        pos = np.searchsorted(needed, a)
        pos[pos >= len(needed)] = 0
        m = needed[pos] == a
        if m.any():
            ids_l.append(a[m])
            lon_l.append(np.asarray(lons)[m])
            lat_l.append(np.asarray(lats)[m])
    if ids_l:
        ids = np.concatenate(ids_l)
        order = np.argsort(ids, kind="stable")
        ids, lons, lats = ids[order], np.concatenate(lon_l)[order], np.concatenate(lat_l)[order]
    else:
        ids, lons, lats = np.empty(0, np.int64), np.empty(0), np.empty(0)
    log("nodes: %d needed, %d found" % (len(needed), len(ids)))
    return ways, ids, lons, lats


def build_edges(ways, ids, lons, lats, min_length=0.001, split_at=(), profile=rules.DEFAULT_PROFILE,
                urban_density=rules.URBAN_DENSITY_DEFAULT, *, barriers=()):
    """Yield Edge objects, split at shared nodes (and at split_at node ids), with per-mode times.

    The car speed of an edge depends on the area class of its first node (rules.area), as
    Valhalla uses the density of the node an edge leaves: with urban_density, a way without
    maxspeed gets the urban speed (rules.URBAN_FACTORS) in urban areas. Only the Generic
    profile uses it.
    A ferry carries every allowed mode at the same speed for the full crossing.
    Pass barriers to split at their nodes, apportion control delays on the
    approaching edges and set the corresponding residual junction costs.
    min_length is the default XY tolerance of a geodatabase (1 mm). One step of an OSM
    longitude (1e-7 degrees) is under 1 cm away from the equator, and dropping such an
    edge would cut the road.
    """
    use_density = urban_density and rules.uses_density(profile) and len(ids)
    rel = density.relative_density(ways, ids, lons, lats) if use_density else None
    areas = [rules.area(d) for d in range(density.MAX_RELATIVE + 1)]
    # how often each node is used: ends count twice so ways always split there
    all_refs = []
    for _, _, refs in ways:
        if len(refs) < 2:
            continue
        all_refs.extend(refs)
        all_refs.append(refs[0])
        all_refs.append(refs[-1])
    barriers = tuple(barriers)
    ft, tf = _control_costs(ways, barriers, profile)
    for r in itertools.chain(split_at, (b.node for b in barriers)):
        all_refs.extend((r, r))
    uniq, counts = np.unique(np.asarray(all_refs, dtype=np.int64), return_counts=True)

    def lookup(refs):
        r = np.asarray(refs, dtype=np.int64)
        pos = np.searchsorted(ids, r)
        pos[pos >= len(ids)] = 0
        found = ids[pos] == r if len(ids) else np.zeros(len(r), bool)
        cpos = np.searchsorted(uniq, r)
        return pos, found, counts[cpos]

    for wid, tags, refs in ways:
        if len(refs) < 2:
            continue
        pos, found, cnt = lookup(refs)
        ferry = rules.is_ferry(tags)
        if ferry and not found.all():
            # A clipped crossing has neither a reliable length nor a full duration.
            continue
        parts = _segments(refs, pos, found, cnt, lons, lats, min_length)
        classes = rules.access_values(tags)
        (car, foot, bike), prv = rules.access(tags, classes)
        speeds = None
        source = interval = None
        if ferry:
            ms = None
            kph = rules.FERRY_SPEED
            duration = rules.duration_minutes(tags.get("duration"))
            source = "duration" if duration is not None else "speed"
            interval = rules.duration_minutes(tags.get("interval"))
            if duration is not None:
                # Buffer only this crossing. Allocate its duration by the length
                # of each emitted part, including splits at controls and terminals.
                parts = list(parts)
                kph = sum(length for _, _, _, length in parts) * 0.06 / duration
        else:
            kph = rules.car_speed(tags, profile) if car else 0
            ms = rules.maxspeed(tags)
            if rel is not None and car and ms is None and tags["highway"] in rules.URBAN_FACTORS:
                speeds = {"rural": kph, "urban": rules.car_speed(tags, profile, area="urban")}
        ow = rules.oneway(tags)
        bow = rules.oneway(tags, for_bike=True)
        names = rules.name_sources(tags)
        for seg, ends, start, length in parts:
            area = areas[rel[pos[start]]] if rel is not None else "rural"
            speed = speeds[area] if speeds else kph
            along = ft.get(ends[1], 0.0) if car and not ferry and ow != "TF" else 0.0
            against = tf.get(ends[0], 0.0) if car and not ferry and ow != "FT" else 0.0
            edge = _edge(seg, ends, length, wid, tags, car, foot, bike, speed, ms, ow, bow, prv, ferry,
                         classes, along, against, source, interval, names, start)
            edge.area = area
            yield edge


def _segments(refs, pos, found, cnt, lons, lats, min_length):
    """Split at junctions and gaps. Retain the first node index for road density."""
    seg = []
    length = 0.0
    for i in range(len(refs)):
        if found[i]:
            point = (float(lons[pos[i]]), float(lats[pos[i]]))
            if not seg:
                start = i
            else:
                length += haversine(*seg[-1], *point)
            seg.append(point)
            if cnt[i] < 2:
                continue
        if len(seg) >= 2 and length >= min_length and length > 0:
            end = i if found[i] else i - 1
            yield seg, (int(refs[start]), int(refs[end])), start, length
        # The split point starts the next edge. A gap breaks the way.
        seg = seg[-1:] if found[i] else []
        start = i
        length = 0.0


def _edge(seg, ends, length, wid, tags, car, foot, bike, kph, ms, ow, bow, prv, ferry,
          classes, along, against, source, interval, names, start):
    # Keep tiny fractions of a crossing positive and avoid cumulative rounding.
    crossing = length * 0.06 / kph if ferry else None

    def minutes(speed):
        if ferry:
            return crossing
        return round(length / 1000.0 / speed * 60.0, 6)

    name_ar, name_en = tags.get(names[0]), tags.get(names[1])
    values = (
        float(wid), "ferry" if ferry else tags.get("highway"), tags.get("name"), tags.get("ref"), ow, bow, ms,
        float(kph) if car else None,
        int(bool(car)), int(bool(foot)), int(bool(bike)),
        int(bool(prv[0])), int(bool(prv[1])), int(bool(prv[2])),
        round(length, 3),
        minutes(kph) if car and kph else None,
        minutes(rules.WALK_SPEED) if foot else None,
        minutes(bike) if bike else None,
        int(not ferry and rules.is_roundabout(tags)), int(not ferry and rules.unpaved(tags)), int(rules.is_toll(tags)),
        int(not ferry and rules.is_limited_access(tags)),
        name_ar, name_en, "ar" if name_ar else None, "en" if name_en else None,
        0, 0, *classes, along, against, tags.get("layer"), tags.get("bridge"), tags.get("tunnel"),
        crossing, None, source, interval, *names, str(ends[0]), str(ends[1]), start,
    )
    return Edge(seg, values, ends)


# mode -> (allowed field, direction field or None, time field)
_MODE_COLUMNS = {
    "car": ("car_ok", "oneway", "car_min"),
    "foot": ("foot_ok", None, "walk_min"),
    "bike": ("bike_ok", "bike_oneway", "bike_min"),
}


def _strong_components(adj, nodes):
    """Strongly connected components of a directed graph (iterative Tarjan).

    adj maps node -> list of successor nodes. Returns a dict node -> component id.
    """
    index, low, comp = {}, {}, {}
    on_stack, stack = set(), []
    counter = 0
    n_comp = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on_stack.add(v)
            succ = adj.get(v, ())
            recurse = False
            while i < len(succ):
                w = succ[i]
                i += 1
                if w not in index:
                    work.append((v, i))
                    work.append((w, 0))
                    recurse = True
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            if recurse:
                continue
            if low[v] == index[v]:
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp[w] = n_comp
                    if w == v:
                        break
                n_comp += 1
            if work:
                u = work[-1][0]
                low[u] = min(low[u], low[v])
    return comp


def _scc_labels(n, src, dst):
    """Strong component label of each of n graph nodes, for arcs src[i] -> dst[i].

    Uses scipy when it is installed (ArcGIS Pro ships it), else the pure-Python
    Tarjan above. Labels are numbers; only equality between them matters.
    """
    try:
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import connected_components
    except ImportError:
        adj = {k: [] for k in range(n)}
        for a, b in zip(src.tolist(), dst.tolist()):
            adj[a].append(b)
        comp = _strong_components(adj, range(n))
        return np.fromiter((comp[k] for k in range(n)), dtype=np.int64, count=n)
    graph = csr_matrix((np.ones(len(src), dtype=np.int8), (src, dst)), shape=(n, n))
    return connected_components(graph, directed=True, connection="strong")[1]


def _mode_components(edges, mode, barriers):
    """Return eligible edges, main-component mask, edge-bearing SCC count and closed nodes.

    Keep the mask empty of matches for a purely acyclic network. The importer's
    historical behavior is to leave all edges open in that case.
    """
    ok_f, dir_f, _ = _MODE_COLUMNS[mode]
    ok_i = FIELD_NAMES.index(ok_f)
    dir_i = FIELD_NAMES.index(dir_f) if dir_f else None
    bidx = {n: k for k, (n, _, _, _) in enumerate(BARRIER_FIELDS)}
    closed_nodes = {b.node for b in barriers if not b.values[bidx[ok_f]]}
    used = [e for e in edges if e.values[ok_i] and e.ends is not None]
    if not used:
        return used, np.zeros(0, dtype=bool), 0, closed_nodes
    # graph node keys: the OSM node id, or a key of its own per edge end at
    # a closed barrier node (the barrier cuts the graph there)
    keys = {}
    ea = np.empty(len(used), dtype=np.int64)
    eb = np.empty(len(used), dtype=np.int64)
    fwd = np.empty(len(used), dtype=bool)
    bwd = np.empty(len(used), dtype=bool)
    for k, e in enumerate(used):
        a, b = ((n, k) if n in closed_nodes else n for n in e.ends)
        ea[k] = keys.setdefault(a, len(keys))
        eb[k] = keys.setdefault(b, len(keys))
        d = e.values[dir_i] if dir_i is not None else "B"
        fwd[k] = d in ("FT", "B")
        bwd[k] = d in ("TF", "B")
    src = np.concatenate([ea[fwd], eb[bwd]])
    dst = np.concatenate([eb[fwd], ea[bwd]])
    label = _scc_labels(len(keys), src, dst)
    la, lb = label[ea], label[eb]
    inside = la == lb
    if not inside.any():
        return used, inside, 0, closed_nodes
    sizes = np.bincount(la[inside])
    best = np.flatnonzero(sizes == sizes.max())
    # on a tie, the component met first in edge order wins
    main = la[inside][np.isin(la[inside], best)][0]
    return used, (la == main) & (lb == main), int(np.count_nonzero(sizes)), closed_nodes


def keep_largest_components(edges, log=print, barriers=()):
    """Close each mode on every edge outside that mode's largest component.

    A route can only be solved between two points that reach each other. OSM
    extracts are clipped at their boundary and contain private or isolated
    pieces (garages, ramps cut by the clip), which leave one-way traps and
    islands. For each mode this keeps the largest strongly connected component
    (direction aware for cars and bicycles) and marks every other edge as not
    allowed for that mode. Edges stay in the data. Returns the edge list.

    Barriers (Barrier objects) closed to a mode cut that mode's graph at their
    node, so a compound behind a locked gate is not counted as reachable.
    """
    edges = list(edges)
    for mode, (ok_f, _, time_f) in _MODE_COLUMNS.items():
        used, main, count, _ = _mode_components(edges, mode, barriers)
        if count == 0:
            continue
        ok_i, time_i = FIELD_NAMES.index(ok_f), FIELD_NAMES.index(time_f)
        out = np.flatnonzero(~main)
        for k in out.tolist():
            e = used[k]
            v = list(e.values)
            v[ok_i] = 0
            v[time_i] = None
            e.values = tuple(v)
        log("%s: kept %d edges in the largest connected network, closed %d outside it"
            % (mode, len(used) - len(out), len(out)))
    return edges


def close_unreached_points(edges, barriers):
    """Close each barrier point to the modes that no edge at the point allows.

    Network Analyst can locate a stop on a junction unless the travel mode restricts it
    (https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/locating-analysis-inputs.html).
    A crossing or gate on a footpath would then hold a driving stop that no road reaches.
    Call it after keep_largest_components. Returns the number of points changed per mode.
    """
    bidx = {n: k for k, (n, _, _, _) in enumerate(BARRIER_FIELDS)}
    changed = {}
    for mode, (ok_f, _, _) in _MODE_COLUMNS.items():
        ok_i, open_i = FIELD_NAMES.index(ok_f), bidx[ok_f]
        reached = {n for e in edges if e.values[ok_i] for n in e.ends or ()}
        out = [b for b in barriers if b.values[open_i] and b.node not in reached]
        for b in out:
            b.values = b.values[:open_i] + (0,) + b.values[open_i + 1:]
        changed[mode] = len(out)
    return changed


# ---------------------------------------------------------------------------
# Barriers and turn restrictions
# ---------------------------------------------------------------------------

CONTROL_FIELDS = [
    *_ACCESS_FIELDS,
    ("control_dir", "TEXT", 255, "OSM control direction"),
    ("control_state", "TEXT", 16, "Control delay assignment"),
    ("junction_s", "DOUBLE", None, "Residual junction delay (s)"),
    ("elevation", "LONG", None, "Junction connectivity level"),
]
BARRIER_FIELDS = [
    ("osm_id", "DOUBLE", None, "OSM node id"),
    ("barrier", "TEXT", 32, "Barrier type"),
    ("osm_access", "TEXT", 32, "OSM access"),
    ("car_ok", "SHORT", None, "Car may pass"),
    ("foot_ok", "SHORT", None, "Walking may pass"),
    ("bike_ok", "SHORT", None, "Cycling may pass"),
    ("control", "TEXT", 32, "Traffic control (signals, stop, give way, crossing)"),
    ("car_prv", "SHORT", None, "Private for cars (avoided)"),
    ("foot_prv", "SHORT", None, "Private for walking (avoided)"),
    ("bike_prv", "SHORT", None, "Private for cycling (avoided)"),
    ("delay_s", "DOUBLE", None, "Car delay (s)"),
] + CONTROL_FIELDS
NEWER_BARRIER_FIELDS = ("control", "car_prv", "foot_prv", "bike_prv", "delay_s") + tuple(f[0] for f in CONTROL_FIELDS)
TURN_FIELDS = [
    ("osm_id", "DOUBLE", None, "OSM relation id"),
    ("restriction", "TEXT", 32, "OSM restriction"),
    ("car_r", "SHORT", None, "Restricted for cars"),
    ("bike_r", "SHORT", None, "Restricted for cycling"),
]


class Barrier(object):
    __slots__ = ("node", "lon", "lat", "values")

    def __init__(self, node, lon, lat, values):
        self.node, self.lon, self.lat, self.values = node, lon, lat, values


def assign_levels(edges, barriers=()):
    """Assign logical endpoint and junction elevations in place and return an audit."""
    return levels.assign(edges, barriers, FIELD_NAMES, [f[0] for f in BARRIER_FIELDS])


def _barrier(nid, lon, lat, tags, profile, kind=None):
    (car, foot, bike), prv = rules.barrier_access(tags)
    delay = rules.node_delays(tags, profile)
    control = kind or rules.control(tags)
    if kind:
        delay = float(rules.NODE_DELAYS[profile][kind])
    values = (float(nid), tags.get("barrier"), tags.get("access"), int(car), int(foot), int(bike), control,
              int(prv[0]), int(prv[1]), int(prv[2]), float(delay),
              *rules.access_values(tags), rules.control_direction(tags), "junction", float(delay), 0)
    return Barrier(nid, lon, lat, values)


_SIGNALS = ("traffic_signals", "inferred_signals")


def _signal_nodes(barriers):
    i = [f[0] for f in BARRIER_FIELDS].index("control")
    return [b for b in barriers if b.values[i] in _SIGNALS]


def _near(points, radius_m):
    """Map each point index to the indexes of other points within radius_m (grid lookup)."""
    cell = radius_m / 111000.0
    grid = {}
    for k, (lon, lat) in enumerate(points):
        grid.setdefault((int(lon // cell), int(lat // cell)), []).append(k)
    out = {}
    for k, (lon, lat) in enumerate(points):
        cx, cy = int(lon // cell), int(lat // cell)
        out[k] = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in grid.get((cx + dx, cy + dy), ())
                  if j != k and haversine(lon, lat, *points[j]) <= radius_m]
    return out


def _halve_clustered_signals(barriers):
    """Keep the historical delay_s calculation for networks refreshed with an older template."""
    sig = _signal_nodes(barriers)
    near = _near([(b.lon, b.lat) for b in sig], rules.SIGNAL_CLUSTER_M)
    d_i = [f[0] for f in BARRIER_FIELDS].index("delay_s")
    for k, b in enumerate(sig):
        if near[k]:
            v = list(b.values)
            v[d_i] = v[d_i] / 2.0
            b.values = tuple(v)


def _road_chains(ways):
    """Follow each car road through the nodes where its way is split.

    Yields lists of (tags, refs, reverse) in travel order. Two ways continue
    each other when they are the only ends at a node, or the only two there
    with the same name (else ref, else class), and a car can pass from one to
    the other. Anything less certain is not joined.
    """
    roads, ends = [], {}
    for _, tags, refs in ways:
        if len(refs) < 2 or rules.is_ferry(tags) or not rules.modes(tags)[0]:
            continue
        k = len(roads)
        roads.append((tags, refs))
        if refs[0] != refs[-1]:
            ends.setdefault(refs[0], []).append((k, 0))
            ends.setdefault(refs[-1], []).append((k, 1))

    def passable(a, b):
        """A car can arrive at the shared node on end a and leave on end b."""
        return (rules.oneway(roads[a[0]][0]) != ("FT", "TF")[a[1]]
                and rules.oneway(roads[b[0]][0]) != ("TF", "FT")[b[1]])

    links = {}
    for meeting in ends.values():
        pairs = [meeting]
        if len(meeting) > 2:
            named = {}
            for end in meeting:
                tags = roads[end[0]][0]
                named.setdefault(tags.get("name") or tags.get("ref") or tags.get("highway"), []).append(end)
            pairs = named.values()
        for pair in pairs:
            if len(pair) == 2 and (passable(*pair) or passable(*pair[::-1])):
                links[pair[0]], links[pair[1]] = pair[1], pair[0]

    used = set()

    def follow(k, entry):
        chain = []
        while k not in used:
            used.add(k)
            chain.append((*roads[k], entry == 1))
            k, entry = links.get((k, 1 - entry), (k, entry))
        return chain

    for k in range(len(roads)):
        for entry in (0, 1):
            if k not in used and (k, entry) not in links:
                yield follow(k, entry)
    for k in range(len(roads)):  # what is left are closed rings
        if k not in used:
            yield follow(k, 0)


def _signal_shares(groups):
    """Charge each direction through a group of close signals for one signal.

    A group maps each node to the direction it applies to along the road, or
    None for a junction charge, which both directions pay. A junction can be
    in the group of each road that crosses there and takes its smallest share.
    Directional signals then cover only what the junctions leave unpaid.
    """
    shares = {}
    for group in groups:
        junctions = [n for n, reverse in group.items() if reverse is None]
        for node in junctions:
            shares[node] = min(shares.get(node, 1.0), 1.0 / len(junctions))
    for group in groups:
        unpaid = max(0.0, 1.0 - sum(shares[n] for n, reverse in group.items() if reverse is None))
        for reverse in (False, True):
            nodes = [n for n, r in group.items() if r is reverse]
            for node in nodes:
                shares[node] = unpaid / len(nodes)
    return shares


def _control_costs(ways, barriers, profile):
    """Move only unambiguous directional car delays to the arriving edges.

    https://wiki.openstreetmap.org/wiki/Key:traffic_signals:direction
    A shared node may belong to multiple ways drawn in different directions.
    Keep a single junction charge and flag that case instead of guessing.
    """
    along, against = {}, {}
    if not barriers:
        return along, against
    idx = {f[0]: i for i, f in enumerate(BARRIER_FIELDS)}
    ci, di = idx["control"], idx["control_dir"]
    controls = {b.node: b for b in barriers if b.values[ci]}
    if not controls:
        return along, against
    signals = _SIGNALS + ("crossing_signals",)
    owners, arrivals, runs = {}, set(), []
    for chain in _road_chains(ways):
        run = []  # (signal node, way drawn against the chain), in travel order
        previous = None
        for tags, refs, reverse in chain:
            ow = rules.oneway(tags)
            last = len(refs) - 1
            hits = [(i, n) for i, n in enumerate(refs) if n in controls]
            for i, node in reversed(hits) if reverse else hits:
                # A node where a way is split has one owner if both parts are drawn the same way.
                if previous != (node, reverse) or i != (last if reverse else 0):
                    owners[node] = owners.get(node, 0) + 1
                b = controls[node]
                direction = b.values[di]
                if direction == "forward" and i > 0 and ow != "TF":
                    arrivals.add(node)
                if direction == "backward" and i < last and ow != "FT":
                    arrivals.add(node)
                if b.values[ci] in signals:
                    run.append((node, reverse))
            previous = refs[0 if reverse else -1], reverse
        if run:
            runs.append(run)
    directions = {n: controls[n].values[di] for n in arrivals if owners[n] == 1}
    inactive = {n for n, b in controls.items() if b.values[di] in ("forward", "backward") and n not in arrivals}
    groups = []
    for run in runs:
        prior = None
        for node, reverse in run:
            if node in inactive:
                continue
            b = controls[node]
            if prior is None or haversine(prior.lon, prior.lat, b.lon, b.lat) > rules.SIGNAL_CLUSTER_M:
                groups.append({})
            groups[-1][node] = (directions[node] == "backward") != reverse if node in directions else None
            prior = b
    shares = _signal_shares(groups)
    table = rules.NODE_DELAYS.get(profile) or rules.NODE_DELAYS[rules.DEFAULT_PROFILE]
    for node, b in controls.items():
        row = list(b.values)
        gate = float(table["gate"]) if row[idx["barrier"]] in rules.GATES else 0.0
        delay = table[row[ci]] * shares.get(node, 1.0)
        state = "junction"
        if node in directions:
            state = directions[node]
            target = along if state == "forward" else against
            target[node] = delay
            delay = 0.0
        elif node in inactive:
            state = "no_approach" if node in owners else "no_car"
            delay = 0.0
        elif row[di] in ("forward", "backward"):
            state = "ambiguous"
        elif row[di] not in (None, "both"):
            state = "unsupported"
        row[idx["control_state"]] = state
        row[idx["junction_s"]] = gate + delay
        b.values = tuple(row)
    return along, against


def infer_signals(ways, nodes, barriers, profile=rules.DEFAULT_PROFILE):
    """Barrier objects for untagged signals where major roads cross.

    A node gets an inferred signal when ways of the SIGNAL_CLASSES meet there
    with at least three major road arms from at least two roads (different
    names, or four arms when unnamed), no roundabout, and no tagged signal,
    stop or give-way within SIGNAL_CLUSTER_M metres.
    """
    ids, lons, lats = nodes
    arms, names = {}, {}
    roundabout = set()
    for _, tags, refs in ways:
        if rules.is_ferry(tags):
            continue
        hw = tags.get("highway")
        major = hw in rules.SIGNAL_CLASSES
        last = len(refs) - 1
        for i, r in enumerate(refs):
            if rules.is_roundabout(tags):
                roundabout.add(r)
            if major:
                arms[r] = arms.get(r, 0) + (1 if i in (0, last) else 2)
                names.setdefault(r, set()).add(tags.get("name") or tags.get("ref") or "")
    controlled = [(b.lon, b.lat) for b in barriers
                  if b.values[6] in ("traffic_signals", "stop", "give_way", "crossing_signals")]
    pos = {int(n): k for k, n in enumerate(ids)}
    cands = []
    for r, n_arms in arms.items():
        if n_arms < 3 or r in roundabout or r not in pos:
            continue
        nm = names[r]
        named = {x for x in nm if x}
        if not (len(named) >= 2 or (n_arms >= 4 and len(nm) >= 1 and len(named) < 2 and "" in nm)):
            continue
        cands.append(r)
    pts = [(float(lons[pos[r]]), float(lats[pos[r]])) for r in cands]
    near = _near(pts + controlled, rules.SIGNAL_CLUSTER_M)
    tagged = set(b.node for b in barriers)
    out = []
    for k, r in enumerate(cands):
        if r in tagged or any(j >= len(pts) for j in near[k]):
            continue
        out.append(_barrier(r, pts[k][0], pts[k][1], {}, profile, kind="inferred_signals"))
    return out


class Turn(object):
    """One restricted movement, including all vertices of its interior edges."""
    __slots__ = ("coords", "values", "edge_count")

    def __init__(self, coords, values, edge_count=2):
        self.coords, self.values = coords, values
        self.edge_count = edge_count


def read_extras(path, ways, log=print, profile=rules.DEFAULT_PROFILE, nodes=None, *, audit=None, exits=None):
    """Read the barriers and traffic control nodes on routable ways and the turn restrictions between them.

    Returns (barriers, restrictions): a list of Barrier (barriers, signals,
    stop and give-way signs, crossings, and with the profile's infer_signals
    the inferred signals where major roads cross; ``nodes`` = (ids, lons, lats)
    is needed for those) and a list of (relation_id, tags, from_way, via,
    to_way) for restrictions on routable ways. The via member is a node ID
    or a tuple of way IDs. Each entry represents one approach/exit pair.
    Pass the same audit list to this function and build_turns to include
    both membership failures and movement outcomes.
    Pass a dict as exits to collect {node ID: exit number} of the motorway junctions on the ways.
    """
    rd = _reader(path)
    on_ways = {r for _, _, refs in ways for r in refs}
    way_ids = {w for w, _, _ in ways}
    barriers = []
    for nid, lon, lat, tags in rd.read_tagged_nodes(path, lambda t: rules.is_barrier(t) or rules.is_exit_node(t)):
        if nid not in on_ways:
            continue
        if exits is not None and rules.is_exit_node(tags):
            exits[nid] = tags["ref"].strip()
        if not rules.is_barrier(tags):
            continue
        barriers.append(_barrier(nid, lon, lat, tags, profile))
    if nodes is not None and (rules.NODE_DELAYS.get(profile) or {}).get("infer_signals"):
        inferred = infer_signals(ways, nodes, barriers, profile)
        barriers.extend(inferred)
        log("traffic signals inferred where major roads cross: %d" % len(inferred))
    _halve_clustered_signals(barriers)
    bidx = {n: k for k, (n, _, _, _) in enumerate(BARRIER_FIELDS)}
    blocking = sum(1 for b in barriers if not all(b.values[bidx[f]] for f in ("car_ok", "foot_ok", "bike_ok")))
    controls = sum(1 for b in barriers if b.values[bidx["control"]])
    log("barriers and traffic control: %d nodes on roads, %d closed to at least one mode, %d with traffic control"
        % (len(barriers), blocking, controls))

    restrictions, counts = R.normalize(rd.read_relations(path, rules.is_restriction), way_ids, audit)
    log("turn restrictions: {total} source relations, {via_node} via a node, {via_way} via a way; "
        "{invalid} invalid, {outside} missing source ways, {inapplicable} without applicable static rules, "
        "{conditional} with unsupported conditions".format(**counts))
    return barriers, restrictions


MAX_TURN_EDGES = 50  # ArcGIS Pro Create Turn Feature Class limit
TURN_POINT_M = 1.0  # distance of a turn's first and last vertex from its junction


def turn_point(a, b):
    """The point TURN_POINT_M from a towards b (at most halfway), in lon/lat."""
    length = haversine(a[0], a[1], b[0], b[1])
    f = 0.5 if length <= 2 * TURN_POINT_M else TURN_POINT_M / length
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def _via_chain(frm, via, to, by_way, at):
    """Return a unique chain of edges and connecting nodes, or None.

    Order the via ways by connectivity from the approach, even if listed
    out of order. Each must be one contiguous run of edges, which can be
    split at crossings or barriers and traversed in either direction.
    """
    if not via or len(set(via)) != len(via) or frm in via or to in via:
        return None
    links = {}
    for way in via:
        if not by_way.get(way):
            return None
        for edge in by_way[way]:
            for n in edge.ends:
                links.setdefault(n, []).append(edge)
    ends = [n for n in links if len(links[n]) == 1]
    if len(ends) != 2 or any(len(es) > 2 for es in links.values()):
        return None

    def incident(way):
        return [(node, e) for node in ends for e in at[node] if int(e.values[0]) == way]

    starts, stops = incident(frm), incident(to)
    if len(starts) != 1 or len(stops) != 1:
        return None
    node, first = starts[0]
    end, last = stops[0]
    if node == end or first.ends[0] == first.ends[1] or last.ends[0] == last.ends[1]:
        return None
    path, junctions = [first], [node]
    while node != end:
        edge = next(e for e in links[node] if e is not path[-1])
        node = edge.ends[1] if edge.ends[0] == node else edge.ends[0]
        path.append(edge)
        junctions.append(node)
    if len(junctions) != len(links):  # a disconnected cycle in addition to the chain
        return None
    runs = itertools.groupby(path[1:], key=lambda e: int(e.values[0]))
    if sum(1 for _ in runs) != len(via):  # disjoint pieces of a way joined by another via member
        return None
    return path + [last], junctions


def _via_movements(path, junctions, kind, at):
    """Prohibit a full 'no' movement or each deviation from an 'only' path."""
    if kind == "no":
        yield path, junctions, ""
        return
    for i, node in enumerate(junctions, 1):
        for e in at[node]:
            if e is path[i]:
                continue
            reason = ""
            if e.ends[0] == e.ends[1]:
                reason = "loop exit has ambiguous direction"
            elif i > 1 and e is path[i - 1]:
                # Reversing on a via edge would make it both exterior and interior.
                reason = "reversal onto an interior edge"
            yield path[:i] + [e], junctions[:i], reason


def _chain(frm, via, to, by_way, at):
    if isinstance(via, tuple):
        chain = _via_chain(frm, via, to, by_way, at)
        return (chain, "") if chain else (None, "disconnected or ambiguous via-way chain")

    pair = []
    for role, way in (("from", frm), ("to", to)):
        matches = [e for e in at.get(via, ()) if int(e.values[0]) == way]
        if not matches:
            return None, "'%s' way %d does not reach the via node" % (role, way)
        if len(matches) != 1 or matches[0].ends[0] == matches[0].ends[1]:
            return None, "'%s' way %d is not split at the via node or forms a loop" % (role, way)
        pair.append(matches[0])
    return (pair, [via]), ""


def _direction_problem(path, junctions, mode, closed):
    """Check the approach, interior and exit in their actual traversal directions."""
    ok, direction, _ = _MODE_COLUMNS[mode]
    ok_i, dir_i = FIELD_NAMES.index(ok), FIELD_NAMES.index(direction)
    for i, edge in enumerate(path):
        if len(edge.values) == 1:  # geometry-only Edge with just a way ID
            continue
        if not edge.values[ok_i] or (closed and edge in closed[mode]):
            return "access closed on way %d" % edge.values[0]
        forward = edge.ends[1] == junctions[0] if i == 0 else edge.ends[0] == junctions[i - 1]
        if edge.values[dir_i] not in ("B", "FT" if forward else "TF"):
            return "wrong direction on way %d" % edge.values[0]
    return ""


def _movement_id(path, junctions):
    """An ordered set of OSM node and way references, unique within this snapshot."""
    first, last = path[0].ends, path[-1].ends
    start = first[0] if junctions[0] == first[1] else first[1]
    end = last[1] if junctions[-1] == last[0] else last[0]
    return str(start) + "".join("/%d/%d" % (e.values[0], n) for e, n in zip(path, [*junctions, end]))


def build_turns(edges, restrictions, log=print, *, audit=None, strict=False, closed=None):
    """Turn restriction relations -> Turn objects on the built edges.

    Validate the named movement for each mode before expanding an only_* rule.
    Reject conflicting sets of deviations as a unit. Resolve via-node turns
    first. An optional audit list collects prebuild records; strict mode
    rejects chains exceeding the ArcGIS limit instead of just reporting them.
    The report can simulate component filtering with closed edges per mode.
    https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/turns-in-the-network-dataset.html
    """
    node_rels, way_rels = [], []
    for rel in restrictions:
        (way_rels if isinstance(rel[3], tuple) else node_rels).append(rel)
    by_way = {w: [] for r in way_rels for w in r[3]}
    # Index only junctions reached by a relation, not the whole road network.
    at = {r[3]: [] for r in node_rels}
    if by_way:
        if not isinstance(edges, (list, tuple)):
            edges = list(edges)
        for e in edges:
            wid = int(e.values[0])
            if e.ends is not None and wid in by_way:
                by_way[wid].append(e)
                for node in e.ends:
                    at.setdefault(node, [])
    if at:
        for e in edges:
            if e.ends is not None:
                a, b = e.ends
                if a in at:
                    at[a].append(e)
                if b != a and b in at:
                    at[b].append(e)

    def near(e, via):
        """A point on the segment of e that touches the via node, TURN_POINT_M from the node.

        Never another junction (at most half the segment). Not the middle of a long segment:
        a point interpolated in longitude/latitude leaves the projected straight segment by
        more than the XY tolerance once the segment is a few hundred meters long, and the
        network then cannot snap the turn ("The first/last vertex could not be snapped to a
        network edge", seen on 4 of 1,620 Saudi Arabia restrictions).
        """
        a, b = (e.coords[-1], e.coords[-2]) if e.ends[1] == via else (e.coords[0], e.coords[1])
        return turn_point(a, b)

    def via_xy(e, via):
        return e.coords[-1] if e.ends[1] == via else e.coords[0]

    def add(path, junctions, rid, name, mode):
        car, bike = mode == "car", mode == "bike"
        key = (tuple(path), tuple(junctions))
        if key in seen:  # same movement, merge modes
            old = seen[key]
            old.values = old.values[:2] + (max(old.values[2], int(car)), max(old.values[3], int(bike)))
            return
        coords = [near(path[0], junctions[0]), via_xy(path[0], junctions[0])]
        for edge, node in zip(path[1:-1], junctions[:-1]):
            # Update By Geometry needs a vertex inside every edge. A straight
            # two-point connector otherwise contributes only its junctions.
            if len(edge.coords) == 2:
                coords.append(near(edge, node))
            coords.extend(edge.coords[1:] if edge.ends[0] == node else edge.coords[-2::-1])
        coords.append(near(path[-1], junctions[-1]))
        seen[key] = Turn(coords, (float(rid), name[:32], int(car), int(bike)), len(path))
        turns.append(seen[key])

    turns, seen, pairs = [], {}, set()
    exterior, interior = set(), set()
    required = {"car": set(), "bike": set()}
    for group in (node_rels, way_rels):
        if not group:
            continue
        initial = len(turns)
        converted = too_long = conflicts = 0
        omissions = set()
        for rel in group:
            rid, tags, frm, via, to = rel
            chain, problem = _chain(frm, via, to, by_way, at)
            if chain and len(chain[0]) > MAX_TURN_EDGES:
                too_long += 1
                problem = "relation %d needs %d edges (maximum %d)" % (rid, len(chain[0]), MAX_TURN_EDGES)
                if strict:
                    raise ValueError(problem)
            added = conflict = False
            for mode, value, reason in rules.restriction_modes(tags):
                if not value:
                    R.record(audit, rel, mode, "not_applicable", reason)
                    continue
                if problem:
                    R.record(audit, rel, mode, "invalid" if not chain else "over_limit", problem)
                    continue
                path, junctions = chain
                reason = _direction_problem(path, junctions, mode, closed)
                if reason:
                    if audit is not None:
                        R.record(audit, rel, mode, "untraversable", reason, _movement_id(path, junctions))
                    continue
                kind = value.split("_", 1)[0]
                moves, omitted = [], False
                for p, ns, unsupported in _via_movements(path, junctions, kind, at):
                    if _direction_problem(p, ns, mode, closed):
                        continue
                    if unsupported:
                        omitted = True
                        omissions.add(unsupported)
                        if audit is not None:
                            R.record(audit, rel, mode, "unsupported", unsupported, _movement_id(p, ns))
                    else:
                        moves.append((p, ns))
                if not moves:
                    if not omitted:
                        R.record(audit, rel, mode, "redundant", "no traversable alternative exit")
                    continue
                # An only rule needs every prefix of its designated path open.
                # Two inconsistent rules must not jointly close every exit.
                prefixes = [(tuple(path[:i + 1]), tuple(junctions[:i])) for i in range(1, len(path))] if kind == "only" else []
                flag = 2 if mode == "car" else 3
                if (any(k in seen and seen[k].values[flag] for k in prefixes)
                        or any((tuple(p), tuple(ns)) in required[mode] for p, ns in moves)):
                    conflict = True
                    R.record(audit, rel, mode, "conflict", "conflicting mandatory and prohibited movements")
                    continue
                # Two turns cannot have the same first and last edges, for example the
                # U-turns at both ends of one edge. Leave out the second one only.
                new_pairs, distinct, clashes = set(), [], []
                for p, ns in moves:
                    pair = (p[0], p[-1])
                    if (pair in pairs or pair in new_pairs) and (tuple(p), tuple(ns)) not in seen:
                        clashes.append((p, ns))
                        continue
                    new_pairs.add(pair)
                    distinct.append((p, ns))
                outer = {e for pair in new_pairs for e in pair}
                inner = {e for p, _ in moves for e in p[1:-1]}
                if not distinct or outer & inner or outer & interior or inner & exterior:
                    conflict = True
                    R.record(audit, rel, mode, "conflict", "conflicting interior or exterior edges")
                    continue
                for p, ns in clashes:
                    omissions.add("same first and last edges as another turn")
                    if audit is not None:
                        R.record(audit, rel, mode, "unsupported", "same first and last edges as another turn",
                                 _movement_id(p, ns))
                for p, ns in distinct:
                    add(p, ns, rid, value, mode)
                    if audit is not None:
                        R.record(audit, rel, mode, "generated", value, _movement_id(p, ns))
                required[mode].update(prefixes)
                pairs.update(new_pairs)
                exterior.update(outer)
                interior.update(inner)
                added = True
            converted += added
            conflicts += conflict and not added
        skipped = len(group) - converted
        via_type = "way" if group is way_rels else "node"
        log("via-%s restrictions: %d converted, %d skipped (%d over edge limit, %d conflicting, "
            "%d invalid, redundant or inapplicable); %d turn features"
            % (via_type, converted, skipped, too_long, conflicts, skipped - too_long - conflicts, len(turns) - initial))
        if omissions:
            log("Some restrictions have unsupported movements: " + ", ".join(sorted(omissions)))
    log("turns: %d restricted turns from %d approach/exit pairs" % (len(turns), len(node_rels) + len(way_rels)))
    return turns


def utm_epsg(lon, lat):
    """WGS 84 / UTM zone EPSG code for a point."""
    zone = int((lon + 180) // 6) + 1
    zone = min(max(zone, 1), 60)
    return (32600 if lat >= 0 else 32700) + zone
