"""Map a user's attribute fields and values to OSM tags.

suggest() proposes a mapping from field names and the values in them. The user confirms or
edits it, it can be saved as JSON for the next update, and check() lists every value that
would be lost before anything is merged. Nothing is guessed silently: a value without a
mapping is reported and gives no tag.
"""
import re
from collections import Counter

from . import rules

__all__ = ["KEYS", "VALUES_LIST", "IGNORE", "suggest", "check", "tags", "to_tables", "from_tables"]

# OSM key -> words that name it in a field name, best first
KEYS = {
    "name:ar": ("namear", "arname", "arabicname", "streetnamear", "الاسم", "اسمالشارع", "اسمالطريق"),
    "name:en": ("nameen", "enname", "englishname", "streetnameen", "الاسمالانجليزي"),
    "name": ("name", "streetname", "stname", "fullname", "roadname", "اسم"),
    "ref": ("ref", "roadno", "routeno", "roadnumber", "رقمالطريق"),
    "highway": ("highway", "roadclass", "streetclass", "class", "fclass", "roadtype", "streettype", "category",
                "النوع", "التصنيف", "نوعالطريق"),
    "oneway": ("oneway", "direction", "dir", "trafficdir", "الاتجاه"),
    "maxspeed": ("maxspeed", "speedlimit", "speed", "speedkph", "kph", "السرعه", "سرعه"),
    "average_speed": ("averagespeed", "avgspeed", "speedavg", "meanspeed", "drivingspeed", "travelspeed", "freeflowspeed",
                      "متوسطالسرعه"),
    "bridge": ("bridge", "isbridge", "جسر"),
    "tunnel": ("tunnel", "istunnel", "نفق"),
    "layer": ("layer", "level", "zlevel", "المستوى"),
    "surface": ("surface", "pavement", "السطح"),
    "lanes": ("lanes", "lanecount", "numlanes", "عددالمسارات", "المسارات"),
    "access": ("access", "restriction"),
}
CLASSES = sorted(rules.OSRM_SPEEDS) + ["footway", "pedestrian", "path", "steps", "cycleway", "track", "crossing",
                                          "footbridge"]
# common words -> highway value; a suggestion for the user to confirm, not a rule
CLASS_WORDS = {
    "freeway": "motorway", "expressway": "motorway", "highway": "trunk", "arterial": "primary",
    "majorarterial": "primary", "minorarterial": "secondary", "main": "primary", "collector": "tertiary",
    "local": "residential", "alley": "service", "ramp": "motorway_link",
    "footbridge": "footbridge", "pedestrianbridge": "footbridge",
    "sidewalk": "footway", "stairs": "steps", "سريع": "motorway", "شرياني": "primary", "رئيسي": "primary",
    "فرعي": "tertiary", "تجميعي": "tertiary", "محلي": "residential", "سكني": "residential", "خدمه": "service",
    "دوليه": "motorway", "دولي": "motorway", "رءيسي": "primary", "رئيسيه": "primary", "رئيسه": "primary",
    "شريانيه": "primary", "شريان": "primary", "ثانوي": "secondary", "ثانويه": "secondary", "فرعيه": "tertiary",
    "تجميعيه": "tertiary", "مجمع": "tertiary", "محليه": "residential", "داخلي": "residential", "سكنيه": "residential",
    "سريعه": "motorway", "زقاق": "service", "major": "primary", "minor": "tertiary", "distributor": "secondary",
    "regional": "primary", "اقليمي": "primary",
    "جسرمشاه": "footbridge", "ممرمشاه": "footway", "خطمشاه": "crossing",
}
# FT, TF, N and B follow the Oneway convention of Esri street data (N: closed both ways)
ONEWAY = {"ft": "yes", "f": "yes", "yes": "yes", "y": "yes", "1": "yes", "true": "yes", "oneway": "yes", "نعم": "yes",
          "اتجاهواحد": "yes", "باتجاهواحد": "yes", "اتجاهين": "no", "باتجاهين": "no", "ذواتجاهين": "no",
          "ثنائيالاتجاه": "no",
          "احاديالاتجاه": "yes", "twodirections": "no", "onedirection": "yes", "bidirectional": "no", "بالاتجاهين": "no",
          "tf": "-1", "t": "-1", "-1": "-1", "reverse": "-1",
          "h": "yes", "b": "no", "no": "no", "0": "no", "false": "no", "both": "no", "twoway": "no", "لا": "no"}
YES_NO = {"yes": "yes", "y": "yes", "1": "yes", "true": "yes", "t": "yes", "نعم": "yes",
          "no": "no", "n": "no", "0": "no", "false": "no", "f": "no", "لا": "no"}
VALUES = {"oneway": ONEWAY, "bridge": YES_NO, "tunnel": YES_NO}
CODED = ("highway",) + tuple(VALUES)        # keys whose values need a value mapping


