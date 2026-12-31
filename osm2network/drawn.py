"""Put the streets that a user drew in the roads into new OSM data, with the method of Merge Streets With OSM.

merge.merge connects them to the streets of OSM, also between two junctions, and leaves out what OSM has by now.
"""
import json
import zlib
from collections import Counter

import numpy as np

from . import changes as C, merge as M, rules

# the lines go back as they were drawn, and no street of OSM changes
OPTIONS = {"align": False, "bend": False, "join": "none", "links": False, "names": "osm", "match_m": 3.0}
_TAGS = {"highway": "highway", "name": "name", "ref": "ref", "maxspeed_kph": "maxspeed", "car_kph": rules.SPEED_TAG,
         "name_ar": "name:ar", "name_en": "name:en", "osm_layer": "layer", "osm_bridge": "bridge", "osm_tunnel": "tunnel"}
_ONEWAY = {"FT": "yes", "TF": "-1", "B": "no"}
_FLAGS = {"car_ok": "motor_vehicle", "foot_ok": "foot", "bike_ok": "bicycle"}


def tags(values):
    """OSM tags for the values of a drawn street."""
    out = {tag: C.text(values[name]) for name, tag in _TAGS.items() if values.get(name) not in (None, "", 0)}
    if values.get("oneway") in _ONEWAY:
        out["oneway"] = _ONEWAY[values["oneway"]]
    if values.get("bike_oneway") == "B" and out.get("oneway") in ("yes", "-1"):
        out["oneway:bicycle"] = "no"
    out.update({tag: "yes" if values[name] else "no" for name, tag in _FLAGS.items() if values.get(name) is not None})
    if values.get("roundabout"):
        out["junction"] = "roundabout"
    if values.get("toll"):
        out["toll"] = "yes"
    return out


def add(ways, ids, lons, lats, streets, log=print):
    """(ways, ids, lons, lats, {new way id: number of its street}) with the drawn streets.

    streets: [([(lon, lat), ...], values as JSON)]. One without a class of road is left out: nobody knows who may use it.
    """
    user, numbers = [], []
    for n, (line, values) in enumerate(streets):
        try:
            own = tags({k.lower(): v for k, v in json.loads(values or "{}").items()})
        except (ValueError, AttributeError):        # a row that was typed by hand
            continue
        if rules.is_routable(own):
            user.append((line, own))
            numbers.append(n)
    if not user or ids.min() < 0 or min(way[0] for way in ways) < 0:       # merge cannot add to a merged file
        return ways, ids, lons, lats, {}
    out, *nodes, report = M.merge(ways, ids, lons, lats, user, M.Options(**OPTIONS), log=log)
    ids, lons, lats, name = _by_place(*nodes)
    # the id of a new way comes from its line and not from its place in the list, for the same reason
    old, new, count, found = {way: own for way, own, _ in ways}, iter(report["new_ways"]), Counter(), {}
    for k, (way, own, refs) in enumerate(out):
        if way < 0:
            n = next(new)
            line = zlib.crc32(repr([(round(x, 6), round(y, 6)) for x, y in user[n][0]]).encode())
            count[line] += 1
            way = -(line * 1000 + count[line])
            found[way] = numbers[n]
        out[k] = way, old.get(way, own), [name.get(n, n) for n in refs]
    return out, ids, lons, lats, found


def _by_place(ids, lons, lats):
    """Name each new node after its place, so that it has the same id in the next run and edits beside it are found."""
    ids = np.array(ids, np.int64)
    new = np.flatnonzero(ids < 0)
    places = -(np.rint((lons[new] + 180) * 1e6).astype(np.int64) * 10 ** 9 + np.rint((lats[new] + 90) * 1e6).astype(np.int64) + 1)
    if len(np.unique(places)) < len(new):
        return ids, lons, lats, {}
    name = dict(zip(ids[new].tolist(), places.tolist()))
    ids[new] = places
    order = np.argsort(ids, kind="stable")
    return ids[order], lons[order], lats[order], name
