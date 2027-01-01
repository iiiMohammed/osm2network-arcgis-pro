"""Put the edits of a user into new OSM data, before the network is split into modes, levels and turns.

An edit is a changes.Change. It belongs to the stretch of a way between two OSM nodes. The nodes find the stretch again
when the way was cut, joined to another one, turned around or got another id. In a year 0.3% to 3.3% of the segments of
Khobar, Riyadh and Berlin were cut and about 1% were under another way id (Geofabrik extracts of 2026-01-01 and 2026-12-25).
"""
import math
from collections import Counter, defaultdict
from itertools import zip_longest

import numpy as np

from . import changes as C
from . import edges as E
from . import rules

KEPT = "in the network"
SAME = "now in OSM too"
CHECK = "in the network, but OSM changed it too"
OVERRULED = "changed again by the tool"
OPEN = "not in the network"
PENDING = "the run did not finish"

KEEP_FIELD = "keep_edit"
KEYS = ("osm_id", "from_node", "to_node", "way_pos")
_AT = {name: i for i, name in enumerate(E.FIELD_NAMES)}
_SIZE = {name: size for name, kind, size, _ in E.FIELDS if kind == "TEXT"}
_CAST = {name: {"TEXT": str, "DOUBLE": float}.get(kind, lambda v: int(float(v))) for name, kind, _, _ in E.FIELDS}
_TIMES = {"car_min": "car_ok", "walk_min": "foot_ok", "bike_min": "bike_ok"}
# what the tool fills in again after an edit of another field
_FOLLOWS = {"name_ar": ("name",), "name_en": ("name",), "car_min": ("car_kph", "car_ok"), "walk_min": ("foot_ok",),
            "bike_min": ("bike_ok",)}
_TURNED = {"FT": "TF", "TF": "FT"}
# what a turned line changes, apart from the one-way fields
_ENDS = ("ft_delay", "tf_delay", "f_elev", "t_elev")


# what belongs to an end or to the whole of a street, and cannot be given to its pieces
_WHOLE = ("length_m", "crossing_min", "wait_min", *_ENDS)
_KIND = {name: kind for name, kind, _, _ in E.FIELDS}
LIMITS = {"SHORT": 2 ** 15 - 1, "LONG": 2 ** 31 - 1, "DOUBLE": 1e300}
# what the network and the exit signs cannot do without
_NEEDED = {"highway", "oneway", "bike_oneway", "car_ok", "foot_ok", "bike_ok", "car_prv", "foot_prv", "bike_prv",
           "roundabout", "unpaved", "toll", "limited", "length_m", "f_elev", "t_elev", "ft_delay", "tf_delay"}
# lines of the user at most this many meters from both ends of a deleted street can stand for it
BESIDE = 10.0
# what a user can clear on a street of a network without a record
_CLEARED = ("name", "ref", "maxspeed_kph", "name_ar", "name_en")


def cast(field, value):
    """The value of a field from its text. A field of the user stays text."""
    return None if value is None else _CAST.get(field, str)(value)


def _close(a, b, part=1e-3):
    return a == b or None not in (a, b) and math.isclose(a, b, rel_tol=part)


def _fits(change):
    """Whether the value can be in the field. The user can also edit the layer of edits by hand."""
    try:
        cast(change.field, change.original)
        value = cast(change.field, change.mine)
    except (ValueError, OverflowError):
        return False
    if not change.field or value in (None, "") and change.field in _NEEDED:
        return False
    if change.field in ("oneway", "bike_oneway") and value not in ("FT", "TF", "B"):
        return False
    if change.field in ("car_ok", "foot_ok", "bike_ok") and value not in (0, 1):
        return False        # the network takes only 1 as open
    if change.field in ("ft_delay", "tf_delay", "crossing_min", "wait_min") and value is not None and not value >= 0:
        return False
    limit = LIMITS.get(_KIND.get(change.field))
    if limit:
        return value is None or -limit - 1 <= value <= limit     # also false for a value that is not a number
    return change.field not in _SIZE or len(value or "") <= _SIZE[change.field]


