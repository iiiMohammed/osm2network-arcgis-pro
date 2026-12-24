"""OSM node identity determines connectivity. Elevations are logical levels.

https://wiki.openstreetmap.org/wiki/Key:layer
https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/understanding-connectivity.htm
"""
import re


def _hint(layer, bridge, tunnel):
    """Choose a preferred level. Do not assume that a tag applies across a ramp."""
    up = bridge not in (None, "", "no", "0", "false")
    down = tunnel not in (None, "", "no", "0", "false")
    if layer is not None and re.fullmatch(r"[+-]?[0-9]{1,10}", layer.strip()):
        n = int(layer)
        if -(2**31) <= n < 2**31:
            return n, up and down
    return int(up) - int(down), layer is not None or (up and down)


def _resolve_ties(nodes, labels):
    """Separate distinct OSM nodes at the same XY, even if their hints match."""
    reserved = {labels[n] for n in nodes}
    taken = set()
    free = 0
    for node in sorted(nodes):
        if labels[node] in taken:
            while free in reserved or free in taken:
                free += 1
            labels[node] = free
        taken.add(labels[node])
    return len(nodes) - len(reserved)


def assign(edges, barriers, fields, point_fields):
    """Apply logical levels and report ambiguous hints without editing geometry.

    Every incidence of a shared OSM node uses one level, including the ends
    of ramps, bridges and tunnels. A layer change alone cannot cut such a
    connection. Conversely, distinct nodes with coincident endpoint XYs
    require distinct levels. No nearest-neighbor joins are made. Input must
    be the reusable collection of edges that will be inserted.
    """
    fi, ti = fields.index("f_elev"), fields.index("t_elev")
    li, bi, ui = (fields.index(name) for name in ("osm_layer", "osm_bridge", "osm_tunnel"))
    ji = point_fields.index("elevation")
    labels, first, collisions = {}, {}, {}
    transitions, ambiguous = set(), set()
    malformed = orphan = 0

    def register(node, xy, hint):
        # Match the coordinate precision written by the road insert cursor.
        x, y = xy
        key = round(x * 10**8), round(y * 10**8)
        other = first.setdefault(key, node)
        if node != other:
            collisions.setdefault(key, {other}).add(node)
        old = labels.setdefault(node, hint)
        if old != hint:
            transitions.add(node)
            if old and hint:
                ambiguous.add(node)
            # Prefer a nonzero hint on entry/exit. Break conflicting hints
            # deterministically, without disconnecting an explicit junction.
            if not old or (hint and hint < old):
                labels[node] = hint

    for edge in edges:
        row = edge.values
        hint, bad = _hint(row[li], row[bi], row[ui])
        malformed += bad
        register(edge.ends[0], edge.coords[0], hint)
        register(edge.ends[1], edge.coords[-1], hint)
    for b in barriers:
        if b.node not in labels:
            orphan += 1
            register(b.node, (b.lon, b.lat), 0)

    ties = sum(_resolve_ties(nodes, labels) for nodes in collisions.values())
    for edge in edges:
        a, b = edge.ends
        if labels[a] != edge.values[fi] or labels[b] != edge.values[ti]:
            row = list(edge.values)
            row[fi], row[ti] = labels[a], labels[b]
            edge.values = tuple(row)
    for b in barriers:
        if labels[b.node] != b.values[ji]:
            row = list(b.values)
            row[ji] = labels[b.node]
            b.values = tuple(row)

    return {"coincident_xy": len(collisions), "level_ties": ties, "transition_nodes": len(transitions),
            "ambiguous_nodes": len(ambiguous), "invalid_hint_edges": malformed, "orphan_barriers": orphan}
