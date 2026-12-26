"""Write a copy of an OpenStreetMap file with changed and added ways and added nodes.

Everything else, such as turn restrictions, signals, stations and tags this toolbox does not
use, is copied as it is. A changed way keeps its id and the time of its last edit.
A .osm.pbf file is copied block by block, so a country file needs
little memory. Added ways and nodes have negative ids, the OpenStreetMap convention for
objects that are not in its database: https://wiki.openstreetmap.org/wiki/Elements
A way whose parts have different names keeps its id on every part, because turn restrictions
refer to it. The file is meant for the tools of this toolbox, not for upload.
"""
import os
import struct
import xml.etree.ElementTree as ET
import zlib

from . import pbf

__all__ = ["write"]

NODES = WAYS = 8000     # per block, the usual size in published files
UNIT = 1e-7             # degrees of one step in a file with the default granularity


def same_file(a, b):
    """Whether two paths name one file: also through links, and in another case where the system ignores it."""
    try:
        return os.path.samefile(a, b)
    except OSError:         # one does not exist yet
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def partial_file(target):
    """Make an empty file beside the target to write to. A file that has the name already is not ours."""
    name, k = target + ".part", 1
    while True:
        try:
            open(name, "xb").close()
            return name
        except FileExistsError:
            k += 1
            name = "%s.%d.part" % (target, k)


def give_name(partial, target):
    """Rename a finished file, but not over a file that was made in the meantime."""
    if os.path.lexists(target):
        raise FileExistsError("%s was made by something else while this tool was running" % target)
    os.rename(partial, target)      # Windows refuses an existing name here too


def write(source, target, before, after, new_nodes):
    """Copy source to target with the ways of a merge.

    before, after: [(id, tags, refs)] as given to and returned by merge.merge().
    new_nodes: [(id, lon, lat)]. Keys that `before` did not hold keep their value in the file.
    """
    if same_file(source, target):
        raise ValueError("the output file must not be the input file")
    if source.lower().endswith(".pbf") != target.lower().endswith(".pbf"):
        raise ValueError("the output file must be of the same type as the input file: .osm.pbf or .osm")
    old = {w[0]: w for w in before}
    parts = {}
    for w in after:
        parts.setdefault(w[0], []).append(w)
    changed = {}
    for wid, group in parts.items():
        if wid not in old or len(group) > 1 or group[0][1] != old[wid][1] or list(group[0][2]) != list(old[wid][2]):
            changed[wid] = group
    partial = partial_file(target)
    try:
        (_write_pbf if source.lower().endswith(".pbf") else _write_xml)(source, partial, old, changed, sorted(new_nodes))
        give_name(partial, target)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def _tags(full, old, new):
    """Tags of the file with the changes of the merge."""
    out = {k: v for k, v in full.items() if k in new or k not in old}
    out.update(new)
    return out


# --- PBF ------------------------------------------------------------------------------------