def _plain(s):
    s = re.sub("[أإآ]", "ا", str(s).lower()).replace("ة", "ه")
    return re.sub(r"[\W_]+", "", s)


def _text(v):
    """Field value as text; None when empty. 60.0 becomes 60."""
    if v is None or v != v:
        return None
    if isinstance(v, float) and v == int(v):
        v = int(v)
    return str(v).strip() or None


def _guess(key, value):
    p = _plain(value) if value != "-1" else value
    if key != "highway":
        return VALUES[key].get(p)
    v = value.strip().lower()
    if v in CLASSES or p in CLASS_WORDS:
        return v if v in CLASSES else CLASS_WORDS[p]
    # "Primary Road", "02 - Local street": the first word that names a class
    known = [w for w in _tokens(value) if w in CLASSES or w in CLASS_WORDS]
    return (known[0] if known[0] in CLASSES else CLASS_WORDS[known[0]]) if known else None


def _tokens(s):
    """Words of a field name or value: street_NameAr -> street, name, ar."""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(s))
    s = re.sub("[أإآ]", "ا", s.lower()).replace("ة", "ه")
    return [w[2:] if w.startswith("ال") and len(w) > 4 else w for w in re.findall(r"[^\W\d_]+", s)]


NAME = {"name", "nam", "nm", "naam", "nom", "nombre", "nome", "اسم"}
CLASS = {"class", "classification", "type", "category", "hierarchy", "functional", "تصنيف", "نوع", "فئه"}
AVERAGE = {"average", "avg", "mean", "driving", "travel", "actual", "measured", "flow", "متوسط", "فعليه"}
ARABIC, ENGLISH = {"ar", "a", "ara", "arabic", "عربي"}, {"en", "e", "eng", "english", "انجليزي"}
OTHER = {"city", "district", "region", "municipality", "owner", "user", "editor", "created", "modified", "source", "مدينه", "حي",
         "بلديه", "منطقه"}


# parts that also count inside a word, for field names written as one word (STREETCLASSIFICATION)
GLUED = (("oneway", ("oneway", "direction", "richt", "اتجاه")),
         ("highway", ("classif", "class", "category", "hierarchy", "type", "تصنيف", "نوع")),
         ("maxspeed", ("speed", "سرعه")))


def _by_words(field, values, label):
    """OSM key for a field whose name is not in KEYS, from the words in it and the values, or None."""
    words = set(_tokens(field))
    if not values or words & OTHER:
        return None
    if words & NAME or any(w.endswith("name") for w in words):
        script = sum(bool(re.search("[\u0600-\u06ff]", v)) for v in values) / len(values)
        if words & ARABIC or script > 0.5:
            return "name:ar"
        return "name:en" if words & ENGLISH else "name"
    text = _plain(field)
    glued = next((key for key, parts in GLUED if any(p in text for p in parts)), None)
    if words & CLASS or glued == "highway":
        # a class field has few values, and some of them say what kind of street it is
        few = len(set(values)) <= 40
        return "highway" if few and any(_guess("highway", label(v)) for v in set(values)) else None
    if glued == "oneway":
        # a compass bearing or a list of places is not a driving direction
        known = {v for v in set(values) if _guess("oneway", label(v))}
        return "oneway" if len(set(values)) <= 10 and known else None
    if glued == "maxspeed":
        return "average_speed" if words & AVERAGE or text.startswith(("avg", "average")) else "maxspeed"
    return "lanes" if words & {"lanes", "lane", "مسارات"} else None


def _other_number(code, description):
    """Whether a coded value stands for something else than its own number: 3 for "60 km/h", 1 for "fast"."""
    return all(float(n) != rules.given_speed(code) for n in re.findall(r"\d+(?:\.\d+)?", description))