class Edit(object):
    """One edit and what became of it."""
    __slots__ = ("change", "state", "osm_now", "put", "oid", "fresh", "coords", "source")

    def __init__(self, change, oid=None, fresh=True):
        self.change, self.oid, self.fresh = change, oid, fresh
        self.state, self.osm_now, self.put = OPEN, None, []
        self.coords = None      # the line of the edge in WGS 84, where the saved line does not fit it
        self.source = change    # the edit that this one is a part of

    def on(self, e, original, mine):
        """The part of this edit on one edge. It has the key of the edge, so that the next run knows it again."""
        c = self.change
        key = tuple(e.values[_AT[k]] for k in KEYS)
        new = c._replace(key=key, original=original, mine=mine, length=e.values[_AT["length_m"]] if c.length else None)
        same = _identity(new) == _identity(c) and (original, mine) == (c.original, c.mine) and _close(new.length, c.length)
        part = Edit(new, self.oid if same else None, self.fresh)
        part.source = self.source
        if tuple(map(C.text, key)) != tuple(map(C.text, c.key)) or key[1] == key[2]:
            part.coords = e.coords      # only the line tells the direction of a street that ends where it begins
        return part


class _Finder(object):
    """Finds the edges between two nodes of a way."""

    def __init__(self, edges, ways, keys, before):
        self.before = before
        wanted = {n for key in keys for n in key[1:3]}
        self.places = defaultdict(list)     # a merged file can have several ways with one id, which are parts of a way
        self.by_node = defaultdict(set)
        for way, _, refs in ways:
            shared = wanted.intersection(refs)
            if shared:
                for n in shared:
                    self.by_node[n].add((way, len(self.places[way])))
                self.places[way].append(refs)
        self.all, self.at = edges, None
        self.edges = defaultdict(list)
        for e in edges:
            way, start = int(e.values[0]), e.values[_AT["way_pos"]]
            for part, refs in enumerate(self.places.get(way, ())):
                if start < len(refs) and refs[start] == e.ends[0] and e.ends[1] in refs[start + 1:]:
                    self.edges[way, part].append((start, refs.index(e.ends[1], start + 1), e))
                    break

    def find(self, key, length, shape=None):
        """(edges, whether the line is turned, whether one edge is longer than the stretch), or None.

        shape: the line of the edited street as WKB, in any coordinate system
        """
        way, first, last, pos = key
        same = None
        for part in range(len(self.places.get(way, ()))):
            for start, _, e in self.edges[way, part]:
                if start == pos and e.ends == (first, last):
                    # after OSM turned or cut a ring, its other side can have the key of the edited one
                    same = [e], False, False
                    if first == last or (not length or _as_long([e], length)) and not _other_side(shape, *same[:2]):
                        return same
        both = self.by_node[first] & self.by_node[last]
        own = [place for place in both if place[0] == way]
        if not own:
            place = self._elsewhere(way, first, last, both, length)
            return place if place and not _other_side(shape, *place[:2]) else None
        place = (self._on(own[0], first, last, length) if len(own) == 1 else None) or same
        if not place or place[2] or first == last:
            return place
        # OSM can have cut a ring, or begun it at another node. Then this can be its other side, which has another shape.
        # The length does not tell: it changes when a mapper draws the street again
        off = _off(shape, *place[:2])
        if off <= 0.05:
            return place
        elsewhere = self._elsewhere(way, first, last, both, length)
        if elsewhere and _off(shape, *elsewhere[:2]) < off - 0.05:
            return elsewhere
        # The edited part can be gone, and this is the rest of the ring: it runs the other way or over nodes where other parts
        # of the way met
        refs = self.places[own[0][0]][own[0][1]]
        rest = place[1] or self.before and ({n for e in place[0] for n in e.ends} - {first, last}) & self.before(way)
        return None if _other_side(shape, *place[:2]) or refs[0] == refs[-1] or rest else place

    def _elsewhere(self, way, first, last, places, length):
        if self.before is None or way < 0:      # the merge tool gives its numbers to other streets
            return None
        return self._other(first, last, places, length) or self._chain(way, first, last, length)

    def _other(self, first, last, places, length):
        # a way that was there beside the edited one is another street
        found = [self._on(place, first, last, length) for place in places if not {first, last} <= self.before(place[0])]
        if len(found) != 1 or not found[0]:
            return None
        # another way between the same nodes can be another street
        return found[0] if length and not found[0][2] and _as_long(found[0][0], length) else None

    def _chain(self, way, first, last, length):
        """The edges of the way and of new ways that together lead from one node to the other over the same length.

        OSM gives a part of a way another id when a mapper splits it. Two such paths are no answer.
        """
        if not length or first == last:
            return None
        if self.at is None:
            self.at = defaultdict(list)
            for e in self.all:
                for a, b in (e.ends, e.ends[::-1]):
                    self.at[a].append((b, e, a != e.ends[0]))
        spare, found, steps = 1 + 0.01 * length, [], 0
        open_paths = [(first, 0.0, ())]
        while open_paths:
            node, size, path = open_paths.pop()
            for other, e, turned in self.at[node]:
                steps += 1
                more = size + e.values[_AT["length_m"]]
                if steps > 20000 or len(found) > 1:
                    return None
                if more > length + spare or any(e is used for used, _ in path):
                    continue
                there = self.before(int(e.values[0])) if int(e.values[0]) != way else ()
                if there and (set(e.ends) <= there or {first, last} <= there):
                    continue        # it was there beside the edited street
                if other == last:
                    if more >= length - spare:
                        found.append((*path, (e, turned)))
                else:
                    open_paths.append((other, more, (*path, (e, turned))))
        if len(found) != 1 or len({turned for _, turned in found[0]}) != 1:
            return None
        turned = found[0][0][1]
        return [e for e, _ in found[0]][::-1 if turned else 1], turned, False      # in the order of the way, as in _between

    def _on(self, place, first, last, length):
        refs = self.places[place[0]][place[1]]
        spots = [(a, b) for a, n in enumerate(refs) if n == first for b, m in enumerate(refs) if m == last
                 and (a != b if first != last else a < b)]
        found = [self._between(place, *spot) for spot in spots]
        if len(spots) == 1:
            return found[0]
        # a closed way has its first node twice: the length tells which side was edited
        found = [f for f in found if f and not f[2] and length and _as_long(f[0], length)]
        return found[0] if len(found) == 1 else None

    def _between(self, place, a, b):
        low, high = min(a, b), max(a, b)
        at, inside = low, []
        for start, end, e in sorted(self.edges[place], key=lambda x: x[0]):
            if start <= low and high <= end and (start, end) != (low, high):
                return [e], a > b, True
            if start == at and end <= high:
                inside.append(e)
                at = end
        return (inside, a > b, False) if at == high else None


