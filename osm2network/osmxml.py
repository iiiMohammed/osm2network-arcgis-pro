"""Reader for OpenStreetMap XML files (.osm), with the same API as pbf.py.

Useful for small extracts saved from the OSM website or Overpass.
"""
import xml.etree.ElementTree as ET

__all__ = ["read_ways", "read_nodes", "read_tagged_nodes", "read_relations"]


def read_ways(path, keep, ids=()):
    """Yield (way_id, tags, refs) for ways where keep(tags) is true or whose id is in ids."""
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag == "way":
            tags = {t.get("k"): t.get("v") for t in el.iter("tag")}
            if keep(tags) or int(el.get("id")) in ids:
                refs = [int(n.get("ref")) for n in el.iter("nd")]
                yield int(el.get("id")), tags, refs
            el.clear()
        elif el.tag in ("node", "relation"):
            el.clear()


def read_nodes(path, wanted=None, batch=8000):
    """Yield (ids, lons, lats) lists, only for node ids in `wanted` (all nodes when None)."""
    ids, lons, lats = [], [], []
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag == "node":
            nid = int(el.get("id"))
            if (wanted is None or nid in wanted) and el.get("lat") is not None:
                ids.append(nid)
                lons.append(float(el.get("lon")))
                lats.append(float(el.get("lat")))
                if len(ids) >= batch:
                    yield ids, lons, lats
                    ids, lons, lats = [], [], []
            el.clear()
        elif el.tag in ("way", "relation"):
            el.clear()
    if ids:
        yield ids, lons, lats


def read_tagged_nodes(path, keep):
    """Yield (id, lon, lat, tags) for nodes whose tags satisfy keep(tags)."""
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag == "node":
            tags = {t.get("k"): t.get("v") for t in el.iter("tag")}
            if tags and el.get("lat") is not None and keep(tags):
                yield int(el.get("id")), float(el.get("lon")), float(el.get("lat")), tags
            el.clear()
        elif el.tag in ("way", "relation"):
            el.clear()


def read_relations(path, keep):
    """Yield (id, tags, members) for relations where keep(tags) is true."""
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag == "relation":
            tags = {t.get("k"): t.get("v") for t in el.iter("tag")}
            if keep(tags):
                members = [(m.get("type"), int(m.get("ref")), m.get("role") or "") for m in el.iter("member")]
                yield int(el.get("id")), tags, members
            el.clear()
        elif el.tag in ("node", "way"):
            el.clear()
