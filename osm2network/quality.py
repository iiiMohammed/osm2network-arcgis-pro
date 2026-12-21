"""Data-quality report for the roads in an OSM extract.

Measures what decides routing quality before any network is built: how much of
the driving network has names (Arabic and English), speed limits, lanes and
one-way tags, how many islands and one-way traps each travel mode has, where
road ends stop just short of another road ("near misses", usually a missing
junction), roads that cross on the same level without a shared node, turn
restriction relations that routers cannot use, and trips whose drive time in
one direction is more than twice the time back (often a wrong one-way tag).
numpy only, so it runs in CI and in ArcGIS Pro.

The checks mirror the issue types that organised OSM editing teams fix in
Saudi Arabia (missing roads, isolated highways, crossings without a shared
node). See docs/quality-and-benchmark.md.
"""
import heapq
import math
import random

import numpy as np

from . import edges as E
from . import rules

__all__ = ["QUALITY_TAGS", "MAJOR", "RESTRICTION_VALUES", "build", "build_inputs", "read_restrictions", "analyze", "to_markdown",
           "ISSUE_FIELDS"]

# extra OSM keys the report needs on top of rules.TAGS
QUALITY_TAGS = ("name:ar", "name:en", "lanes", "maxspeed:forward", "maxspeed:backward", "noexit",
                "layer", "bridge", "tunnel", "covered")
# restriction values listed on https://wiki.openstreetmap.org/wiki/Relation:restriction
RESTRICTION_VALUES = ("no_right_turn", "no_left_turn", "no_u_turn", "no_straight_on", "only_right_turn",
                      "only_left_turn", "only_u_turn", "only_straight_on", "no_entry", "no_exit")
# road classes where a missing speed limit, name or one-way tag matters most
MAJOR = ("motorway", "trunk", "primary", "secondary")
ISSUE_FIELDS = ("issue", "osm_id", "highway", "lon", "lat", "detail")

_IDX = {n: i for i, n in enumerate(E.FIELD_NAMES)}


def _v(e, name):
    return e.values[_IDX[name]]


def is_arabic(text):
    return bool(text) and any("\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f" for ch in text)


def build_inputs(path, log=print):
    """Split at the same barriers and traffic controls as the network importer."""
    ways, ids, lons, lats = E.read_osm(path, log=log, extra_tags=QUALITY_TAGS)
    barriers, _ = E.read_extras(path, ways, log=log, nodes=(ids, lons, lats))
    tags = {wid: t for wid, t, _ in ways}
    edges = list(E.build_edges(ways, ids, lons, lats, split_at=[b.node for b in barriers]))
    return edges, tags, barriers


def build(path, log=print):
    """Return edges and tags. Use build_inputs for the barrier-aware report."""
    edges, tags, _ = build_inputs(path, log)
    return edges, tags


def read_restrictions(path):
    """Turn restriction relations in an extract: a list of (relation id, tags, members)."""
    return list(E._reader(path).read_relations(path, rules.is_restriction))


def _entrance_audit(edges, used, main, count, closed, targets):
    """Audit exact OSM way and endpoint pairs. Never search for a nearby substitute."""
    if not targets:
        return []
    keys = {(a["way"], a["node"]) for a in targets}
    found, eligible, retained = set(), set(), set()
    for e in edges:
        for node in e.ends or ():
            key = (int(_v(e, "osm_id")), node)
            if key in keys:
                found.add(key)
    for e, keep in zip(used, main):
        for node in e.ends:
            key = (int(_v(e, "osm_id")), node)
            if key in keys:
                eligible.add(key)
                if keep:
                    retained.add(key)
    result = []
    for a in targets:
        key = (a["way"], a["node"])
        if key not in found:
            status = "missing_endpoint"
        elif key not in eligible:
            status = "mode_excluded"
        elif a["node"] in closed:
            status = "closed_barrier"
        elif not count:
            status = "no_round_trip_component"
        elif key not in retained:
            status = "outside_main"
        else:
            status = "retained"
        result.append(dict(a, status=status))
    return result


def _pct(part, whole):
    return round(100.0 * part / whole, 1) if whole else 0.0