def _bend(points):
    """How far a line bends away from the straight line between its ends: 0 for none, 0.3 for half a circle. Left or right
    gives the sign."""
    x, y = points[0]
    if abs(x) <= 360 and abs(y) <= 90:      # degrees: in the shape that a map projection gives the line
        points = [(a * math.cos(math.radians(y)), b) for a, b in points]
    size = sum(map(math.dist, points, points[1:]))
    return C.winding(points) / size ** 2 if size else 0.0


def _bends(shape, edges, turned):
    """The bends of the edited street and of the edges, or None."""
    was = [p for part in C.parts(shape) for p in part] if shape and len(shape) >= 9 else []     # shorter is no line
    return (_bend(was), _bend([p for e in edges for p in e.coords]) * (-1 if turned else 1)) if was else None


def _off(shape, edges, turned):
    """How much the edges bend in another way than the edited street did."""
    bends = _bends(shape, edges, turned)
    return abs(bends[0] - bends[1]) if bends else 0.0


def _other_side(shape, edges, turned):
    """Whether the edges bend to the other side of the line between their ends than the edited street did."""
    was, now = _bends(shape, edges, turned) or (0, 0)
    # a street that is nearly straight can bend to both sides when a mapper draws it again
    return was * now < 0 and min(abs(was), abs(now)) > 0.02 and max(abs(was), abs(now)) > 0.1


