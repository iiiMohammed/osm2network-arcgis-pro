"""Put the edits of a user into new OSM data, before the network is split into modes, levels and turns.

An edit is a changes.Change. It belongs to the stretch of a way between two OSM nodes. The nodes find the stretch again
when the way was cut, joined to another one, turned around or got another id. In a year 0.3% to 3.3% of the segments of
Khobar, Riyadh and Berlin were cut and about 1% were under another way id (Geofabrik extracts of 2026-01-01 and 2026-12-25).
"""
import math
from collections import Counter, defaultdict

from . import changes as C
from . import edges as E
from . import rules

KEPT = "in the network"
SAME = "now in OSM too"
CHECK = "in the network, but OSM changed it too"
OVERRULED = "changed again by the tool"
OPEN = "not in the network"

KEEP_FIELD = "keep_edit"
KEYS = ("osm_id", "from_node", "to_node", "way_pos")
_AT = {name: i for i, name in enumerate(E.FIELD_NAMES)}
_SIZE = {name: size for name, kind, size, _ in E.FIELDS if kind == "TEXT"}
_CAST = {name: {"TEXT": str, "DOUBLE": float}.get(kind, lambda v: int(float(v))) for name, kind, _, _ in E.FIELDS}
_TIMES = {"car_min": "car_ok", "walk_min": "foot_ok", "bike_min": "bike_ok"}
_TURNED = {"FT": "TF", "TF": "FT"}
# what a turned line changes, apart from the one-way fields
_ENDS = ("ft_delay", "tf_delay", "f_elev", "t_elev")


# what belongs to an end or to the whole of a street, and cannot be given to its pieces
_WHOLE = ("length_m", "crossing_min", "wait_min", *_ENDS)
_KIND = {name: kind for name, kind, _, _ in E.FIELDS}
LIMITS = {"SHORT": 2 ** 15 - 1, "LONG": 2 ** 31 - 1, "DOUBLE": 1e300}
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
    limit = LIMITS.get(_KIND.get(change.field))
    if limit:
        return value is None or abs(value) <= limit     # also false for a value that is not a number
    return change.field not in _SIZE or len(value or "") <= _SIZE[change.field]


class Edit(object):
    """One edit and what became of it."""
    __slots__ = ("change", "state", "osm_now", "put", "oid")

    def __init__(self, change):
        self.change, self.state, self.osm_now, self.put, self.oid = change, OPEN, None, [], None


class _Finder(object):
    """Finds the edges between two nodes of a way."""

    def __init__(self, edges, ways, keys):
        wanted = {n for key in keys for n in key[1:3]}
        self.places = {}
        for way, _, refs in ways:
            if not wanted.isdisjoint(refs):
                self.places[way] = refs
        self.by_node = defaultdict(set)
        for way, refs in self.places.items():
            for n in wanted.intersection(refs):
                self.by_node[n].add(way)
        self.edges = defaultdict(list)
        for e in edges:
            way = int(e.values[0])
            if way in self.places:
                start = e.values[_AT["way_pos"]]
                self.edges[way].append((start, self.places[way].index(e.ends[1], start + 1), e))

    def find(self, key, length):
        """(edges, whether the line is turned, whether one edge is longer than the stretch), or None."""
        way, first, last, pos = key
        for start, _, e in self.edges.get(way, ()):
            if start == pos and e.ends == (first, last):
                return [e], False, False
        ways = self.by_node[first] & self.by_node[last]
        if way in ways:
            return self._on(way, first, last)
        found = [self._on(w, first, last) for w in ways]
        if len(found) != 1 or not found[0]:
            return None
        # another way between the same nodes can be another street
        size = sum(e.values[_AT["length_m"]] for e in found[0][0])
        return found[0] if length and not found[0][2] and abs(size - length) <= 1 + 0.01 * length else None

    def _on(self, way, first, last):
        refs = self.places[way]
        if refs.count(first) != 1 or refs.count(last) != 1 or first == last:
            return None
        a, b = refs.index(first), refs.index(last)
        low, high = min(a, b), max(a, b)
        at, inside = low, []
        for start, end, e in sorted(self.edges[way], key=lambda x: x[0]):
            if start <= low and high <= end and (start, end) != (low, high):
                return [e], a > b, True
            if start == at and end <= high:
                inside.append(e)
                at = end
        return (inside, a > b, False) if at == high else None


