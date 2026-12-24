"""Exit signs for driving directions, from the OSM destination tags.

ArcGIS reads highway signs from a signpost feature class and a table that lists
the street features of each signpost's maneuver (Esri: "Signposts",
https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/signposts.html).

OSM puts the text of a sign on the road that leaves the junction (wiki:
Key:destination), so each signpost here is a maneuver of two edges: an approach
to the node where the signed way starts, and the first edge of that way.

* ExitName: junction:ref of the way, or the exit number (ref) of the
  motorway_junction node for a link that leaves a road that is not a link.
* Branch: destination:ref (route numbers) and destination:street.
* Toward: destination.

Signs per lane (destination:lanes) are not used: they do not say which exit
they belong to without knowing the lane. Standard library only.
"""
from . import rules
from .edges import FIELD_NAMES

MAX_NAMES = 10    # Esri: at most 10 branches and 10 destinations per signpost
TEXT = 255
FIELDS = ([("ExitName", "TEXT", TEXT, "Exit number")]
          + [f for k in range(MAX_NAMES) for f in (
              ("Branch%d" % k, "TEXT", TEXT, None), ("Branch%dDir" % k, "TEXT", 16, None),
              ("Branch%dLng" % k, "TEXT", 8, None), ("Branch%dClass" % k, "SHORT", None, None))]
          + [f for k in range(MAX_NAMES) for f in (
              ("Toward%d" % k, "TEXT", TEXT, None), ("Toward%dLng" % k, "TEXT", 8, None),
              ("Toward%dClass" % k, "SHORT", None, None))])
STREET_FIELDS = [("SignpostID", "LONG", None, None), ("Sequence", "LONG", None, None),
                 ("EdgeFCID", "LONG", None, None), ("EdgeFID", "LONG", None, None),
                 ("EdgeFrmPos", "DOUBLE", None, None), ("EdgeToPos", "DOUBLE", None, None)]
INDEXED = ("SignpostID", "Sequence", "EdgeFCID", "EdgeFID")   # Esri recommends an index on each
STREET_NAME, ROUTE_NUMBER = 0, 1   # Branch/Toward class values

_COL = {n: FIELD_NAMES.index(n) for n in ("osm_id", "highway", "oneway", "car_ok", "f_elev", "t_elev")}


class Signpost(object):
    __slots__ = ("coords", "values", "maneuver")

    def __init__(self, coords, values, maneuver):
        self.coords = coords        # [(lon, lat), ...] in WGS84, in the direction of travel
        self.values = values        # tuple in FIELDS order
        self.maneuver = maneuver    # [(index of the edge, True if traveled along its line), ...]


def _split(value):
    return [p.strip()[:TEXT] for p in (value or "").split(";") if p.strip()]


def _names(tags, key, languages, suffix):
    """[(text, language or None)] of a name key, in sign order, with the languages of a name together."""
    by_lang = []
    for lang, variants in languages:
        values = next((v for v in (_split(tags.get(k + suffix)) for k in variants) if v), None)
        if values:
            by_lang.append((lang, values))
    plain = _split(tags.get(key + suffix))
    # the plain value repeats one of the languages; keep it when a language is missing
    known = {v for _, values in by_lang for v in values}
    if plain and len(by_lang) < len(languages) and not set(plain) <= known:
        by_lang.insert(0, (None, plain))
    longest = max((len(v) for _, v in by_lang), default=0)
    return [(values[k], lang) for k in range(longest) for lang, values in by_lang if k < len(values)]


def sign(tags, forward=True):
    """(exit number, branches, towards) signed for one direction of a way, or None.

    Branches and towards are lists of (text, language or None, class). The plain keys
    describe a one-way road; two-way roads use :forward and :backward.
    """
    way = rules.oneway(tags)
    suffixes = [":forward" if forward else ":backward"]
    if way == ("FT" if forward else "TF"):
        suffixes.append("")

    def pick(read):
        return next((v for v in map(read, suffixes) if v), None)

    towards, streets = (pick(lambda s, key=key, langs=langs: _names(tags, key, langs, s)) or []
                        for key, langs in rules.SIGN_NAME_KEYS)
    refs = pick(lambda s: _split(tags.get("destination:ref" + s))) or []
    number = pick(lambda s: _split(tags.get("junction:ref" + s)))
    branches = [(r, None, ROUTE_NUMBER) for r in refs] + [(t, lang, STREET_NAME) for t, lang in streets]
    if not (number or branches or towards):
        return None
    return " / ".join(number)[:TEXT] if number else None, branches, [(t, lang, STREET_NAME) for t, lang in towards]


def _values(number, branches, towards):
    row = [number]
    for k in range(MAX_NAMES):
        text, lang, kind = branches[k] if k < len(branches) else (None, None, None)
        row += [text, None, lang, kind]
    for k in range(MAX_NAMES):
        row += towards[k] if k < len(towards) else (None, None, None)
    return tuple(row)


def build(edges, ways, exits, log=print):
    """Signposts of the driving network.

    edges: the built edges, after their access and levels are final. ways: (id, tags,
    refs) as read. exits: {node ID: exit number} of the motorway junctions. A signpost is
    made for each approach that has another way out, so a sign is only given where
    there is a choice.
    """
    starts = {}    # (way, node, forward) -> sign, where a signed way or a possible exit starts
    for wid, tags, refs in ways:
        if len(refs) < 2:
            continue
        for forward, node in ((True, refs[0]), (False, refs[-1])):
            found = sign(tags, forward)
            if found or (node in exits and tags.get("highway", "").endswith("_link")):
                starts[wid, node, forward] = found or (None, [], [])
    nodes = {node for _, node, _ in starts}
    arrive, leave = {}, {}
    for i, e in enumerate(edges):
        if e.ends[0] not in nodes and e.ends[1] not in nodes:
            continue
        v = e.values
        if not v[_COL["car_ok"]] or e.ends[0] == e.ends[1]:
            continue
        for forward in (True, False):
            if v[_COL["oneway"]] not in ("B", "FT" if forward else "TF"):
                continue
            (a, la), (b, lb) = (e.ends[0], v[_COL["f_elev"]]), (e.ends[1], v[_COL["t_elev"]])
            if not forward:
                (a, la), (b, lb) = (b, lb), (a, la)
            if a in nodes:
                leave.setdefault((a, la), []).append((i, forward))
            if b in nodes:
                arrive.setdefault((b, lb), []).append((i, forward))

    def link(i):
        return edges[i].values[_COL["highway"]].endswith("_link")

    out = []
    for (node, level), exits_here in leave.items():
        for i, forward in exits_here:
            found = starts.get((int(edges[i].values[_COL["osm_id"]]), node, forward))
            if not found:
                continue
            for j, along in arrive.get((node, level), ()):
                if j == i or all(k in (i, j) for k, _ in exits_here):
                    continue
                number, branches, towards = found
                if not number and link(i) and not link(j):
                    number = exits.get(node)
                if not (number or branches or towards):
                    continue
                approach = edges[j].coords if along else edges[j].coords[::-1]
                leaving = edges[i].coords if forward else edges[i].coords[::-1]
                out.append(Signpost(list(approach) + list(leaving[1:]), _values(number, branches, towards),
                                    [(j, along), (i, forward)]))
    numbered = sum(1 for s in out if s.values[0])
    log("exit signs: %d, %d with an exit number" % (len(out), numbered))
    return out