def _varint(v):
    v &= 0xFFFFFFFFFFFFFFFF         # a negative int64 takes ten bytes
    out = bytearray()
    while v > 0x7F:
        out.append(v & 0x7F | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


def _field(number, value):
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + bytes(value)


def _zigzag(v):
    return v << 1 if v >= 0 else (-v << 1) - 1


def _deltas(values):
    last, out = 0, []
    for v in values:
        out.append(_varint(_zigzag(v - last)))
        last = v
    return b"".join(out)


def _blob(kind, data):
    blob = _field(2, len(data)) + _field(3, zlib.compress(data))
    header = _field(1, kind.encode()) + _field(3, len(blob))
    return struct.pack(">I", len(header)) + header + blob


def _way_block(ways, edited=None):
    """edited: {way id: seconds of its last edit in OpenStreetMap}."""
    strings, group = {"": 0}, []
    for wid, tags, refs in ways:
        for text in (t for kv in tags.items() for t in kv):
            strings.setdefault(text, len(strings))
        group.append(_field(3, _field(1, wid) + _field(2, b"".join(_varint(strings[k]) for k in tags))
                            + _field(3, b"".join(_varint(strings[v]) for v in tags.values()))
                            + (_field(4, _field(2, edited[wid])) if edited and edited.get(wid) else b"")
                            + _field(8, _deltas(refs))))
    table = b"".join(_field(1, s.encode("utf-8")) for s in strings)
    return _field(1, table) + _field(2, b"".join(group))


def _node_block(nodes):
    ids, lons, lats = zip(*nodes)
    dense = (_field(1, _deltas(ids)) + _field(8, _deltas(round(v / UNIT) for v in lats))
             + _field(9, _deltas(round(v / UNIT) for v in lons)))
    return _field(1, _field(1, b"")) + _field(2, _field(2, dense))


def _header(data):
    """The header without the promise that the objects are sorted."""
    return b"".join(_field(fn, v) for fn, _, v in pbf._fields(memoryview(data))
                    if not (fn == 5 and bytes(v) == b"Sort.Type_then_ID"))


def _take_ways(data, changed):
    """(block without the changed ways, {way id: its tags}, {way id: its last edit}, whether it has relations)."""
    strings, groups, _, _, _ = pbf._block_parts(data)
    taken, edited, rest, relations = {}, {}, [], False
    unit = next((v for fn, _, v in pbf._fields(memoryview(data)) if fn == 18), 1000)     # milliseconds
    for g in groups:
        keep = []
        for fn, _, v in pbf._fields(g):
            relations |= fn == 4
            if fn == 3:
                way = {f: x for f, _, x in pbf._fields(v)}
                wid = pbf.signed(way[1])
                if wid in changed:
                    keys, vals = pbf._packed_uint(way.get(2, b"")), pbf._packed_uint(way.get(3, b""))
                    taken[wid] = {strings[a]: strings[b] for a, b in zip(keys, vals)}
                    when = {f: x for f, _, x in pbf._fields(way.get(4, b""))}.get(2)
                    if when:
                        edited[wid] = when * unit // 1000
                    continue
            keep.append(_field(fn, v))
        rest.append(b"".join(keep))
    if not taken:
        return data, taken, edited, relations
    head = b"".join(_field(fn, v) for fn, _, v in pbf._fields(memoryview(data)) if fn != 2)
    return head + b"".join(_field(2, g) for g in rest if g), taken, edited, relations


def _write_pbf(source, target, old, changed, new_nodes):
    left, full, edited, done = set(changed), {}, {}, False

    def finish(f):
        ways = [(wid, _tags(full.get(wid, {}), old[wid][1] if wid in old else {}, tags), refs)
                for group in changed.values() for wid, tags, refs in group]
        for k in range(0, len(ways), WAYS):
            f.write(_blob("OSMData", _way_block(ways[k:k + WAYS], edited)))

    with open(target, "wb") as f:
        for kind, data in pbf.iter_blocks(source):
            if kind == "OSMHeader":
                pbf._check_header(data)
                f.write(_blob(kind, _header(data)))
                for k in range(0, len(new_nodes), NODES):
                    f.write(_blob("OSMData", _node_block(new_nodes[k:k + NODES])))
                continue
            if kind == "OSMData" and not done:
                data, taken, when, relations = _take_ways(data, left)
                full.update(taken)
                edited.update(when)
                if relations:           # nodes, ways, relations: the usual order
                    finish(f)
                    done = True
            f.write(_blob(kind, data))
        if not done:
            finish(f)
    lost = [wid for wid in changed if wid in old and wid not in full]
    if lost:
        raise ValueError("%d ways were not found where expected in %s; sort the file first, for example with "
                         "osmium sort" % (len(lost), source))


# --- XML ------------------------------------------------------------------------------------

def _write_xml(source, target, old, changed, new_nodes):
    tree = ET.parse(source)
    root = tree.getroot()
    full, edited = {}, {}
    for el in root.findall("way"):
        if int(el.get("id")) in changed:
            full[int(el.get("id"))] = {t.get("k"): t.get("v") for t in el.iter("tag")}
            edited[int(el.get("id"))] = el.get("timestamp")
            root.remove(el)
    at = next((k for k, el in enumerate(root) if el.tag == "relation"), len(root))
    added = []
    for nid, lon, lat in new_nodes:
        added.append(ET.Element("node", {"id": str(nid), "lon": "%.7f" % lon, "lat": "%.7f" % lat}))
    for group in changed.values():
        for wid, tags, refs in group:
            el = ET.Element("way", {"id": str(wid)})
            if edited.get(wid):
                el.set("timestamp", edited[wid])
            for r in refs:
                ET.SubElement(el, "nd", {"ref": str(r)})
            for k, v in _tags(full.get(wid, {}), old[wid][1] if wid in old else {}, tags).items():
                ET.SubElement(el, "tag", {"k": k, "v": v})
            added.append(el)
    root[at:at] = added
    tree.write(target, encoding="utf-8", xml_declaration=True)