def _key(change):
    if len(change.key) != len(KEYS):
        return None
    try:
        return tuple(int(float(v)) if i in (0, 3) else int(v) for i, v in enumerate(change.key))
    except (TypeError, ValueError):
        return None


def from_marked(key, length, fields, values):
    """The values of a street with keep_edit in a network that has no record of the original, as edits without an original."""
    skip = {*KEYS, "length_m", "f_elev", "t_elev"}     # the tool measures and assigns these
    return [C.Change(C.VALUE, key, f, None, C.text(v), None, length) for f, v in zip(fields, values)
            if f not in skip and (v not in (None, "") or f in _CLEARED)]


def apply(edges, ways, changes, profile=rules.DEFAULT_PROFILE):
    """Change the edges as the user did. Returns (edges, edits, original, removed, extra).

    original: {id of edge: {field: OSM value}} of the edited fields, for the copy that shows the edits next time
    removed: edges of deleted streets
    extra: {id of edge: {field: text}} for the user's own fields
    """
    edges = list(edges)
    edits = [Edit(c) for c in changes]
    keep = {_key(c) for c in changes if c.field == KEEP_FIELD and c.mine == "1"}
    keys = {_key(c) for c in changes if c.kind in (C.VALUE, C.DELETED)} - {None}
    finder = _Finder(edges, ways, keys)
    lengths = {_key(c): c.length for c in changes if c.length}
    found = {key: finder.find(key, lengths.get(key)) for key in keys}
    by_field = defaultdict(list)        # (edge, field or None for a deleted street) -> edits
    edge_of = {}
    for edit in edits:
        c = edit.change
        place = found.get(_key(c)) if c.kind == C.DELETED or c.kind == C.VALUE and _fits(c) else None
        for e in place[0] if place else ():
            by_field[id(e), c.field].append((edit, place))
            edge_of[id(e)] = e
    original, extra, gone = defaultdict(dict), defaultdict(dict), set()
    fields_of = defaultdict(dict)
    for (edge, field), asked in by_field.items():
        if asked[0][1][2]:
            # the new edge is longer than the edited streets: they must cover all of it and agree
            length = edge_of[edge].values[_AT["length_m"]]
            total = sum(edit.change.length or 0 for edit, _ in asked)
            if abs(total - length) > 1 + 0.01 * length or not _agree(asked):
                continue
        elif not _agree(asked):
            continue
        fields_of[edge][field] = asked
    for edge, asked in fields_of.items():
        e = edge_of[edge]
        if None in asked:
            gone.add(edge)
            for edit, _ in asked[None]:
                edit.state = KEPT
            continue
        _edit(e, asked, keep, original[edge], extra[edge], profile)
    removed = [e for e in edges if id(e) in gone]
    return ([e for e in edges if id(e) not in gone], edits, {k: v for k, v in original.items() if v}, removed,
            {k: v for k, v in extra.items() if v})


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


