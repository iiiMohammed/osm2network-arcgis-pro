"""What a car cannot drive through: walls, buildings, railways and water that OSM has near a possible join.

A loose end is not joined to the street ahead when one of these lies in between. OSM does not map every
wall, so nothing found does not prove that the way is free. numpy only, no ArcGIS dependency.

Tags: https://wiki.openstreetmap.org/wiki/Key:barrier (linear barriers), Key:building, Key:railway,
Key:waterway and Tag:natural%3Dwater.
"""
from array import array
import math

import numpy as np

from . import edges as E

BARRIERS = {"cable_barrier", "city_wall", "ditch", "fence", "guard_rail", "handrail", "hedge", "jersey_barrier",
            "retaining_wall", "wall"}
RAILS = {"rail", "light_rail", "subway", "narrow_gauge", "monorail", "construction"}      # a tram runs in the street
WATERS = {"river", "canal", "stream", "drain", "ditch", "tidal_channel"}
KINDS = "wall", "building", "railway", "water"
AROUND_M = 200.0        # a line that comes this close to a join is looked at


def kind(tags):
    """"wall", "building", "railway", "water", or None when a car can pass at street level."""
    if (tags.get("tunnel", "no") != "no" or tags.get("bridge", "no") != "no"
            or tags.get("location") in ("underground", "overhead")):
        return None
    # water below a bridge, or a railway in a cutting, often has layer=-1 and is still open to the sky
    if tags.get("layer", "0") not in ("0", "") and (
            tags.get("railway") == "subway" or not (tags.get("railway") in RAILS or _is_water(tags))):
        return None
    if tags.get("barrier") in BARRIERS:
        return "wall"
    if tags.get("building", "no") not in ("no", "roof"):
        return "building"
    if tags.get("railway") in RAILS:
        return "railway"
    return "water" if _is_water(tags) else None


def _is_water(tags):
    return tags.get("waterway") in WATERS or tags.get("natural") == "water"


def read(path, places):
    """Obstacles of an OSM file near the places [(lon, lat)], as [(lon1, lat1, lon2, lat2, kind)]."""
    if not places:
        return []
    dy = AROUND_M / 110574.0
    dx = AROUND_M / (111320.0 * max(math.cos(math.radians(places[0][1])), 0.01))
    cells = {(math.floor(x / dx) + i, math.floor(y / dy) + j) for x, y in places for i in (-1, 0, 1) for j in (-1, 0, 1)}
    wide = 1 << 32
    keys = np.array(sorted(i * wide + j for i, j in cells), np.int64)
    rd, at = E._reader(path), {}
    for ids, lons, lats in rd.read_nodes(path):
        lons, lats = np.asarray(lons), np.asarray(lats)
        near = np.isin(np.floor(lons / dx).astype(np.int64) * wide + np.floor(lats / dy).astype(np.int64), keys)
        if near.any():
            at.update(zip(np.asarray(ids)[near].tolist(), zip(lons[near].tolist(), lats[near].tolist())))
    # the outline of a large building or lake is often a relation, and its ways have no tags of their own
    part_of = {}
    areas = rd.read_relations(path, lambda t: t.get("type") == "multipolygon" and kind(t) in ("building", "water"))
    for _, tags, members in areas:
        part_of.update((ref, kind(tags)) for what, ref, _ in members if what == "way")
    out, far = [], (array("q"), array("q"), [])
    for wid, tags, refs in rd.read_ways(path, lambda t: kind(t) is not None, part_of):
        what = kind(tags)
        if what is None:
            if "highway" in tags:
                continue        # a road along the shore, not the shore itself
            what = part_of[wid]
        seen = [r in at for r in refs]
        if what == "building" and not any(seen):
            continue        # no wall of a building is so long that both of its ends are out of sight
        for a, b, x, y in zip(refs, refs[1:], seen, seen[1:]):
            if x and y:
                out.append(at[a] + at[b] + (what,))
            else:
                for part, value in zip(far, (a, b, what)):
                    part.append(value)
    if not far[0]:
        return out
    # a railway or a canal can pass close by between two nodes that are far away. All of the file is in this
    # list, so it stays in arrays
    a, b = (np.frombuffer(part, np.int64) for part in far[:2])
    ends = np.unique(np.concatenate([a, b]))
    xy = np.full((len(ends), 2), np.nan)
    for ids, lons, lats in rd.read_nodes(path):
        k = np.minimum(np.searchsorted(ends, ids), len(ends) - 1)
        ours = ends[k] == np.asarray(ids)
        xy[k[ours]] = np.column_stack([lons, lats])[ours]
    p, q = xy[np.searchsorted(ends, a)], xy[np.searchsorted(ends, b)]
    low, high = (np.array([(i + e, j + e) for i, j in cells]) * (dx, dy) for e in (0, 1))
    with np.errstate(invalid="ignore"):
        close = (np.maximum(p, q) >= low.min(0)).all(1) & (np.minimum(p, q) <= high.max(0)).all(1)
    for k in np.flatnonzero(close).tolist():
        (x1, y1), (x2, y2) = p[k].tolist(), q[k].tolist()
        steps = int(max(abs(x1 - x2) / dx, abs(y1 - y2) / dy)) + 1
        if any((math.floor((x1 + (x2 - x1) * i / steps) / dx), math.floor((y1 + (y2 - y1) * i / steps) / dy)) in cells
               for i in range(steps + 1)):
            out.append((x1, y1, x2, y2, far[2][k]))
    return out


def between(p, q, lines):
    """The kind of the first line [(x1, y1, x2, y2, kind)] that crosses the way from p to q, or None."""
    dx, dy, best = q[0] - p[0], q[1] - p[1], (2.0, None)
    for x1, y1, x2, y2, what in lines:
        ex, ey = x2 - x1, y2 - y1
        den = dx * ey - dy * ex
        if den:
            t = ((x1 - p[0]) * ey - (y1 - p[1]) * ex) / den
            s = ((x1 - p[0]) * dy - (y1 - p[1]) * dx) / den
            if 0 <= t <= 1 and 0 <= s <= 1 and t < best[0]:
                best = t, what
    return best[1]
