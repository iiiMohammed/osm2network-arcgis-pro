"""Turn relation membership shared by the OSM import and data-quality report.

Structural checks are independent of the edge geometry and the ArcGIS build.
See https://wiki.openstreetmap.org/wiki/Relation:restriction#Members
"""
from . import rules


def _problem(tags, members, frm, via, to):
    values = [v for k, v in tags.items() if (k == "restriction" or k.startswith("restriction:"))
              and not k.endswith(":conditional")]
    if not values and not any(k.endswith(":conditional") and k.startswith("restriction:") for k in tags):
        return "missing restriction value"
    # An unusable value for one vehicle type (restriction:hgv=none) leaves the others valid.
    known = [v for v in values if v in rules.RESTRICTION_VALUES]
    if values and not known:
        return "unknown restriction value '%s'" % values[0]
    values = known
    if any(t != "way" for t, _, role in members if role in ("from", "to")):
        return "'from' and 'to' must be ways"
    if not frm or not to:
        return "no 'from' or no 'to' way"
    if len(frm) > 1 and set(values) != {"no_entry"}:
        return "%d 'from' ways (only no_entry may have more than one)" % len(frm)
    if len(to) > 1 and set(values) != {"no_exit"}:
        return "%d 'to' ways (only no_exit may have more than one)" % len(to)
    if len(set(frm)) != len(frm) or len(set(to)) != len(to):
        return "repeated 'from' or 'to' way"
    if not via or not ((len(via) == 1 and via[0][0] == "node") or all(t == "way" for t, _ in via)):
        return "needs one 'via' node or one or more 'via' ways"
    if len(set(via)) != len(via):
        return "repeated 'via' member"
    return ""


def record(audit, relation, mode, status, reason, movement_id=None):
    """A generated feature is not evidence of a linked or traversed turn."""
    if audit is None:
        return
    rid, _, frm, via, to = relation
    if isinstance(via, list):  # raw membership, including malformed combinations
        ids = [ref for _, ref in via]
        types = {t for t, _ in via}
        via_type = next(iter(types)) if len(types) == 1 else "mixed" if types else None
    elif isinstance(via, tuple):
        ids, via_type = list(via), "way"
    else:
        ids, via_type = [via], "node"
    audit.append({"snapshot": None, "relation_id": rid, "mode": mode, "from": frm, "to": to,
                  "via": ids, "via_type": via_type,
                  "status": status, "reason": reason, "movement_id": movement_id, "proof": "prebuild"})


def normalize(relations, way_ids, audit=None):
    """Return single approach/exit tuples, and counts and reasons per *source* relation.

    Validate all members before expanding. At most one side may be plural.
    Missing roads can mean a clipped extract or a way excluded by the road filter.
    Each approach of a no_entry (exit of a no_exit) is a movement of its own, so a
    missing one leaves the rest in force, as in OSRM (restriction_parser.cpp makes
    one restriction per pair and extraction_containers.cpp drops the unusable ones).
    """
    counts = {"total": 0, "via_node": 0, "via_way": 0, "invalid": 0, "outside": 0,
              "conditional": 0, "inapplicable": 0}
    normalized = []
    for rid, tags, members in relations:
        counts["total"] += 1
        frm = [ref for t, ref, role in members if t == "way" and role == "from"]
        to = [ref for t, ref, role in members if t == "way" and role == "to"]
        via = [(t, ref) for t, ref, role in members if role == "via"]
        via_ways = tuple(ref for t, ref in via if t == "way")
        via_nodes = [ref for t, ref in via if t == "node"]
        if via_nodes:
            counts["via_node"] += 1
        elif via_ways:
            counts["via_way"] += 1
        original = (rid, tags, frm, via, to)
        problem = _problem(tags, members, frm, via, to)
        missing = [w for w in (*frm, *to, *via_ways) if w not in way_ids]
        starts = [w for w in frm if w in way_ids]
        ends = [w for w in to if w in way_ids]
        partial = missing and starts and ends and all(w in way_ids for w in via_ways)
        conditional = [k for k in tags if k.startswith("restriction:") and k.endswith(":conditional")]
        if conditional:
            counts["conditional"] += 1
            record(audit, original, "conditional", "unsupported", "conditional rules ignored: " + ", ".join(conditional))
        if problem or (missing and not partial):
            status = "invalid" if problem else "outside"
            counts[status] += 1
            reason = problem or "missing routable way(s): " + ", ".join(map(str, missing))
            for mode in ("car", "bike"):
                record(audit, original, mode, status, reason)
            continue
        modes = list(rules.restriction_modes(tags))
        if not any(value for _, value, _ in modes):
            counts["inapplicable"] += 1
            for mode, _, reason in modes:
                record(audit, original, mode, "not_applicable", reason)
            continue
        middle = via_nodes[0] if via_nodes else via_ways
        if partial:
            for start in frm:
                for end in to:
                    absent = [w for w in (start, end) if w not in way_ids]
                    for mode in ("car", "bike") if absent else ():
                        record(audit, (rid, tags, start, middle, end), mode, "outside",
                               "missing routable way(s): " + ", ".join(map(str, absent)))
        for start in starts:
            for end in ends:
                normalized.append((rid, tags, start, middle, end))
    return normalized, counts