def _edit(e, asked, keep, original, extra, profile):
    values = list(e.values)
    length = values[_AT["length_m"]]

    def put(field, value):
        values[_AT[field]] = value

    for field, group in asked.items():
        edit, place = group[0]
        if field not in _AT:
            extra[field] = edit.change.mine
            for other, _ in group:
                other.state = KEPT
            continue
        was, mine = _mine(edit, place)
        now = values[_AT[field]]
        if (len(place[0]) > 1 or place[2]) and field in _WHOLE or place[1] and field in _ENDS:
            continue
        if field == "car_kph" and not (mine and mine > 0):
            continue
        if field in _TIMES:
            if len(place[0]) > 1 and not edit.change.length:
                continue
            same, untouched = (_close(now and now / length, v) for v in (mine, was))
            value = None if mine is None else round(mine * length, 6)
            if not edit.change.length:
                same, untouched, value = _close(now, mine), _close(now, was), mine
        else:
            same, untouched, value = now == mine, now == was, mine
        forced = any(_key(other.change) in keep for other, _ in group)
        original[field] = now
        put(field, value)
        for other, _ in group:
            # one edit can go to several edges: report the one that needs a look
            state = SAME if same else KEPT if untouched or forced else CHECK
            if other.state != CHECK:
                other.state = state
                other.osm_now = C.text(now)
            other.put.append((e, field, value))

    # what follows from an edit, where the user did not set it too. The copy gets these values as well, so they are
    # not taken for edits the next time.
    if "name" in asked:
        for lang in ("ar", "en"):
            if values[_AT[lang + "_source"]] in (None, "name") and "name_" + lang not in asked:
                name = values[_AT["name"]]
                put("name_" + lang, name)
                put("lang_" + lang, lang if name else None)
                put(lang + "_source", "name" if name else None)
    speeds = {"walk_min": rules.WALK_SPEED, "bike_min": rules.BIKE_SPEED}
    for field, ok in _TIMES.items():
        if field in asked or ok not in asked and not (field == "car_min" and "car_kph" in asked):
            continue
        if not values[_AT[ok]]:
            put(field, None)
        elif values[_AT["highway"]] == "ferry" and "car_kph" not in asked:
            put(field, values[_AT["crossing_min"]])     # a ferry carries every mode at its own speed
        elif field != "car_min":
            put(field, _minutes(length, speeds[field]))
        else:
            kph = values[_AT["car_kph"]]
            if not kph:
                tags = {"highway": values[_AT["highway"]]}
                kph = rules.car_speed(tags, profile) or rules.car_speed({"highway": "service"}, profile)
                put("car_kph", float(kph))
            put(field, _minutes(length, kph))
    e.values = tuple(values)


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


class Edits(object):
    """The edits found in the roads together with those of earlier runs, and where they go.

    found: changes between the roads and their record
    rows: (ObjectID, change, state) of the layer of edits
    applied: keys of the deleted streets that an earlier run left out. When the user removed the row of one, it comes back
    everything: the roads or their record are gone, so the layer of edits is the only record left
    """

    def __init__(self, found, rows=(), everything=False, applied=()):
        rows = list(rows)
        listed = {_identity(change) for _, change, _ in rows}
        self.back = [c for c in found if c.kind == C.DELETED and c.key in applied and _identity(c) not in listed]
        found = [c for c in found if c not in self.back] if self.back else found
        now = {_identity(c) for c in found}
        self._keep = {_identity(c)[1] for c in found if c.field == KEEP_FIELD and c.mine == "1"}
        self._flagged, self.old_rows, again, seen = set(), [], [], set()
        for oid, change, state in rows:
            me = _identity(change)
            if state == CHECK:
                self._flagged.add(me)
            # what is in the network is found there, unless the user took it back
            wanted = everything or state in (None, OPEN, OVERRULED) or state == SAME and me[1] in self._keep
            if wanted and me not in now and me not in seen:
                seen.add(me)
                again.append((oid, change))
            else:
                self.old_rows.append(oid)
        self.changes = list(found) + [change for _, change in again]
        self._oids = [None] * len(found) + [oid for oid, _ in again]
        self.edges, self.edits, self.original, self.removed, self.extra = [], [], {}, [], {}
        self.recorded = not everything
        # whether the roads are there, the fields that the user added, and the records of all layers
        self.exists, self.own, self.records = True, [], {}

    def apply(self, edges, ways, profile=rules.DEFAULT_PROFILE):
        edges, self.edits, self.original, self.removed, self.extra = apply(edges, ways, self.changes, profile)
        for edit, oid in zip(self.edits, self._oids):
            edit.oid = oid
        self.edges = edges
        return edges

    def verify(self):
        verify(self.edits, self.original)
        for edit in self.edits:
            me = _identity(edit.change)
            # still not looked at: the user deletes the row after a look
            if edit.state == KEPT and me in self._flagged and me[1] not in self._keep:
                edit.state = CHECK

    def counts(self):
        return Counter(edit.state for edit in self.edits)
