"""A compact record of the rows of a layer, to find later which rows somebody changed.

A block holds up to SIZE rows, column by column: numbers as float64, other values as indexes into the list of different
values. Riyadh (330,000 streets, 45 fields, with their lines) takes a fraction of the size and of the time of a copy
made with Copy Features. Blocks are read without running code from the geodatabase, unlike a pickle.
"""
import itertools
import json
import struct
import zlib

import numpy as np

SIZE = 100000
_EXACT = 2 ** 53        # whole numbers up to here are the same in float64


def _plain(value):
    """A value as the block can hold it. ArcGIS can write an empty text where the toolbox writes none."""
    if value is None or value == "":
        return None
    return value if isinstance(value, (int, float, str)) else str(value)


def _numbers(column):
    """The column as float64 with NaN for no value, or None when it holds anything else."""
    if not isinstance(next((v for v in column if v is not None), 0), (int, float)):
        return None
    try:
        out = np.array(column, np.float64)      # None becomes NaN
    except (OverflowError, ValueError, TypeError):
        return None
    if np.isnan(out).sum() != column.count(None) or (np.abs(out[~np.isnan(out)]) > _EXACT).any():
        return None
    return out


def _sizes(lines):
    return np.array([len(s or b"") for s in lines], np.uint32)


def _codes(column, index):
    """The place of each value of the column in the index, -1 for a value that is not in it."""
    places = {v: index.get(_plain(v), -1) for v in dict.fromkeys(column)}
    return np.array(list(map(places.__getitem__, column)), np.int64)


def pack(names, rows):
    """bytes of the rows (id, line as WKB, *values)."""
    ids, lines, *columns = zip(*rows) if rows else [()] * (len(names) + 2)
    parts, kinds = [np.array(ids, np.int64).tobytes(), _sizes(lines).tobytes(), b"".join(s or b"" for s in lines)], []
    for column in columns:
        numbers = _numbers(column)
        if numbers is not None:
            parts.append(numbers.tobytes())
            kinds.append(None)
            continue
        index = {v: k for k, v in enumerate(dict.fromkeys(map(_plain, dict.fromkeys(column))))}
        parts.append(_codes(column, index).astype(np.uint32).tobytes())
        kinds.append(list(index))
    parts = [zlib.compress(part, 1) for part in parts]
    head = zlib.compress(json.dumps({"names": list(names), "kinds": kinds, "sizes": [len(p) for p in parts]}).encode(), 1)
    return struct.pack("<I", len(head)) + head + b"".join(parts)


class Block(object):
    def __init__(self, data):
        data = bytes(data)
        at = 4 + struct.unpack_from("<I", data)[0]
        head = json.loads(zlib.decompress(data[4:at]))
        parts = []
        for size in head["sizes"]:
            parts.append(zlib.decompress(data[at:at + size]))
            at += size
        self.names = head["names"]
        self.ids = np.frombuffer(parts[0], np.int64)
        self._ends = np.concatenate(([0], np.cumsum(np.frombuffer(parts[1], np.uint32), dtype=np.int64)))
        self._lines = parts[2]
        self._columns = [(np.frombuffer(part, np.float64 if kind is None else np.uint32), kind)
                         for part, kind in zip(parts[3:], head["kinds"])]

    def row(self, i, names):
        """(id, line, values) of a row, with None for a name that the block does not have."""
        values = {}
        for name, (column, kind) in zip(self.names, self._columns):
            value = column[i].item() if kind is None else kind[column[i]]
            values[name] = None if value != value else value
        return int(self.ids[i]), self._lines[self._ends[i]:self._ends[i + 1]], tuple(values.get(name) for name in names)

    def columns(self, names):
        """The values of some fields of all rows, as an iterable of tuples."""
        out = []
        for name in names:
            column, kind = self._columns[self.names.index(name)]
            out.append(column.tolist() if kind is None else [kind[k] for k in column.tolist()])
        return zip(*out)

    def changed(self, names, rows):
        """(indexes here, indexes in rows) of the rows that are not the same in both. rows: (id, line, *values)."""
        if not rows:
            return range(len(self.ids)), ()
        ids, lines, *columns = zip(*rows)
        ids = np.array(ids, np.int64)
        _, mine, other = np.intersect1d(self.ids, ids, return_indices=True)
        differs = np.zeros(len(mine), bool)
        stored = dict(zip(self.names, self._columns))
        for name, column in zip(names, columns):
            old, kind = stored.get(name, (None, None))
            if old is None:     # a field that the user added: every value in it is new
                new, old = np.array([_plain(v) is not None for v in column], bool), np.zeros(len(self.ids), bool)
            elif kind is None:
                new = _numbers(column)
                if new is None:     # text where the block has numbers or no values at all
                    different = [_plain(column[k]) != (None if v != v else v) for v, k in zip(old[mine].tolist(), other)]
                    differs |= np.array(different, bool)
                    continue
                differs |= (old[mine] != new[other]) & ~(np.isnan(old[mine]) & np.isnan(new[other]))
                continue
            else:
                new = _codes(column, {v: k for k, v in enumerate(kind)})
            differs |= old[mine] != new[other]
        if (len(ids) == len(self.ids) == len(mine) and (np.diff(self._ends) == _sizes(lines)).all()
                and self._lines == b"".join(s or b"" for s in lines)):
            return np.flatnonzero(differs).tolist(), np.flatnonzero(differs).tolist()
        same = [self._lines[self._ends[i]:self._ends[i + 1]] == (lines[k] or b"") for i, k in zip(mine, other)]
        differs |= ~np.array(same, bool)
        return (np.setdiff1d(np.arange(len(self.ids)), mine[~differs]).tolist(),
                np.setdiff1d(np.arange(len(ids)), other[~differs]).tolist())


def blocks(names, rows):
    """The packed blocks of any number of rows. No rows give one empty block: the layer has a record all the same."""
    rows = iter(rows)
    some = list(itertools.islice(rows, SIZE))
    while True:
        yield pack(names, some)
        some = list(itertools.islice(rows, SIZE))
        if not some:
            return


def differences(saved, names, rows):
    """(old rows, new rows) that are not the same, as (id, line, values). saved: the blocks; rows: (id, line, *values).

    Rows are paired by their id first, which is fast. Where ids changed, all rows come out, and the caller finds the
    equal ones among them by their keys.
    """
    old, new, rows, row = [], [], iter(rows), None
    for data in saved:
        block, group = Block(data), []
        last = block.ids.max() if len(block.ids) else -1
        row = next(rows, None) if row is None else row
        while row is not None and row[0] <= last:
            group.append(row)
            row = next(rows, None)
        mine, other = block.changed(names, group)
        old += [block.row(i, names) for i in mine]
        new += [(group[k][0], bytes(group[k][1] or b""), tuple(group[k][2:])) for k in other]
    rest = itertools.chain([] if row is None else [row], rows)
    return old, new + [(r[0], bytes(r[1] or b""), tuple(r[2:])) for r in rest]
