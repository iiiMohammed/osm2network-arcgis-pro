"""Minimal, dependency-free reader for OpenStreetMap PBF files.

Implements just enough of the format (https://wiki.openstreetmap.org/wiki/PBF_Format)
to read node coordinates and ways with tags. Only zlib-compressed and raw blobs are
supported, which is what every common producer (osmium, osmosis, Geofabrik) writes.

Pure Python plus the standard library, so it runs in the ArcGIS Pro Python
environment without installing anything.
"""
import struct
import zlib

__all__ = ["iter_blocks", "read_ways", "read_nodes", "read_tagged_nodes", "read_relations", "PBFError"]


class PBFError(ValueError):
    pass


# ---------------------------------------------------------------------------
# protobuf wire-format helpers
# ---------------------------------------------------------------------------

def _varint(buf, pos):
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if b < 0x80:
            return result, pos
        shift += 7


def _fields(buf):
    """Yield (field_number, wire_type, value) for one message.

    value is an int for varints and a memoryview for length-delimited fields.
    """
    pos = 0
    end = len(buf)
    while pos < end:
        key, pos = _varint(buf, pos)
        fn, wt = key >> 3, key & 7
        if wt == 0:
            val, pos = _varint(buf, pos)
        elif wt == 2:
            ln, pos = _varint(buf, pos)
            val = buf[pos:pos + ln]
            pos += ln
        elif wt == 1:
            val = buf[pos:pos + 8]
            pos += 8
        elif wt == 5:
            val = buf[pos:pos + 4]
            pos += 4
        else:
            raise PBFError("unsupported protobuf wire type %d" % wt)
        yield fn, wt, val


def _packed_uint(buf):
    out = []
    pos = 0
    end = len(buf)
    append = out.append
    while pos < end:
        # inline varint for speed
        b = buf[pos]
        pos += 1
        if b < 0x80:
            append(b)
            continue
        result = b & 0x7F
        shift = 7
        while True:
            b = buf[pos]
            pos += 1
            result |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
        append(result)
    return out


def _zz(v):
    return (v >> 1) ^ -(v & 1)


def signed(v):
    """An int64 field: ids of objects that are not in OpenStreetMap are negative."""
    return v - (1 << 64) if v >> 63 else v


def _packed_sint_delta(buf):
    """Packed zig-zag sint64 values, delta-decoded."""
    out = []
    acc = 0
    append = out.append
    for v in _packed_uint(buf):
        acc += (v >> 1) ^ -(v & 1)
        append(acc)
    return out


# ---------------------------------------------------------------------------
# file blocks
# ---------------------------------------------------------------------------

def iter_blocks(path):
    """Yield (type, uncompressed_bytes) for every blob in the file."""
    with open(path, "rb") as f:
        while True:
            head = f.read(4)
            if not head:
                return
            if len(head) < 4:
                raise PBFError("truncated file")
            (hlen,) = struct.unpack(">I", head)
            header = memoryview(f.read(hlen))
            btype, dsize = None, 0
            for fn, _, val in _fields(header):
                if fn == 1:
                    btype = bytes(val).decode("utf-8")
                elif fn == 3:
                    dsize = val
            blob = memoryview(f.read(dsize))
            data = None
            for fn, _, val in _fields(blob):
                if fn == 1:
                    data = bytes(val)
                elif fn == 3:
                    data = zlib.decompress(val)
                elif fn in (4, 5, 6, 7):
                    raise PBFError("unsupported blob compression (field %d); "
                                   "re-encode the file with zlib, e.g. 'osmium cat'" % fn)
            if data is None:
                raise PBFError("empty blob")
            yield btype, data


def _check_header(data):
    supported = {"OsmSchema-V0.6", "DenseNodes", "HistoricalInformation"}
    for fn, _, val in _fields(memoryview(data)):
        if fn == 4:
            feat = bytes(val).decode("utf-8")
            if feat not in supported:
                raise PBFError("unsupported required feature: " + feat)


def _block_parts(data):
    """Split a PrimitiveBlock into (strings, groups, gran, lat_off, lon_off)."""
    strings = []
    groups = []
    gran, lat_off, lon_off = 100, 0, 0
    for fn, _, val in _fields(memoryview(data)):
        if fn == 1:
            strings = [bytes(s).decode("utf-8") for f2, _, s in _fields(val) if f2 == 1]
        elif fn == 2:
            groups.append(val)
        elif fn == 17:
            gran = val
        elif fn == 19:
            lat_off = _zz(val)
        elif fn == 20:
            lon_off = _zz(val)
    return strings, groups, gran, lat_off, lon_off


def _primitive_blocks(path):
    for btype, data in iter_blocks(path):
        if btype == "OSMHeader":
            _check_header(data)
        elif btype == "OSMData":
            yield data


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def read_ways(path, keep, ids=()):
    """Yield (way_id, tags, refs) for ways where keep(tags) is true or whose id is in ids.

    tags is a dict of str -> str, refs a list of node ids.
    """
    for data in _primitive_blocks(path):
        strings, groups, _, _, _ = _block_parts(data)
        for g in groups:
            for fn, _, wbuf in _fields(g):
                if fn != 3:
                    continue
                wid, keys, vals, refs = 0, None, None, None
                for f2, _, v in _fields(wbuf):
                    if f2 == 1:
                        wid = signed(v)
                    elif f2 == 2:
                        keys = _packed_uint(v)
                    elif f2 == 3:
                        vals = _packed_uint(v)
                    elif f2 == 8:
                        refs = v
                if not keys and wid not in ids:
                    continue
                tags = {strings[k]: strings[v] for k, v in zip(keys, vals)} if keys else {}
                if wid in ids or keep(tags):
                    yield wid, tags, _packed_sint_delta(refs) if refs is not None else []


