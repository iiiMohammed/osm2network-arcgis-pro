"""Land parcels of the user: where cars and people can pass, by the use of the parcel.

                car                 on foot
  plot          no                  no
  park          no                  yes
  passage       no                  yes
  street        yes                 yes
  unknown       only suggested      only suggested

A loose end is not joined to a street across a parcel that its travel mode cannot cross. A parcel without a use
may be a plot or the land of a street, so the join is left to the user. A passage without a path in OSM or in the
user's streets is a place where a path may be missing. numpy only, no ArcGIS dependency.
"""
import math

import numpy as np

from . import fieldmap as F

USES = {"Building plot": "plot", "Park": "park", "Passage for walking": "passage", "Street": "street", "Unknown": None}
REASON = {"plot": "building plot in between", "park": "park in between", "passage": "passage for walking in between",
          None: "parcel of unknown use in between"}
WORDS = {
    "street": {"street", "streets", "road", "roads", "row", "highway", "شارع", "شوارع", "طريق", "طرق"},
    "passage": {"passage", "alley", "walkway", "pedestrian", "footpath", "path", "ممر", "ممرات", "مشاه"},
    "park": {"park", "parks", "garden", "gardens", "playground", "حديقه", "حدائق", "منتزه", "متنزه"},
    "plot": {"plot", "building", "residential", "commercial", "industrial", "retail", "office", "offices", "house",
             "houses", "housing", "townhouse", "townhouses", "villa", "villas", "apartment", "apartments", "school",
             "mosque", "hospital", "سكني", "سكنيه", "تجاري", "تجاريه", "صناعي", "مبنى", "مسكن", "فيلا", "عماره", "مدرسه",
             "مسجد", "مستشفى", "مكتبي"}}
NOISE_M = 1.0           # a parcel that covers less of the way than this is drawing noise
PATH_M = 5.0            # a path this close to a place in the passage is the path of that passage
MIN_PASSAGE_M = 10.0    # a shorter passage needs no path of its own


def guess(value):
    """The use that the words of a field value name, as a key of USES. A car park or two uses at once are unknown."""
    words = set(F._tokens(value))
    found = {use for use, known in WORDS.items() if words & known}
    if "car" in words or "parking" in words or len(found) != 1:
        return "Unknown"
    use = found.pop()
    return next(name for name, u in USES.items() if u == use)


class Parcels(object):
    """Parcels in memory: [(rings, use)], rings: [[(lon, lat), ...]] with holes as further rings."""

    def __init__(self, items=()):
        self.items = list(items)
        self._boxes = {}        # use -> its parcels and their boxes, for areas()

    def near(self, places):
        """The parcels that may lie within some 50 m of one of the places [(lon, lat)]."""
        return self.items

    def passages(self, box):
        """[rings] of the passages in the box (west, south, east, north)."""
        return [rings for rings, use in self.items if use == "passage"]

    def areas(self, box, use):
        """[rings] of the parcels with this use that may reach into the box (west, south, east, north)."""
        if use not in self._boxes:
            found = [rings for rings, u in self.items if u == use and len(rings) and len(rings[0])]
            self._boxes[use] = found, np.array([(*np.min(r[0], axis=0), *np.max(r[0], axis=0)) for r in found]).reshape(-1, 4)
        w, s, e, n = box
        found, b = self._boxes[use]
        return [found[k] for k in np.flatnonzero((b[:, 0] <= e) & (b[:, 2] >= w) & (b[:, 1] <= n) & (b[:, 3] >= s)).tolist()]


def inside(points, rings):
    """Which of the points lie in the polygon (even-odd rule, so holes count)."""
    points, out = np.asarray(points, float).reshape(-1, 2), np.zeros(len(points), bool)
    for ring in rings:
        a = np.asarray(ring, float)
        b = np.roll(a, -1, axis=0)
        for (x1, y1), (x2, y2) in zip(a, b):
            if y1 != y2:
                k = (points[:, 1] >= min(y1, y2)) & (points[:, 1] < max(y1, y2))
                out[k] ^= points[k, 0] < x1 + (points[k, 1] - y1) * (x2 - x1) / (y2 - y1)
    return out


def covered(p, q, rings):
    """Metres of the way from p to q that lie in the polygon."""
    p, d = np.asarray(p, float), np.asarray(q, float) - np.asarray(p, float)
    cuts = [0.0, 1.0]
    for ring in rings:
        a = np.asarray(ring, float)
        e = np.roll(a, -1, axis=0) - a
        den = d[0] * e[:, 1] - d[1] * e[:, 0]
        v = a - p
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (v[:, 0] * e[:, 1] - v[:, 1] * e[:, 0]) / den
            s = (v[:, 0] * d[1] - v[:, 1] * d[0]) / den
        cuts += t[(den != 0) & (t > 0) & (t < 1) & (s >= 0) & (s <= 1)].tolist()
    cuts = np.unique(cuts)
    mid = p + d * ((cuts[1:] + cuts[:-1]) / 2)[:, None]
    return float(np.diff(cuts)[inside(mid, rings)].sum() * np.hypot(*d))


def between(p, q, parcels, walk=False):
    """Why nobody can get from p to q in a car, or on foot, across the parcels [(rings, use)] in metres; None when free."""
    low, high = np.minimum(p, q), np.maximum(p, q)
    found = set()
    for rings, use in parcels:
        if use == "street" or walk and use in ("park", "passage"):
            continue
        a = np.asarray(rings[0], float)
        if (a.max(0) < low).any() or (a.min(0) > high).any():
            continue
        if covered(p, q, rings) >= NOISE_M:
            found.add(use)
    return next((REASON[use] for use in ("plot", "park", "passage", None) if use in found), None)


def length(rings):
    """The longest extent of a polygon in metres."""
    a = np.asarray(rings[0], float)
    a = a - a.mean(0)
    axis = np.linalg.svd(a, full_matrices=False)[2]
    return float(np.ptp(a @ axis.T, axis=0).max())


def without_path(passages, near_path):
    """[(point, metres)] of the passages where most places have no way for walking. near_path(points, metres) -> bools."""
    out = []
    for rings in passages:
        long = length(rings)
        if long < MIN_PASSAGE_M:
            continue
        a = np.asarray(rings[0], float)
        low, size = a.min(0), np.ptp(a, axis=0)
        area = max(abs(float(np.sum(a[:, 0] * np.roll(a[:, 1], -1) - a[:, 1] * np.roll(a[:, 0], -1)))) / 2, 1.0)
        step = max(min(area / long / 2, 5.0), 0.5)          # two places across the width of the passage
        step = max(step, math.sqrt(size[0] * size[1] / 20000.0))
        x, y = (np.arange(low[k] + step / 2, low[k] + size[k], step) for k in (0, 1))
        points = np.column_stack([v.ravel() for v in np.meshgrid(x, y)])
        points = points[inside(points, rings)]
        if len(points) and near_path(points, PATH_M).mean() < 0.5:
            middle = points[np.hypot(*(points - points.mean(0)).T).argmin()]
            out.append((middle, long))
    return out