def _as_long(edges, length):
    return abs(sum(e.values[_AT["length_m"]] for e in edges) - length) <= 1 + 0.01 * length


def _key(change):
    if len(change.key) != len(KEYS):
        return None
    try:
        return tuple(int(float(v)) if i in (0, 3) else int(v) for i, v in enumerate(change.key))
    except (TypeError, ValueError):
        return None


def _same_place(key, place, length, ends):
    """Whether the edges are where the edited street was. Merging a layer again can give its numbers to other streets.

    ends: ((lon, lat), (lon, lat)) of the edited street
    """
    if not place or min(key[:3]) > 0:
        return place
    edges, turned, longer = place
    if longer or not ends or not length or not _as_long(edges, length):
        return None
    first, last = edges[0].coords[0], edges[-1].coords[-1]
    if turned:
        first, last = edges[-1].coords[-1], edges[0].coords[0]
    far = max(E.haversine(*a, *b) for a, b in zip(ends, (first, last)))
    return place if far <= 1 else None


def _around(place, shape):
    """The place of a street that ends where it begins. Its nodes do not tell whether OpenStreetMap turned it, its line does."""
    edges, turned, longer = place
    old, new = [p for part in C.parts(shape) for p in part], [p for e in edges for p in e.coords]
    if longer or not old or any(a.coords[-1] != b.coords[0] for a, b in zip(edges, edges[1:])):
        return place
    return edges, C.winding(old) * C.winding(new) < 0, longer


def from_marked(key, length, fields, values, shape=None, saved=None):
    """The values of a street with keep_edit in a network that has no record of the original, as edits without an original.

    saved: {lower-case field: change} of the street in the layer of edits. When a run stopped before it wrote the record, these
        are the edits of the street. Only what the user changed in them after that run is new.
    """
    skip = {*KEYS, "length_m", "f_elev", "t_elev"}     # the tool measures and assigns these
    now = [C.Change(C.VALUE, key, f, None, C.text(v), shape, length) for f, v in zip(fields, values) if f not in skip]
    if saved and KEEP_FIELD in saved:
        known = [(c, saved[c.field.lower()]) for c in now if c.field.lower() in saved]
        return [c._replace(original=was.original) for c, was in known if (c.mine or None) != (was.mine or None)]
    return [c for c in now if c.mine or c.field in _CLEARED]


