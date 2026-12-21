"""Road density, to tell urban roads from rural ones (Valhalla's method).

Valhalla estimates the road density (km of road per km2) around every graph
node while it builds its tiles and treats a node as urban when the relative
density is above 8. Untagged roads that leave an urban node get the lower
urban speed of their road class. Source, Valhalla master:

- src/mjolnir/graphenhancer.cc: NodeRoadlengths, DensityCellId, BuildDensityIndex
  (grid level 14 cells, a 2 km radius, density = km / km2, relative = round(0.7 x density),
  at most 15)
- src/mjolnir/speed_assigner.h: kMaxRuralDensity = 8 and the urban speed per road class
- docs/docs/concepts/speeds.md, "Road density adjustment"

This module needs numpy only.
"""
import math

import numpy as np

from . import rules

__all__ = ["relative_density", "is_density_road", "URBAN_DENSITY", "RADIUS_KM"]

RADIUS_KM = 2.0                     # kDensityRadius
GRID_LEVEL = 14                     # DensityCellId::kGridLevel
CELL_DEG = (1 << GRID_LEVEL) / 1e7  # DensityCellId::kSizeDeg, about 181 m of latitude
METERS_PER_DEG_LAT = 110567.0       # midgard/constants.h kMetersPerDegreeLat
URBAN_DENSITY = 8                   # speed_assigner.h kMaxRuralDensity: urban above this
MAX_RELATIVE = 15

# Roads counted in the density: Valhalla's NodeRoadlengths counts road and generic service
# edges, ramps, turn channels, alleys and emergency access roads, not living streets,
# driveways, parking aisles, drive-throughs, tracks or paths.
DENSITY_HIGHWAYS = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
                    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
                    "residential", "service"}
NOT_COUNTED_SERVICE = {"driveway", "parking_aisle", "drive-through", "drive_through"}


def is_density_road(tags):
    hw = tags.get("highway")
    if hw not in DENSITY_HIGHWAYS or tags.get("area") == "yes" or rules.is_ferry(tags):
        return False
    return not (hw == "service" and tags.get("service") in NOT_COUNTED_SERVICE)


def _haversine(lon1, lat1, lon2, lat2):
    r = 6371008.8
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


def relative_density(ways, ids, lons, lats):
    """Relative road density (0-15) of every node, aligned with the sorted node arrays.

    Each road segment adds its length to both of its nodes, as Valhalla adds the length
    of every directed edge to the node it leaves. Node lengths are summed per grid cell;
    a cell's density is the road length in all cells within 2 km (Valhalla's elliptic
    neighbourhood of cells) divided by their area.
    """
    ids = np.asarray(ids, dtype=np.int64)
    out = np.zeros(len(ids), dtype=np.int8)
    if not len(ids):
        return out
    refs, starts = [], []
    for _, tags, r in ways:
        if len(r) >= 2 and is_density_road(tags):
            starts.append(len(refs))
            refs.extend(r)
    if not refs:
        return out
    refs = np.asarray(refs, dtype=np.int64)
    pos = np.searchsorted(ids, refs)
    pos[pos >= len(ids)] = 0
    found = ids[pos] == refs
    pair = found[:-1] & found[1:]
    first = np.zeros(len(refs), bool)
    first[starts] = True
    pair &= ~first[1:]                       # no segment across two ways
    a, b = pos[:-1][pair], pos[1:][pair]
    lons = np.asarray(lons, dtype=np.float64)
    lats = np.asarray(lats, dtype=np.float64)
    seg = _haversine(lons[a], lats[a], lons[b], lats[b])
    node_len = np.bincount(a, seg, len(ids)) + np.bincount(b, seg, len(ids))

    # grid cells as in DensityCellId: coordinates in 1e-7 degrees shifted by the grid level
    cx = ((lons + 180.0) * 1e7).astype(np.int64) >> GRID_LEVEL
    cy = ((lats + 90.0) * 1e7).astype(np.int64) >> GRID_LEVEL
    key = (cy << 20) | cx                    # row-major, so a run of x in one row is contiguous
    ukey, inv = np.unique(key, return_inverse=True)
    cell_len = np.bincount(inv, node_len, len(ukey))
    csum = np.concatenate(([0.0], np.cumsum(cell_len)))
    ux, uy = ukey & ((1 << 20) - 1), ukey >> 20

    lat_deg = RADIUS_KM * 1000.0 / METERS_PER_DEG_LAT
    cell_lat = (uy.astype(np.float64) + 0.5) * CELL_DEG - 90.0
    lat_cos = np.cos(np.radians(cell_lat))
    yn = math.ceil(lat_deg / CELL_DEG)
    xn = np.ceil(lat_deg / lat_cos / CELL_DEG).astype(np.int64)
    total = np.zeros(len(ukey))
    count = np.zeros(len(ukey))
    for dy in range(-yn, yn + 1):
        # cells (x + nx, y + dy) with nx^2 + dy^2 <= xn * yn and |nx| <= xn
        room = xn * yn - dy * dy
        ok = room >= 0
        w = np.minimum(xn, np.floor(np.sqrt(np.maximum(room, 0))).astype(np.int64))
        row = (uy + dy) << 20
        lo = np.searchsorted(ukey, row | (ux - w), "left")
        hi = np.searchsorted(ukey, row | (ux + w), "right")
        total += np.where(ok, csum[hi] - csum[lo], 0.0)
        count += np.where(ok, 2 * w + 1, 0)
    cell_km = CELL_DEG * METERS_PER_DEG_LAT / 1000.0
    area = cell_km * cell_km * lat_cos
    # km/km2; lengths are counted at both nodes of a segment, hence 0.0005 (Valhalla)
    density = total * 0.0005 / (area * count)
    rel = np.minimum(np.floor(density * 0.7 + 0.5), MAX_RELATIVE).astype(np.int8)
    return rel[inv]
