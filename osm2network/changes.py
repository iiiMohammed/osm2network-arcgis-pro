"""Find what a user changed by hand in a layer of the toolbox, against the copy that was saved when it was written.

A row is (key, geometry as WKB, values). The key holds the OSM identifiers of a road segment and not its ObjectID. ArcGIS
Pro can split a street when a new one is snapped to it, and copies all values to both parts, so several rows can have one
key: https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/network-dataset-street-editing.html
"""
import json
import math
import struct
from collections import Counter, defaultdict
from itertools import zip_longest
from typing import NamedTuple, Optional

# In meters, ten times the default XY tolerance of a geodatabase. A split point is not exactly on the line, because
# coordinates are stored in steps of the XY resolution.
# https://pro.arcgis.com/en/pro-app/latest/help/data/geodatabases/overview/the-properties-of-a-spatial-reference.htm
TOLERANCE = 0.01
# PART is a value on a piece of a street that was cut
VALUE, PART, SHAPE, ADDED, DELETED = "value", "part", "shape", "added", "deleted"


class Change(NamedTuple):
    """shape: the line of the user, or the one from before the edit where only a value changed or the street is gone."""
    kind: str
    key: tuple
    field: Optional[str]
    original: Optional[str]
    mine: Optional[str]
    shape: Optional[bytes]
    length: Optional[float] = None      # length_m of the street before the edit


def plain_values(values):
    """The values as the record holds them, see snapshot._plain."""
    return tuple(None if v is None or v == "" else v if isinstance(v, (int, float, str)) else str(v) for v in values)


def leftovers(old, new):
    """(old rows, new rows) without the ones that are the same in both. Both must come in nearly the same order.

    Only rows without their equal so far are held in memory, so a large layer with few changes stays cheap.
    """
    waiting = Counter(), Counter()
    for pair in zip_longest(old, new):
        rows = [row and (row[0], row[1], plain_values(row[2])) for row in pair]
        if rows[0] == rows[1]:
            continue
        for side, row in enumerate(rows):
            if row is None:
                continue
            others = waiting[1 - side]
            if others[row] > 1:
                others[row] -= 1
            elif row in others:
                del others[row]
            else:
                waiting[side][row] += 1
    return tuple(list(side.elements()) for side in waiting)


def differ(old, new, near=TOLERANCE):
    """Whether anything was edited in a layer whose rows have no key, such as the barriers or turns."""
    old, new = leftovers(old, new)
    return len(old) != len(new) or any(a[2] != b[2] or not _same_line(a[1], b[1], near) for a, b in zip(old, new))


def parts(wkb):
    """[[(x, y), ...], ...] of a WKB line or point. Z and M values are left out."""
    if not wkb:
        return []
    data, at = bytes(wkb), 0

    def read(form):
        nonlocal at
        out = struct.unpack_from(order + form, data, at)
        at += struct.calcsize(order + form)
        return out

    def line():
        nonlocal at, order
        order = "<" if data[at] else ">"
        at += 1
        kind = read("I")[0]
        # ISO adds 1000 for Z, 2000 for M and 3000 for both; the older form sets the two highest bits
        size = 2 + (0, 1, 1, 2)[(kind & 0xFFFF) // 1000 % 4] + (kind >> 31) + (kind >> 30 & 1)
        kind = (kind & 0xFFFF) % 1000
        if kind == 1:       # a barrier
            return [[read("%dd" % size)[:2]]]
        count = read("I")[0]
        if kind == 5:
            return [p for _ in range(count) for p in line()]
        if kind != 2:
            raise ValueError("Not a line (WKB type %d)" % kind)
        flat = read("%dd" % (count * size))
        return [[flat[i:i + 2] for i in range(0, len(flat), size)]]

    order = "<"
    return line()


def _length(line):
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))


def _same_line(a, b, near, turned=False):
    a, b = parts(a), parts(b)
    if turned:
        a = [part[::-1] for part in a[::-1]]
    return len(a) == len(b) and all(
        len(p) == len(q) and all(math.dist(v, w) <= near for v, w in zip(p, q)) for p, q in zip(a, b))


def _position(point, line, near, start=0.0):
    """Distance along the line of the first place at or after start where it passes the point, or None."""
    done = 0.0
    for a, b in zip(line, line[1:]):
        size = math.dist(a, b)
        if size and done + size >= start - near:
            t = ((point[0] - a[0]) * (b[0] - a[0]) + (point[1] - a[1]) * (b[1] - a[1])) / size / size
            t = min(max(t, 0.0), 1.0)
            place = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
            if math.dist(point, place) <= near and done + t * size >= start - near:
                return done + t * size
        done += size
    return None


def _stretch(piece, whole, near):
    """(from, to) along the whole line that the piece covers in the same direction, or None."""
    piece, whole = parts(piece), parts(whole)
    if len(piece) != 1 or len(whole) != 1:
        return None
    begin = at = _position(piece[0][0], whole[0], near)
    for a, b in zip(piece[0], piece[0][1:]):
        if at is None:
            return None
        end = _position(b, whole[0], near, at)
        middle = _position(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), whole[0], near, at)
        if end is None or middle is None or middle > end + near:
            return None
        at = end
    if at is None or abs(at - begin - _length(piece[0])) > near * len(piece[0]):
        return None
    return begin, at


def distance(point, line):
    """From a point to the nearest place on a line [(x, y), ...]."""
    out = math.dist(point, line[0])
    for a, b in zip(line, line[1:]):
        size = math.dist(a, b)
        if size:
            t = ((point[0] - a[0]) * (b[0] - a[0]) + (point[1] - a[1]) * (b[1] - a[1])) / size / size
            t = min(max(t, 0.0), 1.0)
            out = min(out, math.dist(point, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))))
    return out