def apply(edges, ways, changes, profile=rules.DEFAULT_PROFILE, oids=(), before=None, near=C.TOLERANCE,
          ends=None, gone_before=()):
    """Change the edges as the user did. Returns (edges, edits, original, removed, extra).

    oids: for each change its row in the layer of edits, or None when it was found in the roads now. That one wins.
    before: gives the OSM nodes at which the edges of a way began and ended in the edited roads. Without it, an edit
        cannot go to a way with another id
    ends: gives the first and last (lon, lat) of a change, or None
    near: C.TOLERANCE in the units of the lines
    gone_before: the rows of deleted streets that an earlier run left out of the network
    edits: one for each edge and field, and one for each change that is not or not completely in the network
    original: {id of edge: {field: OSM value}} of the edited fields, for the copy that shows the edits next time
    removed: edges of deleted streets
    extra: {id of edge: {field: text}} for the user's own fields
    """
    edges = list(edges)
    edits = [Edit(c, oid, oid is None) for c, oid in zip_longest(changes, oids)]
    keep = {_key(c) for c in changes if c.field == KEEP_FIELD and c.mine == "1"}
    keys = {_key(c) for c in changes if c.kind in (C.VALUE, C.DELETED)} - {None}
    finder = _Finder(edges, ways, keys, before)
    by_age = [edit.change for edit in sorted(edits, key=lambda edit: edit.fresh)]      # what the roads show now wins
    lengths = {_key(c): c.length for c in by_age if c.length}
    shapes = {_key(c): c.shape for c in by_age if c.kind in (C.VALUE, C.DELETED)}
    found = {key: finder.find(key, lengths.get(key), shapes.get(key)) for key in keys}
    # these have the line from before the edit. An older row of a moved line does not
    numbered = {_key(c): c for c in by_age if c.kind in (C.VALUE, C.DELETED) and c.shape and _key(c)
                and min(_key(c)[:3]) < 0} if ends else {}
    found = {key: _same_place(key, place, lengths.get(key), numbered.get(key) and ends(numbered[key]))
             for key, place in found.items()}
    # lines of earlier runs are not in the roads, where the user deleted a street now
    now = [edit.change for edit in edits if edit.fresh]
    firm = {id(edit.change) for edit in edits if edit.fresh or edit.oid in gone_before}
    covered = _covered(now, near) | _covered(changes, near) - firm
    by_field = defaultdict(list)        # (edge, field or None for a deleted street) -> edits
    edge_of, places = {}, defaultdict(list)
    for edit in edits:
        c = edit.change
        place = None
        if c.kind == C.DELETED and id(c) not in covered or c.kind == C.VALUE and _fits(c):
            place = found.get(_key(c))
            if place and c.shape and numbered.get(_key(c), c) is not c:
                place = _same_place(_key(c), place, c.length, ends(c))      # an older row can be of another street
            if place and c.shape and _key(c)[1] == _key(c)[2]:
                place = _around(place, c.shape)
        for e in place[0] if place else ():
            by_field[id(e), c.field].append((edit, place))
            places[id(edit)].append((id(e), c.field))
            edge_of[id(e)] = e
    original, extra, gone, done = defaultdict(dict), defaultdict(dict), set(), {}
    fields_of = defaultdict(dict)
    for (edge, field), asked in by_field.items():
        if any(edit.fresh for edit, _ in asked):
            asked = [(edit, place) for edit, place in asked if edit.fresh]
        if asked[0][1][2]:
            # the new edge is longer than the edited streets: they must cover all of it and agree
            length = edge_of[edge].values[_AT["length_m"]]
            total = sum(edit.change.length or 0 for edit, _ in asked)
            if abs(total - length) > 1 + 0.01 * length or not _agree(asked):
                continue
        elif not _agree(asked):
            continue
        fields_of[edge][field] = asked
    edited = {edge_of[edge].values[0] for edge in fields_of}
    tags_of = {way: tags for way, tags, _ in ways if way in edited}
    for edge, asked in fields_of.items():
        e = edge_of[edge]
        if None in asked:
            gone.add(edge)
            first = asked[None][0][0]
            done[edge, None] = first, first.on(e, first.change.original, None)
            done[edge, None][1].state = KEPT
            continue
        done.update(_edit(e, asked, keep, original[edge], extra[edge], profile, tags_of[e.values[0]]))
    removed = [e for e in edges if id(e) in gone]
    out = []
    for edit in edits:
        mine = places[id(edit)]
        out += [done[place][1] for place in mine if place in done and done[place][0] is edit]
        if not mine or any(place not in done and not (place[0] in gone and place[1]) for place in mine):
            out.append(edit)
    return ([e for e in edges if id(e) not in gone], out, {k: v for k, v in original.items() if v}, removed,
            {k: v for k, v in extra.items() if v})