def suggest(rows, labels=None, chosen=None):
    """Proposed mapping {"fields": {osm key: field}, "values": {osm key: {value: osm value or None}}}.

    labels: {field: {code: description}} for fields that hold codes, such as a coded value domain. The
    description says what a code means; the mapping still goes by the code.
    chosen: {osm key: field} from the user. Then only the values are proposed.
    """
    labels = {f: {_text(c): str(d) for c, d in v.items()} for f, v in (labels or {}).items()}
    rows = list(rows)
    fields = list(rows[0]) if rows else []
    plain = {f: _plain(f) for f in fields}
    filled = {f: [v for v in (_text(r.get(f)) for r in rows) if v is not None] for f in fields}
    out, used = {}, set()

    def usable(key, f):
        """An empty field gives nothing, a road number that never repeats is a record id, and a speed is no code."""
        v = filled[f]
        if "speed" in key and any(_other_number(c, d) for c, d in labels.get(f, {}).items()):
            return False
        return bool(v) and not (key == "ref" and len(v) >= 100 and len(set(v)) > 0.9 * len(v))

    if chosen is not None:
        out, used = {k: f for k, f in chosen.items() if f in fields}, set(fields)
    for rank in range(max(map(len, KEYS.values()))):
        for key, words in KEYS.items():
            if chosen is not None or key in out or rank >= len(words):
                continue
            hit = next((f for f in fields if f not in used and plain[f] == words[rank] and usable(key, f)), None)
            if hit:
                out[key] = hit
                used.add(hit)
    found = {f: _by_words(f, filled[f], lambda v, f=f: labels.get(f, {}).get(v, v)) for f in fields if f not in used}
    # of several name fields (street, city, source) the one with the most different names is the street's;
    # of other fields the one that is filled most often
    order = sorted(found, key=lambda f: -len(set(filled[f]) if (found[f] or "").startswith("name") else filled[f]))
    for f in order:
        key = found[f]
        if key and key not in out and usable(key, f):
            out[key] = f
            used.add(f)
    values = {k: {v: _guess(k, labels.get(f, {}).get(v, v)) for v in sorted({_text(r[f]) for r in rows} - {None})}
              for k, f in out.items() if k in CODED}
    return {"fields": out, "values": values}


def _no_speed(key, v):
    """Whether v is the value of a speed field and not a usable speed."""
    return (key == "maxspeed" and rules.parse_maxspeed(v) in (None, 0)
            or key == "average_speed" and rules.given_speed(v) is None)


def tags(row, mapping, default_class=None):
    """OSM tags of one user feature."""
    out = {}
    for key, field in mapping["fields"].items():
        v = _text(row.get(field))
        if v is not None and key in CODED:
            v = mapping["values"].get(key, {}).get(v)
        if v is not None and _no_speed(key, v):
            v = None
        if v is not None:
            out[rules.SPEED_TAG if key == "average_speed" else key] = v
    if "highway" not in out and default_class:
        out["highway"] = default_class
    if out.get("highway") == "crossing":
        out.update(highway="footway", footway="crossing")
    if out.get("highway") == "footbridge":
        out.update(highway="footway", bridge="yes")
    if "name" not in out:
        name = out.get("name:ar") or out.get("name:en")
        if name:
            out["name"] = name
    return out


def check(rows, mapping):
    """Problems to show before merging: [(osm key, field, value, number of features)].

    A value the user chose to ignore (from_tables) is not a problem.
    """
    out = Counter()
    for row in rows:
        for key, field in mapping["fields"].items():
            if field not in row:
                out[(key, field, "field is missing")] += 1
                continue
            v = _text(row[field])
            if v is None:
                continue
            if key in CODED:
                bad = v not in mapping["values"].get(key, {}) if mapping.get("confirmed") else \
                    mapping["values"].get(key, {}).get(v) is None
            else:
                bad = _no_speed(key, v)
            if bad:
                out[(key, field, v)] += 1
    if "highway" not in mapping["fields"]:
        out[("highway", None, "no field gives the street class")] += 1
    return [k + (n,) for k, n in out.items()]


IGNORE = "(ignore)"
VALUES_LIST = CLASSES + ["yes", "no", "-1", IGNORE]     # what the value table of the tool offers


def to_tables(mapping, labels=None):
    """A mapping as the two tables of the tool: [[osm key, field]] and [[osm key, your value, osm value]].

    A code with a description is shown by its description. from_tables() reads the tables back.
    """
    labels = labels or {}
    fields = [[k, f] for k, f in mapping["fields"].items()]
    values = []
    for key, got in mapping["values"].items():
        names = {_text(c): str(d) for c, d in labels.get(mapping["fields"][key], {}).items()}
        for v, osm in got.items():
            row = [key, names.get(v, v), osm or IGNORE]
            if row not in values:
                values.append(row)
    return fields, values


def from_tables(fields, values, labels=None):
    """The mapping behind the two tables of the tool."""
    labels, out = labels or {}, {"fields": {}, "values": {}, "confirmed": True}
    for key, field in fields:
        if key not in KEYS:
            raise ValueError("%s is not one of the OSM keys: %s" % (key, ", ".join(KEYS)))
        if key in out["fields"]:
            raise ValueError("%s is mapped to two fields" % key)
        out["fields"][key] = str(field)
    for key, value, osm in values:
        if key not in out["fields"]:
            continue
        got = None if osm in (None, "", IGNORE) else str(osm)
        allowed = CLASSES if key == "highway" else ("yes", "no", "-1") if key == "oneway" else ("yes", "no")
        if got is not None and got not in allowed:
            raise ValueError("%s cannot be %s. Use one of: %s" % (key, got, ", ".join(allowed)))
        out["values"].setdefault(key, {})[_text(value)] = got
    for key, got in out["values"].items():
        for code, name in labels.get(out["fields"][key], {}).items():
            if _text(code) not in got and _text(name) in got:
                got[_text(code)] = got[_text(name)]
    return out