def read_nodes(path, wanted=None):
    """Yield (ids, lons, lats) lists per block, only for node ids in `wanted` (all nodes when None).

    `wanted` must support the `in` operator (a set, or an object with __contains__).
    """
    for data in _primitive_blocks(path):
        strings, groups, gran, lat_off, lon_off = _block_parts(data)
        ids_out, lon_out, lat_out = [], [], []
        for g in groups:
            for fn, _, buf in _fields(g):
                if fn == 2:  # DenseNodes
                    ids = lats = lons = None
                    for f2, _, v in _fields(buf):
                        if f2 == 1:
                            ids = _packed_sint_delta(v)
                        elif f2 == 8:
                            lats = _packed_sint_delta(v)
                        elif f2 == 9:
                            lons = _packed_sint_delta(v)
                    if not ids:
                        continue
                    for i, nid in enumerate(ids):
                        if wanted is None or nid in wanted:
                            ids_out.append(nid)
                            lat_out.append(1e-9 * (lat_off + gran * lats[i]))
                            lon_out.append(1e-9 * (lon_off + gran * lons[i]))
                elif fn == 1:  # plain Node
                    nid = lat = lon = 0
                    for f2, _, v in _fields(buf):
                        if f2 == 1:
                            nid = _zz(v)
                        elif f2 == 8:
                            lat = _zz(v)
                        elif f2 == 9:
                            lon = _zz(v)
                    if wanted is None or nid in wanted:
                        ids_out.append(nid)
                        lat_out.append(1e-9 * (lat_off + gran * lat))
                        lon_out.append(1e-9 * (lon_off + gran * lon))
        if ids_out:
            yield ids_out, lon_out, lat_out


def read_tagged_nodes(path, keep):
    """Yield (id, lon, lat, tags) for nodes whose tags satisfy keep(tags)."""
    for data in _primitive_blocks(path):
        strings, groups, gran, lat_off, lon_off = _block_parts(data)
        for g in groups:
            for fn, _, buf in _fields(g):
                if fn == 2:  # DenseNodes
                    ids = lats = lons = kv = None
                    for f2, _, v in _fields(buf):
                        if f2 == 1:
                            ids = _packed_sint_delta(v)
                        elif f2 == 8:
                            lats = _packed_sint_delta(v)
                        elif f2 == 9:
                            lons = _packed_sint_delta(v)
                        elif f2 == 10:
                            kv = _packed_uint(v)
                    if not ids or not kv:
                        continue
                    k = 0
                    for i, nid in enumerate(ids):
                        tags = {}
                        while k < len(kv) and kv[k] != 0:
                            tags[strings[kv[k]]] = strings[kv[k + 1]]
                            k += 2
                        k += 1
                        if tags and keep(tags):
                            yield (nid, 1e-9 * (lon_off + gran * lons[i]), 1e-9 * (lat_off + gran * lats[i]), tags)
                elif fn == 1:  # plain Node
                    nid = lat = lon = 0
                    keys = vals = None
                    for f2, _, v in _fields(buf):
                        if f2 == 1:
                            nid = _zz(v)
                        elif f2 == 2:
                            keys = _packed_uint(v)
                        elif f2 == 3:
                            vals = _packed_uint(v)
                        elif f2 == 8:
                            lat = _zz(v)
                        elif f2 == 9:
                            lon = _zz(v)
                    if keys:
                        tags = {strings[a]: strings[b] for a, b in zip(keys, vals)}
                        if keep(tags):
                            yield nid, 1e-9 * (lon_off + gran * lon), 1e-9 * (lat_off + gran * lat), tags


_MEMBER_TYPES = ("node", "way", "relation")


def read_relations(path, keep):
    """Yield (id, tags, members) for relations where keep(tags) is true.

    members is a list of (type, ref, role) with type "node", "way" or "relation".
    """
    for data in _primitive_blocks(path):
        strings, groups, _, _, _ = _block_parts(data)
        for g in groups:
            for fn, _, rbuf in _fields(g):
                if fn != 4:
                    continue
                rid, keys, vals, roles, memids, types = 0, None, None, [], [], []
                for f2, _, v in _fields(rbuf):
                    if f2 == 1:
                        rid = signed(v)
                    elif f2 == 2:
                        keys = _packed_uint(v)
                    elif f2 == 3:
                        vals = _packed_uint(v)
                    elif f2 == 8:
                        roles = _packed_uint(v)
                    elif f2 == 9:
                        memids = _packed_sint_delta(v)
                    elif f2 == 10:
                        types = _packed_uint(v)
                if not keys:
                    continue
                tags = {strings[k]: strings[v] for k, v in zip(keys, vals)}
                if keep(tags):
                    members = [(_MEMBER_TYPES[t], m, strings[r]) for t, m, r in zip(types, memids, roles)]
                    yield rid, tags, members