def _covered(changes, near):
    """ids of the deleted streets that new or changed lines of the user replace: the lines lead from one end to the other.

    Such lines are not put back yet. Without the deleted street the network would have a gap. The user can have merged two
    streets, or have drawn the street again in several parts or beside the old place.
    """
    beside = near * BESIDE / C.TOLERANCE
    lines = [part for c in changes if c.kind in (C.SHAPE, C.ADDED) for part in C.parts(c.shape) if len(part) > 1]
    gone = [(c, [p for part in C.parts(c.shape) for p in part]) for c in changes if c.kind == C.DELETED] if lines else []
    gone = [(c, points) for c, points in gone if points]
    if not gone:
        return set()
    boxes = np.array([[min(xs), min(ys), max(xs), max(ys)] for xs, ys in (zip(*line) for line in lines)])
    boxes += [-beside, -beside, beside, beside]

    def touching(point, near=beside):
        x, y = point
        hits = np.flatnonzero((boxes[:, 0] <= x) & (boxes[:, 1] <= y) & (boxes[:, 2] >= x) & (boxes[:, 3] >= y))
        return [i for i in hits.tolist() if C.distance(point, lines[i]) <= near]
    group = list(range(len(lines)))         # lines that meet are in one group

    def head(i):
        while group[i] != i:
            group[i] = i = group[group[i]]
        return i
    for i, line in enumerate(lines):
        for end in (line[0], line[-1]):
            for other in touching(end):
                group[head(i)] = head(other)
    out = set()
    for c, points in gone:
        start, end = points[0], points[-1]
        if math.dist(start, end) <= beside:         # nearly a loop: the lines must lead to its far side
            end = max(points, key=lambda p: math.dist(start, p))
        # one line at one end of a short street leads nowhere
        close = max(near, min(beside, math.dist(start, end) / 4))
        first, last = ({head(i) for i in touching(p, close)} for p in (start, end))
        if first & last:
            out.add(id(c))
    return out


def _agree(asked):
    values = [_mine(*a)[1] for a in asked]
    return all(v == values[0] or asked[0][0].change.field in _TIMES and _close(v, values[0]) for v in values)


def _mine(edit, place):
    """(value before the edit, value of the user), turned with the line."""
    c, turned = edit.change, place[1]
    was, mine = cast(c.field, c.original), cast(c.field, c.mine)
    if turned and c.field in ("oneway", "bike_oneway"):
        return _TURNED.get(was, was), _TURNED.get(mine, mine)
    if c.field in _TIMES and c.length:      # as a speed: a piece of the street takes a part of the time
        return tuple(None if v is None else v / c.length for v in (was, mine))
    return was, mine


def _minutes(length, kph):
    return round(length / 1000.0 / kph * 60.0, 6)