_ALONG = {"FT": "TF", "TF": "FT"}
_ENDS = {"ft_delay": "tf_delay", "tf_delay": "ft_delay", "f_elev": "t_elev", "t_elev": "f_elev"}


def winding(points):
    """Twice the area inside a closed line: positive when it runs anticlockwise."""
    x0, y0 = points[0]
    return sum((a[0] - x0) * (b[1] - y0) - (b[0] - x0) * (a[1] - y0) for a, b in zip(points, points[1:]))


def _is_turned(old, new):
    """Whether the ends of a changed line lie nearer to the other ends of the old one. A closed line has only one end."""
    a, b = ([p for part in parts(line) for p in part] for line in (old, new))
    if a and b and a[0] == a[-1] and b[0] == b[-1]:
        return winding(a) * winding(b) < 0
    return bool(a and b) and (math.dist(a[0], b[-1]) + math.dist(a[-1], b[0])
                              < math.dist(a[0], b[0]) + math.dist(a[-1], b[-1]))


def _as_before(old, new, fields):
    """The new row with its values for the direction that the line had before the user turned it around.

    The one-way fields follow the line, so turning a one-way street is an edit of its direction. The delays and levels
    belong to the ends. The Flip Line tool leaves them as they are, so only new values there are edits.
    """
    was, values = dict(zip(fields, old[2])), dict(zip(fields, new[2]))
    now = dict(values)
    for name in ("oneway", "bike_oneway"):
        if name in now:
            now[name] = _ALONG.get(now[name], now[name])
    for name, other in _ENDS.items():
        if name in now and other in now:
            now[name] = values[other] if values[other] != was[other] else was[name]
    return new[0], new[1], tuple(now[name] for name in fields)


def _split_of(row, rows, near):
    """The rows that together are exactly the given row, cut at new points."""
    if len(rows) < 2:
        return []
    found = sorted(((stretch, i) for i, new in enumerate(rows) for stretch in [_stretch(new[1], row[1], near)] if stretch))
    pieces, at = [], 0.0
    for (begin, end), i in found:
        if abs(begin - at) <= 2 * near:
            pieces.append(rows[i])
            at = end
    whole = sum(map(_length, parts(row[1])))
    return pieces if len(pieces) > 1 and abs(at - whole) <= 2 * near else []


def text(value):
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer() and abs(value) < 2 ** 53:
        return str(int(value))
    return str(value)


def full(row, fields):
    """All values of a street in one text."""
    return json.dumps({f: v if isinstance(v, (int, float, str)) else str(v) for f, v in zip(fields, row[2]) if v is not None},
                      ensure_ascii=False)


def _length_m(row, fields):
    return row[2][fields.index("length_m")] if "length_m" in fields else None


def _values_changed(old, new, fields, kind=VALUE):
    for field, was, now in zip(fields, old[2], new[2]):
        if was != now:
            yield Change(kind, old[0], field, text(was), text(now), new[1], _length_m(old, fields))


def find(old, new, fields, near=TOLERANCE):
    """Every change between the saved rows and the current ones, as a list of Change.

    A street that was only cut into pieces or whose line was turned around has not changed, but the direction of a one-way
    street that was turned has. near: TOLERANCE in the units of the lines.
    """
    old, new = leftovers(old, new)
    now = defaultdict(list)
    for row in new:
        now[row[0]].append(row)
    was = defaultdict(list)
    for row in old:
        was[row[0]].append(row)
    out = []
    for key, rows in was.items():
        found, left = now.pop(key, []), []
        for row in rows:
            turned = False
            same = next((i for i, r in enumerate(found) if r[1] == row[1]), None)
            if same is None:
                same = next((i for i, r in enumerate(found) if _same_line(r[1], row[1], near)), None)
            if same is None:
                same = next((i for i, r in enumerate(found) if _same_line(r[1], row[1], near, True)), None)
                turned = same is not None
            pieces = [found[same]] if same is not None else _split_of(row, found, near)
            if not pieces:
                left.append(row)
                continue
            changed = [list(_values_changed(row, _as_before(row, piece, fields) if turned else piece, fields))
                       for piece in pieces]
            # what all pieces have is an edit of the whole street. Pro copies the values when it cuts a street
            common = set.intersection(*({(c.field, c.mine) for c in some} for some in changed))
            out += [c._replace(shape=row[1]) for c in changed[0] if (c.field, c.mine) in common]
            out += [c._replace(kind=PART) for some in changed for c in some if (c.field, c.mine) not in common]
            for piece in pieces:
                del found[next(i for i, r in enumerate(found) if r is piece)]
        # a line with the same key is what is left of the street, so the street was not deleted
        for row, new_row in zip(left, found):
            out.append(Change(SHAPE, key, None, None, None, new_row[1]))
            if _is_turned(row[1], new_row[1]):
                new_row = _as_before(row, new_row, fields)
            if len(left) == len(found) == 1:
                out += [c._replace(shape=row[1]) for c in _values_changed(row, new_row, fields)]
            else:
                out += _values_changed(row, new_row, fields, PART)
        both = min(len(left), len(found))
        out += [Change(DELETED, key, None, full(row, fields), None, row[1], _length_m(row, fields)) for row in left[both:]]
        now[key] = found[both:]
    out += [Change(ADDED, key, None, None, full(row, fields), row[1]) for key, rows in now.items() for row in rows]
    return out