def analyze(edges, tags, near_miss_m=5.0, boundary_m=200.0, max_issues_per_type=5000, restrictions=None,
            trip_pairs=200, trip_km=(0.5, 5.0), trip_ratio=2.0, seed=1, snapshot=None, *, barriers=(), entrances=()):
    """Return (summary dict, list of issue dicts) for built edges.

    edges must come from build_edges (before keep_largest_components), tags maps
    OSM way id -> tags read with QUALITY_TAGS. restrictions is the list from
    read_restrictions(); without it the turn restriction checks are skipped.
    trip_pairs random driving trips between trip_km straight-line kilometres
    are timed both ways; trip_pairs=0 skips that check.
    """
    issues = []
    counts = {}

    def issue(kind, wid, hw, lon, lat, detail=""):
        counts[kind] = counts.get(kind, 0) + 1
        if counts[kind] <= max_issues_per_type:
            issues.append({"issue": kind, "osm_id": int(wid), "highway": hw, "lon": round(lon, 7),
                           "lat": round(lat, 7), "detail": detail})

    # ---- attribute coverage, weighted by length, on the driving network
    classes = {}
    total = {"km": 0.0, "named": 0.0, "name_ar": 0.0, "name_en": 0.0, "maxspeed": 0.0, "lanes": 0.0,
             "oneway": 0.0}
    major_oneway = [0.0, 0.0]   # km of divided-looking major roads, km with an explicit oneway tag
    flagged = set()
    for e in edges:
        if not _v(e, "car_ok"):
            continue
        wid = int(_v(e, "osm_id"))
        t = tags.get(wid, {})
        hw = _v(e, "highway") or ""
        km = (_v(e, "length_m") or 0.0) / 1000.0
        name = t.get("name")
        has = {
            "named": bool(name or t.get("ref") or t.get("name:ar") or t.get("name:en")),
            "name_ar": bool(t.get("name:ar") or is_arabic(name)),
            "name_en": bool(t.get("name:en") or (name and not is_arabic(name))),
            "maxspeed": bool(rules.parse_maxspeed(t.get("maxspeed")) or t.get("maxspeed:forward")
                             or t.get("maxspeed:backward")),
            "lanes": bool(t.get("lanes")),
            "oneway": _oneway_tagged(t),
        }
        c = classes.setdefault(hw, {"km": 0.0, "named": 0.0, "name_ar": 0.0, "name_en": 0.0,
                                    "maxspeed": 0.0, "lanes": 0.0, "oneway": 0.0, "ways": set()})
        c["km"] += km
        c["ways"].add(wid)
        total["km"] += km
        for k, ok in has.items():
            if ok:
                c[k] += km
                total[k] += km
        if hw in MAJOR:
            major_oneway[0] += km
            if has["oneway"]:
                major_oneway[1] += km
            if wid not in flagged:
                lon, lat = e.coords[len(e.coords) // 2]
                if not has["maxspeed"]:
                    issue("major_no_maxspeed", wid, hw, lon, lat, "no maxspeed on a %s road" % hw)
                if not has["named"]:
                    issue("major_unnamed", wid, hw, lon, lat, "no name or ref on a %s road" % hw)
                flagged.add(wid)

    by_class = []
    for hw, c in sorted(classes.items(), key=lambda kv: -kv[1]["km"]):
        by_class.append({"highway": hw, "ways": len(c["ways"]), "km": round(c["km"], 2),
                         "named_pct": _pct(c["named"], c["km"]), "name_ar_pct": _pct(c["name_ar"], c["km"]),
                         "name_en_pct": _pct(c["name_en"], c["km"]), "maxspeed_pct": _pct(c["maxspeed"], c["km"]),
                         "lanes_pct": _pct(c["lanes"], c["km"]), "oneway_pct": _pct(c["oneway"], c["km"])})

    # ---- connectivity per travel mode
    connectivity = {}
    for mode in ("car", "foot", "bike"):
        used, main, count, closed = E._mode_components(edges, mode, barriers)
        targets = [a for a in entrances if a["mode"] == mode]
        out_e, out_km, seen = 0, 0.0, set()
        for k in np.flatnonzero(~main):
            e = used[k]
            out_e += 1
            out_km += (_v(e, "length_m") or 0.0) / 1000.0
            wid = int(_v(e, "osm_id"))
            if mode == "car" and wid not in seen:
                seen.add(wid)
                lon, lat = e.coords[len(e.coords) // 2]
                issue("car_island_or_trap", wid, _v(e, "highway"), lon, lat,
                      "outside the main round-trip network (island, barrier or one-way trap)")
        connectivity[mode] = {
            "edges": len(used), "components": count, "closed_barrier_nodes": len(closed),
            "main_pct": _pct(len(used) - out_e, len(used)), "outside_edges": out_e,
            "outside_km": round(out_km, 2), "retained_edges": len(used) - out_e if count else len(used),
            "retained_components": int(count > 0),
            "entrances": _entrance_audit(edges, used, main, count, closed, targets),
        }

    # ---- dead ends and near misses on the driving network
    dead, near = _dead_ends(edges, tags, near_miss_m, boundary_m, issue)
    crossings = _crossings(edges, tags, issue)
    restr = _restrictions(edges, restrictions, issue) if restrictions is not None else None
    if restr is not None:
        restr["per_100_km"] = round(100.0 * restr["total"] / total["km"], 2) if total["km"] else 0.0
    trips = _asymmetric_trips(edges, trip_pairs, trip_km, trip_ratio, seed, issue) if trip_pairs else None

    summary = {
        "car_km": round(total["km"], 2),
        "coverage_pct": {k: _pct(total[k], total["km"])
                         for k in ("named", "name_ar", "name_en", "maxspeed", "lanes", "oneway")},
        "major_oneway_tagged_pct": _pct(major_oneway[1], major_oneway[0]),
        "by_class": by_class,
        "connectivity": connectivity,
        "dead_ends": dead,
        "near_misses": near,
        "crossings": crossings,
        "restrictions": restr,
        "trips": trips,
        "issue_counts": counts,
    }
    return summary, issues


def _dead_ends(edges, tags, near_miss_m, boundary_m, issue):
    """Count car dead ends away from the extract boundary and flag near misses."""
    degree, where, owner = {}, {}, {}
    xs, ys = [], []
    for e in edges:
        if not _v(e, "car_ok") or e.ends is None:
            continue
        a, b = e.ends
        wid = int(_v(e, "osm_id"))
        for node, xy in ((a, e.coords[0]), (b, e.coords[-1])):
            degree[node] = degree.get(node, 0) + 1
            where[node] = xy
            owner.setdefault(node, set()).add(wid)
        for x, y in e.coords:
            xs.append(x)
            ys.append(y)
    if not xs:
        return 0, 0
    lon0, lat0 = float(np.mean(xs)), float(np.mean(ys))
    kx = 111320.0 * math.cos(math.radians(lat0))
    ky = 110540.0
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)

    # grid of every vertex of the driving network, keyed by cell, for the near-miss search
    cell = max(near_miss_m, 1.0)
    grid = {}
    for e in edges:
        if not _v(e, "car_ok"):
            continue
        wid = int(_v(e, "osm_id"))
        for x, y in e.coords:
            gx, gy = int((x - lon0) * kx // cell), int((y - lat0) * ky // cell)
            grid.setdefault((gx, gy), []).append((x, y, wid))

    dead = near = 0
    for node, d in degree.items():
        if d != 1:
            continue
        x, y = where[node]
        if ((x - minx) * kx < boundary_m or (maxx - x) * kx < boundary_m
                or (y - miny) * ky < boundary_m or (maxy - y) * ky < boundary_m):
            continue   # clipped by the extract boundary, not a real dead end
        wid = next(iter(owner[node]))
        t = tags.get(wid, {})
        if t.get("noexit") == "yes":
            continue
        dead += 1
        gx, gy = int((x - lon0) * kx // cell), int((y - lat0) * ky // cell)
        best = None
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for px, py, pw in grid.get((gx + i, gy + j), ()):
                    if pw in owner[node]:
                        continue
                    dm = math.hypot((px - x) * kx, (py - y) * ky)
                    if dm <= near_miss_m and (best is None or dm < best[0]):
                        best = (dm, pw)
        if best:
            near += 1
            issue("near_miss", wid, "ferry" if rules.is_ferry(t) else t.get("highway", ""), x, y,
                  "road ends %.1f m from way %d without a shared node" % (best[0], best[1]))
    return dead, near


def _oneway_tagged(t):
    """True when the way says its direction: any oneway value, or a tag that implies oneway=yes.

    junction=roundabout/circular and highway=motorway imply oneway=yes by definition
    (https://wiki.openstreetmap.org/wiki/Key:oneway#Implied_oneway_restriction).
    """
    return ("oneway" in t or t.get("junction") in ("roundabout", "circular") or t.get("highway") == "motorway")


def _level(t):
    """(layer, brunnel) of a way: layer=* (default 0) and whether it is a bridge, tunnel or covered."""
    try:
        layer = int(float(t.get("layer", "0")))
    except ValueError:
        layer = 0
    brunnel = any(t.get(k, "no") != "no" for k in ("bridge", "tunnel", "covered"))
    return layer, brunnel


def _crossings(edges, tags, issue, cell_m=50.0):
    """Routable ways that cross on the same level without a shared node.

    Two ways that cross at grade must share a node there; ways that pass at
    different levels carry a different layer=* or bridge/tunnel/covered
    (https://wiki.openstreetmap.org/wiki/Key:layer). Pairs on different layers,
    or where only one is a bridge, tunnel or covered, are left out; so are
    highway areas and ferry crossings, which do not imply road junctions. Returns
    {"car": n, "other": n}: crossing way pairs that cars may both use, and the rest.
    """
    x1, y1, x2, y2, owner = [], [], [], [], []
    info = []   # per edge: (way id, highway, car_ok, layer, brunnel)
    for e in edges:
        wid = int(_v(e, "osm_id"))
        t = tags.get(wid, {})
        if t.get("area") == "yes" or rules.is_ferry(t) or len(e.coords) < 2:
            continue
        k = len(info)
        info.append((wid, t.get("highway", ""), bool(_v(e, "car_ok"))) + _level(t))
        for (a, b), (c, d) in zip(e.coords, e.coords[1:]):
            x1.append(a), y1.append(b), x2.append(c), y2.append(d), owner.append(k)
    if not owner:
        return {"car": 0, "other": 0}
    x1, y1, x2, y2 = (np.asarray(v, float) for v in (x1, y1, x2, y2))
    owner = np.asarray(owner, np.int64)
    lat0 = float(np.mean(y1))
    kx, ky = 111320.0 * math.cos(math.radians(lat0)), 110540.0
    ox, oy = float(min(x1.min(), x2.min())), float(min(y1.min(), y2.min()))
    # local metres
    X1, X2 = (x1 - ox) * kx, (x2 - ox) * kx
    Y1, Y2 = (y1 - oy) * ky, (y2 - oy) * ky
    cx0 = (np.minimum(X1, X2) // cell_m).astype(np.int64)
    cx1 = (np.maximum(X1, X2) // cell_m).astype(np.int64)
    cy0 = (np.minimum(Y1, Y2) // cell_m).astype(np.int64)
    cy1 = (np.maximum(Y1, Y2) // cell_m).astype(np.int64)
    nx, ny = cx1 - cx0 + 1, cy1 - cy0 + 1
    per = nx * ny
    seg = np.repeat(np.arange(len(owner)), per)
    off = np.arange(per.sum()) - np.repeat(np.cumsum(per) - per, per)
    cx = cx0[seg] + off % nx[seg]
    cy = cy0[seg] + off // nx[seg]
    key = cx * (int(cy1.max()) + 2) + cy
    order = np.lexsort((seg, key))
    key, seg = key[order], seg[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    sizes = np.diff(np.r_[starts, len(key)])
    pa, pb = [], []
    for size in np.unique(sizes):
        if size < 2:
            continue
        g = starts[sizes == size]
        members = seg[g[:, None] + np.arange(size)]
        i, j = np.triu_indices(size, 1)
        pa.append(members[:, i].ravel())
        pb.append(members[:, j].ravel())
    if not pa:
        return {"car": 0, "other": 0}
    a, b = np.concatenate(pa), np.concatenate(pb)
    keep = owner[a] != owner[b]
    a, b = a[keep], b[keep]
    # same way (an edge of one way next to another of the same way) is not a crossing
    wa = np.array([info[k][0] for k in owner[a]], np.int64) if len(a) else np.empty(0, np.int64)
    wb = np.array([info[k][0] for k in owner[b]], np.int64) if len(b) else np.empty(0, np.int64)
    keep = wa != wb
    a, b = a[keep], b[keep]

    def orient(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    o1 = orient(X1[a], Y1[a], X2[a], Y2[a], X1[b], Y1[b])
    o2 = orient(X1[a], Y1[a], X2[a], Y2[a], X2[b], Y2[b])
    o3 = orient(X1[b], Y1[b], X2[b], Y2[b], X1[a], Y1[a])
    o4 = orient(X1[b], Y1[b], X2[b], Y2[b], X2[a], Y2[a])
    eps = 1e-6   # square metres: an end that touches the other segment is not a proper crossing
    hit = (((o1 > eps) & (o2 < -eps)) | ((o1 < -eps) & (o2 > eps))) & \
          (((o3 > eps) & (o4 < -eps)) | ((o3 < -eps) & (o4 > eps)))
    a, b = a[hit], b[hit]
    out = {"car": 0, "other": 0}
    seen = set()
    for sa, sb in zip(a.tolist(), b.tolist()):
        ia, ib = info[owner[sa]], info[owner[sb]]
        if ia[3] != ib[3] or ia[4] != ib[4]:
            continue   # different layer, or one passes over or under the other
        pair = (min(ia[0], ib[0]), max(ia[0], ib[0]))
        if pair in seen:
            continue
        seen.add(pair)
        # the crossing point
        den = (X2[sa] - X1[sa]) * (Y2[sb] - Y1[sb]) - (Y2[sa] - Y1[sa]) * (X2[sb] - X1[sb])
        u = ((X1[sb] - X1[sa]) * (Y2[sb] - Y1[sb]) - (Y1[sb] - Y1[sa]) * (X2[sb] - X1[sb])) / den
        lon = x1[sa] + u * (x2[sa] - x1[sa])
        lat = y1[sa] + u * (y2[sa] - y1[sa])
        both_car = ia[2] and ib[2]
        out["car" if both_car else "other"] += 1
        issue("crossing_no_node" if both_car else "crossing_no_node_other", ia[0], ia[1], float(lon), float(lat),
              "crosses way %d (%s) on the same level without a shared node" % (ib[0], ib[1]))
    return out


def _restrictions(edges, relations, issue):
    """Check turn restriction relations against https://wiki.openstreetmap.org/wiki/Relation:restriction.

    A relation needs a known restriction value, one "from" way (several only for
    no_entry), one "to" way (several only for no_exit) and a "via" node or one or
    more "via" ways; the from and to ways must start or end at the via node
    (otherwise split them). Relations whose from or to way is not a road in the
    extract (often cut by the extract edge) are counted as outside and not checked.
    Via-way restrictions are counted; their geometry is not checked.
    """
    at, ends_of, mid = {}, {}, {}   # node -> xy; way -> [first node, last node]; way -> xy
    for e in edges:
        if e.ends is None:
            continue
        wid = int(_v(e, "osm_id"))
        a, b = e.ends
        at[a], at[b] = e.coords[0], e.coords[-1]
        if wid not in ends_of:
            ends_of[wid] = [a, b, set()]
            mid[wid] = e.coords[len(e.coords) // 2]
        ends_of[wid][1] = b
        ends_of[wid][2].update((a, b))
    out = {"total": 0, "via_node": 0, "via_way": 0, "valid": 0, "invalid": 0, "outside": 0}
    for rid, tags, members in relations:
        out["total"] += 1
        frm = [m[1] for m in members if m[0] == "way" and m[2] == "from"]
        to = [m[1] for m in members if m[0] == "way" and m[2] == "to"]
        via_n = [m[1] for m in members if m[0] == "node" and m[2] == "via"]
        via_w = [m[1] for m in members if m[0] == "way" and m[2] == "via"]
        values = [v for k, v in tags.items() if k.startswith("restriction") and k != "restriction:conditional"
                  and not k.endswith(":conditional")]
        if via_w and not via_n:
            out["via_way"] += 1
        elif via_n:
            out["via_node"] += 1
        if any(w not in ends_of for w in frm + to + via_w):
            out["outside"] += 1
            continue
        value = values[0] if values else ""
        problems = []
        if any(v not in RESTRICTION_VALUES for v in values) or not values:
            problems.append("unknown restriction value '%s'" % value)
        if not frm or not to:
            problems.append("no 'from' or no 'to' way")
        if len(frm) > 1 and value != "no_entry":
            problems.append("%d 'from' ways (only no_entry may have more than one)" % len(frm))
        if len(to) > 1 and value != "no_exit":
            problems.append("%d 'to' ways (only no_exit may have more than one)" % len(to))
        if (len(via_n) == 1) == bool(via_w) or len(via_n) > 1:
            problems.append("needs one 'via' node or one or more 'via' ways")
        elif via_n:
            v = via_n[0]
            for role, ws in (("from", frm), ("to", to)):
                for w in ws:
                    first, last, nodes = ends_of[w]
                    if v not in nodes:
                        problems.append("'%s' way %d does not reach the via node" % (role, w))
                    elif v not in (first, last):
                        problems.append("'%s' way %d is not split at the via node" % (role, w))
        if not problems:
            out["valid"] += 1
            continue
        out["invalid"] += 1
        xy = at.get(via_n[0]) if via_n else None
        if xy is None and (frm or to or via_w):
            xy = mid[(frm or to or via_w)[0]]
        if xy is None:
            continue  # nothing on the roads to place the issue at (e.g. only a via node off the roads)
        issue("restriction_invalid", rid, value, xy[0], xy[1], "relation %d: %s" % (rid, "; ".join(problems)))
    return out


def _asymmetric_trips(edges, pairs, km_range, ratio, seed, issue):
    """Time random driving trips both ways and flag those where one way takes more than ratio x the other.

    On a correct network, driving from A to B and back takes about as long;
    a large difference usually means a one-way tag in the wrong direction or a
    one-way where the road is two-way. Every one-way edge on the faster route
    that the slower direction cannot use is reported, since one of them forces
    the detour (https://wiki.openstreetmap.org/wiki/Key:oneway: the way direction
    of oneway=yes, and oneway=-1 for the reverse).
    """
    node_ix, xy, adj = {}, [], []

    def ix(n, c):
        k = node_ix.get(n)
        if k is None:
            k = node_ix[n] = len(xy)
            xy.append(c)
            adj.append([])
        return k

    arcs = set()
    for e in edges:
        if not _v(e, "car_ok") or not _v(e, "car_min") or e.ends is None:
            continue
        a, b = ix(e.ends[0], e.coords[0]), ix(e.ends[1], e.coords[-1])
        if a == b:
            continue
        d, t = _v(e, "oneway"), float(_v(e, "car_min"))
        info = (int(_v(e, "osm_id")), _v(e, "highway"), e.coords[len(e.coords) // 2], d != "B")
        if d in ("FT", "B"):
            adj[a].append((b, t, info))
            arcs.add((a, b))
        if d in ("TF", "B"):
            adj[b].append((a, t, info))
            arcs.add((b, a))
    n = len(xy)
    out = {"pairs": 0, "flagged": 0, "ratio": ratio}
    if n < 2:
        return out
    lon = np.array([p[0] for p in xy])
    lat = np.array([p[1] for p in xy])
    kx = 111.32 * math.cos(math.radians(float(lat.mean())))

    def search(o, d, limit):
        dist, pred = {o: 0.0}, {}
        pq = [(0.0, o)]
        while pq:
            t, u = heapq.heappop(pq)
            if u == d:
                path, v = [], d
                while v != o:
                    p, info = pred[v]
                    path.append((p, v, info))
                    v = p
                return t, path[::-1]
            if t > dist.get(u, math.inf) or t > limit:
                continue
            for v, w, info in adj[u]:
                nt = t + w
                if nt < dist.get(v, math.inf):
                    dist[v] = nt
                    pred[v] = (u, info)
                    heapq.heappush(pq, (nt, v))
        return None, None

    rnd = random.Random(seed)
    tries, flagged_ways = 0, set()
    while out["pairs"] < pairs and tries < pairs * 200:
        tries += 1
        o, d = rnd.randrange(n), rnd.randrange(n)
        km = math.hypot((lon[o] - lon[d]) * kx, (lat[o] - lat[d]) * 110.54)
        if not km_range[0] <= km <= km_range[1]:
            continue
        t1, p1 = search(o, d, math.inf)
        if t1 is None:
            continue
        t2, p2 = search(d, o, ratio * t1)
        if t2 is None:
            # no route back within ratio x t1: either a trap (reported as an island) or a long detour
            t2, p2 = search(d, o, math.inf)
            if t2 is None:
                continue
        out["pairs"] += 1
        if max(t1, t2) <= ratio * min(t1, t2):
            continue
        out["flagged"] += 1
        fast = p1 if t1 < t2 else p2
        for a, b, (wid, hw, (x, y), one) in fast:
            if one and (b, a) not in arcs and wid not in flagged_ways:
                flagged_ways.add(wid)
                issue("oneway_suspect", wid, hw, x, y,
                      "one-way on a trip that takes %.1f min one way and %.1f min back (%.4f,%.4f to %.4f,%.4f)"
                      % (min(t1, t2), max(t1, t2), lon[o], lat[o], lon[d], lat[d]))
    out["flagged_pct"] = _pct(out["flagged"], out["pairs"])
    out["suspect_ways"] = len(flagged_ways)
    return out


def to_markdown(summary, title="OSM data-quality report"):
    """Readable report for a pull request comment, a CI summary or a file."""
    s = summary
    c = s["coverage_pct"]
    lines = ["# " + title, "",
             "Driving network: **%.1f km**." % s["car_km"], "",
             "| Coverage (share of driving km) | % |", "|---|---|",
             "| Named (name, ref, name:ar or name:en) | %.1f |" % c["named"],
             "| Arabic name (name:ar or Arabic name) | %.1f |" % c["name_ar"],
             "| English name (name:en or Latin name) | %.1f |" % c["name_en"],
             "| maxspeed | %.1f |" % c["maxspeed"],
             "| lanes | %.1f |" % c["lanes"],
             "| oneway tagged or implied | %.1f |" % c.get("oneway", 0.0),
             "| oneway tagged or implied, major roads | %.1f |" % s["major_oneway_tagged_pct"], "",
             "| Class | Ways | km | Named % | Arabic % | English % | maxspeed % | lanes % | oneway % |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in s["by_class"]:
        lines.append("| %s | %d | %.1f | %.1f | %.1f | %.1f | %.1f | %.1f | %.1f |" % (
            r["highway"], r["ways"], r["km"], r["named_pct"], r["name_ar_pct"], r["name_en_pct"],
            r["maxspeed_pct"], r["lanes_pct"], r.get("oneway_pct", 0.0)))
    lines += ["", "| Mode | Edges | Components | In main network % | Edges outside | km outside | "
              "Closed barrier nodes | Edges retained | Components retained |",
              "|---|---|---|---|---|---|---|---|---|"]
    for m, r in s["connectivity"].items():
        lines.append("| %s | %d | %d | %.1f | %d | %.2f | %d | %d | %d |" % (
            m, r["edges"], r["components"], r["main_pct"], r["outside_edges"], r["outside_km"],
            r["closed_barrier_nodes"], r["retained_edges"], r["retained_components"]))
    lines += ["", "Retained counts simulate the largest-component filter. Components contain at least one internal "
              "edge. With none, the filter leaves access unchanged. Confirm legal movements with route tests."]
    lines += ["", "Driving dead ends (away from the extract edge): %d. Near misses: %d." % (s["dead_ends"], s["near_misses"])]
    x = s.get("crossings")
    if x is not None:
        lines.append("Roads crossing on the same level without a shared node: %d between driving roads, %d others."
                     % (x["car"], x["other"]))
    r = s.get("restrictions")
    if r is not None:
        lines.append("Turn restrictions: %d (%.2f per 100 driving km): %d via a node, %d via a way; %d valid, "
                     "%d invalid, %d cut by the extract edge." % (r["total"], r["per_100_km"], r["via_node"],
                                                                  r["via_way"], r["valid"], r["invalid"], r["outside"]))
    t = s.get("trips")
    if t is not None:
        lines.append("Trips timed both ways: %d; %d (%.1f%%) take more than %g x longer one way; %d one-way roads "
                     "to review." % (t["pairs"], t["flagged"], t.get("flagged_pct", 0.0), t["ratio"],
                                     t.get("suspect_ways", 0)))
    lines += ["", "| Issue | Count |", "|---|---|"]
    for k, n in sorted(s["issue_counts"].items()):
        lines.append("| %s | %d |" % (k, n))
    return "\n".join(lines) + "\n"