def _edit(e, asked, keep, original, extra, profile, tags):
    """Change one edge. Returns {(edge, field): (the edit that was used, its part on this edge)}.

    tags: of its way in OpenStreetMap
    """
    values, before, done = list(e.values), e.values, {}
    length = values[_AT["length_m"]]

    def put(field, value):
        values[_AT[field]] = value

    for field, group in asked.items():
        edit, place = group[0]
        if field not in _AT:
            extra[field] = edit.change.mine
            done[id(e), field] = edit, edit.on(e, edit.change.original, edit.change.mine)
            done[id(e), field][1].state = KEPT
            continue
        was, mine = _mine(edit, place)
        now = values[_AT[field]]
        if (len(place[0]) > 1 or place[2]) and field in _WHOLE or place[1] and field in _ENDS:
            continue
        if field == "car_kph" and not (mine and mine > 0):
            continue
        if field in _TIMES:
            ok = _TIMES[field]
            is_open = _mine(*asked[ok][0])[1] if ok in asked else values[_AT[ok]]
            if mine is None and is_open or mine is not None and mine < 0:
                continue        # the network reads an empty time as 0, so the street would be free
            if len(place[0]) > 1 and not edit.change.length:
                continue
            same, untouched = (_close(now and now / length, v) for v in (mine, was))
            value = None if mine is None else round(mine * length, 6)
            if not edit.change.length:
                same, untouched, value = _close(now, mine), _close(now, was), mine
        else:
            same, untouched, value = now == mine, now == was, mine
        forced = any(_key(other.change) in keep for other, _ in group)
        if same:                # times can differ a little: the roads and their record must not
            value = now
        original[field] = now
        put(field, value)
        if field in _TIMES and edit.change.length and was is not None:
            was = round(was * length, 6)
        part = edit.on(e, C.text(was), C.text(value))
        part.state = SAME if same else KEPT if untouched or forced else CHECK
        part.osm_now = C.text(now)
        part.put.append((e, field, value))
        done[id(e), field] = edit, part

    # what follows from an edit, where the user did not set it too. The copy gets these values as well, so they are
    # not taken for edits the next time.
    if "name" in asked:
        for lang in ("ar", "en"):
            if values[_AT[lang + "_source"]] in (None, "name") and "name_" + lang not in asked:
                name = values[_AT["name"]]
                put("name_" + lang, name)
                put("lang_" + lang, lang if name else None)
                put(lang + "_source", "name" if name else None)
    push = values[_AT["highway"]] in rules.BIKE_PUSH_HIGHWAYS
    speeds = {"walk_min": rules.WALK_SPEED, "bike_min": rules.BIKE_PUSH if push else rules.BIKE_SPEED}
    for field, ok in _TIMES.items():
        if (id(e), field) in done or ok not in asked and not (field == "car_min" and "car_kph" in asked):
            continue
        if not values[_AT[ok]]:
            put(field, None)
        elif before[_AT[ok]] and before[_AT[field]] and not (field == "car_min" and "car_kph" in asked):
            continue        # OSM allows it too, so the time is right already
        elif values[_AT["highway"]] == "ferry" and not (field == "car_min" and "car_kph" in asked):
            put(field, values[_AT["crossing_min"]])     # a ferry carries every mode at its own speed
        elif field != "car_min":
            put(field, _minutes(length, speeds[field]))
        else:
            kph = values[_AT["car_kph"]]
            if not kph:
                # as for every other street of the profile, with the class and the limit that the user set
                tags = {**tags, "highway": values[_AT["highway"]]}
                if "maxspeed_kph" in asked:
                    tags["maxspeed"] = C.text(values[_AT["maxspeed_kph"]])
                kph = rules.car_speed(tags, profile, area=e.area) or rules.car_speed({"highway": "service"}, profile)
                put("car_kph", float(kph))
            put(field, _minutes(length, kph))
    e.values = tuple(values)
    return done


def verify(edits, original):
    """Find edits that a later step changed again. Edges outside the largest connected network are closed, for example.

    The copy then keeps the value of the tool, or that value would be taken for an edit of the user next time.
    """
    for edit in edits:
        for e, field, value in edit.put:
            if e.values[_AT[field]] != value:
                edit.state = OVERRULED
                original.get(id(e), {}).pop(field, None)


def _identity(change):
    """What makes two edits the same one. Edits of new lines and of pieces have no key of their own."""
    key = tuple(map(C.text, change.key))
    return (change.kind, key + (None,) * (len(KEYS) - len(key)), change.field,
            change.shape if change.kind in (C.ADDED, C.PART) or not all(key) or len(key) < len(KEYS) else None)


def _way_and_nodes(change):
    way, *nodes = map(C.text, change.key[:3])
    return {("way", way), *(("node", node) for node in nodes)}


class Edits(object):
    """The edits found in the roads together with those of earlier runs, and where they go.

    found: changes between the roads and their record
    rows: (ObjectID, change, state) of the layer of edits
    applied: keys of the deleted streets that an earlier run left out. When the user removed the row of one, it comes back
    everything: the roads or their record are gone, so the layer of edits is the only record left
    """

    def __init__(self, found, rows=(), everything=False, applied=()):
        rows, names = list(rows), {name: name for name in E.FIELD_NAMES}
        for c in (*found, *(c for _, c, _ in rows)):        # ArcGIS does not tell "Width" from "width"
            names.setdefault((c.field or "").lower(), c.field)
        found = [c._replace(field=names[(c.field or "").lower()]) for c in found]
        rows = [(oid, c._replace(field=names[(c.field or "").lower()]), state) for oid, c, state in rows]
        listed = {_identity(change) for _, change, _ in rows}
        # a run that stopped before the new roads can have written rows for streets that these roads do not have
        shown = {_identity(c) for c in found}
        stopped = {place for _, c, state in rows if state == PENDING and c.kind == C.DELETED and _identity(c) not in shown
                   for place in _way_and_nodes(c)}
        self.back = [c for c in found if c.kind == C.DELETED and c.key in applied and _identity(c) not in listed
                     and not stopped & _way_and_nodes(c)]
        found = [c for c in found if c not in self.back] if self.back else found
        now = {_identity(c) for c in found}
        # a line that the user moved earlier says nothing about a street that is deleted now
        now |= {_identity(c._replace(kind=C.SHAPE)) for c in found if c.kind == C.DELETED}
        marks = [*found, *(c for _, c, _ in rows)] if everything else found
        self._keep = {_identity(c)[1] for c in marks if c.field == KEEP_FIELD and c.mine == "1"}
        self._flagged, self.old_rows, again, seen = set(), [], [], set()
        # edits that were there already when the user set a name or time back to OSM. A newer one changes these as always
        active = {_identity(c)[1:3] for _, c, state in rows if state != SAME and c.kind == C.VALUE}
        for oid, change, state in rows:
            me = _identity(change)
            if state == CHECK:
                self._flagged.add(me)
            # what is in the network is found there, unless the user took it back
            wanted = (state in (None, OPEN, OVERRULED) or state == SAME and (
                          me[1] in self._keep or any((me[1], field) in active for field in _FOLLOWS.get(change.field, ())))
                      or everything and state != SAME)
            if wanted and me not in now and me not in seen:
                seen.add(me)
                again.append((oid, change))
            else:
                self.old_rows.append(oid)
        self._gone = {oid for oid, change, state in rows if change.kind == C.DELETED and state in (KEPT, PENDING, CHECK)}
        self.changes = list(found) + [change for _, change in again]
        self._oids = [None] * len(found) + [oid for oid, _ in again]
        self.edges, self.edits, self.original, self.removed, self.extra = [], [], {}, [], {}
        self.recorded = not everything
        # whether the roads are there, the fields that the user added, and the records of all layers
        self.exists, self.own, self.records = True, [], {}
        self.before, self.near, self.ends = None, C.TOLERANCE, None      # see apply
        self.reference = None       # the coordinate system of the lines
        self.definitions = {}       # {lower-case name: definition} of the user's fields that edits of earlier runs have
        self.drawn = []             # ObjectIDs of the streets that the user drew in the roads
        self.unsaved = []           # fields of the user with values that cannot be put back

    def apply(self, edges, ways, profile=rules.DEFAULT_PROFILE):
        edges, self.edits, self.original, self.removed, self.extra = apply(edges, ways, self.changes, profile, self._oids,
                                                                                    self.before, self.near, self.ends, self._gone)
        self.old_rows += sorted({oid for oid in self._oids if oid is not None} - {edit.oid for edit in self.edits})
        self.edges = edges
        return edges

    def verify(self):
        verify(self.edits, self.original)
        for edit in self.edits:
            me = _identity(edit.source)
            # still not looked at: the user deletes the row after a look
            if edit.state == KEPT and me in self._flagged and me[1] not in self._keep:
                edit.state = CHECK

    def counts(self):
        return Counter(edit.state for edit in self.edits)
