"""ArcGIS Pro operations used by the OSM2Network toolbox.

Each public function maps to one geoprocessing tool and can also be called
from a Python window or a standalone script run with ArcGIS Pro's Python.
"""
from contextlib import contextmanager, nullcontext, suppress
import datetime
import functools
import json
import math
import os
import random
import re
import shutil
import tempfile
import time
import urllib.request
import uuid
from xml.etree import ElementTree
import zlib

import arcpy
import numpy as np

from . import changes as C
from . import edits as D
from . import edges as E
from . import fieldmap as F
from . import merge as M
from . import parcels as PC
from . import parking as K
from . import od_matrix
from . import osmwrite
from . import publishing as P
from . import service_checks
from . import routing_services as R
from . import routewatch as W
from . import rules
from . import gps
from . import signposts as G
from . import snapshot as Q
from . import lines as L
from . import stations as S
from . import template as T

DEFAULT_FDS = "OSM"
DEFAULT_ROADS = "Roads"
JUNCTIONS = "_Junctions"        # Pro adds this to the name of a network for its system junctions
DEFAULT_NETWORK = "OSM_ND"
DEFAULT_TIME_ZONE = "UTC"
TRAVEL_MODES = ("Driving", "Walking", "Cycling")
INDEXED = ("highway", "oneway", "bike_oneway", "car_ok", "foot_ok", "bike_ok")
_DELETED = 2 ** 62       # instead of the ObjectID, for a street that the user deleted
# The record of the layers as the toolbox wrote them, see snapshot.py. dataset: the id of the layer it belongs to
ORIGINAL_FIELDS = [
    ("layer", "TEXT", 160, "Layer"),
    ("dataset", "LONG", None, "Id of the layer (DSID)"),
    ("part", "LONG", None, "Part"),
    ("last", "SHORT", None, "1 = last part"),
    ("osm2network_original", "BLOB", None, "Rows as OSM2Network wrote them, compressed"),
]
EDIT_FIELDS = [
    ("change", "TEXT", 16, "Change (value, part, shape, added, deleted)"),
    ("osm_id", "TEXT", 20, "OSM way id"),
    ("from_node", "TEXT", 20, "First OSM node id"),
    ("to_node", "TEXT", 20, "Last OSM node id"),
    ("way_pos", "TEXT", 20, "Start vertex in way (zero-based)"),
    ("field", "TEXT", 64, "Edited field"),
    ("original", "TEXT", 32000, "Value from OSM"),
    ("mine", "TEXT", 32000, "Your value"),
    ("saved", "DATE", None, "Saved on"),
    ("osm_now", "TEXT", 32000, "Value from OSM now"),
    ("state", "TEXT", 64, "What became of the edit"),
    ("length_m", "DOUBLE", None, "Length of the street (m)"),
    ("definition", "TEXT", 32000, "Definition of a field that you added"),
]
# also tells this layer from a copy of the roads that the user made
DRAWN_FIELDS = [("drawn_saved_on", "DATE", None, "Saved by the toolbox on")]
KEEP_FIELDS = [(D.KEEP_FIELD, "SHORT", None, "1 = keep my edits, also when OSM changes")]
_FIELD_TYPES = {"String": "TEXT", "Integer": "LONG", "SmallInteger": "SHORT", "Double": "DOUBLE", "Single": "FLOAT",
                "Date": "DATE", "Guid": "GUID", "BigInteger": "BIGINTEGER", "DateOnly": "DATEONLY", "TimeOnly": "TIMEONLY"}
_MODE_FIELD = {"Driving": "car_ok", "Walking": "foot_ok", "Cycling": "bike_ok"}


def _msg(text):
    arcpy.AddMessage(text)


def _progress(label):
    try:
        arcpy.SetProgressorLabel(label)
    except Exception:
        pass
    _msg(label)


# ---------------------------------------------------------------------------
# 1. Download
# ---------------------------------------------------------------------------

def download_extract(url, out_file):
    """Download an OSM extract (.osm.pbf or .osm) from a URL to a local file."""
    if not url.lower().startswith(("https://", "http://")):
        raise arcpy.ExecuteError("URL must start with https:// or http://")
    _check_outputs(files=[out_file])
    _progress("Downloading " + url)
    req = urllib.request.Request(url, headers={"User-Agent": "osm2network-arcgis-pro"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=60) as r:
        tmp = osmwrite.partial_file(out_file)
        with _undo_on_error(file=tmp):
            with open(tmp, "wb") as f:
                total = 0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
            size = r.headers.get("Content-Length")
            if size and int(size) != total:
                raise arcpy.ExecuteError("The download stopped early: %d of %s bytes. Run the tool again." % (total, size))
            osmwrite.give_name(tmp, out_file)
    _msg("Saved %s (%.1f MB in %.0f s)" % (out_file, total / 1e6, time.time() - t))
    return out_file


# ---------------------------------------------------------------------------
# 2. Import
# ---------------------------------------------------------------------------

def _ensure_gdb(gdb):
    if arcpy.Exists(gdb):
        return gdb
    folder, name = os.path.split(gdb)
    if not name.lower().endswith(".gdb"):
        raise arcpy.ExecuteError("Output workspace must be a file geodatabase (.gdb)")
    arcpy.management.CreateFileGDB(folder or os.getcwd(), name)
    return gdb


def _dataset_name(path):
    """Name of a feature class in a feature dataset as the geodatabase lists it.

    In an enterprise geodatabase names are qualified (database.owner.Roads or
    OWNER.Roads) and network tools only accept the qualified form, which
    Describe does not return for a path built from the plain name.
    """
    fds, name = os.path.split(path)
    gdb, fds_name = os.path.split(fds)
    plain = name.split(".")[-1].lower()
    saved = arcpy.env.workspace
    try:
        arcpy.env.workspace = gdb
        for fc in arcpy.ListFeatureClasses(feature_dataset=fds_name) or []:
            if fc.split(".")[-1].lower() == plain:
                return fc
    finally:
        arcpy.env.workspace = saved
    return name


def _barrier_fields(fc):
    """Barrier field names, mapped to the names an existing feature class uses.

    Networks made by version 0.1.x call the access field "access",
    a reserved word in Oracle.
    """
    names = [f[0] for f in E.BARRIER_FIELDS]
    if not arcpy.ListFields(fc, "osm_access") and arcpy.ListFields(fc, "access"):
        names = ["access" if n == "osm_access" else n for n in names]
    return names


def _is_enterprise(path):
    """True when path is in an enterprise (remote) geodatabase."""
    # A file geodatabase is known by its name. To ask ArcGIS Pro about each folder of the path takes a second in an Update
    for part in reversed(str(path).replace("\\", "/").lower().split("/")):
        if part.endswith((".gdb", ".sde")):
            if part.endswith(".gdb"):
                return False
            break
    while path:
        if arcpy.Exists(path) and arcpy.Describe(path).dataType == "Workspace":
            return arcpy.Describe(path).workspaceType == "RemoteDatabase"
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent
    return False


def _turn_fids(turns):
    """Ordered edge ID slots in this turn source, including older two-edge schemas."""
    fields = {f.name.lower() for f in arcpy.ListFields(turns)}
    slots = []
    while "edge%dfid" % (len(slots) + 1) in fields:
        slots.append("Edge%dFID" % (len(slots) + 1))
    return slots


def _check_turn_capacity(source, turns):
    """Reject a lossy reload before unregistering versioning or replacing any data."""
    required = max((turn.edge_count for turn in turns), default=2)
    capacity = len(_turn_fids(source))
    if required > capacity:
        raise arcpy.ExecuteError(
            "This extract needs %d edges per turn, but %s supports %d. "
            "Choose Upgrade current network or Create upgraded copy. No data was replaced."
            % (required, source, capacity))


def _link_turns(turns):
    """Update By Geometry on a turn feature class; warn about turns it could not link to edges."""
    result = arcpy.na.UpdateByGeometry(turns)
    for i in range(result.messageCount):
        if result.getSeverity(i) == 1:
            arcpy.AddWarning(result.getMessage(i))
    total = unlinked = 0
    slots = _turn_fids(turns)
    # Update By Geometry can leave an unresolved suffix. Empty trailing slots are normal.
    count_field = ["edge_count"] if arcpy.ListFields(turns, "edge_count") else []
    with arcpy.da.SearchCursor(turns, slots + count_field) as cur:
        for row in cur:
            total += 1
            expected = row[-1] if count_field else 2
            if not expected or expected > len(slots) or any(fid in (None, -1) for fid in row[:expected]):
                unlinked += 1
    if unlinked:
        arcpy.AddWarning("%d of %d turn restrictions are not linked to road edges and have no effect"
                         % (unlinked, total))
    else:
        _msg("Linked %d turn restrictions to the road edges" % total)
    return unlinked


def _has_rows(fc):
    with arcpy.da.SearchCursor(fc, ["OID@"]) as cur:
        for _ in cur:
            return True
    return False


def _relink_turns(nd, turns):
    """Link turns once the network has edge elements, then build again so they take effect.

    Update By Geometry does not mark dirty areas, so an incremental build keeps
    the turns rejected from the first build ("Cannot find at junction"): the
    second build is a full one.
    """
    _progress("Linking turn restrictions to the road edges")
    unlinked = _link_turns(turns)
    _progress("Building the network dataset with the linked turns")
    result = arcpy.na.BuildNetwork(nd, "FORCE_FULL_BUILD")
    for i in range(result.messageCount):
        if result.getSeverity(i) == 1:
            arcpy.AddWarning(result.getMessage(i))
    return result, unlinked


def _register_as_versioned(fds):
    """Register an enterprise feature dataset as traditional versioned, once.

    In an enterprise geodatabase a network dataset is created on nonversioned
    data, but its sources can only be edited (Update By Geometry, reloading
    the roads) when they are registered as traditional versioned.
    """
    if not arcpy.Describe(fds).isVersioned:
        _progress("Registering %s as versioned (traditional)" % fds)
        # Registering needs an exclusive schema lock; drop this process's cached connections first.
        arcpy.management.ClearWorkspaceCache()
        arcpy.management.RegisterAsVersioned(fds, "NO_EDITS_TO_BASE")


UPDATE_REBUILD = "Rebuild"
UPDATE_IN_PLACE = "In place"
ACTION_REFRESH = "Refresh existing network"
ACTION_UPGRADE = "Upgrade current network"
ACTION_COPY = "Create upgraded copy"


def _unsaved_edits():
    """True when this ArcGIS Pro has unsaved edits, also in other data than that of the tool.

    Truncate Table then refuses to work, and an edit session of a tool would end with the user's: saved or dropped together.
    The test is a table in memory. A list of the layers would miss one that was removed from the map after the edit.
    """
    table = os.path.join("memory", "osm2network_" + uuid.uuid4().hex)
    with arcpy.EnvManager(addOutputsToMap=False):
        arcpy.management.CreateTable(*os.path.split(table))
        try:
            arcpy.management.TruncateTable(table)
        except arcpy.ExecuteError as exc:
            if "160592" not in str(exc):        # Truncation not allowed while editing
                raise
            return True
        finally:
            arcpy.management.Delete(table)
    return False


def check_unsaved_edits():
    """Stop a tool before it starts.

    Not for use during the run: an edit that the user makes then is not seen, and ArcGIS Pro drops it at the next Delete or
    Truncate Table of any tool.
    """
    if _unsaved_edits():
        raise arcpy.ExecuteError("The tool stopped, because you have unsaved edits in ArcGIS Pro. Save or discard them, then "
                                 "run the tool again.")


def _check_maps(paths, preview=False):
    """Stop when a layer on an open map has one of these paths as its source. A route layer has the path of its network.

    The test of the locks misses them: ArcGIS Pro closes the layers of the output of a tool for the run. Pro 3.8 can then
    delete the network only in part, without an error. Returns True when a preview found one.
    """
    try:
        project = arcpy.mp.ArcGISProject("CURRENT")
    except OSError:     # not in an ArcGIS Pro window
        return False
    paths = {os.path.normcase(os.path.normpath(path)) for path in paths}
    found = sorted({layer.name for view in project.listMaps() for layer in view.listLayers()
                    if layer.supports("DATASOURCE") and os.path.normcase(os.path.normpath(layer.dataSource)) in paths})
    if not found:
        return False
    reason = "Remove these layers from all maps of the project, then run the tool again: %s." % ", ".join(found)
    if not preview:
        raise arcpy.ExecuteError("Nothing was changed. " + reason)
    arcpy.AddWarning("Blocked: " + reason)
    return True


def _check_rebuild_locks(sources, gdb, traffic, preview=False, networks=()):
    """Detect busy sources before unregistering or deleting the network.

    Testing the network alone can miss a reader on Roads. TestSchemaLock does
    not reserve a lock, so the actual schema operations can still fail.
    """
    targets = list(sources)
    if traffic:
        targets.append(os.path.join(gdb, T.TRAFFIC_JOIN_TABLE))
    arcpy.management.ClearWorkspaceCache()
    blocked = _check_maps([*targets, *networks], preview)
    for target in targets:
        if not arcpy.TestSchemaLock(target):
            blocked = True
            reason = ("An exclusive schema lock is required on %s. Stop services using this network, "
                      "remove its layers from open maps, also in this ArcGIS Pro, and close other connections "
                      "using it, then retry after the lock is released. Keep the data store registered." % target)
            if preview:
                arcpy.AddWarning("Blocked: " + reason)
            else:
                arcpy.AddError(reason)
                raise arcpy.ExecuteError(reason)
    if preview and not blocked:
        _msg("Schema locks: no blockers detected now. Locks are checked again when applying.")


def _check_versions(fds, preview=False):
    """Unregistering would discard edits in child versions."""
    if not arcpy.Describe(fds).isVersioned:
        return
    gdb = os.path.dirname(fds)
    versions = [v.name for v in arcpy.da.ListVersions(gdb)]
    others = [name for name in versions if not name.upper().endswith(".DEFAULT")]
    if len(versions) != 1 and not others:
        raise arcpy.ExecuteError("Could not confirm a single Default version. Check the geodatabase versions.")
    if others:
        reason = ("The geodatabase has versions other than Default (%s). Unregistering would delete their "
                  "edits. Use Create upgraded copy or refresh using In place." % ", ".join(others[:5]))
        if preview:
            arcpy.AddWarning("Blocked: " + reason)
        else:
            raise arcpy.ExecuteError(reason)


def _unregister_versioned(fds):
    if not arcpy.Describe(fds).isVersioned:
        return
    _check_versions(fds)
    _progress("Unregistering %s as versioned" % fds)
    arcpy.management.ClearWorkspaceCache()
    # KEEP_EDIT fails with ERROR 000316 after a build (the build writes edits), so compress Default instead
    arcpy.management.UnregisterAsVersioned(fds, "NO_KEEP_EDIT", "COMPRESS_DEFAULT")


def _add_fields(table, fields):
    """Add (name, type, length, alias) fields in one Add Fields call instead of one Add Field each."""
    arcpy.management.AddFields(table, [[name, ftype, alias or "", length or "", "", ""]
                                       for name, ftype, length, alias in fields])


def _make_edges(ways, ids, lons, lats, keep_connected, barriers=None, profile=rules.DEFAULT_PROFILE,
                urban_density=rules.URBAN_DENSITY_DEFAULT, edits=None):
    """Split ways into edges with per-mode times; returns the list of edges.

    edits: the edits of the user (D.Edits). They come before everything that depends on the values of all edges.
    """
    barriers = [] if barriers is None else barriers
    _progress("Splitting ways at intersections and computing travel times")
    density_mode = ("on" if urban_density else "off") if rules.uses_density(profile) else "not used"
    _msg("Car speed profile: %s, urban density speeds: %s" % (profile, density_mode))
    edge_list = list(E.build_edges(ways, ids, lons, lats, profile=profile, barriers=barriers,
                                   urban_density=urban_density))
    if edits:
        _progress("Putting your edits into the new roads")
        edge_list = edits.apply(edge_list, ways, profile)
        if edits.removed:       # a barrier without a street would be an error in the network
            left = {n for e in edge_list for n in e.ends}
            alone = {n for e in edits.removed for n in e.ends} - left
            barriers[:] = [b for b in barriers if b.node not in alone]
    if keep_connected:
        _progress("Keeping the largest connected network for each travel mode")
        edge_list = E.keep_largest_components(edge_list, log=_msg, barriers=barriers)
    if not edge_list:
        raise arcpy.ExecuteError("No network edges could be built from the OSM file")
    _msg("Barrier points on roads a mode cannot use, closed to it: "
         + ", ".join("%s=%d" % item for item in E.close_unreached_points(edge_list, barriers).items()))
    audit = E.assign_levels(edge_list, barriers=barriers)
    _msg("Endpoint connectivity: " + ", ".join("%s=%d" % item for item in audit.items()))
    if audit["ambiguous_nodes"] or audit["invalid_hint_edges"] or audit["orphan_barriers"]:
        arcpy.AddWarning("Check ambiguous levels, invalid layer tags or unlinked controls before using these roads.")
    state = [f[0] for f in E.BARRIER_FIELDS].index("control_state")
    uncertain = sum(b.values[state] in ("ambiguous", "unsupported", "no_approach") for b in barriers)
    if uncertain:
        arcpy.AddWarning("Review %d controls with unclear directions or no matching approach in control_state." % uncertain)
    if edits and edits.edits:
        edits.verify()
        _msg("Your edits: " + ", ".join("%d %s" % (n, state) for state, n in sorted(edits.counts().items())))
    _msg("Edges: %d" % len(edge_list))
    return edge_list


def _insert_edges(fc, edge_list):
    """Insert edges (WGS 84 coordinates) into a feature class in any coordinate system.

    The geometry is Esri JSON with spatialReference 4326: an insert cursor projects
    geometries whose spatial reference differs from the feature class itself (Esri,
    InsertCursor), so no scratch feature class or Project tool is needed. Measured in
    ArcGIS Pro 3.8 it is as fast as a WKT insert into a WGS 84 feature class alone,
    with identical coordinates. Networks made by 0.1.x lack the newer fields:
    write the ones they have (E.NEWER_FIELDS). Returns the ObjectID of each edge.
    """
    _progress("Writing %d edges to %s" % (len(edge_list), _dataset_name(fc)))
    oids = []
    have = {f.name.lower() for f in arcpy.ListFields(fc)}
    keep = [k for k, n in enumerate(E.FIELD_NAMES) if n not in E.NEWER_FIELDS or n.lower() in have]
    with arcpy.da.InsertCursor(fc, ["SHAPE@JSON"] + [E.FIELD_NAMES[k] for k in keep]) as cur:
        for e in edge_list:
            js = ('{"paths":[[' + ",".join("[%.8f,%.8f]" % c for c in e.coords)
                  + ']],"spatialReference":{"wkid":4326}}')
            oids.append(cur.insertRow([js] + [e.values[k] for k in keep]))
    return oids


def _new_roads_fc(fds, name, spatial_ref, own=()):
    """own: the fields that the user added to the old roads, as rows for the Add Fields tool."""
    arcpy.management.CreateFeatureclass(fds, name, "POLYLINE", spatial_reference=spatial_ref)
    path = os.path.join(fds, name)
    _add_fields(path, E.FIELDS + ([] if _is_enterprise(os.path.dirname(fds)) else KEEP_FIELDS))
    if own:
        arcpy.management.AddFields(path, [list(field) for field in own])
    return path


def extra_names(roads):
    """Paths of the barrier and turn feature classes that go with a roads feature class."""
    return roads + "_Barriers", roads + "_Turns"


def signpost_names(roads):
    """Paths of the signpost feature class (beside the roads) and its streets table (in the geodatabase)."""
    gdb = os.path.dirname(os.path.dirname(roads))
    return roads + "_Signposts", os.path.join(gdb, os.path.basename(roads) + "_Signposts_Streets")


def original_name(roads):
    """Path of the table that records the roads, barriers and turns as the toolbox wrote them."""
    return os.path.join(os.path.dirname(os.path.dirname(roads)), os.path.basename(roads) + "_Original")


def _originals(roads):
    """The table with the records, when there is one."""
    path = original_name(roads)
    if _is_enterprise(os.path.dirname(path)):
        return []
    return [path] if arcpy.Exists(path) and has_fields(path, [f[0] for f in ORIGINAL_FIELDS]) else []


def _records(roads):
    """{(layer, dataset): recorded blocks} of the layers that go with the roads."""
    parts = {}
    for path in _originals(roads):
        with arcpy.da.SearchCursor(path, [f[0] for f in ORIGINAL_FIELDS]) as cursor:
            for name, dataset, part, last, data in cursor:
                parts.setdefault((name, dataset), {})[part] = last, bytes(data)
    # a run that was stopped can leave a part of a record, which would show all other streets as new ones
    return {key: [some[k][1] for k in sorted(some)] for key, some in parts.items()
            if sorted(some) == list(range(len(some))) and some[len(some) - 1][0]}


def _record_key(layer, about):
    """With the id of the dataset: another layer with the same name has no record, for example one of an older version."""
    return os.path.basename(layer).lower(), int(about.DSID)


def _copy_layer(source, target):
    """Copy all features as they are, whatever extent or coordinate system the geoprocessing environment has."""
    with arcpy.EnvManager(overwriteOutput=False, extent=None, outputCoordinateSystem=None, outputZFlag="Same As Input",
                          outputMFlag="Same As Input"):
        arcpy.management.CopyFeatures(source, target)
    counts = [int(arcpy.management.GetCount(path)[0]) for path in (source, target)]
    if counts[0] != counts[1]:
        raise arcpy.ExecuteError("The copy %s has %d of %d features." % (target, counts[1], counts[0]))


def _drawn_layer(roads):
    return os.path.join(os.path.dirname(os.path.dirname(roads)), os.path.basename(roads) + "_Drawn")


def _save_drawn(roads, oids, own=()):
    """Add streets that the user drew in the roads to the layer that collects them. own: see _new_roads_fc."""
    path, about = _drawn_layer(roads), arcpy.Describe(roads)
    if not arcpy.Exists(path):
        arcpy.management.CreateFeatureclass(*os.path.split(path), "POLYLINE", template=roads,
                                            spatial_reference=about.spatialReference)
        _add_fields(path, DRAWN_FIELDS)
    new = [list(field) for field in own if field[0].lower() not in _value_fields(arcpy.Describe(path))]
    if new:     # the user added them to the roads after this layer was made
        arcpy.management.AddFields(path, new)
    have = _value_fields(arcpy.Describe(path))
    names, wanted = [f.name for name, f in _value_fields(about).items() if name in have and name != "drawn_saved_on"], set(oids)
    fields, now = names + ["drawn_saved_on"], datetime.datetime.now().replace(microsecond=0)
    with arcpy.da.SearchCursor(roads, ["OID@", "SHAPE@WKB", "SHAPE@"] + names) as cursor:
        streets = {}        # two streets can have one line
        for oid, wkb, *row in cursor:
            if oid in wanted and wkb:
                streets.setdefault(bytes(wkb), []).append(row)
    with _editing(os.path.dirname(path)):
        # a run that failed has added streets already, maybe with other values
        with arcpy.da.UpdateCursor(path, ["SHAPE@WKB"] + fields, spatial_reference=about.spatialReference) as cursor:
            for wkb, *_ in cursor:
                rows = streets.get(bytes(wkb or b""))
                if rows:
                    cursor.updateRow([wkb, *rows.pop(0)[1:], now])
        with arcpy.da.InsertCursor(path, ["SHAPE@"] + fields) as cursor:
            for rows in streets.values():
                for row in rows:
                    cursor.insertRow([*row, now])
    return path


def _save_originals(roads, edits, edge_list, oids):
    """Record the layers that were just written, to find what the user edits in them later.

    The roads hold the edits already. The record gets the values of OSM there, so it shows the same edits next time.
    """
    if edits and edits.extra:
        _write_own_fields(roads, edits, edge_list, oids)
    path = original_name(roads)
    if _is_enterprise(os.path.dirname(path)):
        return
    _progress("Recording the original roads, to find your edits later")
    if not arcpy.Exists(path):
        arcpy.management.CreateTable(*os.path.split(path))
        _add_fields(path, ORIGINAL_FIELDS)
    with arcpy.da.InsertCursor(path, [f[0] for f in ORIGINAL_FIELDS]) as cursor:
        for layer in (roads, *extra_names(roads)):
            if not arcpy.Exists(layer):
                continue
            about = arcpy.Describe(layer)
            fields = _value_fields(about)
            if layer == roads and not all(name in fields for name in D.KEYS):
                continue        # a network of an older version, whose streets cannot be found again
            if layer == roads and D.KEEP_FIELD not in fields:
                _add_fields(roads, KEEP_FIELDS)
            names = [f.name for f in fields.values()]
            rows = _rows(layer, names)
            if layer == roads and edits:
                rows = _without_edits(rows, names, edits, about.spatialReference)
            blocks = Q.blocks([name.lower() for name in names], rows)
            part, data = 0, next(blocks)
            while data:
                following = next(blocks, None)
                cursor.insertRow([*_record_key(layer, about), part, int(following is None), data])
                part, data = part + 1, following


def _without_edits(rows, names, edits, spatial_ref):
    """The rows of the roads with the values of OSM where the user has others, and the streets that the user deleted."""
    names = [name.lower() for name in names]
    keys = [name for name in D.KEYS if name in names]
    places, at = [names.index(name) + 2 for name in keys], [E.FIELD_NAMES.index(name) for name in keys]
    values = {tuple(C.text(e.values[k]) for k in at): edits.original[id(e)] for e in edits.edges if id(e) in edits.original}
    for row in rows:
        osm = values and values.get(tuple(C.text(row[k]) for k in places))
        if osm:
            row = (*row[:2], *(osm.get(name, value) for name, value in zip(names, row[2:])))
        yield row
    for e in edits.removed:
        line = arcpy.AsShape({"paths": [[list(c) for c in e.coords]], "spatialReference": {"wkid": 4326}}, True)
        known = dict(zip(E.FIELD_NAMES, e.values))
        yield (_DELETED, line.projectAs(spatial_ref).WKB, *(known.get(name) for name in names))


def _empty_originals(roads):
    """The record must go before the roads: one that belongs to other roads would show edits nobody made."""
    for path in _originals(roads):
        arcpy.management.TruncateTable(path)


def _rows(layer, names):
    """(ObjectID, line as WKB, *values) of each feature."""
    with arcpy.da.SearchCursor(layer, ["OID@", "SHAPE@WKB"] + names) as cursor:
        yield from cursor


def _near(spatial_ref):
    """The distance that counts as the same place, in the units of a coordinate system."""
    meters = 111320.0 if spatial_ref.type == "Geographic" else spatial_ref.metersPerUnit or 1.0     # of a degree
    return C.TOLERANCE / meters


def _nodes_by_way(rows):
    out = {}
    for way, first, last in rows:
        for node in (first, last):
            try:
                out.setdefault(int(way or 0), set()).add(int(node))
            except (TypeError, ValueError):     # drawn by the user
                pass
    return out


def _is_edited(layer, about, saved):
    """Whether the user edited the barriers or turns since the toolbox recorded them."""
    names = [f.name for f in _value_fields(about).values()]
    old, new = Q.differences(saved, [name.lower() for name in names], _rows(layer, names))
    old, new = ([((), line, values) for _, line, values in rows] for rows in (old, new))
    return C.differ(old, new, _near(about.spatialReference)) or any(
        f.type in ("Blob", "Raster") and _has_values(layer, f.name) for f in about.fields)


def _changes(layer, about, saved):
    """(edits, keys of streets that were deleted before, ObjectIDs of drawn streets) in a layer since
    the toolbox recorded it. about: its description.
    """
    # the names can be in capitals, for example after a copy from an enterprise geodatabase
    names = [name if name == D.KEEP_FIELD or name in E.FIELD_NAMES else f.name for name, f in _value_fields(about).items()]
    lower = [name.lower() for name in names]
    keys = [lower.index(name) for name in D.KEYS if name in lower]
    old, new = Q.differences(saved, lower, _rows(layer, names))
    applied = {tuple(values[k] for k in keys) for oid, _, values in old if oid == _DELETED}
    ids = [oid for oid, *_ in new]
    old, new = ([(tuple(values[k] for k in keys), line, values) for _, line, values in rows] for rows in (old, new))
    found = C.find(old, new, names, _near(about.spatialReference))
    added = {(c.shape, c.mine) for c in found if c.kind == C.ADDED}
    lines = {line for line, _ in added}
    rows = ((oid, (key, line, C.plain_values(values))) for oid, (key, line, values) in zip(ids, new) if line in lines)
    return found, applied, sorted(oid for oid, row in rows if (row[1], C.full(row, names)) in added)


def _value_fields(about):
    """{lower-case name: field} of the fields of a described layer whose values can be compared and written again."""
    # ArcGIS fills these itself, the last four when editor tracking is on
    skip = {str(getattr(about, kind + "FieldName", "")).lower()
            for kind in ("OID", "shape", "length", "area", "creator", "createdAt", "editor", "editedAt")}
    # Update By Geometry fills the edges of a turn after the copy was made
    turns = str(getattr(about, "name", "")).lower().endswith("_turns")
    return {f.name.lower(): f for f in about.fields
            if f.name.lower() not in skip and f.type not in ("OID", "Geometry", "Blob", "Raster", "GlobalID")
            and not (turns and re.fullmatch(r"edge\d*(end|fcid|fid|pos)", f.name.lower()))}


def _new_table_name(gdb, name):
    """A name in the geodatabase that nothing has yet."""
    name += datetime.datetime.now().strftime("_%Y%m%d_%H%M%S")
    path, k = os.path.join(gdb, name), 1
    while arcpy.Exists(path):
        k += 1
        path = os.path.join(gdb, "%s_%d" % (name, k))
    return path


def _edits_layer(roads):
    return os.path.join(os.path.dirname(os.path.dirname(roads)), os.path.basename(roads) + "_Edits")


def _is_edits_layer(path):
    return has_fields(path, ["change", *D.KEYS, "field", "original", "mine"])


def _check_edit_names(roads):
    """Stop, before anything is replaced, when other data has a name that saving the edits needs."""
    if _is_enterprise(roads):
        return
    gdb = os.path.dirname(os.path.dirname(roads))
    wanted = {_edits_layer(roads): _is_edits_layer,
              _drawn_layer(roads): lambda found: has_fields(found, [*D.KEYS, "highway", "drawn_saved_on"])}
    wanted[original_name(roads)] = lambda found: has_fields(found, [f[0] for f in ORIGINAL_FIELDS])
    for path, ours in wanted.items():
        # names are unique across a whole geodatabase
        found = path if arcpy.Exists(path) else os.path.join(gdb, os.path.basename(path))
        if arcpy.Exists(found) and not ours(found):
            raise arcpy.ExecuteError("Nothing was changed. %s is not a layer of this toolbox, but the tool needs its name to "
                                     "save your edits. Rename it first." % found)


def _has_values(layer, field):
    try:
        with arcpy.da.SearchCursor(layer, ["OID@"], arcpy.AddFieldDelimiters(layer, field) + " IS NOT NULL") as cursor:
            return next(iter(cursor), None) is not None
    except RuntimeError:        # not a field for a query: better a copy too many
        return True


def _find_edits(roads):
    """What the user edited in the roads since the toolbox wrote them, with the edits of earlier runs. Writes nothing.

    Returns D.Edits, or None when there can be none. A network without a record, from an older version, cannot show
    which values are edits. There a street with 1 in the field keep_edit keeps all its values.
    """
    if _is_enterprise(os.path.dirname(os.path.dirname(roads))):
        return None
    path, exists = _edits_layer(roads), arcpy.Exists(roads)
    saved = arcpy.Exists(path) and _is_edits_layer(path)
    like = roads if exists else path if saved else next(filter(arcpy.Exists, extra_names(roads)), None)
    if not like:
        return None
    rows = list(_saved_edits(path, like)) if saved else []
    records, recorded, found, applied, own, nodes, unsaved, drawn, back = _records(roads), None, [], (), [], None, [], [], []
    if exists:
        _progress("Looking for your own edits in the roads")
        about = arcpy.Describe(roads)
        fields, recorded = _value_fields(about), records.get(_record_key(roads, about))
        own = [[f.name, _FIELD_TYPES[f.type], f.aliasName, f.length, "" if f.defaultValue is None else f.defaultValue,
                f.domain or ""]
               for name, f in fields.items()
               if name not in E.FIELD_NAMES and name != D.KEEP_FIELD and f.type in _FIELD_TYPES]
        unsaved = [f for f in about.fields if f.type not in (*_FIELD_TYPES, "OID", "Geometry", "GlobalID")]
        if recorded and all(name in Q.Block(recorded[0]).names for name in D.KEYS):
            blocks = recorded

            def nodes():
                return _nodes_by_way(row for data in blocks for row in Q.Block(data).columns(D.KEYS[:3]))
        if recorded and next(_rows(roads, []), None) is None:       # Get Count sees only the processing extent
            # nobody deletes every street one by one: the roads were emptied to load them again
            _msg("%s is empty, so all streets come from OpenStreetMap again, with the edits in %s" % (roads, path))
            exists, recorded = False, None
    if recorded:
        found, applied, drawn = _changes(roads, about, recorded)
    elif exists and all(name in fields for name in (*D.KEYS, "length_m", D.KEEP_FIELD)):
        names, way_ends, there = list(fields), [], set()
        listed = {}
        # a finished run leaves a record of the roads
        stopped = bool(_originals(roads)) or any(state == D.PENDING for _, _, state in rows)
        for _, c, _ in rows if stopped else ():
            if c.kind == C.VALUE and c.field:
                listed.setdefault(tuple(map(C.text, c.key)), {})[c.field.lower()] = c
        shown = [name if name in E.FIELD_NAMES or name == D.KEEP_FIELD else fields[name].name for name in names]

        def nodes():
            return _nodes_by_way(way_ends)
        for _, shape, *values in _rows(roads, [fields[name].name for name in names]):
            key = tuple(values[names.index(k)] for k in D.KEYS)
            way_ends.append(key[:3])
            if stopped:
                there.add(tuple(map(C.text, key)))
            if values[names.index(D.KEEP_FIELD)] == 1:
                found += D.from_marked(key, values[names.index("length_m")], shown, values, bytes(shape or b""),
                                       listed.get(tuple(map(C.text, key))))
        # the run that stopped did not write the streets that the user had deleted, so the user has put these back
        back = [oid for oid, c, state in rows
                if state == D.PENDING and c.kind == C.DELETED and tuple(map(C.text, c.key)) in there]
        rows = [row for row in rows if row[0] not in back]
        if not way_ends or stopped:     # a run that stopped can have written a part of the roads: the old ways are unknown
            nodes = None
    lost = {f.name.lower() for f in unsaved}
    found = [c for c in found if (c.field or "").lower() not in lost]
    edits = D.Edits(found, rows, everything=not recorded,
                    applied=applied if saved else ())
    edits.old_rows += back
    if edits.back:
        _msg("Streets that you deleted before and whose rows you removed from %s come back: %d" % (path, len(edits.back)))
    edits.exists, edits.own, edits.records, edits.drawn = exists, own, records, drawn
    if saved and has_fields(path, ["definition"]):
        with arcpy.da.SearchCursor(path, ["field", "definition"]) as cursor:
            edits.definitions = {field.lower(): text for field, text in cursor if field and text}
    if exists:
        edits.unsaved = [f.name for f in unsaved if _has_values(roads, f.name)]
    edits.reference = reference = arcpy.Describe(like).spatialReference
    edits.near = _near(reference)
    if nodes:
        ways = functools.lru_cache(None)(nodes)         # few runs need it
        edits.before = lambda way: ways().get(way, set())

    def ends(change):
        line = arcpy.FromWKB(bytearray(change.shape), reference).projectAs(arcpy.SpatialReference(4326))
        return tuple((point.X, point.Y) for point in (line.firstPoint, line.lastPoint))
    edits.ends = ends
    return edits


def _saved_edits(path, like):
    """(ObjectID, change, state) of the layer of edits, with the lines in the coordinate system of another layer."""
    have = {f.name.lower() for f in arcpy.ListFields(path)}
    names = ["change", *D.KEYS, "field", "original", "mine"] + [n for n in ("length_m", "state") if n in have]
    with arcpy.da.SearchCursor(path, ["OID@", "SHAPE@WKB"] + names,
                               spatial_reference=arcpy.Describe(like).spatialReference) as cursor:
        for oid, shape, *row in cursor:
            values = dict(zip(names, row))
            change = C.Change(values["change"], tuple(values[k] for k in D.KEYS), values["field"], values["original"],
                              values["mine"], bytes(shape or b""), values.get("length_m"))
            yield oid, change, values.get("state")


def _write_edits(roads, edits):
    """Write all edits to the layer of edits, before the roads are replaced. _finish_edits writes their final state.

    When the run stops in between and the old roads are still there, they show these edits themselves.

    Rows of earlier runs go when the network shows the edit again, or when the user took it back.
    """
    path = _edits_layer(roads)
    new = [edit for edit in edits.edits if edit.oid is None]
    size = {name: length for name, _, length, _ in EDIT_FIELDS}["mine"]
    if any(len(value or "") > size for edit in new for value in (edit.change.original, edit.change.mine)):
        raise arcpy.ExecuteError("Nothing was changed. A street has more values than %s can hold." % path)
    if not new and not edits.old_rows:
        return
    if not arcpy.Exists(path):
        arcpy.management.CreateFeatureclass(*os.path.split(path), "POLYLINE",
                                            spatial_reference=arcpy.Describe(roads).spatialReference)
        _add_fields(path, EDIT_FIELDS)
    have = {f.name.lower() for f in arcpy.ListFields(path)}
    missing = [f for f in EDIT_FIELDS if f[0] not in have]
    if missing:
        _add_fields(path, missing)
    now, target = datetime.datetime.now().replace(microsecond=0), arcpy.Describe(path).spatialReference
    reference = edits.reference
    fields = {**edits.definitions, **{field[0].lower(): json.dumps(field, default=str) for field in edits.own}}
    same_place, old = target.exportToString() == reference.exportToString(), set(edits.old_rows)
    with _editing(os.path.dirname(path)):
        with arcpy.da.InsertCursor(path, ["SHAPE@"] + [f[0] for f in EDIT_FIELDS]) as cursor:
            for edit in new:
                c = edit.change
                # the coordinate system can differ from the one of an earlier run
                shape = arcpy.FromWKB(bytearray(c.shape), reference) if c.shape else None
                if edit.coords:
                    shape = arcpy.AsShape({"paths": [[list(point) for point in edit.coords]],
                                           "spatialReference": {"wkid": 4326}}, True).projectAs(target)
                elif shape and not same_place:
                    shape = shape.projectAs(target)
                keys = [C.text(value) for value in c.key] + [None] * (len(D.KEYS) - len(c.key))
                state = D.OPEN
                if edit.fresh and edit.state in (D.KEPT, D.SAME, D.CHECK):
                    state = D.CHECK if edit.state == D.CHECK else D.PENDING
                edit.oid = cursor.insertRow([shape, c.kind, *keys, c.field, c.original, c.mine, now, None, state, c.length,
                                              fields.get((c.field or "").lower())])
        if old:     # last: without an edit session, a failure before this loses nothing
            with arcpy.da.UpdateCursor(path, ["OID@"]) as cursor:
                for (oid,) in cursor:
                    if oid in old:
                        cursor.deleteRow()


def _warn_enterprise(roads):
    arcpy.AddWarning("Edits that you made by hand in %s and its barriers and turns are not saved in an enterprise "
                     "geodatabase." % roads)


def _layers_to_save(roads, edits):
    """[(layer, whether it has a record)] with edits that do not go into the new network."""
    out = [(roads, False)] if edits.exists and (edits.unsaved or not edits.recorded) else []
    for layer in filter(arcpy.Exists, extra_names(roads)):
        about = arcpy.Describe(layer)
        recorded = edits.records.get(_record_key(layer, about))
        if recorded and _is_edited(layer, about, recorded) or not recorded and (edits.exists or _has_rows(layer)):
            out.append((layer, bool(recorded)))
    return out


def _warn_copy(roads, edits):
    """Say which edits an upgraded copy does not have. The source keeps them."""
    if edits is None:
        if _is_enterprise(roads):
            _warn_enterprise(roads)
        return
    if edits.drawn:
        arcpy.AddWarning("The copy does not have the %d streets that you drew in %s. To put them in, select them there, run "
                         "Merge Streets With OSM on them and the original OSM file, and update the copy with the new file."
                         % (len(edits.drawn), roads))
    layers = _layers_to_save(roads, edits)
    if edits.exists and not edits.recorded:
        arcpy.AddWarning("This network has no record of the original roads, so the tool cannot tell which values you edited. "
                         "The copy has only the edits of streets with 1 in the field keep_edit.")
    elif layers:
        arcpy.AddWarning("The copy does not have your edits in " + ", ".join(
            layer if layer != roads else "the fields %s of %s" % (", ".join(edits.unsaved), roads) for layer, _ in layers))


def _save_edits(roads, edits):
    """Save what the user edited in the layers of the toolbox, before they are replaced.

    Edited barriers and turns are saved as a full copy of their layer. A network without a record, from an older version,
    gets a full copy of all its layers.
    """
    if edits is None:       # see _find_edits
        if _is_enterprise(roads):
            _warn_enterprise(roads)
        return
    gdb, saved = os.path.dirname(os.path.dirname(roads)), []
    for layer, recorded in _layers_to_save(roads, edits):
        copy = _new_table_name(gdb, os.path.basename(layer) + ("_Edited" if recorded else "_Before"))
        _copy_layer(layer, copy)
        saved.append(copy)
    _write_edits(roads, edits)
    if edits.drawn:
        path = _save_drawn(roads, edits.drawn, edits.own)
        arcpy.AddWarning("%d streets that you drew are not in the new network. All streets that you drew are saved in %s. "
                         "To put them in, run Merge Streets With OSM on this layer and the original OSM file, and update the "
                         "network with the new file. Fields such as car_ok do not come along." % (len(edits.drawn), path))
    if edits.unsaved:
        arcpy.AddWarning("The tool cannot put back the values of these fields: %s. The old layers are saved in: %s"
                         % (", ".join(edits.unsaved), ", ".join(saved)))
    if not edits.recorded and edits.exists:
        arcpy.AddWarning("This network has no record of the original roads, so the tool cannot tell which values you edited. "
                         "Only streets with 1 in the field keep_edit keep theirs, and only in a network that has the "
                         "fields from_node, to_node and way_pos: upgrade an older one. The old layers are saved in: "
                         + ", ".join(saved))
    elif len(saved) > bool(edits.unsaved):
        arcpy.AddWarning("Your edits of barriers and turns are not in the new network. The edited layers are saved in: "
                         + ", ".join(saved))


def _typed(value, field):
    """The value for a field of the user from its text. Raises ValueError when it does not fit."""
    if value is None:
        return None
    if field.type == "Guid":
        return "{%s}" % str(uuid.UUID(value)).upper()
    if field.type == "String":
        if field.length and len(value) > field.length:
            raise ValueError("too long")
        return value
    limit = {"SmallInteger": D.LIMITS["SHORT"], "Integer": D.LIMITS["LONG"], "BigInteger": 2 ** 53, "Single": 3e38,
             "Double": D.LIMITS["DOUBLE"]}.get(field.type)
    if limit:
        number = float(value) if field.type in ("Double", "Single") or "." in value else int(value)
        if not -limit - 1 <= number <= limit:
            raise ValueError("too large")
        return number if field.type in ("Double", "Single") else int(number)
    moment = {"Date": datetime.datetime, "DateOnly": datetime.date, "TimeOnly": datetime.time}[field.type]
    return moment.fromisoformat(value)


def _write_own_fields(roads, edits, edge_list, oids):
    """Write the values of the fields that the user added."""
    names = sorted({name for values in edits.extra.values() for name in values}, key=str.lower)
    have = _value_fields(arcpy.Describe(roads))
    if D.KEEP_FIELD not in have:        # an enterprise geodatabase has no use for it
        names = [name for name in names if name != D.KEEP_FIELD]
    lost = [name for name in names if name.lower() not in have]
    if lost:        # the old roads were gone, for example after a run that was stopped
        domains = {domain.name for domain in arcpy.da.ListDomains(os.path.dirname(os.path.dirname(roads)))}
        taken = {f.name.lower() for f in arcpy.ListFields(roads)}
        for name in lost:
            if name.lower() in taken or arcpy.ValidateFieldName(name, roads) != name:
                continue        # typed by hand in the layer of edits: the edit stays open
            field = json.loads(edits.definitions.get(name.lower()) or "null") or [name, "TEXT", name, 32000, "", ""]
            arcpy.management.AddFields(roads, [[*field[:5], field[5] if field[5] in domains else ""]])
        have = _value_fields(arcpy.Describe(roads))
    rows, unfit, edge_of = {}, set(), {}
    for e, oid in zip(edge_list, oids):
        if id(e) in edits.extra:
            edge_of[oid] = id(e)
        for name, value in edits.extra.get(id(e), {}).items():
            try:
                rows.setdefault(oid, {})[name] = _typed(value, have[name.lower()])
            except (ValueError, KeyError, OverflowError):
                unfit.add((name, value))
    for edit in edits.edits:
        if (edit.change.field, edit.change.mine) in unfit:
            edit.state = D.OPEN
    names = [name for name in names if name.lower() in have]
    with arcpy.da.UpdateCursor(roads, ["OID@"] + names) as cursor:
        for oid, *row in cursor:
            if oid in rows:
                # the record gets what a row has without the edit
                edits.original.setdefault(edge_of[oid], {}).update(
                    (name.lower(), value) for name, value in zip(names, row) if name in rows[oid])
                cursor.updateRow([oid] + [rows[oid].get(name, value) for name, value in zip(names, row)])


def _write_states(path, edits):
    by_oid = {edit.oid: edit for edit in edits.edits}
    with _editing(os.path.dirname(path)), arcpy.da.UpdateCursor(path, ["OID@", "state", "osm_now"]) as cursor:
        for oid, *_ in cursor:
            if oid in by_oid:
                cursor.updateRow([oid, by_oid[oid].state, by_oid[oid].osm_now])


def _finish_edits(roads, edits):
    """Write in the layer of edits what became of each edit."""
    if not edits or not edits.edits:
        return
    path = _edits_layer(roads)
    try:
        _write_states(path, edits)
    except (arcpy.ExecuteError, RuntimeError) as exc:       # the roads are complete: only the report is not
        arcpy.AddWarning("Your edits are in the new roads as far as possible, but the field state in %s could not be "
                         "written: %s" % (path, exc))
        return
    _warn_states(edits, "Look at the field state in %s." % path)


def _warn_states(edits, where):
    count = edits.counts()
    moved = sum(edit.change.kind == C.SHAPE for edit in edits.edits)
    if moved:
        arcpy.AddWarning("%d streets whose line you moved have the line of OpenStreetMap again. %s Your lines are kept there."
                         % (moved, where))
    if count[D.OPEN] or count[D.CHECK] or count[D.OVERRULED]:
        arcpy.AddWarning("%s Of your edits, %d are not in the network, %d are on streets that OSM changed too, and %d were "
                         "changed again by the tool." % (where, count[D.OPEN], count[D.CHECK], count[D.OVERRULED]))


def _has_signposts(roads):
    return all(arcpy.Exists(p) for p in signpost_names(roads))


def _create_signposts(roads, spatial_ref):
    """Empty signpost feature class and streets table, with the fields and indexes Esri documents."""
    fc, table = signpost_names(roads)
    arcpy.management.CreateFeatureclass(os.path.dirname(fc), os.path.basename(fc), "POLYLINE",
                                        spatial_reference=spatial_ref)
    _add_fields(fc, G.FIELDS)
    arcpy.management.CreateTable(*os.path.split(table))
    _add_fields(table, G.STREET_FIELDS)
    for f in G.INDEXED:
        arcpy.management.AddIndex(table, [f], "idx_" + f)


def _write_signposts(roads, signposts, oids):
    """Fill the empty signpost feature class and streets table. oids: the ObjectID of each road edge."""
    fc, table = signpost_names(roads)
    fcid = _edge_fcid(roads)
    with arcpy.da.InsertCursor(fc, ["SHAPE@JSON"] + [f[0] for f in G.FIELDS]) as cur:
        ids = [cur.insertRow(['{"paths":[[' + ",".join("[%.8f,%.8f]" % c for c in s.coords)
                              + ']],"spatialReference":{"wkid":4326}}', *s.values]) for s in signposts]
    with arcpy.da.InsertCursor(table, [f[0] for f in G.STREET_FIELDS]) as cur:
        for sid, s in zip(ids, signposts):
            for k, (edge, forward) in enumerate(s.maneuver, 1):
                cur.insertRow([sid, k, fcid, oids[edge], *((0.0, 1.0) if forward else (1.0, 0.0))])
    _msg("Exit signs: %d" % len(signposts))


@contextmanager
def _editing(gdb, versioned=False):
    """One edit session and operation: everything is saved together or not at all."""
    editor = arcpy.da.Editor(gdb)
    editor.startEditing(False, versioned)
    editor.startOperation()
    try:
        yield
        editor.stopOperation()
        editor.stopEditing(True)
    except BaseException:   # a cancelled tool must not save half of the edits either
        editor.abortOperation()
        editor.stopEditing(False)
        raise


def _load_extras(roads, barriers, turns, spatial_ref, replace=False, min_capacity=5):
    """Write barriers (points) and turns (polylines) into the feature dataset of roads.

    Geometries are projected from WGS 84 in memory, which avoids scratch
    feature classes and the Project tool. Creates <roads>_Barriers and
    <roads>_Turns, or with replace appends to them (they must exist and be
    empty). Returns their paths.
    """
    fds = os.path.dirname(roads)
    b_fc, t_fc = extra_names(roads)
    if replace:
        # sources of an existing network dataset can only be edited in an edit session
        with _editing(os.path.dirname(fds)):
            _write_extras(b_fc, t_fc, barriers, turns, spatial_ref)
    else:
        arcpy.management.CreateFeatureclass(fds, os.path.basename(b_fc), "POINT", spatial_reference=spatial_ref)
        _add_fields(b_fc, E.BARRIER_FIELDS)
        # Use the Esri default of five slots unless the input needs a longer chain.
        capacity = max(min_capacity, max((r.edge_count for r in turns), default=2))
        arcpy.na.CreateTurnFeatureClass(fds, os.path.basename(t_fc), capacity)
        _add_fields(t_fc, E.TURN_FIELDS + [("edge_count", "SHORT", None, "Expected edge count")])
        _write_extras(b_fc, t_fc, barriers, turns, spatial_ref)
    return b_fc, t_fc


def _write_extras(b_fc, t_fc, barriers, turns, spatial_ref):
    wgs84 = arcpy.SpatialReference(4326)
    # networks made by older versions lack the newer barrier fields: write what they have
    names = _barrier_fields(b_fc)
    keep = [k for k, n in enumerate(names) if arcpy.ListFields(b_fc, n)]
    with arcpy.da.InsertCursor(b_fc, ["SHAPE@"] + [names[k] for k in keep]) as cur:
        for r in barriers:
            g = arcpy.PointGeometry(arcpy.Point(r.lon, r.lat), wgs84).projectAs(spatial_ref)
            cur.insertRow([g] + [r.values[k] for k in keep])
    count_field = ["edge_count"] if arcpy.ListFields(t_fc, "edge_count") else []
    with arcpy.da.InsertCursor(t_fc, ["SHAPE@"] + [f[0] for f in E.TURN_FIELDS] + count_field) as cur:
        for r in turns:
            line = arcpy.Polyline(arcpy.Array([arcpy.Point(x, y) for x, y in r.coords]), wgs84)
            values = list(r.values)
            if count_field:
                values.append(r.edge_count)
            cur.insertRow([line.projectAs(spatial_ref)] + values)
    _msg("Barriers: %d features, turns: %d features" % (len(barriers), len(turns)))


def _read_all(osm_file, profile=rules.DEFAULT_PROFILE):
    """Ways, nodes, barriers (and traffic control), turn restrictions and exit numbers of an OSM file."""
    _progress("Reading OSM ways and nodes")
    ways, ids, lons, lats = E.read_osm(osm_file, log=_msg)
    if not ways or not len(ids):
        raise arcpy.ExecuteError("No routable roads found in " + osm_file)
    _progress("Reading barriers, traffic signals, crossings and turn restrictions")
    exits = {}
    barriers, restrictions = E.read_extras(osm_file, ways, log=_msg, profile=profile, nodes=(ids, lons, lats),
                                           exits=exits)
    return ways, ids, lons, lats, barriers, restrictions, exits


def _own_layers(roads):
    """{lower-case name: fields that show who made it} of the layers that an import writes into the feature dataset."""
    barriers, turns = extra_names(roads)
    marks = {roads: ("osm_id", "highway", "car_ok", "foot_ok"), barriers: ("osm_id", "barrier", "car_ok"),
             turns: ("osm_id", "restriction", "car_r"), signpost_names(roads)[0]: tuple(f[0] for f in G.FIELDS)}
    return {_plain(path).lower(): fields for path, fields in marks.items()}


def _children(fds):
    """(path, name, data type) of everything in a feature dataset.

    Not Describe(fds).children: when a layer of the old network is open in the same process, Pro then keeps the old
    definition and exports an incomplete template of the new network. Measured in Pro 3.8.
    """
    errors = []         # Walk passes over an error by default: the dataset would look empty, and be deleted
    paths = [os.path.join(folder, name) for folder, folders, names in arcpy.da.Walk(fds, onerror=errors.append, datatype="Any")
             for name in folders + names]
    if errors and paths:
        raise errors[0]
    if not paths:       # Walk reports an error for an empty dataset, so ask again
        paths = [os.path.join(fds, child.name) for child in arcpy.Describe(fds).children]
    return [(path, os.path.basename(path), arcpy.Describe(path).dataType) for path in paths]


def _dataset_items(fds):
    """{lower-case name: (path, data type)} of everything in a feature dataset."""
    with arcpy.EnvManager(workspace=os.path.dirname(fds)):
        items = {name: "FeatureClass" for name in arcpy.ListFeatureClasses(feature_dataset=os.path.basename(fds)) or []}
    items.update((name, kind) for _, name, kind in _children(fds))
    return {_plain(name).lower(): (os.path.join(fds, name), kind) for name, kind in items.items()}


def _network_uses(about):
    """Lower-case names of every layer and table that the definition of a network dataset names."""
    names = [s.name for s in (*about.edgeSources, *about.junctionSources, *about.turnSources)] + [about.timeZoneTableName]
    if about.supportsDirections:
        names += [about.directions.signpostFeatureClassName, about.directions.signpostStreetsTableName]
    if about.supportsHistoricalTrafficData:
        names += [about.historicalTrafficData.profilesTableName, about.historicalTrafficData.joinTableName]
    return {_plain(name).lower() for name in names if name}


def _own_datasets(gdb):
    """Paths of the feature datasets; in an enterprise geodatabase without those of other owners, who have own names."""
    with arcpy.EnvManager(workspace=gdb):
        names = arcpy.ListDatasets("", "Feature") or []
    if _is_enterprise(gdb):
        # a login can have no name here or another one than its schema: then look at all of them
        user = str(getattr(arcpy.Describe(gdb).connectionProperties, "user", "")).lower()
        names = [name for name in names if name.lower().split(".")[-2:-1] == [user]] or names
    return [os.path.join(gdb, name) for name in names]


def _check_shared(gdb, names, gone, advice="Delete that network first, or use another geodatabase."):
    """Stop when a network that stays uses a layer or table that would be replaced. gone: paths of networks that go."""
    # plain names: the database lists a dataset by its qualified name, also when a path holds the plain one
    names, gone = ({_plain(name).lower() for name in group} for group in (names, gone))
    for fds in _own_datasets(gdb) if names else ():
        for path, _, kind in _children(fds):
            if kind == "NetworkDataset" and _plain(path).lower() not in gone:
                used = names & _network_uses(arcpy.Describe(path))
                if used:
                    raise arcpy.ExecuteError("Nothing was changed. The network %s uses %s, which would be replaced. %s"
                                             % (path, ", ".join(sorted(used)), advice))


def _sort_dataset(fds, roads):
    """(networks, layers, others, tied): the names in a feature dataset, by who made them.

    networks, layers: made by this toolbox, so an import replaces them. A network dataset of any name is ours when all
    its sources are: it cannot stay without them, and its system junctions go with it.
    others: data of the user that can stay where it is.
    tied: data of the user that an import cannot leave alone. It uses our layers or has the name of one, or is of a
    kind that can use them without saying so here (a terrain, for example).
    """
    items, made = _dataset_items(fds), _own_layers(roads)
    layers = [name for name, fields in made.items()
              if name in items and items[name][1] == "FeatureClass" and has_fields(items[name][0], fields)]
    networks, junctions, tied = [], [], [name for name in made if name in items and name not in layers]
    relations, topologies = {}, {}
    for name, (path, kind) in items.items():
        about = arcpy.Describe(path)
        if kind == "NetworkDataset":
            system = about.systemJunctionSource.name
            sources = [s.name for s in (*about.edgeSources, *about.junctionSources, *about.turnSources) if s.name != system]
        elif kind == "Topology":
            topologies[name] = {_plain(source).lower() for source in about.featureClassNames}
            continue
        elif kind not in ("FeatureClass", "RelationshipClass"):
            tied.append(name)
            continue
        else:
            relations[name] = [_plain(relation) for relation in getattr(about, "relationshipClassNames", None) or []]
            continue
        used = [_plain(source).lower() in layers for source in sources]
        if kind == "NetworkDataset" and used and all(used):
            networks.append(name)
            junctions.append(_plain(system).lower())
        elif any(used):
            tied.append(name)
    replaced = {*layers, *junctions}        # a relationship class would be deleted with its layer
    tied += [relation for name in relations if name in replaced for relation in relations[name]]
    tied += [name for name, members in topologies.items() if members & replaced]
    others = [name for name in items if name not in (*networks, *junctions, *layers, *tied)]
    return [[os.path.basename(items[name][0]) if name in items else name for name in names]
            for names in (networks, layers, others, tied)]


def _known(spatial_ref):
    return spatial_ref is not None and bool(spatial_ref.name) and spatial_ref.name != "Unknown"


def _check_network_name(gdb, name):
    if arcpy.ValidateTableName(name, gdb) != name or len(name + JUNCTIONS) > 160:       # the limit of a file geodatabase
        raise arcpy.ExecuteError("%s is not a valid name for a network dataset. Use letters, digits and underscores, begin "
                                 "with a letter, and keep it short." % name)


def _check_import(roads, overwrite, spatial_ref=None, network_name=None):
    """Stop, before anything is deleted, when an import would replace data that this toolbox did not make.

    Returns (paths to delete, networks among them, names that stay in the feature dataset).
    """
    fds = os.path.dirname(roads)
    gdb = os.path.dirname(fds)
    table = signpost_names(roads)[1]        # it is outside the feature dataset
    remove = [table] if arcpy.Exists(table) and has_fields(table, [f[0] for f in G.STREET_FIELDS]) else []
    if remove and not overwrite:
        raise arcpy.ExecuteError("%s already exists, from an earlier run. Turn on Overwrite or use another geodatabase."
                                 % table)
    replaced = {os.path.basename(path).lower() for path in remove}
    networks, layers, others = [], [], []
    if arcpy.Exists(fds):
        if not overwrite:
            raise arcpy.ExecuteError("%s already exists. Turn on Overwrite or choose another name." % fds)
        about = arcpy.Describe(fds)
        if about.dataType != "FeatureDataset":
            raise arcpy.ExecuteError("%s is not a feature dataset. Choose another name." % fds)
        networks, layers, others, tied = _sort_dataset(fds, roads)
        if tied:
            raise arcpy.ExecuteError(
                "Nothing was changed. This data was not made by this toolbox, but it uses the roads in %s, has the name of "
                "a layer that the tool writes, or can depend on them: %s. Move or delete it first, or use another "
                "geodatabase." % (fds, ", ".join(sorted(tied))))
        if others:
            current = about.spatialReference
            if _is_enterprise(gdb):
                raise arcpy.ExecuteError("Nothing was changed. In an enterprise geodatabase the tool replaces a whole "
                                         "feature dataset, and %s also holds your own data: %s. Use another geodatabase."
                                         % (fds, ", ".join(sorted(others))))
            if _known(spatial_ref) and spatial_ref.name != current.name and (
                    not current.factoryCode or spatial_ref.factoryCode != current.factoryCode):
                raise arcpy.ExecuteError("Nothing was changed. %s holds your own data (%s) in %s, so its coordinate system "
                                         "must stay. Leave Coordinate System empty, or use another geodatabase."
                                         % (fds, ", ".join(sorted(others)), current.name))
            if not _known(spatial_ref) and current.type != "Projected":
                raise arcpy.ExecuteError("Nothing was changed. %s holds your own data (%s) and has no projected coordinate "
                                         "system, which a network needs for lengths in meters. Use another geodatabase."
                                         % (fds, ", ".join(sorted(others))))
            remove = [os.path.join(fds, name) for name in networks + layers[::-1]] + remove
        else:
            # With a layer of the network on a map, Pro 3.8 can delete the feature dataset without an error and leave the
            # roads at the root of the geodatabase. It does not when the network is deleted first.
            first = [] if _is_enterprise(gdb) else networks
            remove = [os.path.join(fds, name) for name in first] + [fds] + remove
        replaced |= set(_dataset_items(fds)) - {_plain(name).lower() for name in others}
        if _is_enterprise(gdb):
            _check_versions(fds)
    related = getattr(arcpy.Describe(table), "relationshipClassNames", None) if table in remove else None
    if related:
        raise arcpy.ExecuteError("Nothing was changed. A relationship class or attachments of yours use %s, which would be "
                                 "replaced: %s. Delete them first, or use another geodatabase." % (table, ", ".join(related)))
    ours = [os.path.join(fds, name) for name in layers] + [path for path in remove if path == table]
    _check_shared(gdb, ours, [os.path.join(fds, name) for name in networks])
    # one busy layer would stop the import when the network is gone already
    _check_rebuild_locks(ours + _originals(roads), gdb, False, networks=[os.path.join(fds, name) for name in networks])
    # names are unique across a whole geodatabase
    layers = roads, *extra_names(roads)
    names = [os.path.basename(p) for p in (*layers, *signpost_names(roads))]
    _check_edit_names(roads)
    reserved = names + [os.path.basename(path) for path in (original_name(roads), _edits_layer(roads), _drawn_layer(roads))]
    if os.path.basename(fds).lower() in [n.lower() for n in reserved[len(names):]]:
        raise arcpy.ExecuteError("The tool needs the name %s for your edits. Choose another name for the feature dataset."
                                 % os.path.basename(fds))
    if network_name and network_name.lower() in [n.lower() for n in reserved]:
        raise arcpy.ExecuteError("The roads use the name %s. Choose another network name." % network_name)
    if network_name:
        _check_network_name(gdb, network_name)
    if network_name and arcpy.Exists(gdb):      # Pro does not find a network of another dataset by a short path
        for dataset in _own_datasets(gdb):
            if _plain(dataset).lower() != _plain(fds).lower() and arcpy.Exists(os.path.join(dataset, network_name)):
                raise arcpy.ExecuteError("%s already exists in %s. Choose another network name." % (network_name, dataset))
    for name in names + ([network_name, network_name + JUNCTIONS] if network_name else []):
        kept = name.lower() in [_plain(n).lower() for n in others]
        if kept or name.lower() not in replaced and arcpy.Exists(os.path.join(gdb, name)):
            raise arcpy.ExecuteError("%s already exists in %s. Choose another name or geodatabase." % (name, gdb))
    return remove, networks, others


def import_osm(osm_file, gdb, fds_name=DEFAULT_FDS, roads_name=DEFAULT_ROADS,
               spatial_ref=None, overwrite=False, keep_connected=True, speed_profile=rules.DEFAULT_PROFILE,
               urban_density=rules.URBAN_DENSITY_DEFAULT):
    """Read an OSM file and write a routable road feature class.

    With keep_connected, each travel mode is closed on the edges outside its
    largest connected network (islands and one-way traps), so that any two
    points open to a mode can reach each other.

    Returns the path of the roads feature class.
    """
    t0 = time.time()
    fds = os.path.join(gdb, fds_name)
    roads = os.path.join(fds, roads_name)
    _check_import(roads, overwrite, spatial_ref)
    ways, ids, lons, lats, barriers, restrictions, exits = _read_all(osm_file, speed_profile)

    edits = _find_edits(roads)
    edge_list = _make_edges(ways, ids, lons, lats, keep_connected, barriers, speed_profile, urban_density, edits)
    turns = E.build_turns(edge_list, restrictions, log=_msg, strict=True)

    remove, networks, others = _check_import(roads, overwrite, spatial_ref)       # again: reading a large file takes minutes
    if others:
        utm = arcpy.SpatialReference(E.utm_epsg(float(np.median(lons)), float(np.median(lats))))
        current = arcpy.Describe(fds).spatialReference
        if not _known(spatial_ref) and current.name != utm.name:
            arcpy.AddWarning("The roads take the coordinate system of the feature dataset (%s), because it holds your own "
                             "data. For this area %s is more exact." % (current.name, utm.name))
        spatial_ref = current
        _msg("Your own data in %s stays: %s" % (fds, ", ".join(sorted(others))))
    elif not _known(spatial_ref):
        lon_c, lat_c = float(np.median(lons)), float(np.median(lats))
        spatial_ref = arcpy.SpatialReference(E.utm_epsg(lon_c, lat_c))
        _msg("Coordinate system: %s (picked from the data's center)" % spatial_ref.name)

    _ensure_gdb(gdb)
    if remove or edits:         # the roads can be gone after a run that was stopped, but not the layer of edits
        _save_edits(roads, edits)
    if networks:
        _msg("Deleted with the old roads, because they are built on them alone: " + ", ".join(sorted(networks)))
    for path in remove:
        if os.path.basename(path) in networks:
            _delete_network(path)
        else:
            arcpy.management.Delete(path)
    names = [os.path.basename(path) for path in (roads, *extra_names(roads), *signpost_names(roads))]
    # in an enterprise geodatabase the plain name can also find the layer of another owner
    left = [] if not remove or _is_enterprise(gdb) else [name for name in names if arcpy.Exists(os.path.join(gdb, name))]
    if left:
        raise arcpy.ExecuteError("ArcGIS Pro did not delete the old layers completely. Left in %s: %s. "
                                 "Do not delete anything. Make the network in a new geodatabase, as in Recover a previous "
                                 "network in docs/user-guide.md." % (gdb, ", ".join(left)))
    _empty_originals(roads)     # not earlier: when a delete fails, the old roads still need their record
    if not others:
        arcpy.management.CreateFeatureDataset(gdb, fds_name, spatial_ref)

    oids = _insert_edges(_new_roads_fc(fds, roads_name, spatial_ref, edits.own if edits else ()), edge_list)
    _load_extras(roads, barriers, turns, spatial_ref)
    _save_originals(roads, edits, edge_list, oids)
    _finish_edits(roads, edits)
    if _is_enterprise(gdb):
        _msg("Exit signs are supported in file geodatabases only.")
    else:
        _create_signposts(roads, spatial_ref)
        _write_signposts(roads, G.build(edge_list, ways, exits, log=_msg), oids)
    _msg("Roads written to %s in %.1f s" % (roads, time.time() - t0))
    return roads


# ---------------------------------------------------------------------------
# 3. Indexes
# ---------------------------------------------------------------------------

def add_indexes(roads):
    """Add attribute indexes on the fields the network evaluators read."""
    have = {i.name.lower() for i in arcpy.ListIndexes(roads)}
    for f in INDEXED:
        name = "idx_" + f
        if name not in have:
            arcpy.management.AddIndex(roads, [f], name)
            _msg("Index " + name)
    return roads


# ---------------------------------------------------------------------------
# 4. Network dataset
# ---------------------------------------------------------------------------

def _check_na():
    if arcpy.CheckExtension("Network") != "Available":
        raise arcpy.ExecuteError("The Network Analyst extension is not available.")
    arcpy.CheckOutExtension("Network")


def _export_template(nd, base_xml):
    """Export the template of a plain network dataset.

    Inside a geoprocessing tool, Pro can export a stub template (only the
    dataset name, FullPropsRetrieved=false) for a network dataset created a
    moment earlier in the same process. Clearing the workspace cache makes Pro
    read the full definition; the export is checked before it is used.
    """
    for attempt in range(3):
        arcpy.management.ClearWorkspaceCache()
        arcpy.Describe(nd)
        if os.path.exists(base_xml):
            os.remove(base_xml)
        arcpy.na.CreateTemplateFromNetworkDataset(nd, base_xml)
        with open(base_xml, encoding="utf-8-sig") as f:
            if "<EvaluatedNetworkAttributes" in f.read():
                return base_xml
        _msg("Template export was incomplete, retrying (%d)" % (attempt + 1))
    raise arcpy.ExecuteError("ArcGIS Pro exported an incomplete network template for " + nd)


def windows_time_zones():
    """Windows time zone names (what a network's TimeZones table stores)."""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Time Zones")
        names, i = [], 0
        while True:
            try:
                names.append(winreg.EnumKey(key, i))
            except OSError:
                break
            i += 1
        return sorted(names)
    except Exception:
        return [DEFAULT_TIME_ZONE, "Arab Standard Time"]


def _check_time_zone_table(gdb, time_zone, gone=()):
    """Stop, before anything is replaced, when the time zones of the geodatabase belong to something else.

    gone: paths of the networks that this run replaces.
    """
    table = os.path.join(gdb, T.TIME_ZONE_TABLE)
    if not arcpy.Exists(table):
        return
    names = [f.name.upper() for f in arcpy.ListFields(table) if f.type != "OID"]
    rows = []
    if "MSTIMEZONE" in names:
        with arcpy.da.SearchCursor(table, ["MSTIMEZONE"]) as cur:
            rows = [r[0] for r in cur]
    if rows[:1] == [time_zone]:
        return
    if (names != ["MSTIMEZONE"] or len(rows) > 1):
        raise arcpy.ExecuteError("%s holds other data than the one time zone of this toolbox. Use another geodatabase."
                                 % table)
    _check_shared(gdb, [table], gone, "One geodatabase has one time zone: choose %s, or use another geodatabase."
                  % (rows[0] if rows else "the same one"))
    _check_rebuild_locks([table], gdb, False)


def _check_traffic_tables(gdb, gone=()):
    """Stop, before anything is replaced, when the traffic tables belong to something else. gone: see above."""
    tables = {os.path.join(gdb, T.TRAFFIC_PROFILES_TABLE): T.traffic_slice_fields() + ["ProfileName"],
              os.path.join(gdb, T.TRAFFIC_JOIN_TABLE): ["EdgeFCID", "EdgeFID", *T.TRAFFIC_PROFILE_FIELDS]}
    found = [table for table in tables if arcpy.Exists(table)]
    for table in found:
        if not has_fields(table, tables[table]):
            raise arcpy.ExecuteError("%s was not made by this toolbox. Rename it, or use another geodatabase." % table)
    _check_shared(gdb, found, gone)
    _check_rebuild_locks(found, gdb, False)


def _time_zone_table(gdb, time_zone, replace=True):
    """Create (or replace) the one-row TimeZones table the network's TimeZoneID points at."""
    table = os.path.join(gdb, T.TIME_ZONE_TABLE)
    if arcpy.Exists(table):
        if not replace:
            raise arcpy.ExecuteError("Table already exists: " + table)
        with arcpy.da.SearchCursor(table, ["MSTIMEZONE"]) as cur:
            rows = [r[0] for r in cur]
        if rows[:1] == [time_zone]:
            return table
        if rows:
            _msg("Replacing time zone %s with %s in %s (one time zone per geodatabase)" % (rows[0], time_zone, table))
        arcpy.management.Delete(table)
    arcpy.management.CreateTable(gdb, T.TIME_ZONE_TABLE)
    arcpy.management.AddField(table, "MSTIMEZONE", "TEXT", field_length=64)
    with arcpy.da.InsertCursor(table, ["MSTIMEZONE"]) as cur:
        cur.insertRow((time_zone,))
    return table


def _signpost_sources(roads):
    return tuple(_plain(p) for p in signpost_names(roads))


def _existing_signposts(roads):
    return [p for p in signpost_names(roads) if arcpy.Exists(p)]


def _owns_signposts(xml, roads):
    """True if a network's template uses the signposts this toolbox writes for its roads."""
    current = T.signpost_sources(xml)
    return (current is not None and tuple(n.lower() for n in current)
            == tuple(n.lower() for n in _signpost_sources(roads)) and _has_signposts(roads))


def _has_routing_fields(roads, barriers):
    """Do not guess how to complete a partially customized schema."""
    states = set()
    for fc, fields in ((roads, E.ROUTING_FIELDS), (barriers, E.CONTROL_FIELDS)):
        if arcpy.Exists(fc):
            names = {f.name.lower() for f in arcpy.ListFields(fc)}
            states.update(name in names for name, *_ in fields)
    if len(states) > 1:
        raise arcpy.ExecuteError("Partial routing schema. Create a separate network from the original OSM file.")
    return True in states


def _read_profiles(gdb, traffic, time_zone):
    """The rows of a traffic profile CSV, or an error that says why the network cannot use it."""
    from . import traffic as TR
    if _is_enterprise(gdb):
        raise arcpy.ExecuteError("Traffic profiles are supported in file geodatabases only")
    try:
        profiles = TR.profiles(TR.read_csv(traffic), os.path.splitext(os.path.basename(traffic))[0])
    except (OSError, TR.ProfileError) as e:
        raise arcpy.ExecuteError("Traffic profile CSV %s: %s" % (traffic, e)) from e
    if not time_zone:
        raise arcpy.ExecuteError("Traffic profiles need a time zone")
    return profiles


def _plain_template(roads, barriers, turns, network_name, model, work, base_xml):
    """Write the template of a plain network dataset on layers like these, made in a scratch geodatabase.

    Not in the real feature dataset: while a layer of the old network is open in the same process, Pro exports an
    incomplete template there (measured in Pro 3.8). The old network can also stay until the template is ready.
    """
    fds = os.path.dirname(roads)
    scratch = arcpy.management.CreateFileGDB(work, "plain.gdb").getOutput(0)
    try:
        spare = arcpy.management.CreateFeatureDataset(scratch, _plain(fds), arcpy.Describe(fds).spatialReference).getOutput(0)
        for layer, kind in ((roads, "POLYLINE"), (barriers, "POINT")):
            if layer:
                arcpy.management.CreateFeatureclass(spare, _plain(layer), kind, layer)
        if turns:
            arcpy.na.CreateTurnFeatureClass(spare, _plain(turns))
        sources = [_plain(layer) for layer in (roads, barriers, turns) if layer]
        arcpy.na.CreateNetworkDataset(spare, network_name, sources, model)
        _export_template(os.path.join(spare, network_name), base_xml)
    finally:
        arcpy.management.Delete(scratch)


def _check_junctions(fds, nd):
    """Stop when data of the user uses the system junctions, which a network dataset takes with it when it is deleted."""
    system = _plain(arcpy.Describe(nd).systemJunctionSource.name).lower()
    used_by = []
    for path, name, kind in _children(fds):
        if kind == "Topology" and system in {_plain(member).lower() for member in arcpy.Describe(path).featureClassNames}:
            used_by.append(name)
        elif _plain(name).lower() == system:
            used_by += getattr(arcpy.Describe(path), "relationshipClassNames", None) or []
    if used_by:
        raise arcpy.ExecuteError("Nothing was changed. Your data uses the junctions of the network %s, which go with it: %s. "
                                 "Delete it first, or choose another geodatabase." % (nd, ", ".join(sorted(used_by))))


def _delete_network(nd):
    """Delete a network dataset, and stop before anything else is deleted when a part of it is left.

    With a layer of the network on a map, Pro 3.8 can leave the junctions and the ND_ tables at the root of the geodatabase
    without an error. No new network can have the name then.
    """
    arcpy.management.Delete(nd)
    gdb, left = os.path.dirname(os.path.dirname(nd)), os.path.basename(nd) + JUNCTIONS
    # in an enterprise geodatabase the plain name can also find the layer of another owner
    if not _is_enterprise(gdb) and arcpy.Exists(os.path.join(gdb, left)):
        raise arcpy.ExecuteError("ArcGIS Pro did not delete the network %s completely: %s is left in %s. The roads are still "
                                 "there. Remove the layers of the network from your maps, then follow Recover a previous "
                                 "network in docs/user-guide.md." % (os.path.basename(nd), left, gdb))


def _check_can_empty(fds, sources):
    """Stop when an update could not empty its sources.

    Truncate Table refuses attachments, composite relationship classes, attribute rules and members of a topology.
    """
    names = {_plain(source).lower() for source in sources}
    found = [name for path, name, kind in _children(fds) if kind == "Topology"
             and names & {_plain(member).lower() for member in arcpy.Describe(path).featureClassNames}]
    for source in sources:
        about = arcpy.Describe(source)
        for link in getattr(about, "relationshipClassNames", None) or []:
            gdb = os.path.dirname(fds)
            paths = [path for path in (os.path.join(folder, link) for folder in (fds, gdb, *_own_datasets(gdb)))
                     if arcpy.Exists(path)]
            if _plain(link).lower().endswith("__attachrel"):
                found.append("the attachments of " + _plain(source))
            elif paths and arcpy.Describe(paths[0]).isComposite:
                found.append(link)
        if any(rule.isEnabled for rule in getattr(about, "attributeRules", None) or []):
            found.append("the attribute rules of " + _plain(source))
    if found:
        raise arcpy.ExecuteError("Nothing was changed. The update cannot replace the rows of the network's layers while your "
                                 "data depends on them: %s. Remove it first, or use Create upgraded copy."
                                 % ", ".join(sorted(set(found))))


def create_network(roads, network_name=DEFAULT_NETWORK, template_out=None, time_zone=DEFAULT_TIME_ZONE,
                   traffic=None, driving_side="Right", use_levels=True):
    """Create and build a network dataset with Driving, Walking and Cycling modes.

    The network also gets driving directions, a hierarchy and, when time_zone
    (a Windows time zone name such as "Arab Standard Time") is given, a time
    zone, so it can be published as ArcGIS Enterprise routing services.

    traffic is the path of a profile CSV (traffic.read_csv: an hourly speed
    factor for each weekday, supplied by the user): the network then gets
    historical traffic and Driving uses the time-aware TravelTime cost.

    Returns the network dataset path.
    """
    _check_na()
    work = None
    try:
        _check_outputs(files=[template_out])
        if template_out:        # a folder that is missing or read-only stops here, not after the old network is gone
            open(template_out, "xb").close()
            os.remove(template_out)
        profiles = None
        if traffic:
            profiles = _read_profiles(os.path.dirname(roads), traffic, time_zone)
            if time_zone == DEFAULT_TIME_ZONE:
                arcpy.AddWarning("Traffic profiles use local hours: set the Time Zone of the roads "
                                 "(it is %s)" % time_zone)
        fds = os.path.dirname(roads)
        source = _dataset_name(roads)
        nd = os.path.join(fds, network_name)
        barriers, turns = extra_names(roads)
        directed = _has_routing_fields(roads, barriers)
        if not directed:
            arcpy.AddWarning("Legacy roads retain horizontal connectivity and original costs. "
                             "Import the OSM file again to enable levels, directed signals and strict modes.")
        old = []
        if arcpy.Exists(nd):
            if arcpy.Describe(nd).dataType != "NetworkDataset":
                raise arcpy.ExecuteError("%s exists and is not a network dataset. Choose another network name." % nd)
            old = [os.path.join(fds, n) for n in _sort_dataset(fds, roads)[0] if _plain(n).lower() == network_name.lower()]
            if not old:
                raise arcpy.ExecuteError("%s exists and uses other layers than the roads of this toolbox. Choose another "
                                         "network name." % nd)
            _check_junctions(fds, nd)
            _check_maps(old)
            if _is_enterprise(fds) and arcpy.Describe(fds).isVersioned:     # Pro makes a network on other data only
                raise arcpy.ExecuteError("Nothing was changed. %s is registered as versioned, and ArcGIS Pro cannot make a "
                                         "network dataset there. Use Update OSM Network Dataset, or unregister it first." % fds)
        else:
            _check_network_name(os.path.dirname(fds), network_name)
            if arcpy.Exists(os.path.join(os.path.dirname(fds), network_name + JUNCTIONS)):
                raise arcpy.ExecuteError("%s%s already exists. Choose another network name." % (network_name, JUNCTIONS))
        ours = {_plain(layer).lower() for layer in (roads, barriers, turns)}
        for name in [n for *_, names in arcpy.da.Walk(fds, datatype="NetworkDataset") for n in names]:
            if _plain(name).lower() != network_name.lower() and ours & _network_uses(arcpy.Describe(os.path.join(fds, name))):
                raise arcpy.ExecuteError("Nothing was changed. The network %s uses these roads, and ArcGIS Pro allows one "
                                         "network dataset on a layer. Use its name to replace it, or delete it first." % name)
        if time_zone:
            _check_time_zone_table(os.path.dirname(fds), time_zone, old)
        if profiles:
            _check_traffic_tables(os.path.dirname(fds), old)
        work = tempfile.mkdtemp(prefix="osm2network_")
        base_xml = os.path.join(work, "base_template.xml")
        out_xml = os.path.join(work, "osm_network.xml")

        junction_source = _dataset_name(barriers) if arcpy.Exists(barriers) else None
        turn_source = _dataset_name(turns) if arcpy.Exists(turns) else None
        _progress("Creating a plain network to read Pro's template format")
        model = "ELEVATION_FIELDS" if directed and use_levels else "NO_ELEVATION"
        # the names as the database lists them: their case can differ from the path
        layers = [os.path.join(fds, name) if name else None for name in (source, junction_source, turn_source)]
        _plain_template(*layers, network_name, model, work, base_xml)
        _progress("Adding costs, restrictions, travel modes and directions to the template")
        # templates name sources without the database and owner qualifiers
        plain = lambda n: n.split(".")[-1] if n else n
        T.build_file(base_xml, out_xml, plain(source), time_zone=bool(time_zone),
                     junction_source=plain(junction_source), turn_source=plain(turn_source),
                     traffic=bool(traffic), driving_side=driving_side or "Right", directed=directed, use_levels=use_levels,
                     signposts=_signpost_sources(roads) if _has_signposts(roads) else None)
        _msg("Driving side: %s (turn delays)" % (driving_side or "Right"))

        if template_out:
            open(template_out, "xb").close()        # from here on the file is ours to remove
        with _undo_on_error(file=template_out):
            if template_out:
                shutil.copyfile(out_xml, template_out)
            if old:
                _delete_network(nd)
            if time_zone:
                _time_zone_table(os.path.dirname(fds), time_zone)
                _msg("Time zone: " + time_zone)
            if profiles:
                _traffic_tables(os.path.dirname(fds), profiles)
            _progress("Creating the network dataset from the template")
            if traffic:         # first: the table of a network can only be edited in an edit session
                _fill_traffic_join(nd, roads)
            arcpy.na.CreateNetworkDatasetFromTemplate(out_xml, fds)
            _progress("Building the network dataset")
            t = time.time()
            arcpy.na.BuildNetwork(nd)
            if _is_enterprise(fds):
                _register_as_versioned(fds)
            if turn_source and _has_rows(turns):
                # a second, full build: only needed when there are turns to link
                _relink_turns(nd, turns)
        _drop_recovery(nd)          # it describes a network that this one replaces
        _msg("Built %s in %.1f s" % (nd, time.time() - t))
        modes = list(arcpy.nax.GetTravelModes(nd).keys())
        _msg("Travel modes: " + ", ".join(modes))
        return nd
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)
        arcpy.CheckInExtension("Network")


# ---------------------------------------------------------------------------
# 5. Complete process
# ---------------------------------------------------------------------------

def complete(osm_file, gdb, fds_name=DEFAULT_FDS, network_name=DEFAULT_NETWORK,
             spatial_ref=None, overwrite=False, keep_connected=True, time_zone=DEFAULT_TIME_ZONE,
             speed_profile=rules.DEFAULT_PROFILE, traffic=None, driving_side="Right",
             urban_density=rules.URBAN_DENSITY_DEFAULT, use_levels=True):
    # what stops create_network must stop here, before the import replaces the old network
    if arcpy.CheckExtension("Network") != "Available":
        raise arcpy.ExecuteError("The Network Analyst extension is not available.")
    if traffic:
        _read_profiles(gdb, traffic, time_zone)
    networks = _check_import(os.path.join(gdb, fds_name, DEFAULT_ROADS), overwrite, spatial_ref, network_name)[1]
    gone = [os.path.join(gdb, fds_name, name) for name in networks]
    if time_zone:
        _check_time_zone_table(gdb, time_zone, gone)
    if traffic:
        _check_traffic_tables(gdb, gone)
    roads = import_osm(osm_file, gdb, fds_name, DEFAULT_ROADS, spatial_ref, overwrite, keep_connected,
                       speed_profile, urban_density)
    add_indexes(roads)
    return create_network(roads, network_name, time_zone=time_zone, traffic=traffic, driving_side=driving_side,
                          use_levels=use_levels)


def _replace_in_network(gdb, sources, edge_list, barriers, turns, spatial_ref):
    """Replace the sources of a network dataset in place (enterprise geodatabases).

    Sources of a network dataset can only be edited in an edit session, row by
    row; the build that follows is incremental over the whole extent. The deletes
    and the new rows are one operation, so a failure keeps the old data.
    """
    roads = sources[0]
    _progress("Replacing the roads in " + roads)
    with _editing(gdb, versioned=True):
        for fc in sources:
            with arcpy.da.UpdateCursor(fc, ["OID@"]) as cur:
                for _ in cur:
                    cur.deleteRow()
        _insert_edges(roads, edge_list)
        if len(sources) > 1:
            _write_extras(sources[1], sources[2], barriers, turns, spatial_ref)


def _replace_without_network(nd, gdb, sources, edge_list, roads, traffic, extend=False):
    """Replace the sources of a file geodatabase network dataset quickly.

    The caller has exported the network's own template (attributes, travel
    modes, directions: everything Create made and any later change). This
    deletes the network dataset so its sources are plain feature classes,
    empties them with Truncate Table (which does not take network datasets or
    their sources, and avoids the row-by-row delete in an edit session) and
    writes the new roads straight into them. The caller then creates the
    network again from the template, with the same name, and builds it in full.
    Returns the ObjectID of each new edge.
    """
    _progress("Replacing the roads in " + roads)
    _delete_network(nd)
    _empty_originals(roads)     # not earlier: when the delete fails, the old roads still need their record
    for fc in sources:
        arcpy.management.TruncateTable(fc)
    if traffic:
        arcpy.management.TruncateTable(os.path.join(gdb, T.TRAFFIC_JOIN_TABLE))
    if extend:
        _add_fields(roads, E.ROUTING_FIELDS)
        _add_fields(sources[1], E.CONTROL_FIELDS)
    return _insert_edges(roads, edge_list)


def _plain(path):
    return os.path.basename(path).split(".")[-1]


def _check_copy_target(source, target):
    """Never replace a feature dataset or shared tables through a second connection."""
    if not target.lower().endswith((".gdb", ".sde")) or not arcpy.Exists(target):
        raise arcpy.ExecuteError("Choose an existing empty file geodatabase or a dedicated .sde connection.")
    if os.path.normcase(os.path.realpath(source)) == os.path.normcase(os.path.realpath(target)):
        raise arcpy.ExecuteError("The copy requires a different target geodatabase or owner.")
    desc = arcpy.Describe(target)
    owner = desc.connectionProperties.user.lower() if desc.workspaceType == "RemoteDatabase" else None
    with arcpy.EnvManager(workspace=target):
        items = (arcpy.ListDatasets() or []) + (arcpy.ListFeatureClasses() or []) + (arcpy.ListTables() or [])
    for item in items:
        parts = item.lower().split(".")
        if not owner or len(parts) == 1 or parts[-2] == owner:
            raise arcpy.ExecuteError("The target geodatabase or owner must be empty. Found " + item)


def _check_upgrade_owner(gdb, roads):
    props = arcpy.Describe(gdb).connectionProperties
    parts = _dataset_name(roads).lower().split(".")
    if len(parts) < 2 or parts[-2] != props.user.lower():
        raise arcpy.ExecuteError("Upgrade current network requires the source owner's connection.")
    if not (getattr(props, "version", "") or "").upper().endswith(".DEFAULT"):
        raise arcpy.ExecuteError("Upgrade current network requires a connection to the Default version.")


def _check_upgrade_fields(barriers, turns, slots):
    turn_fields = [f[0] for f in E.TURN_FIELDS] + ["Edge1End"]
    turn_fields += ["Edge%d%s" % (i, suffix) for i in range(1, slots + 1) for suffix in ("FCID", "FID", "Pos")]
    additions = {f[0] for f in E.CONTROL_FIELDS}
    original = [n for n in _barrier_fields(barriers) if n not in additions]
    for source, required in [(barriers, original), (turns, turn_fields)]:
        fields = {f.name.lower() for f in arcpy.ListFields(source)}
        missing = [name for name in required if name.lower() not in fields]
        if missing:
            raise arcpy.ExecuteError("Cannot upgrade %s. Missing fields: %s" % (source, ", ".join(missing)))


def _upgrade_tables(gdb, use_zone, traffic):
    """Only reload the standard, single-zone OSM tables referenced by this network."""
    zone = None
    if use_zone:
        with arcpy.da.SearchCursor(os.path.join(gdb, T.TIME_ZONE_TABLE), ["MSTIMEZONE"]) as cur:
            zones = [row[0] for row in cur]
        if len(zones) != 1 or not zones[0]:
            raise arcpy.ExecuteError("Upgrade requires a single valid TimeZones row.")
        zone = zones[0]
    if traffic != has_traffic(gdb) or traffic != arcpy.Exists(os.path.join(gdb, T.TRAFFIC_JOIN_TABLE)):
        raise arcpy.ExecuteError("Traffic tables do not match this network. Check the shared geodatabase before upgrading.")
    profiles = []
    if traffic:
        if _is_enterprise(gdb) or not zone:
            raise arcpy.ExecuteError("Historical traffic requires a file geodatabase and a time zone.")
        fields = ["OID@", "ProfileName"] + T.traffic_slice_fields()
        with arcpy.da.SearchCursor(os.path.join(gdb, T.TRAFFIC_PROFILES_TABLE), fields) as cur:
            profiles = sorted((row[0], row[1], row[2:]) for row in cur)
        if [r[0] for r in profiles] != list(range(1, 8)):
            raise arcpy.ExecuteError("Upgrade requires seven traffic profiles with IDs 1 through 7.")
    return zone, profiles


def _only_hierarchy_hint(message):
    """Whether a build warned only that no road has hierarchy 1, as in an area without a motorway.

    Pro gives this hint and real errors in one message, 030116, and names a file with a line for each.
    """
    found = re.search(r'"([^"]+\.txt)"', message)
    try:
        with open(found.group(1), encoding="utf-8-sig", errors="replace") as f:
            lines = [line for line in f if line.strip()]
    except (AttributeError, OSError):
        return False
    return len(lines) == 1 and "should have hierarchy value 1" in lines[0]


def _check_build(result, nd):
    """The first build precedes turn linking. Check the final build, including recovery."""
    for i in range(result.messageCount):
        if result.getSeverity(i) == 1 and "030116" in result.getMessage(i):
            if _only_hierarchy_hint(result.getMessage(i)):
                continue
            text = "Network build errors in %s. %s" % (nd, result.getMessage(i))
            arcpy.AddError(text)        # else a tool shows only 000582
            raise arcpy.ExecuteError(text)


def _copy_records(sources, gdb, restored):
    """Copy the record of the original roads and the layer of edits beside a copy of the feature dataset. Returns names."""
    if _is_enterprise(gdb):
        return []
    backup, records, edits = os.path.dirname(restored), _originals(sources[0]), _edits_layer(sources[0])
    paths = records + [edits] * bool(arcpy.Exists(edits) and _is_edits_layer(edits))
    for path in paths:
        arcpy.management.Copy(path, os.path.join(backup, os.path.basename(path)))
    ids = {}        # the record knows a layer by its id, which is another one in the copy
    for layer in sources if records else ():
        copy = os.path.join(restored, _plain(layer))
        ids[_record_key(layer, arcpy.Describe(layer))] = int(arcpy.Describe(copy).DSID)
    for path in records:
        with arcpy.da.UpdateCursor(os.path.join(backup, os.path.basename(path)), ["layer", "dataset"]) as cursor:
            for name, dataset in cursor:
                if (name, dataset) in ids:
                    cursor.updateRow([name, ids[name, dataset]])
    return [os.path.basename(path) for path in paths]


def _backup_network(folder, nd, sources, template, modes, zone, profiles, signposts=False):
    """Copy the feature dataset and its dependencies, then verify the recovery network."""
    if not folder or not os.path.isdir(folder):
        raise arcpy.ExecuteError("Choose an existing Backup Folder before upgrading the current network.")
    if any(p.lower().endswith(".gdb") for p in os.path.realpath(folder).split(os.sep)):
        raise arcpy.ExecuteError("Choose a Backup Folder outside the geodatabase.")
    fds = os.path.dirname(nd)
    gdb = os.path.dirname(fds)
    recovery = tempfile.mkdtemp(prefix="OSM2Network_", dir=folder)
    _progress("Backing up the current network in " + recovery)
    shutil.copyfile(template, os.path.join(recovery, "network.xml"))
    backup = os.path.join(recovery, "recovery.gdb")
    restored = os.path.join(backup, _plain(fds))
    rebuilt = os.path.join(restored, _plain(nd))
    arcpy.management.CreateFileGDB(recovery, "recovery.gdb")
    arcpy.management.Copy(fds, restored)
    expected = [(fc, os.path.join(restored, _plain(fc))) for fc in sources]
    tables = [T.TIME_ZONE_TABLE] if zone else []
    tables += _copy_records(sources, gdb, restored)
    if profiles:
        tables += [T.TRAFFIC_PROFILES_TABLE, T.TRAFFIC_JOIN_TABLE]
    if signposts:
        fc, table = signpost_names(sources[0])
        expected.append((fc, os.path.join(restored, _plain(fc))))
        tables.append(_plain(table))
    expected += [(os.path.join(gdb, table), os.path.join(backup, table)) for table in tables]
    for original, copy in expected:
        if not arcpy.Exists(copy) or int(arcpy.management.GetCount(copy)[0]) != int(arcpy.management.GetCount(original)[0]):
            raise arcpy.ExecuteError("Recovery copy verification failed for " + original)
    try:
        _check_build(arcpy.na.BuildNetwork(rebuilt, "FORCE_FULL_BUILD"), rebuilt)
    except arcpy.ExecuteError:
        arcpy.AddError("Nothing was changed in the current network. When you deleted streets by hand, their barriers are left "
                       "without a street: run Refresh existing network first, which removes them, then upgrade.")
        raise
    if sorted(arcpy.nax.GetTravelModes(rebuilt)) != modes:
        raise arcpy.ExecuteError("The recovery network has different travel modes. Upgrade cancelled.")
    _msg("Verified recovery network: " + rebuilt)
    return recovery


def _widen_turns(source, capacity):
    if len(_turn_fids(source)) < capacity:
        arcpy.na.IncreaseMaximumEdges(source, capacity)
    if not arcpy.ListFields(source, "edge_count"):
        _add_fields(source, [("edge_count", "SHORT", None, "Expected edge count")])
    if len(_turn_fids(source)) < capacity or not arcpy.ListFields(source, "edge_count"):
        raise arcpy.ExecuteError("Turn schema upgrade failed for " + source)


def _copy_sources(target, fds_name, roads_name, sr, edges, barriers, turns, capacity, zone, profiles, signposts=None,
                  edits=None):
    """Create new sources only. No calls that overwrite a destination are allowed."""
    fds = os.path.join(target, fds_name)
    names = [fds_name, roads_name, *extra_names(roads_name), *_signpost_sources(os.path.join(fds, roads_name)),
             T.TIME_ZONE_TABLE, T.TRAFFIC_PROFILES_TABLE, T.TRAFFIC_JOIN_TABLE]
    for name in names:
        if arcpy.Exists(os.path.join(target, name)):
            raise arcpy.ExecuteError("Target already contains " + name)
    arcpy.management.CreateFeatureDataset(target, fds_name, sr)
    # the target does not have the domains of the source
    roads = _new_roads_fc(fds, roads_name, sr, [[*field[:-1], ""] for field in edits.own] if edits else ())
    oids = _insert_edges(roads, edges)
    _load_extras(roads, barriers, turns, sr, min_capacity=capacity)
    _save_originals(roads, edits, edges, oids)
    if edits and _is_enterprise(target):
        if edits.edits:
            _warn_states(edits, "The target is an enterprise geodatabase, which has no list of your edits.")
    elif edits:
        edits.old_rows = []
        for edit in edits.edits:
            edit.oid = None         # the target has no layer of edits yet
        _write_edits(roads, edits)
        _finish_edits(roads, edits)
    if signposts is not None:
        _create_signposts(roads, sr)
        _write_signposts(roads, signposts, oids)
    add_indexes(roads)
    if zone:
        _time_zone_table(target, zone, replace=False)
    if profiles:
        _traffic_tables(target, profiles, replace=False)
    return roads


def _build_replacement(nd, turns, enterprise, modes=None):
    _progress("Building the network dataset")
    t = time.time()
    result = arcpy.na.BuildNetwork(nd)
    if enterprise:
        _register_as_versioned(os.path.dirname(nd))
    if turns and _has_rows(turns):
        result, unlinked = _relink_turns(nd, turns)
        if modes is not None and unlinked:
            raise arcpy.ExecuteError("The upgraded network has unlinked turn restrictions.")
    if modes is not None:
        _check_build(result, nd)
    _msg("Built %s in %.1f s" % (nd, time.time() - t))
    actual = list(arcpy.nax.GetTravelModes(nd))
    _msg("Travel modes: " + ", ".join(actual))
    if modes is not None and sorted(actual) != modes:
        raise arcpy.ExecuteError("The upgraded network has different travel modes. Check the saved definition.")
    return nd


def _upgrade(nd, sources, sr, edges, barriers, turns, action, preview, target, folder, signposts=(), edits=None):
    roads, b_fc, t_fc = sources
    fds = os.path.dirname(nd)
    gdb = os.path.dirname(fds)
    copy = action == ACTION_COPY
    enterprise = _is_enterprise(fds)
    slots = len(_turn_fids(t_fc))
    capacity = max(5, slots, max((turn.edge_count for turn in turns), default=2))
    if slots < 2 or capacity > E.MAX_TURN_EDGES:
        raise arcpy.ExecuteError("Unsupported turn schema or more than 50 edges per turn.")
    _msg(("Preview Upgrade: " if preview else "") + action + " - " + nd)
    if not copy:
        owns_traffic = _owns_traffic(nd, roads)
        _check_edit_names(roads)
        _check_rebuild_locks(sources + _originals(roads) + _existing_signposts(roads), gdb, owns_traffic, preview, [nd])
        _check_junctions(fds, nd)
        _check_can_empty(fds, sources)
        if enterprise:
            _check_upgrade_owner(gdb, roads)
            _check_versions(fds, preview)
            _msg("Enterprise upgrade: rebuild as the owner on Default and register traditional versioning.")
    elif target:
        _check_copy_target(gdb, target)
    destination = (target or "choose an empty geodatabase to apply") if copy else nd
    _msg("Target: " + destination)
    _check_upgrade_fields(b_fc, t_fc, slots)
    extend = not _has_routing_fields(roads, b_fc)
    _msg("Directed costs, source identifiers and endpoint levels: " + ("add" if extend else "keep"))
    _msg("Turn slots: %d -> %d. edge_count: %s." %
         (slots, capacity, "keep" if arcpy.ListFields(t_fc, "edge_count") else "add"))
    _msg("Replacement: %d roads, %d barriers, %d turns." % (len(edges), len(barriers), len(turns)))
    with tempfile.TemporaryDirectory(prefix="osm2network_") as work:
        template = _export_template(nd, os.path.join(work, "network.xml"))
        with open(template, encoding="utf-8-sig") as f:
            xml = f.read()
        try:
            use_zone, traffic = T.upgrade_sources(xml, [_plain(source) for source in sources])
            ferry_xml = T.upgrade_road_class(xml, _plain(roads))
            upgraded = T.upgrade_routing(ferry_xml, _plain(roads), _plain(b_fc), traffic,
                                         use_levels=extend or "<NetworkElevationModel>1</NetworkElevationModel>" in xml)
            owned = _owns_signposts(xml, roads)
            if _is_enterprise(target if copy and target else gdb):
                signposts, signs = None, "not supported in enterprise geodatabases"
                if copy:
                    upgraded = T.set_signposts(upgraded, None)
            elif not copy and T.signpost_sources(xml) and not owned:
                signposts, signs = None, "keep the network's own signpost sources"
            elif not copy and not owned and _existing_signposts(roads):
                raise ValueError("%s or %s exists but the network does not use it. Rename it or create a separate "
                                 "network." % _signpost_sources(roads))
            else:
                signs = "replace" if owned else "add"
                upgraded = T.set_signposts(upgraded, _signpost_sources(roads))
        except ValueError as exc:
            raise arcpy.ExecuteError(str(exc)) from exc
        if signposts is not None and not copy:
            _check_can_empty(fds, _existing_signposts(roads))
        _msg("Exit signs: " + signs + (" (%d)" % len(signposts) if signposts is not None else ""))
        _msg("RoadClass ferry directions: " + ("add" if xml != ferry_xml else "keep"))
        zone, profiles = _upgrade_tables(gdb, use_zone, traffic)
        if traffic:
            _check_traffic_owner(gdb, roads)
        if profiles and copy and target and _is_enterprise(target):
            raise arcpy.ExecuteError("Historical traffic requires a file geodatabase target.")
        modes = sorted(arcpy.nax.GetTravelModes(nd))
        _msg("Preserve travel modes: " + ", ".join(modes))
        expected = sorted(set(modes).union(mode["name"] for mode in T.strict_modes(traffic)))
        if expected != modes:
            _msg("Add travel modes: " + ", ".join(sorted(set(expected) - set(modes))))
        _msg("Time zone: %s. Historical traffic profiles: %d." % (zone or "none", len(profiles)))
        if preview:
            _msg("Preview only. No data changed. " + ("The source will remain unchanged." if copy else
                 "Applying requires a Backup Folder and exclusive schema locks."))
            return None
        new_xml = os.path.join(work, "upgrade.xml")
        with open(new_xml, "w", encoding="utf-8", newline="\n") as f:
            f.write(upgraded)
        recovery = None
        if not copy:
            recovery = _backup_network(folder, nd, sources, template, modes, zone, profiles, owned)
            _drop_recovery(nd)      # from an earlier refresh; the backup replaces it
            _check_rebuild_locks(sources + _originals(roads) + _existing_signposts(roads), gdb, owns_traffic, networks=[nd])
        try:
            if copy:
                _check_copy_target(gdb, target)
                _warn_copy(roads, edits)
                roads = _copy_sources(target, _plain(fds), _plain(roads), sr, edges,
                                      barriers, turns, capacity, zone, profiles, signposts, edits)
                fds = os.path.dirname(roads)
                nd = os.path.join(fds, _plain(nd))
                t_fc = extra_names(roads)[1]
                enterprise = _is_enterprise(target)
            else:
                if enterprise:
                    _unregister_versioned(fds)
                own = _existing_signposts(roads) if signposts is not None else []
                _save_edits(roads, edits)
                oids = _replace_without_network(nd, gdb, sources + own, edges, roads, owns_traffic, extend=extend)
                _widen_turns(t_fc, capacity)
                _load_extras(roads, barriers, turns, sr, replace=True)
                _save_originals(roads, edits, edges, oids)
                _finish_edits(roads, edits)
                if signposts is not None:
                    if not own:
                        _create_signposts(roads, sr)
                    _write_signposts(roads, signposts, oids)
            if profiles:
                _fill_traffic_join(nd, roads)
            arcpy.na.CreateNetworkDatasetFromTemplate(new_xml, fds)
            return _build_replacement(nd, t_fc, enterprise, expected)
        except Exception:
            if recovery:
                arcpy.AddError("Check the current network and versioning before restarting services. "
                               "The verified pre-upgrade copy and original template are in " + recovery)
            else:
                arcpy.AddError("The source is unchanged. Inspect the incomplete target before retrying: " + target)
            raise


RECOVERY_MARK = b"\n<!-- Recovery file of OSM2Network. It is deleted when the network is complete again. -->\n"


def _recovery_file(nd):
    """Where an update keeps the template of a network in a file geodatabase while the network does not exist."""
    gdb = os.path.dirname(os.path.dirname(nd))
    return os.path.join(os.path.dirname(gdb), "%s_%s_recovery.xml" % (os.path.basename(gdb), _plain(nd)))


def _is_recovery(path):
    """Whether an update wrote the file, to its end. A file of the user with the same name stays."""
    try:
        with open(path, "rb") as f:
            return f.read().endswith(RECOVERY_MARK)
    except OSError:
        return False


def _drop_recovery(nd):
    with suppress(OSError):
        if _is_recovery(_recovery_file(nd)):
            os.remove(_recovery_file(nd))


def missing_network(nd):
    """What to do when a network does not exist but its feature dataset does, as after an update that was stopped."""
    fds = os.path.dirname(nd)
    if arcpy.Exists(nd) or not os.path.dirname(fds).lower().endswith((".gdb", ".sde")) or not arcpy.Exists(fds):
        return None
    text = ("The network dataset %s does not exist. Check its name first. An update that was stopped can leave it out. "
            % nd)
    if _is_recovery(_recovery_file(nd)):
        text += ("Restore it with Create Network Dataset From Template and the template %s, then run the update again. Or "
                 % _recovery_file(nd))
    else:
        text += "Restore it from the backup folder of the upgrade, or "
    return text + ("copy the layers you want to keep to a new geodatabase, then run Create OSM Network Dataset with Overwrite "
                   "Existing Feature Dataset. If that fails, create the network in the new geodatabase.")


def update_network(nd, osm_file, keep_connected=True, speed_profile=rules.DEFAULT_PROFILE,
                   urban_density=rules.URBAN_DENSITY_DEFAULT, method=UPDATE_REBUILD, action=ACTION_REFRESH,
                   preview_upgrade=False, target_gdb=None, backup_folder=None):
    """Refresh with the existing definition, upgrade at the same path, or create an upgraded copy.

    Enterprise refresh supports Rebuild (exclusive) and In place (an edit session).
    Upgrade needs an existing backup folder. A copy needs an empty target workspace.
    Preview reports the changes for either upgrade without writing data and returns
    None. Applying returns the updated network dataset path.
    """
    if method not in (UPDATE_REBUILD, UPDATE_IN_PLACE):
        raise arcpy.ExecuteError("Unknown network update method: %s" % method)
    if action not in (ACTION_REFRESH, ACTION_UPGRADE, ACTION_COPY):
        raise arcpy.ExecuteError("Unknown network update action: %s" % action)
    if preview_upgrade and action == ACTION_REFRESH:
        raise arcpy.ExecuteError("Preview Upgrade requires an upgrade action.")
    if action != ACTION_REFRESH and method != UPDATE_REBUILD:
        raise arcpy.ExecuteError("In place is only available for Refresh existing network.")
    if not preview_upgrade and action == ACTION_COPY and not target_gdb:
        raise arcpy.ExecuteError("Choose an empty Target Geodatabase for the upgraded copy.")
    if not preview_upgrade and action == ACTION_UPGRADE and not backup_folder:
        raise arcpy.ExecuteError("Choose a Backup Folder to upgrade the current network.")
    missing = missing_network(nd)
    if missing:
        raise arcpy.ExecuteError(missing)
    _check_na()
    try:
        t0 = time.time()
        roads = _line_source(nd)
        fds = os.path.dirname(nd)
        sr = arcpy.Describe(fds).spatialReference
        before = int(arcpy.management.GetCount(roads)[0])
        road_fields = {field.name.lower() for field in arcpy.ListFields(roads)}
        missing = [f for f in E.FIELD_NAMES if f not in road_fields]
        newer = [f for f in missing if f in E.NEWER_FIELDS]
        missing = [f for f in missing if f not in E.NEWER_FIELDS]
        if newer and action != ACTION_REFRESH:
            additions = {f[0] for f in E.ROUTING_FIELDS}
            missing += [name for name in newer if name not in additions]
        elif newer:
            _msg("Refresh preserves the legacy definition. Preview an upgrade to check available new fields: "
                 + ", ".join(newer))
        if missing:
            raise arcpy.ExecuteError("%s was not created by OSM2Network (missing fields: %s)"
                                     % (roads, ", ".join(missing)))

        ways, ids, lons, lats, barriers, restrictions, exits = _read_all(osm_file, speed_profile)
        b_fc, t_fc = extra_names(roads)
        has_extras = arcpy.Exists(b_fc) and arcpy.Exists(t_fc)
        if not has_extras and (action != ACTION_REFRESH or arcpy.Exists(b_fc) or arcpy.Exists(t_fc)):
            raise arcpy.ExecuteError("Both barrier and turn sources are required. Create a separate network.")
        if action == ACTION_REFRESH:
            _has_routing_fields(roads, b_fc)
        edits = _find_edits(roads)
        edge_list = _make_edges(ways, ids, lons, lats, keep_connected, barriers if has_extras else [],
                                speed_profile, urban_density, edits)
        if has_extras:
            turns = E.build_turns(edge_list, restrictions, log=_msg, strict=True)
            if action != ACTION_REFRESH:
                with arcpy.EnvManager(overwriteOutput=False, extent=None):
                    return _upgrade(nd, [roads, b_fc, t_fc], sr, edge_list, barriers, turns,
                                    action, preview_upgrade, target_gdb, backup_folder,
                                    G.build(edge_list, ways, exits, log=_msg), edits)
            _check_turn_capacity(t_fc, turns)
        else:
            _msg("This network has no barrier and turn sources; create it again to add them.")

        enterprise = _is_enterprise(fds)
        in_place = enterprise and method == UPDATE_IN_PLACE
        gdb = os.path.dirname(fds)
        sources = [roads] + ([b_fc, t_fc] if has_extras else [])
        traffic = _owns_traffic(nd, roads)
        template, signed = None, False
        if in_place:
            _warn_enterprise(roads)
            _register_as_versioned(fds)
            _replace_in_network(gdb, sources, edge_list, barriers, turns if has_extras else (), sr)
        else:
            _check_edit_names(roads)
            _check_rebuild_locks(sources + _originals(roads) + _existing_signposts(roads), gdb, traffic, networks=[nd])
            _check_junctions(fds, nd)
            _check_can_empty(fds, sources)
            work = tempfile.mkdtemp(prefix="osm2network_")
            template = os.path.join(work, "network.xml")
            _progress("Saving the network's template")
            _export_template(nd, template)
            with open(template, encoding="utf-8-sig") as f:
                signed = _owns_signposts(f.read(), roads)
            if signed:
                _check_can_empty(fds, _existing_signposts(roads))
            if not signed and not enterprise:
                _msg("This network has no exit signs from OSM. An upgrade action adds them.")
            if traffic:
                _check_traffic_source(template, gdb, roads, sources)
            _save_edits(roads, edits)
            if enterprise:
                _unregister_versioned(fds)
            else:
                try:        # the temp folder can be emptied before the user reads the message
                    if os.path.exists(_recovery_file(nd)) and not _is_recovery(_recovery_file(nd)):
                        raise FileExistsError(_recovery_file(nd))
                    with open(template, "rb") as source, open(_recovery_file(nd), "wb") as target:
                        target.write(source.read() + RECOVERY_MARK)
                    template = _recovery_file(nd)
                except OSError:
                    _msg("The template of the network stays in " + template)
        try:
            if template:
                own = _existing_signposts(roads) if signed else []
                oids = _replace_without_network(nd, gdb, sources + own, edge_list, roads, traffic)
                if has_extras:
                    _load_extras(roads, barriers, turns, sr, replace=True)
                _save_originals(roads, edits, edge_list, oids)
                _finish_edits(roads, edits)
                if signed:
                    _write_signposts(roads, G.build(edge_list, ways, exits, log=_msg), oids)
            after = int(arcpy.management.GetCount(roads)[0])
            _msg("Edges: %d before, %d after" % (before, after))
            if traffic:
                _fill_traffic_join(nd, roads)
            if template:
                _progress("Creating the network dataset again from its own template")
                arcpy.na.CreateNetworkDatasetFromTemplate(template, fds)
        except Exception as error:
            if template and not arcpy.Exists(nd):
                arcpy.AddError("The network dataset was removed to reload its roads, which may be incomplete. "
                               "Restore it with Create Network Dataset From Template and the template %s, "
                               "then run the update again. The update stopped with: %s" % (template, error))
            elif template and enterprise and not arcpy.Describe(fds).isVersioned:
                arcpy.AddError("%s is not registered as versioned now. Run the update again: it registers it at the end." % fds)
            raise
        if template:
            shutil.rmtree(work, ignore_errors=True)

        _build_replacement(nd, t_fc if has_extras else None, enterprise)
        if template:
            _drop_recovery(nd)
        _msg("Updated in %.1f s" % (time.time() - t0))
        return nd
    except arcpy.ExecuteError as exc:
        # Another reader can connect after TestSchemaLock succeeds.
        if any(code in str(exc) for code in ("000464", "000496", "000601", "160706")):
            arcpy.AddError("A lock may be blocking the update to %s. Stop affected services, close maps and "
                           "other connections, then check the network before retrying. Keep the data store registered."
                           % (target_gdb if action == ACTION_COPY else nd))
        raise
    finally:
        arcpy.CheckInExtension("Network")


# ---------------------------------------------------------------------------
# 6. Check
# ---------------------------------------------------------------------------

def _line_source(nd):
    """Path of the line feature class that feeds a network dataset."""
    fds = os.path.dirname(nd)
    for src in arcpy.Describe(nd).edgeSources:
        path = os.path.join(fds, src.name)
        if arcpy.Exists(path):
            return path
    raise arcpy.ExecuteError("No line source found in " + nd)


def check_network(nd, pairs=50, seed=42, out_routes=None, modes=TRAVEL_MODES):
    """Solve random routes for each travel mode and report how many succeed.

    Returns a dict {mode: (solved, tried)}.
    """
    _check_na()
    try:
        _check_outputs(out_routes)
        roads = _line_source(nd)
        rnd = random.Random(seed)
        all_modes = arcpy.nax.GetTravelModes(nd)
        results = {}
        route_rows = []
        for mode in modes:
            field = _MODE_FIELD.get(mode)
            pts = []
            where = "%s = 1" % field if field else None
            with arcpy.da.SearchCursor(roads, ["SHAPE@"], where) as cur:
                for (shp,) in cur:
                    pts.append(shp.positionAlongLine(0.5, True).firstPoint)
            if len(pts) < 2:
                _msg("%s: not enough edges to test" % mode)
                continue
            route = arcpy.nax.Route(nd)
            route.travelMode = all_modes[mode]
            fields = ["RouteName", "Sequence", "SHAPE@XY"]
            with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, fields) as cur:
                for k in range(pairs):
                    a, b = rnd.sample(pts, 2)
                    cur.insertRow(["%s_%d" % (mode, k), 1, (a.X, a.Y)])
                    cur.insertRow(["%s_%d" % (mode, k), 2, (b.X, b.Y)])
            t = time.time()
            res = route.solve()
            secs = time.time() - t
            solved = 0
            if res.solveSucceeded:
                # Route output names its totals by unit (Total_Minutes, Total_Kilometers).
                with res.searchCursor(arcpy.nax.RouteOutputDataType.Routes,
                                      ["Name", "Total_Minutes", "Total_Kilometers", "SHAPE@"]) as cur:
                    for name, minutes, km, shape in cur:
                        solved += 1
                        meters = km * 1000.0 if km is not None else None
                        route_rows.append((mode, name, minutes, meters, shape))
            results[mode] = (solved, pairs)
            _msg("%s: %d of %d routes solved (%.2f s)" % (mode, solved, pairs, secs))
        if out_routes and route_rows:
            _write_features(out_routes, "POLYLINE", [
                ("TravelMode", "TEXT", 16, None), ("RouteName", "TEXT", 64, None), ("Minutes", "DOUBLE", None, None),
                ("Meters", "DOUBLE", None, None)], arcpy.Describe(roads).spatialReference, route_rows)
            _msg("Routes written to " + out_routes)
        return results
    finally:
        arcpy.CheckInExtension("Network")


# ---------------------------------------------------------------------------
# Test routes: the same trips before and after an update
# ---------------------------------------------------------------------------

TRIP_NAME = 128      # characters; a copy of saved routes in a wider field can hold longer names, which are cut
TRIP_FIELDS = [
    ("trip", "TEXT", TRIP_NAME, "Trip"),
    ("travel_mode", "TEXT", 64, "Travel mode"),
    ("from_lon", "DOUBLE", None, "Longitude of the start"),
    ("from_lat", "DOUBLE", None, "Latitude of the start"),
    ("to_lon", "DOUBLE", None, "Longitude of the end"),
    ("to_lat", "DOUBLE", None, "Latitude of the end"),
    ("minutes", "DOUBLE", None, "Travel time (min)"),
    ("meters", "DOUBLE", None, "Distance (m)"),
]
CHANGE_FIELDS = [
    ("trip", "TEXT", TRIP_NAME, "Trip"),
    ("travel_mode", "TEXT", 64, "Travel mode"),
    ("change", "TEXT", 16, "What changed"),
    ("part", "TEXT", 8, "Before or After"),
    ("min_before", "DOUBLE", None, "Travel time before (min)"),
    ("min_after", "DOUBLE", None, "Travel time after (min)"),
    ("min_diff", "DOUBLE", None, "Time gained or lost (min)"),
    ("pct_diff", "DOUBLE", None, "Time gained or lost (%)"),
    ("m_before", "DOUBLE", None, "Distance before (m)"),
    ("m_after", "DOUBLE", None, "Distance after (m)"),
    ("place", "LONG", None, "Place number"),
]
PLACE_FIELDS = [
    ("place", "LONG", None, "Place number"),
    ("trips", "LONG", None, "Trips that changed here"),
    ("broken", "LONG", None, "Broken"),
    ("moved", "LONG", None, "End moved"),
    ("slower", "LONG", None, "Slower"),
    ("faster", "LONG", None, "Faster"),
    ("other_way", "LONG", None, "Other way"),
    ("max_diff", "DOUBLE", None, "Largest change of time (min)"),
    ("stretch_m", "DOUBLE", None, "Length of the stretch to check (m)"),
]
_NO_ROUTE = ("No route for",)     # one per trip; the tools count and list these trips themselves


def _wgs(lon, lat):
    return arcpy.PointGeometry(arcpy.Point(lon, lat), arcpy.SpatialReference(4326))


def _cut_name(text, size=TRIP_NAME):
    """A name that fits a text field. The field counts UTF-16 units, and an emoji takes two; it is not cut in half."""
    return text.encode("utf-16-le", "surrogatepass")[:2 * size].decode("utf-16-le", "ignore")


def _timed_line(shape, minutes):
    """[(lon, lat, minutes from the start)] of a route with measures.

    "The measurements increase from the first stop and record the cumulative impedance to reach a given position"
    (Make Route Analysis Layer), so they are scaled to the travel time for modes with another impedance.
    Empty when the route has no line or a point without a measure.
    """
    if not shape or not shape.pointCount:
        return []
    paths = json.loads(shape.projectAs(arcpy.SpatialReference(4326)).JSON).get("paths", ())
    points = [(p[0], p[1], p[-1] if len(p) > 2 else None) for path in paths for p in path]     # M is the last value
    if not all(isinstance(m, (int, float)) and m == m for _, _, m in points):
        return []
    end = points[-1][2] if points else 0.0
    return [(x, y, m * minutes / end if end else 0.0) for x, y, m in points]


def _solve_trips(nd, mode, trips, errors=None):
    """{id: (minutes, meters, shape)} of the trips {id: ((lon, lat), (lon, lat))} that have a route.

    A route between two ends at one place has no line, see _has_line. Its shape is that place on the network.
    errors: a list that gets the solver's errors when the whole solve fails.
    """
    places = {}

    def find_places(result, rows):
        lost = {name for name, _, _, shape in rows if not shape or not shape.pointCount}
        if lost:        # SnapX and SnapY are "in the coordinate system of the network dataset" (Route output data types)
            sr = arcpy.Describe(nd).spatialReference
            with result.searchCursor(arcpy.nax.RouteOutputDataType.Stops, ["RouteName", "SnapX", "SnapY"]) as cur:
                places.update((name, arcpy.PointGeometry(arcpy.Point(x, y), sr)) for name, x, y in cur
                              if name in lost and x is not None and y is not None)

    route = arcpy.nax.Route(nd)
    route.travelMode = mode
    route.timeUnits = arcpy.nax.TimeUnits.Minutes
    route.routeShapeType = arcpy.nax.RouteShapeType.TrueShapeWithMeasures
    route.returnRouteEdges = route.returnRouteJunctions = route.returnRouteTurns = False
    route.allowSaveLayerFile = route.allowSaveRouteData = False
    stops = [(str(k), n, _wgs(*point)) for k, ends in trips.items() for n, point in enumerate(ends, 1)]
    rows = _solve(route, [(arcpy.nax.RouteInputDataType.Stops, ["RouteName", "Sequence", "SHAPE@"], stops)],
                  arcpy.nax.RouteOutputDataType.Routes, ["Name", "Total_Minutes", "Total_Kilometers", "SHAPE@"],
                  quiet=_NO_ROUTE, errors=errors, then=find_places)
    return {int(k): (minutes, km * 1000.0, places.get(k, shape)) for k, minutes, km, shape in rows if minutes is not None}


def _has_line(route):
    return bool(route[2]) and route[2].pointCount > 1


def _random_trips(nd, mode_name, count, seed):
    """[(start, end)] as (lon, lat) between random roads that a travel mode may use, over short and long distances."""
    roads = _line_source(nd)
    base = next((m for m in _MODE_FIELD if mode_name.startswith(m)), None)
    if base is None:
        raise arcpy.ExecuteError("No random trips can be made for the travel mode %s. Give your own trips." % mode_name)
    where = "%s = 1" % _MODE_FIELD[base]
    with arcpy.da.SearchCursor(roads, ["OID@"], where) as cur:
        oids = sorted(oid for (oid,) in cur)
    oids = random.Random(seed).sample(oids, min(len(oids), max(1000, 4 * count)))
    field = arcpy.Describe(roads).OIDFieldName
    points = {}
    for k in range(0, len(oids), 500):
        with arcpy.da.SearchCursor(roads, ["OID@", "SHAPE@"], "%s IN (%s)" % (
                field, ",".join(map(str, oids[k:k + 500])))) as cur:
            points.update((oid, _lonlat(shape.positionAlongLine(0.5, True))) for oid, shape in cur if shape)
    points = [points[k] for k in sorted(points)]
    return [(points[a], points[b]) for a, b in W.pick_trips(points, count, seed)]


def _own_trips(nd, layer, name_field, modes):
    """[(name, travel mode, start, end)] from a line layer: each line runs from the start to the end of a trip.

    The result of Save Test Routes keeps its names, travel modes and exact ends. A line that was drawn into it later
    is used as drawn. Trips in the datum of the network go back to longitude and latitude the way the roads came
    (projectAs without a transformation); trips in another datum need the transformation of that datum.
    """
    datums = [arcpy.Describe(item).spatialReference.GCS.name for item in (layer, nd)]
    as_roads = datums[0] == datums[1]
    saved = has_fields(layer, [f[0] for f in TRIP_FIELDS])
    fields = ["OID@", "SHAPE@"] + ([f[0] for f in TRIP_FIELDS[:6]] if saved else [name_field] if name_field else [])
    out, used, empty = [], set(), 0
    with arcpy.da.SearchCursor(layer, fields, **({} if as_roads else _in_wgs84(layer))) as cur:
        for oid, shape, *more in cur:
            if saved and more[1] and None not in more[2:]:
                out.append((_cut_name(more[0] or "Trip %d" % oid), more[1], tuple(more[2:4]), tuple(more[4:6])))
                continue
            if shape is None or shape.pointCount < 2:
                empty += 1
                continue
            name = _cut_name(str(more[0]).strip(), 100) if more and more[0] not in (None, "") else "Trip %d" % oid
            if name in used:
                name = "%s (%d)" % (name, oid)
            used.add(name)
            shape = shape.projectAs(arcpy.SpatialReference(4326)) if as_roads else shape
            ends = [(p.X, p.Y) for p in (shape.firstPoint, shape.lastPoint)]
            out += [(name, mode, ends[0], ends[1]) for mode in ([more[1]] if saved and more[1] else modes)]
    if empty:
        arcpy.AddWarning("%d trips without a line left out" % empty)
    return out


def _travel_modes(nd, names):
    """{name: travel mode} of the network, or an error that names what is missing."""
    try:
        have = arcpy.nax.GetTravelModes(nd)
    except (ValueError, RuntimeError, OSError) as e:
        raise arcpy.ExecuteError("The travel modes of %s cannot be read (%s). Build the network, or create it again."
                                 % (nd, e)) from None
    missing = sorted(set(names) - set(have))
    if missing:
        raise arcpy.ExecuteError("The network has no travel mode named " + ", ".join(missing))
    return {name: have[name] for name in names}


_EXISTS = "%s exists. This tool never replaces data: choose a new name, or delete the old one first."
_DATABASE = re.compile(r"(.*\.(?:gdb|sde|geodatabase|gpkg))[\\/](.+)", re.IGNORECASE)


# The files of one shapefile or dBASE table. Pro writes and deletes them together, also when the .shp is missing.
_SHAPEFILE_PARTS = re.compile(r"(shp|dbf|shx|prj|cpg|sbn|sbx|fbn|fbx|ain|aih|ixs|mxs|qix|(.+\.)?atx|(shp\.|dbf\.)?xml)",
                              re.IGNORECASE)


def _shapefile_part(path):
    """An existing file that belongs to a shapefile or dBASE table, or None. Its name may lack the extension."""
    folder, name = os.path.split(re.sub(r"\.(shp|dbf)$", "", path, flags=re.IGNORECASE))
    start = name.lower() + "."
    try:
        names = sorted(os.listdir(folder))
    except OSError:         # no such folder, or it cannot be read; writing to it says why
        return None
    for found in names:
        if found.lower().startswith(start) and _SHAPEFILE_PARTS.fullmatch(found[len(start):]):
            return os.path.join(folder, found)
    return None


def output_problem(path, validating=False, geodatabase_only=False, table=False, long_names=False):
    """Why a tool cannot write a feature class or table to a path, or None.

    validating: a geodatabase that does not exist yet is no problem, as an earlier step of a model can make it. A
    network dataset with this name in another feature dataset is left to the run: Pro does not find it by this path, so
    it deletes nothing, and to look into every feature dataset makes the dialog slow.
    geodatabase_only: the result belongs in a geodatabase, outside the feature dataset of a network.
    table: the output is a table with field names of more than 10 characters. long_names: the same for a layer. A
    shapefile and a dBASE table cut such names, and a table without an extension in a folder fails.

    The tools never replace data. With arcpy.env.overwriteOutput, ArcGIS Pro deletes an existing output after the
    validation and before a tool runs, so the old result is lost even when the run fails, and an input when the output
    names it by another spelling of its path. So the toolbox asks this in its validation too.
    """
    path = path.rstrip("\\/")
    if arcpy.Exists(path):
        return _EXISTS % path
    folder, name = os.path.split(path)
    if folder.lower() in ("memory", "in_memory"):
        return None
    try:
        about = arcpy.Describe(folder)
    except (OSError, RuntimeError):
        return None if validating else "%s does not exist." % (folder or path)
    in_dataset = about.dataType == "FeatureDataset"
    database = in_dataset or (about.dataType == "Workspace" and not folder.lower().endswith(".gpkg")
                              and about.workspaceType in ("LocalDatabase", "RemoteDatabase"))
    if geodatabase_only:
        if in_dataset and any(names for *_, names in arcpy.da.Walk(folder, datatype="NetworkDataset")):
            return ("Save the result outside the feature dataset of a network: a layer in it can stop the network from "
                    "being created again.")
        if not database:
            return "Save the result in a geodatabase. A shapefile or GeoPackage does not work here: %s" % path
    if not database:        # a name without its extension becomes a shapefile, whose attributes are a dBASE table
        if re.search(r"\.gdb([\\/]|$)", os.path.realpath(folder), re.IGNORECASE):
            return ("ArcGIS Pro reads %s as a folder, not as a geodatabase. Use the path of the geodatabase itself. If it "
                    "was made in this session, restart ArcGIS Pro or Python." % folder)
        if not folder.lower().endswith(".gpkg"):
            if table and os.path.splitext(name)[1].lower() not in (".csv", ".txt"):
                return "Save the table in a geodatabase, or end its name with .csv: %s" % path
            if long_names:
                return "Save the result in a geodatabase. A shapefile cuts the names of its fields: %s" % path
        part = _shapefile_part(path)
        return _EXISTS % part if part else None
    # A name is unique in the whole geodatabase. Pro finds a feature class of a feature dataset without the name of the
    # dataset, but not a network dataset or a topology.
    base = os.path.dirname(folder) if in_dataset else folder
    places = [base] if in_dataset else []       # the path itself was looked up above
    if not validating:
        with arcpy.EnvManager(workspace=base):
            places += [os.path.join(base, d) for d in arcpy.ListDatasets("", "Feature") or []]
    for place in places:
        if arcpy.Exists(os.path.join(place, name)):
            return _EXISTS % os.path.join(place, name)
    return None


def _output_key(path):
    """The same for two outputs that would be one item: a name is unique in a geodatabase, also between datasets."""
    path = os.path.realpath(path.rstrip("\\/"))
    found = _DATABASE.fullmatch(path)
    if not found:       # New and New.shp are one shapefile
        return re.sub(r"\.(shp|dbf)$", "", path.lower())
    base, name = found[1].lower(), re.split(r"[\\/]", found[2])[-1].lower()
    return base, name.split(".")[-1] if base.endswith(".sde") else name


def output_problems(paths, files=(), validating=False, **rules):
    """{path: why it cannot be written} for the outputs of one tool: feature classes or tables, and files.

    rules: see output_problem.
    """
    found, seen = {}, set()
    for path in filter(None, paths):
        problem = output_problem(path, validating, **rules)
        key = _output_key(path)
        if not problem and key in seen:
            problem = "Give each output its own name: %s is used twice." % path
        seen.add(key)
        if problem:
            found[path] = problem
    for path in filter(None, files):
        if os.path.lexists(path):
            found[path] = _EXISTS % path
    return found


def _check_outputs(*paths, files=(), **rules):
    """Stop before any work when an output cannot be written."""
    for problem in output_problems(paths, files, **rules).values():
        raise arcpy.ExecuteError(problem)


def _check_paths(nd, *outputs):
    """Stop before a long solve when the network or an output of the test routes cannot be used."""
    if arcpy.Describe(nd).dataType != "NetworkDataset":
        raise arcpy.ExecuteError("%s is not a network dataset" % nd)
    _check_outputs(*outputs, geodatabase_only=True)


def _write_features(path, shape_type, fields, spatial_ref, rows, shape="SHAPE@", has_m="DISABLED"):
    """Write a new feature class; nothing is left of it when that fails. A row ends with its shape."""
    folder, name = os.path.split(path)
    with arcpy.EnvManager(overwriteOutput=False):
        arcpy.management.CreateFeatureclass(folder, name, shape_type, has_m=has_m, spatial_reference=spatial_ref)
    with _undo_on_error([path]):        # made a moment ago by this function
        _add_fields(path, fields)
        empty = None
        if path.lower().endswith(".shp"):       # a shapefile has no null values
            empty = ["" if f[1] == "TEXT" else None if f[1] == "DATE" else 0 for f in fields]
        zeros = False
        with arcpy.da.InsertCursor(path, [f[0] for f in fields] + [shape]) as cur:
            for row in rows:
                if empty:
                    zeros = zeros or any(value is None and e == 0 for value, e in zip(row, empty))
                    row = [e if value is None else value for value, e in zip(row, empty)] + list(row[len(empty):])
                cur.insertRow(row)
        if zeros:
            arcpy.AddWarning("A shapefile cannot hold empty numbers: they are written as 0. Use a geodatabase to keep them.")


@contextmanager
def _undo_on_error(layers=(), file=None):
    """Remove what this run has written when a later step fails: left behind, it would refuse the same run again."""
    try:
        yield
    except BaseException:       # also a cancelled tool
        for path, remove in [(p, arcpy.management.Delete) for p in layers] + [(file, os.remove)]:
            try:
                if path and (path != file or os.path.exists(file)):
                    remove(path)
            except Exception as e:      # show the error of the run, not this one
                arcpy.AddWarning("Delete %s before you run the tool again: %s" % (path, e))
        raise


def _write_together(*outputs):
    """Write several feature classes (arguments of _write_features), or none."""
    made = []
    with _undo_on_error(made):
        for output in outputs:
            _write_features(*output)
            made.append(output[0])


def _solve_by_mode(nd, modes, trips):
    """Solve [(name, travel mode, start, end)]; {index: (minutes, meters, shape)}."""
    solved = {}
    for name, mode in modes.items():
        mine = {k: t[2:4] for k, t in enumerate(trips) if t[1] == name}
        _progress("Solving %d trips (%s)" % (len(mine), name))
        errors = []
        found = _solve_trips(nd, mode, mine, errors)
        if errors and not found:
            arcpy.AddWarning("The solver found no route for any %s trip. If this is not expected, the cause is in its "
                             "message: %s" % (name, " ".join(dict.fromkeys(errors))))
        solved.update(found)
    return solved


def save_test_routes(nd, out_routes, trips=None, name_field=None, travel_modes=("Driving",), count=200, seed=1):
    """Solve fixed trips and save their routes, to compare with after an update. Returns the number saved."""
    _check_na()
    out_routes = out_routes.rstrip("\\/")
    try:
        _check_paths(nd, out_routes)
        if trips:
            wanted = _own_trips(nd, trips, name_field, travel_modes)
            modes = _travel_modes(nd, sorted({t[1] for t in wanted}))
        else:
            modes = _travel_modes(nd, travel_modes)
            wanted = [("%s %d" % (name, k), name, a, b) for name in modes
                      for k, (a, b) in enumerate(_random_trips(nd, name, count, seed), 1)]
            for name in modes:
                made = sum(t[1] == name for t in wanted)
                if made < count:
                    arcpy.AddWarning("Only %d of %d random trips were found for %s: the network has too few roads for "
                                     "it, or they are too close together." % (made, count, name))
        if not wanted:
            raise arcpy.ExecuteError("There are no trips to save")
        solved = {k: route for k, route in _solve_by_mode(nd, modes, wanted).items() if _has_line(route)}
        if not solved:
            raise arcpy.ExecuteError("None of the %d trips has a route" % len(wanted))
        _write_features(out_routes, "POLYLINE", TRIP_FIELDS, arcpy.Describe(nd).spatialReference, (
            wanted[k][:2] + wanted[k][2] + wanted[k][3] + solved[k] for k in sorted(solved)), has_m="ENABLED")
        _msg("%d of %d test routes saved to %s" % (len(solved), len(wanted), out_routes))
        if len(solved) < len(wanted):
            lost = [wanted[k][0] for k in range(len(wanted)) if k not in solved]
            arcpy.AddWarning("%d trips have no route and are left out: %s" % (
                len(lost), ", ".join(lost[:10]) + (", ..." if len(lost) > 10 else "")))
        return len(solved)
    finally:
        arcpy.CheckInExtension("Network")


def compare_test_routes(nd, saved, out_changes, out_places=None, min_percent=10.0, min_minutes=1.0):
    """Solve saved test routes again and write what changed. Returns (trips to check, broken trips)."""
    _check_na()
    out_changes, out_places = [path and path.rstrip("\\/") for path in (out_changes, out_places)]
    try:
        _check_paths(nd, out_changes, out_places)
        names = [f[0] for f in TRIP_FIELDS]
        if not has_fields(saved, names):
            raise arcpy.ExecuteError("Input Test Routes must be made by Save Test Routes")
        with arcpy.da.SearchCursor(saved, names + ["SHAPE@"]) as cur:
            found = list(cur)
        rows = [row for row in found if None not in row and len(_timed_line(row[-1], row[6])) > 1]
        if not rows:
            raise arcpy.ExecuteError("Input Test Routes has no routes")
        if len(rows) < len(found):
            arcpy.AddWarning("%d lines are not complete saved routes and are left out. Give new trips to Save Test "
                             "Routes first." % (len(found) - len(rows)))
        trips = [(r[0], r[1], r[2:4], r[4:6]) for r in rows]
        modes = _travel_modes(nd, sorted({t[1] for t in trips}))
        solved = _solve_by_mode(nd, modes, trips)
        if not solved:
            arcpy.AddWarning("No trip has a route any more. Check that the network dataset is built.")
        _progress("Comparing the routes")
        changes = {}
        for k, row in enumerate(rows):
            now = solved.get(k)
            if now:     # both ends at one place: when the solver does not say where, the start is taken
                now = _timed_line(now[2], now[0]) or [(_lonlat(now[2]) if now[2] else row[2:4]) + (now[0],)]
            change = W.compare(_timed_line(row[-1], row[6]), now,
                               min_percent, min_minutes)
            if change:
                changes[k] = change
        places, unknown = [], 0
        for name, mode in modes.items():        # a road can be closed to one travel mode only
            mine = [c for k, c in changes.items() if trips[k][1] == name]
            if not mine:
                continue

            def minutes(pairs, mode=mode):
                got = _solve_trips(nd, mode, dict(enumerate(pairs)))
                # a route of under a meter: both ends of the short trip moved to one place
                return [None if k not in got else got[k][0] if got[k][1] >= 1.0 else float("nan")
                        for k in range(len(pairs))]

            _progress("Looking for the cause of the changes (%s)" % name)
            lost = {id(c) for c in W.locate_broken(mine, minutes)}
            unknown += len(lost)
            found = W.group([c for c in mine if id(c) not in lost])
            W.locate(found, minutes)
            places += found
        places.sort(key=lambda p: -len(p.members))
        for number, place in enumerate(places, 1):
            for c in place.members:
                c.place = number
        if unknown:
            arcpy.AddWarning("The cause of %d broken trips was not found. They have no place number. Repair the places "
                             "that were found first and compare again." % unknown)
        _write_changes(nd, rows, solved, changes, places, out_changes, out_places)
        return _report_changes(rows, solved, changes, places)
    finally:
        arcpy.CheckInExtension("Network")


def _write_changes(nd, rows, solved, changes, places, out_changes, out_places):
    wgs = arcpy.SpatialReference(4326)
    sr = arcpy.Describe(nd).spatialReference

    def line(points):
        return arcpy.Polyline(arcpy.Array([arcpy.Point(*p[:2]) for p in points]), wgs).projectAs(sr)

    def lines():
        for k, c in changes.items():
            name, mode, before, meters = _cut_name(rows[k][0]), rows[k][1], rows[k][6], rows[k][7]
            after, new_meters = solved[k][:2] if k in solved else (None, None)
            pct = 100.0 * c.minutes / before if c.minutes is not None and before else None
            for part, points in (("Before", c.before), ("After", c.after)):
                if len(points) > 1:
                    yield (name, mode, c.kind, part, before, after, c.minutes, pct, meters, new_meters, c.place,
                           line(points))

    kinds = (W.BROKEN, W.MOVED, W.SLOWER, W.FASTER, W.OTHER)
    points = ((number, len(p.members)) + tuple(sum(c.kind == kind for c in p.members) for kind in kinds)
              + (max((c.minutes for c in p.members if c.minutes is not None), key=abs, default=None), p.meters,
                 _wgs(*p.point).projectAs(sr)) for number, p in enumerate(places, 1))
    _write_together(*[out for out in ((out_changes, "POLYLINE", CHANGE_FIELDS, sr, lines()),
                                      (out_places, "POINT", PLACE_FIELDS, sr, points)) if out[0]])


def _report_changes(rows, solved, changes, places):
    count = {kind: sum(c.kind == kind for c in changes.values())
             for kind in (W.BROKEN, W.MOVED, W.SLOWER, W.FASTER, W.OTHER)}
    ratios = [solved[k][0] / rows[k][6] for k in solved if rows[k][6]]
    _msg("%d trips compared: %d broken, %d with a moved end, %d slower, %d faster, %d take another way in about the "
         "same time" % ((len(rows),) + tuple(count.values())))
    if ratios:
        _msg("Median change of the travel time: %+.1f%%" % (100.0 * (float(np.median(ratios)) - 1.0)))
    for number, p in enumerate(places[:10], 1):
        kinds = [c.kind for c in p.members]
        _msg("Place %d: %d trips (%s) near %.5f, %.5f (latitude, longitude)" % (
            number, len(kinds), ", ".join("%d %s" % (kinds.count(k), k.lower()) for k in count if k in kinds),
            p.point[1], p.point[0]))
    if len(places) > 10:
        _msg("%d more places" % (len(places) - 10))
    check = len(changes) - count[W.OTHER]
    if check:
        arcpy.AddWarning("%d of %d trips are broken, slower, faster or end at another street. Look at each place: the "
                         "road can have changed, or the map can be wrong there." % (check, len(rows)))
    return check, count[W.BROKEN]


# ---------------------------------------------------------------------------
# Access to stations
# ---------------------------------------------------------------------------

def _labels(layer, fields):
    """{field: {code: description}} from the coded value domains and subtypes of a layer."""
    info = arcpy.Describe(layer)
    out = {}
    try:
        subtypes = arcpy.da.ListSubtypes(layer)
    except (RuntimeError, OSError, ValueError):       # not a geodatabase
        return out
    name = next(iter(subtypes.values()))["SubtypeField"] if subtypes else ""
    if name:
        out[name] = {code: s["Name"] for code, s in subtypes.items()}
    wanted = {f.name: f.domain for f in arcpy.ListFields(layer) if f.name in fields and getattr(f, "domain", None)}
    folder = os.path.dirname(getattr(info, "catalogPath", "") or "")
    if wanted and folder:
        if arcpy.Describe(folder).dataType == "FeatureDataset":
            folder = os.path.dirname(folder)
        coded = {d.name: d.codedValues for d in arcpy.da.ListDomains(folder) if d.domainType == "CodedValue"}
        out.update({f: coded[d] for f, d in wanted.items() if d in coded})
    return out


_ATTRIBUTES = ("String", "Integer", "SmallInteger", "Double", "Single", "BigInteger")


def has_fields(layer, fields):
    """Whether the layer has every one of the fields."""
    names = {f.name.lower() for f in arcpy.ListFields(layer)}
    return all(str(f).lower() in names for f in fields)


def suggest_streets(streets, fields=None, limit=20000):
    """Tables for the Merge Streets With OSM tool: field mapping and value mapping.

    The fields are chosen from the first `limit` features. The values of coded fields come from all features: a class
    that only appears late in the layer would otherwise be missing.
    fields: a field mapping chosen by the user; only the values are suggested then.
    """
    names = [f.name for f in arcpy.ListFields(streets) if f.type in _ATTRIBUTES]
    labels, rows = _labels(streets, names), []
    if not names:
        return [], []
    with arcpy.da.SearchCursor(streets, names) as cur:
        for row in cur:
            rows.append(dict(zip(names, row)))
            if len(rows) >= limit:
                break
    mapping = F.suggest(rows, labels, fields)
    coded = {k: f for k, f in mapping["fields"].items() if k in F.CODED}
    if coded and len(rows) >= limit:
        used = sorted(set(coded.values()))
        with arcpy.da.SearchCursor(streets, used) as cur:
            every = {tuple(row) for row in cur}
        mapping["values"] = F.suggest([dict(zip(used, row)) for row in every], labels, coded)["values"]
    return F.to_tables(mapping, labels)


def suggest_parcel_uses(layer, field):
    """[[value, use]] for the land use mapping: every value of the field, with the use that its words name."""
    return [[v, PC.guess(v)] for v in sorted(set(_parcel_codes(layer, field).values()))]


def _parcel_codes(layer, field):
    """{value in the table: the same as text, or its description} for the land use field of the parcels."""
    field = next((f.name for f in arcpy.ListFields(layer) if f.name.lower() == field.lower()), field)
    label = _labels(layer, [field]).get(field, {})
    with arcpy.da.SearchCursor(layer, [field]) as cur:
        codes = {row[0] for row in cur}
    return {c: F._text(label.get(c, c)) or F._text(c) for c in codes if F._text(c) is not None}


class _LayerParcels(PC.Parcels):
    """Parcels read from a layer, only where they are needed: a city has a million of them."""

    def __init__(self, layer, field=None, uses=None, name="parcels"):
        self.source = arcpy.Describe(layer).spatialReference
        if self.source is None or self.source.name == "Unknown":
            raise arcpy.ExecuteError("Your %s have no coordinate system. Run Define Projection first." % name)
        self.field = next((f.name for f in arcpy.ListFields(layer) if field and f.name.lower() == field.lower()), None)
        if field and not self.field:
            raise arcpy.ExecuteError("Your parcels have no field %s." % field)
        chosen, codes = {str(v): u for v, u in uses or []}, _parcel_codes(layer, self.field) if self.field else {}
        wrong = sorted(set(chosen.values()) - set(PC.USES))
        if wrong:
            raise arcpy.ExecuteError("%s is not a use. Choose from: %s" % (wrong[0], ", ".join(PC.USES)))
        self.use = {c: PC.USES[chosen.get(str(c), chosen.get(text, PC.guess(text)))] for c, text in codes.items()}
        self.layer = layer
        self.asked = self.found = 0       # places asked for, and parcels found near them
        self.kept = None
        self.all_rows = False             # an older release without a spatial filter gives all rows at once

    def near(self, places):
        """The parcels within some 50 m of the places, read square by square; the layer itself is not touched."""
        at = np.asarray(places, float).reshape(-1, 2)
        dy = 1 / 110.574                                        # degrees of 1 km
        dx = dy / max(math.cos(math.radians(float(np.abs(at[:, 1]).max()))), 0.01) if len(at) else dy
        pad, wide = 0.06 * np.array([dx, dy]), 0.25 * np.array([dx, dy])    # datum transformations differ by some metres
        square = np.floor(at / (dx, dy)).astype(int)
        out = {}
        for key in np.unique(square, axis=0):
            spots = at[(square == key).all(1)]
            for oid, part, rings, use in self._read((*(spots.min(0) - wide), *(spots.max(0) + wide))):
                if self.all_rows:
                    spots = at
                low, high = np.min(rings[0], axis=0) - pad, np.max(rings[0], axis=0) + pad
                if ((spots >= low) & (spots <= high)).all(1).any():
                    out[oid, part] = (rings, use)
            if self.all_rows:
                break
        self.asked += len(at)
        self.found += len(out)
        return list(out.values())

    def passages(self, box):
        codes = [c for c, use in self.use.items() if use == "passage"]
        if not codes:
            return []
        name = arcpy.AddFieldDelimiters(self.layer, self.field)
        where = "%s IN (%s)" % (name, ", ".join("'%s'" % c.replace("'", "''") if isinstance(c, str) else str(c) for c in codes))
        w, s, e, n = box
        return [rings for _, _, rings, _ in self._read(box, where) if any(w <= x <= e and s <= y <= n for x, y in rings[0])]

    def areas(self, box, use):
        if self.field and use not in self.use.values():
            return []
        if self.all_rows:       # an older release: read the layer once
            if self.kept is None:
                self.kept = PC.Parcels([(rings, u) for _, _, rings, u in self._read(box)])
            return self.kept.areas(box, use)
        return [rings for _, _, rings, u in self._read(box) if u == use]

    def _read(self, box, where=None):
        """(object id, part, rings, use) of the parcels in a box (west, south, east, north), and perhaps of others."""
        wgs84 = arcpy.SpatialReference(4326)
        change = arcpy.ListTransformations(self.source, wgs84)
        names = ["OID@", "SHAPE@"] + ([self.field] if self.field else [])
        cursor, filtered = _rows_in(self.layer, names, _box_polygon(box, self.source), where_clause=where,
                                    spatial_reference=wgs84, datum_transformation=change[0] if change else None)
        self.all_rows = not filtered
        with cursor as cur:
            for row in cur:
                if row[1] is None:
                    continue
                shape = row[1].densify("ANGLE", 1.0, 0.1) if getattr(row[1], "hasCurves", False) else row[1]
                for k, part in enumerate(shape):
                    rings = [[]]
                    for p in part:          # a hole follows an empty point
                        if p:
                            rings[-1].append((p.X, p.Y))
                        else:
                            rings.append([])
                    rings = [r for r in rings if len(r) > 2]
                    if rings:
                        yield row[0], k, rings, self.use.get(row[2]) if self.field else None


def _box_polygon(box, source):
    """The box (west, south, east, north) in degrees as a polygon in the coordinate system of a layer."""
    w, s, e, n = box
    step = [k / 10.0 for k in range(11)]
    ring = ([(w + (e - w) * k, s) for k in step] + [(e, s + (n - s) * k) for k in step]
            + [(e - (e - w) * k, n) for k in step] + [(w, n - (n - s) * k) for k in step])
    wgs84 = arcpy.SpatialReference(4326)
    area = arcpy.Polygon(arcpy.Array([arcpy.Point(*p) for p in ring]), wgs84)
    # projectAs changes the datum only with a named transformation: the one of the cursor, where it works this way round
    there, back = arcpy.ListTransformations(source, wgs84), arcpy.ListTransformations(wgs84, source)
    name = there[0] if there and there[0] in back else back[0] if back else None
    return area.projectAs(source, name) if name else area.projectAs(source)


def _rows_in(layer, names, area, **options):
    """(cursor, True) over the rows of a layer that meet an area, or (cursor over all rows, False) in older releases."""
    try:
        return arcpy.da.SearchCursor(layer, names, spatial_filter=area, **options), True
    except TypeError:
        return arcpy.da.SearchCursor(layer, names, **options), False


def _read_streets(streets, source, used, mapping, default_class, box, user, oids):
    """Fill user with (coords, tags) and oids with the object id of each line part in the box, and list lost values."""
    wgs84 = arcpy.SpatialReference(4326)
    change = arcpy.ListTransformations(source, wgs84)
    names, rows = ["OID@", "SHAPE@"] + used, []
    options = {"spatial_reference": wgs84, "datum_transformation": change[0] if change else None}
    with _rows_in(streets, names, _box_polygon(box, source), **options)[0] as cur:
        for row in cur:
            if row[1] is None:
                continue
            values = dict(zip(used, row[2:]))
            rows.append(values)
            tags = F.tags(values, mapping, default_class)
            shape = row[1].densify("ANGLE", 1.0, 0.1) if getattr(row[1], "hasCurves", False) else row[1]
            for part in shape:
                user.append(([(p.X, p.Y) for p in part if p], tags))
                oids.append(row[0])
    for key, field, value, count in sorted(F.check(rows, mapping), key=lambda r: -r[3])[:20]:
        if field is not None:
            arcpy.AddWarning("%s = %s has no OSM value for %s (%d features)" % (field, value, key, count))


def merge_streets(osm_file, streets, out_osm, field_table=None, value_table=None, default_class="residential",
                  names="user", out_streets=None, out_review=None, join="needed", out_links=None,
                  parcels=None, parcel_use_field=None, parcel_uses=None, shift=False, sidewalks=None):
    """Write a copy of an OSM file that also has the user's streets. Returns the merge report."""
    _check_outputs(out_streets, out_review, out_links, files=[out_osm])
    if field_table is None:
        field_table, value_table = suggest_streets(streets)
    by_name = {f.name.lower(): f.name for f in arcpy.ListFields(streets)}
    field_table = [[k, by_name.get(str(f).lower(), str(f))] for k, f in field_table]
    used = sorted({f for _, f in field_table})
    labels = _labels(streets, used)
    try:
        mapping = F.from_tables(field_table, value_table or [], labels)
    except ValueError as e:
        raise arcpy.ExecuteError(str(e)) from None
    missing = [f for f in used if not has_fields(streets, [f])]
    if missing:
        raise arcpy.ExecuteError("Your layer has no field %s. Correct the field mapping." % ", ".join(missing))
    source = arcpy.Describe(streets).spatialReference
    if source is None or source.name == "Unknown":
        raise arcpy.ExecuteError("Your streets have no coordinate system. Run Define Projection first.")
    user, oids = [], []
    land = _LayerParcels(parcels, parcel_use_field, parcel_uses) if parcels else None
    paved = _LayerParcels(sidewalks, name="sidewalks") if sidewalks and shift else None

    def read(box):
        _progress("Reading your streets")
        _read_streets(streets, source, used, mapping, default_class, box, user, oids)
        _progress("Comparing your streets with OpenStreetMap")
        return user

    _progress("Reading OSM ways and nodes")
    try:
        rep, added, issues = M.merge_file(osm_file, out_osm, read, M.Options(names=names, join=join, shift=bool(shift)), log=_msg,
                                         parcels=land, sidewalks=paved)
    except ValueError as e:
        raise arcpy.ExecuteError(str(e)) from None
    given = {k for k, _ in mapping["fields"].items()}
    if "average_speed" in given:
        _msg("Your driving speeds were set on %d streets of OSM and on your new streets. Every speed profile uses them "
             "as they are." % rep["driving_speeds"])
    elif "maxspeed" in given:
        _msg("Your speed limits were set on %d streets of OSM and on your new streets. The Generic profile drives at 80%% "
             "of the limit. The Saudi Arabia profile does not use limits. Map the field to average_speed when it holds "
             "the speed that cars drive." % rep["speeds"])
    if rep["outside"]:
        _msg("%d lines are more than %d km from every street of the OSM file and were left out"
             % (rep["outside"], M.NEAR_KM))
    if rep.get("direction_ignored"):
        arcpy.AddWarning("The directions in your layer contradict OSM on more than one in five one-way "
                         "streets and were not used.")
    if rep["not_connected"]:
        arcpy.AddWarning("%d new streets are not connected to the network. See the review points." % rep["not_connected"])
    made = sum(link[2] for link in rep["links"])
    if rep["links"]:
        _msg("Loose ends of new streets that point at another street: %d joined, %d only suggested"
             % (made, len(rep["links"]) - made))
    if "shifted" in rep:
        _msg("%d of your streets ran over building plots or sidewalks and were moved into the free strip between them. "
             "See the review points." % rep["shifted"])
    if "passages" in rep:
        _msg("Your parcels have %d passages for walking, %d of them without a path. See the review points."
             % (rep["passages"], rep["passages_without_path"]))
    if land and land.asked and not land.found:
        arcpy.AddWarning("None of your parcels lies near a loose end of your new streets, so they stopped no join. Check that "
                         "the parcels cover the same area.")
    if land and (rep.get("bent") or max(map(abs, rep.get("shift_m") or (0, 0))) > 2):
        arcpy.AddWarning("Your streets were moved to fit OpenStreetMap, but your parcels were not. If both come from the "
                         "same source, check the links of the loose ends.")
    wgs84 = arcpy.SpatialReference(4326)

    def polyline(coords):
        return arcpy.Polyline(arcpy.Array([arcpy.Point(*c) for c in coords]), wgs84)

    links = ((None if n is None else oids[n], "joined" if joined else "suggested", round(gap, 1), why, polyline((a, b)))
             for n, gap, joined, why, a, b in rep["links"])
    new = ((oids[n], tags.get("highway"), (tags.get("name") or "")[:255], tags.get("oneway"), polyline(coords))
           for n, tags, coords in added)
    review = ((priority, kind, None if n is None else oids[n], None if detail is None else str(detail),
               M.ADVICE.get(kind), place) for kind, priority, n, detail, place in issues)
    with _undo_on_error(file=out_osm):
        _write_together(*[out for out in ((out_links, "POLYLINE", _LINK_FIELDS, wgs84, links),
                                          (out_streets, "POLYLINE", _STREET_FIELDS, wgs84, new),
                                          (out_review, "POINT", _REVIEW_FIELDS, wgs84, review, "SHAPE@XY")) if out[0]])
    _msg("Wrote %s. Use it as the OSM file of Create or Update OSM Network Dataset." % out_osm)
    return rep


_STREET_FIELDS = [("line_oid", "LONG", None, "Your line (object ID)"), ("highway", "TEXT", 30, "OSM class"),
                  ("name", "TEXT", 255, "Name"), ("oneway", "TEXT", 10, "One-way")]
_LINK_FIELDS = [("line_oid", "LONG", None, "Your line (object ID)"), ("status", "TEXT", 10, "Joined or suggested"),
                ("gap_m", "DOUBLE", None, "Gap (m)"), ("reason", "TEXT", 40, "Reason")]
_REVIEW_FIELDS = [("priority", "SHORT", None, "Priority (1 first)"), ("issue", "TEXT", 80, "Issue"),
                  ("line_oid", "LONG", None, "Your line (object ID)"), ("detail", "TEXT", 50, "Meters or OSM way"),
                  ("advice", "TEXT", 255, "What to do")]


def import_stations(osm_file, out_stations, types=S.TYPES):
    """Write the stations, entrances and stops of an OSM file as WGS 84 points. Returns their number."""
    _check_outputs(out_stations)
    _progress("Reading stations, entrances and stops")
    places = S.read_stations(osm_file, types, log=_msg)
    if not places:
        raise arcpy.ExecuteError("No stations of the chosen types found in " + osm_file)
    _write_features(out_stations, "POINT", S.FIELDS, arcpy.SpatialReference(4326),
                    (tuple(p.values) + ((p.lon, p.lat),) for p in places), "SHAPE@XY")
    _msg("%d points written to %s; routes can end at %d of them"
         % (len(places), out_stations, sum(p.access_pt for p in places)))
    return len(places)


def import_lines(osm_file, out_lines, out_stops, types=S.TYPES):
    """Write the transit lines of an OSM file and their stops in travel order. Returns the number of lines."""
    _check_outputs(out_lines, out_stops)
    _check_outputs(out_lines, long_names=True)
    _progress("Reading transit lines and their stops")
    found = L.read_lines(osm_file, types, log=_msg)
    if not found:
        raise arcpy.ExecuteError("No transit lines of the chosen types found in " + osm_file)
    wgs84 = arcpy.SpatialReference(4326)

    def shape(line):
        return arcpy.Polyline(arcpy.Array([arcpy.Array([arcpy.Point(*p) for p in part]) for part in line.parts]),
                              wgs84) if line.parts else None

    _write_together(
        (out_lines, "POLYLINE", L.LINE_FIELDS, wgs84, (line.values + (shape(line),) for line in found)),
        (out_stops, "POINT", L.STOP_FIELDS, wgs84, (values + ((stop.lon, stop.lat),) for line in found
                                                    for stop, values in line.stop_values), "SHAPE@XY"))
    _msg("%d lines written to %s and %d stops to %s"
         % (len(found), out_lines, sum(len(n.stops) for n in found), out_stops))
    return len(found)


def _line_key(values):
    """One text for the values of the line fields: 250, 250.0 and "250" are the same line."""
    if any(v is None for v in values):
        return None
    return " / ".join(str(int(v)) if isinstance(v, float) and v.is_integer() else str(v).strip() for v in values)


def order_line_stops(in_lines, line_fields, in_stops, stop_fields, out_stops, name_field=None, driving_side="Right"):
    """Write the user's stops in travel order along the user's lines. Returns the number of rows."""
    _check_outputs(out_stops)
    if len(line_fields) != len(stop_fields):
        raise arcpy.ExecuteError("Choose as many line fields for the stops as for the lines, in the same order")
    wgs84 = arcpy.SpatialReference(4326)
    lines = {}
    with arcpy.da.SearchCursor(in_lines, ["SHAPE@"] + line_fields, spatial_reference=wgs84) as cur:
        for shape, *values in cur:
            key = _line_key(values)
            if shape is None or key is None:
                continue
            if key in lines:
                raise arcpy.ExecuteError("Two features have the line " + key + ". Each direction must be one feature; "
                                         "add the field that tells them apart")
            lines[key] = [(p.X, p.Y) for part in shape for p in part if p]
    stops, names = {}, {}
    with arcpy.da.SearchCursor(in_stops, ["OID@", "SHAPE@XY"] + stop_fields + ([name_field] if name_field else []),
                               spatial_reference=wgs84) as cur:
        for oid, xy, *values in cur:
            if xy and xy[0] is not None:
                stops[oid] = xy + (_line_key(values[:len(stop_fields)]),)
                names[oid] = str(values[-1]) if name_field and values[-1] is not None else None
    order, lost = L.order_stops(lines, stops, driving_side)
    _write_features(out_stops, "POINT", L.ORDER_FIELDS, wgs84, (
        (key[:255], k, oid, names[oid] and names[oid][:255], int(stops[oid][2] == key), along, off, stops[oid][:2])
        for key, rows in order.items() for k, (oid, along, off) in enumerate(rows, 1)), "SHAPE@XY")
    count = sum(map(len, order.values()))
    _msg("%d stops in order on %d lines written to %s" % (count, sum(bool(r) for r in order.values()), out_stops))
    if lost:
        unknown = sum(stops[s][2] not in lines for s in lost)
        arcpy.AddWarning("%d stops are left out: %d name no line in Input Lines and %d are more than %d m from their line"
                         % (len(lost), unknown, len(lost) - unknown, L.OWN_M))
    empty = sorted(k for k, r in order.items() if len(r) < 2)
    if empty:
        arcpy.AddWarning("%d lines have fewer than 2 stops: %s" % (len(empty), ", ".join(empty[:20])))
    return count


ROUTE_FIELDS = [
    ("origin_id", "LONG", None, "ObjectID of the origin"),
    ("rank", "SHORT", None, "Rank (1 = nearest)"),
    ("station", "TEXT", 32, "Station key (OSM element and id)"),
    ("name", "TEXT", 255, "Station name"),
    ("name_ar", "TEXT", 255, "Station name (Arabic)"),
    ("name_en", "TEXT", 255, "Station name (English)"),
    ("types", "TEXT", 64, "Types"),
    ("kind", "TEXT", 16, "Where the route ends (station, entrance or stop)"),
    ("ref", "TEXT", 64, "Reference of the entrance or stop"),
    ("mode", "TEXT", 64, "Travel mode"),
    ("minutes", "DOUBLE", None, "Travel time (min)"),
    ("meters", "DOUBLE", None, "Distance (m)"),
    ("origin_gap", "DOUBLE", None, "Straight distance from the origin to the route (m)"),
    ("end_gap", "DOUBLE", None, "Straight distance from the route to the station point (m)"),
]


def _access_points(stations, types):
    """{ObjectID: (point, attributes)} of the station points that routes can end at."""
    fields = ["station", "name", "name_ar", "name_en", "types", "kind", "ref"]
    have = {f.name.lower() for f in arcpy.ListFields(stations)}
    if not have.issuperset(fields + ["access_pt"]):
        raise arcpy.ExecuteError("Input Stations must be made by Import OSM Stations")
    wanted = set(types)
    with arcpy.da.SearchCursor(stations, ["OID@", "SHAPE@"] + fields, "access_pt = 1") as cur:
        return {row[0]: (row[1], row[2:]) for row in cur
                if row[1] is not None and wanted & set(row[6].split("; "))}


def _solve(solver, inputs, output, fields, quiet=None, errors=None, then=None):
    """Rows of a solved analysis; inputs: [(input type, fields, rows)]. No rows when nothing was found.

    quiet: the start of warnings that are not passed on. errors: a list that gets the errors of a failed solve.
    then: called with the result and its rows, to read more from it.
    """
    for kind, names, rows in inputs:
        with solver.insertCursor(kind, names) as cur:
            for row in rows:
                cur.insertRow(row)
    res = solver.solve()
    for _, text in res.solverMessages(arcpy.nax.MessageSeverity.Warning):
        if not quiet or not text.startswith(quiet):
            arcpy.AddWarning(text)
    if not res.solveSucceeded:
        if errors is not None:
            errors += [text for _, text in res.solverMessages(arcpy.nax.MessageSeverity.Error)]
        return []
    with res.searchCursor(output, fields) as cur:
        rows = list(cur)
    if then:
        then(res, rows)
    return rows


def _without_avoid(mode):
    """A copy of a travel mode that uses roads to avoid like any other, or None when it avoids none."""
    usage = mode.attributeParameters or {}

    def avoids(name):
        value = usage.get((name, "Restriction Usage"))
        return "Avoid" in name if value is None else float(value) > 1

    kept = [r for r in mode.restrictions if not avoids(r)]
    if len(kept) == len(mode.restrictions):
        return None
    free = arcpy.nax.TravelMode(mode)
    free.restrictions = kept
    free.useHierarchy = "NO_HIERARCHY"
    return free


def _nearest_routes(nd, travel_mode, starts, places, station_of, count, max_minutes):
    """{origin: {point: (minutes, km, shape)}} with at least the routes to the nearest stations.

    Closest Facility picks points by a cost that roads to avoid raise ("Restriction attributes" in
    the ArcGIS Pro help), and reports the real times. So it can leave out a station that is faster
    to reach over a private road. To be sure, a second solve without the Avoid restrictions finds
    every point that could be as fast as the stations found: without them no point takes longer.
    The routes to the points that were left out are then solved with the full travel mode.
    """
    minutes_unit = arcpy.nax.TimeUnits.Minutes
    cf = arcpy.nax.ClosestFacility(nd)
    cf.travelMode = travel_mode
    cf.travelDirection = arcpy.nax.TravelDirection.ToFacility
    cf.timeUnits = minutes_unit
    cf.routeShapeType = arcpy.nax.RouteShapeType.TrueShape
    cf.defaultTargetFacilityCount = S.facilities_needed([station_of[p] for p in places], count)
    kinds, columns = arcpy.nax.ClosestFacilityInputDataType, ["Name", "ID", "SHAPE@"]
    found = {}
    for origin, point, minutes, km, shape in _solve(
            cf, [(kinds.Facilities, columns, [(str(k), str(k), v) for k, v in places.items()]),
                 (kinds.Incidents, columns, [(str(k), str(k), v) for k, v in starts.items()])],
            arcpy.nax.ClosestFacilityOutputDataType.Routes,
            ["IncidentID", "FacilityID", "Total_Minutes", "Total_Kilometers", "SHAPE@"]):
        found.setdefault(int(origin), {})[int(point)] = (minutes, km, shape)

    free = _without_avoid(travel_mode)
    if free is None or cf.defaultTargetFacilityCount >= len(places):
        return found
    limits = {}
    for origin, routes in found.items():
        best = S.nearest_per_station({p: r[0] for p, r in routes.items()}, station_of, count)
        if len(best) == count:  # fewer: every point it can reach is there already
            limits[origin] = min([best[-1][0]] + ([max_minutes] if max_minutes is not None else [])) + 0.001
    if not limits:
        return found
    _progress("Checking for faster stations over roads to avoid")
    od = arcpy.nax.OriginDestinationCostMatrix(nd)
    od.travelMode = free
    od.timeUnits = minutes_unit
    od.lineShapeType = arcpy.nax.LineShapeType.NoLine
    kinds = arcpy.nax.OriginDestinationCostMatrixInputDataType
    pairs = []
    for origin, point, minutes in _solve(
            od, [(kinds.Origins, ["Name", "Cutoff", "SHAPE@"], [(str(k), v, starts[k]) for k, v in limits.items()]),
                 (kinds.Destinations, ["Name", "SHAPE@"], [(str(k), v) for k, v in places.items()])],
            arcpy.nax.OriginDestinationCostMatrixOutputDataType.Lines,
            ["OriginName", "DestinationName", "Total_Time"]):
        origin, point = int(origin), int(point)
        known = [r[0] for p, r in found[origin].items() if station_of[p] == station_of[point]]
        if point not in found[origin] and minutes < min(known, default=float("inf")):
            pairs.append((origin, point))
    if pairs:
        route = arcpy.nax.Route(nd)
        route.travelMode = travel_mode
        route.timeUnits = minutes_unit
        route.routeShapeType = arcpy.nax.RouteShapeType.TrueShape
        stops = [row for o, p in pairs for row in (("%d_%d" % (o, p), 1, starts[o]), ("%d_%d" % (o, p), 2, places[p]))]
        solved = _solve(route, [(arcpy.nax.RouteInputDataType.Stops, ["RouteName", "Sequence", "SHAPE@"], stops)],
                        arcpy.nax.RouteOutputDataType.Routes, ["Name", "Total_Minutes", "Total_Kilometers", "SHAPE@"])
        if len(solved) < len(pairs):
            arcpy.AddWarning("%d of %d extra routes were not solved, so a faster station may be missing"
                             % (len(pairs) - len(solved), len(pairs)))
        for name, minutes, km, shape in solved:
            origin, point = map(int, name.split("_"))
            found[origin][point] = (minutes, km, shape)
    return found


def nearest_stations(nd, origins, stations, out_routes, mode="Walking", count=1, max_minutes=None, types=S.TYPES):
    """Solve the routes from each origin to its nearest stations. Returns (origins reached, origins).

    A station can have many entrances; its best one counts.
    """
    _check_na()
    try:
        _check_outputs(out_routes)
        points = _access_points(stations, types)
        if not points:
            raise arcpy.ExecuteError("Input Stations has no point of the chosen types that a route can end at")
        with arcpy.da.SearchCursor(origins, ["OID@", "SHAPE@"]) as cur:
            starts = {oid: shp for oid, shp in cur if shp is not None}
        if not starts:
            raise arcpy.ExecuteError("Input Origins has no points")
        modes = arcpy.nax.GetTravelModes(nd)
        if mode not in modes:
            raise arcpy.ExecuteError("The network has no travel mode named " + mode)
        _progress("Finding the %d nearest stations of %d origins (%s)" % (count, len(starts), mode))
        station_of = {p: attributes[0] for p, (_, attributes) in points.items()}
        found = _nearest_routes(nd, modes[mode], starts, {p: v[0] for p, v in points.items()}, station_of, count,
                                max_minutes)
        rows, reached = [], set()
        for origin, routes in found.items():
            best = S.nearest_per_station({p: r[0] for p, r in routes.items()}, station_of, count)
            for rank, (minutes, p) in enumerate(best, 1):
                if max_minutes is not None and minutes > max_minutes:
                    break
                reached.add(origin)
                point, attributes = points[p]
                _, km, shape = routes[p]
                rows.append((origin, rank) + tuple(attributes) + (
                    mode, minutes, km * 1000.0, _gap(starts[origin], shape, "firstPoint"),
                    _gap(point, shape, "lastPoint"), shape))
        _write_features(out_routes, "POLYLINE", ROUTE_FIELDS, arcpy.Describe(nd).spatialReference, rows)
        _msg("%d of %d origins reach a station; %d routes written to %s"
             % (len(reached), len(starts), len(rows), out_routes))
        if len(reached) < len(starts):
            arcpy.AddWarning("%d origins reach no station%s" % (
                len(starts) - len(reached), "" if max_minutes is None else " within %g minutes" % max_minutes))
        return len(reached), len(starts)
    finally:
        arcpy.CheckInExtension("Network")


def _read_places(layer, name_field, capacity_field):
    """The user's parking places as parking.Lot, in WGS 84. A selection or definition query of the layer counts."""
    wgs84 = arcpy.SpatialReference(4326)
    source = arcpy.Describe(layer).spatialReference
    if source is None or source.name == "Unknown":
        raise arcpy.ExecuteError("Your parking layer has no coordinate system. Run Define Projection first.")
    change = arcpy.ListTransformations(source, wgs84)
    used = [f for f in (name_field, capacity_field) if f]
    lots = []
    with arcpy.da.SearchCursor(layer, ["OID@", "SHAPE@"] + used, spatial_reference=wgs84,
                               datum_transformation=change[0] if change else None) as cur:
        for oid, shape, *values in cur:
            if shape is None:
                continue
            if shape.type == "point":
                part = [shape.firstPoint]
            elif shape.type == "multipoint":
                part = list(shape)[:1]
            else:
                shape = shape.densify("ANGLE", 1.0, 0.1) if getattr(shape, "hasCurves", False) else shape
                part = list(shape.getPart(0)) if shape.partCount else []
                part = part[:part.index(None)] if None in part else part      # the outer ring, without its holes
            points = [(p.X, p.Y) for p in part if p]
            if not points:
                continue
            values = dict(zip(used, values))
            tags = {"name": values.get(name_field), "capacity": values.get(capacity_field)}
            lots.append(K.Lot("yours/%d" % oid, "yours", points,
                              {k: str(v) for k, v in tags.items() if v is not None and str(v).strip()}))
    return lots


def import_parking(osm_file, out_parking, own=None, name_field=None, capacity_field=None):
    """Write the parking places of an OSM file and of the user's layer as WGS 84 points. Returns their number."""
    _check_outputs(out_parking)
    _progress("Reading parking places")
    osm = K.read_parking(osm_file, log=_msg)
    mine = _read_places(own, name_field, capacity_field) if own else []
    lots = K.combine(mine, osm, log=_msg) if own else osm
    if not lots:
        raise arcpy.ExecuteError("No parking places found. An extract that was filtered to roads has none; use the "
                                 "original one or give your own layer.")
    _progress("Finding the road of each parking place")
    K.find_access(lots, K.read_roads(osm_file, log=_msg), log=_msg)
    _write_features(out_parking, "POINT", K.FIELDS, arcpy.SpatialReference(4326),
                    (tuple(lot.values) + ((lot.lon, lot.lat),) for lot in lots), "SHAPE@XY")
    lost = sum(lot.source == "yours" and lot.reached == "nothing near" for lot in lots)
    if lost:
        arcpy.AddWarning("%d places of yours have no road within %d m. Look at the points with reached = 'nothing near'."
                         % (lost, K.REACH_M))
    _msg("%d parking places written to %s" % (len(lots), out_parking))
    return len(lots)


# ---------------------------------------------------------------------------
# GPS tracks (see gps.py)
# ---------------------------------------------------------------------------

DRIVEN_FIELDS = [
    ("status", "TEXT", 32, "What the drives show"),
    ("drives", "LONG", None, "Drives in a permitted direction"),
    ("against", "LONG", None, "Drives against the direction"),
    ("own", "LONG", None, "Drives in your tracks"),
    ("mapillary", "LONG", None, "Drives in Mapillary"),
    ("last_drive", "DATE", None, "Day of the last drive"),
    ("osm_id", "DOUBLE", None, "OSM way id"),
    ("highway", "TEXT", 32, "Street class"),
    ("name", "TEXT", 255, "Name"),
]
REPAIR_FIELDS = [
    ("kind", "TEXT", 32, "Repair (wrong direction, missing link or missing street)"),
    ("source", "TEXT", 16, "Tracks that support it (own or Mapillary)"),
    ("sure", "SHORT", None, "Nothing speaks against it"),
    ("note", "TEXT", 64, "What speaks against it"),
    ("drives", "LONG", None, "Drives along the line"),
    ("back", "LONG", None, "Drives the other way"),
    ("last_drive", "DATE", None, "Day of the last drive"),
    ("osm_id", "DOUBLE", None, "OSM way id"),
    ("name", "TEXT", 255, "Name"),
    ("edit_url", "TEXT", 255, "Place in the OpenStreetMap editor"),
]
MAPILLARY_CREDIT = "Positions of Mapillary images (https://www.mapillary.com), CC BY-SA 4.0"


def _edit_url(osm_id, coords):
    """The way in the OpenStreetMap editor, or the place when the street is not in OpenStreetMap."""
    if osm_id and osm_id > 0:
        return "https://www.openstreetmap.org/edit?way=%d" % osm_id
    return "https://www.openstreetmap.org/edit#map=19/%.6f/%.6f" % coords[len(coords) // 2][::-1]


def _drive_lines(path, fields, rows):
    """The arguments of _write_features for lines given as (values, coordinates)."""
    wgs84 = arcpy.SpatialReference(4326)
    return path, "POLYLINE", fields, wgs84, (
        [v[:f[2]] if isinstance(v, str) else v for v, f in zip(values, fields)]
        + [arcpy.Polyline(arcpy.Array([arcpy.Point(*c) for c in coords]), wgs84)] for values, coords in rows)


def _name_source(path, credit):
    try:
        about = arcpy.metadata.Metadata(path)
        about.credits = credit
        about.save()
    except Exception:       # an enterprise geodatabase may refuse it; the message names the source too
        arcpy.AddWarning("Name the source when you share %s: %s" % (path, credit))


GPS_ERRORS = (ValueError, OSError, zlib.error, ElementTree.ParseError)


def _file_error(e):
    """The error of a file that is missing, cut off or not what it should be, as a tool error."""
    if isinstance(e, (zlib.error, ElementTree.ParseError)):
        return arcpy.ExecuteError("The OSM file is damaged or incomplete (%s). Download it again." % e)
    return arcpy.ExecuteError(str(e))


def check_with_gps(osm_file, gpx=(), token=None, box=None, since=None, out_streets=None, out_repairs=None, out_osm=None,
                   highway="residential", points=None, least=gps.DRIVES):
    """Compare the streets of an OSM file with drives, and with out_osm write a repaired copy.

    gpx: GPX files. token: the user's own Mapillary client token. box: (west, south, east, north) for Mapillary.
    points: (point layer, time field, trip field or None, vehicle field or None) of the user's own track points.
    least: the number of drives that a proposal needs. since: datetime of the oldest track to use.
    Only repairs that the user's own tracks support are applied. Returns the report.
    """
    if not (gpx or token or points):
        raise arcpy.ExecuteError("Give your own GPS tracks, a Mapillary access token, or both.")
    _check_outputs(out_streets, out_repairs, files=[out_osm])
    oldest = (since if since.tzinfo else since.replace(tzinfo=datetime.timezone.utc)).timestamp() if since else None

    def tick(k, n):
        if k % 20 == 0:
            arcpy.SetProgressorLabel("Reading Mapillary: tile %d of %d" % (k + 1, n))
    try:
        tracks = []
        if gpx:
            _progress("Reading your GPS tracks")
            tracks += gps.read_gpx(gpx, oldest, log=_msg)
        if points:
            _progress("Reading your track points")
            tracks += gps.read_points(_point_rows(*points), oldest, log=_msg)
        if token:
            _progress("Reading the image positions of Mapillary")
            tracks += gps.read_mapillary(box or gps.area(osm_file), token, oldest, log=_msg, tick=tick)
            _msg(MAPILLARY_CREDIT)
        _progress("Comparing the drives with the streets")
        streets, repairs, rep = gps.check(osm_file, tracks, log=_msg, least=least)
    except GPS_ERRORS as e:
        raise _file_error(e) from None
    if not rep["by_car"]:
        arcpy.AddWarning("None of the %d recordings in the area is a drive by car. A recording needs times, and a tenth "
                         "of it at 25 km/h or more." % rep["recordings"])
    else:
        _msg("%(drives)d drives, %(km).0f km by car: %(with_pct).1f%% on a street in its direction, %(against_pct).1f%% "
             "against it, %(off_pct).1f%% away from every street" % rep)
        _msg("Driven: %.0f of %.0f km of streets (%.1f%%). A street without a drive is not wrong, it is only not confirmed."
             % (rep["driven_km"], rep["street_km"], 100 * rep["driven_km"] / rep["street_km"]))
    made = [out for out in (
        _drive_lines(out_streets, DRIVEN_FIELDS, (
            ([r[k] for k in ("status", "drives", "against", "own", "mapillary", "last")]
             + [float(r["osm_id"]), r["highway"], r["name"]], r["coords"]) for r in streets)),
        _drive_lines(out_repairs, REPAIR_FIELDS, (
            ([r.kind, r.source, int(r.sure), r.note, r.drives, r.back, r.last, r.osm_id and float(r.osm_id), r.name,
              _edit_url(r.osm_id, r.coords)], r.coords) for r in repairs))) if out[0]]
    _write_together(*made)
    if token:
        for out in made:
            _name_source(out[0], MAPILLARY_CREDIT)
    for kind in (gps.REVERSE, gps.LINK, gps.STREET):
        got = [r for r in repairs if r.kind == kind]
        _msg("Proposed, %s: %d lines, %d of them sure" % (kind, len(got), sum(r.sure for r in got)))
    if out_osm:
        with _undo_on_error([out[0] for out in made]):
            rep["applied"] = _repair(osm_file, out_osm, [r for r in repairs if r.sure], highway)
    return rep


def _in_wgs84(layer):
    """Cursor options that read a layer in WGS 84, also from another datum."""
    wgs84 = arcpy.SpatialReference(4326)
    about = arcpy.Describe(layer)
    source = about.spatialReference
    if source is None or source.name == "Unknown":
        raise arcpy.ExecuteError("%s has no coordinate system. Run Define Projection first." % layer)
    # an old datum has many transformations, each for its own region
    change = arcpy.ListTransformations(source, wgs84, about.extent)
    return {"spatial_reference": wgs84, "datum_transformation": change[0] if change else None}


def _point_rows(layer, when, trip=None, vehicle=None):
    """(time, longitude, latitude, trip, vehicle) of the points of a layer."""
    extra = [f for f in (trip, vehicle) if f]
    with arcpy.da.SearchCursor(layer, [when, "SHAPE@X", "SHAPE@Y"] + extra, **_in_wgs84(layer)) as cur:
        for row in cur:
            more = dict(zip(extra, row[3:]))
            yield row[0], row[1], row[2], more.get(trip), more.get(vehicle)


def _repair(osm_file, out_osm, repairs, highway):
    own = [r for r in repairs if r.source == gps.OWN]
    if len(own) < len(repairs):
        arcpy.AddWarning("%d proposals rest on Mapillary only and were not applied: its terms do not allow use in "
                         "connection with route guidance. They do allow editing OpenStreetMap: open edit_url, correct "
                         "the street there, and use a newer OSM file." % (len(repairs) - len(own)))
    _progress("Writing the repaired OSM file")
    try:
        done = gps.apply_repairs(osm_file, out_osm, own, highway, log=lambda *_: None, warn=arcpy.AddWarning)
    except GPS_ERRORS as e:
        raise _file_error(e) from None
    _msg("Repaired: %s. Wrote %s. Use it as the OSM file of Create or Update OSM Network Dataset."
         % (", ".join("%s %d" % kv for kv in sorted(done.items())) or "nothing", out_osm))
    return done


def apply_gps_repairs(osm_file, proposals, out_osm, highway="residential"):
    """Write a copy of an OSM file with the proposals of a layer. A selection or definition query of the layer counts."""
    _check_outputs(files=[out_osm])
    names = ["kind", "source", "drives", "back", "osm_id", "name"]
    if not has_fields(proposals, names):
        raise arcpy.ExecuteError("Use the Output Proposed Repairs of Check Streets With GPS Tracks.")
    found = []
    with arcpy.da.SearchCursor(proposals, names + ["SHAPE@"], **_in_wgs84(proposals)) as cur:
        for kind, source, drives, back, osm_id, name, shape in cur:
            if shape is None:
                continue
            shape = shape.densify("ANGLE", 1.0, 0.1) if getattr(shape, "hasCurves", False) else shape
            for part in shape:      # merged proposals have several parts
                coords = [(p.X, p.Y) for p in part if p]
                if len(coords) < 2:
                    continue
                found.append(gps.Repair(kind, source, coords, drives=drives or 0, back=back or 0, name=name, joins=1,
                                        osm_id=None if osm_id is None else int(osm_id)))
    if not found:
        raise arcpy.ExecuteError("The layer has no proposals.")
    return _repair(osm_file, out_osm, found, highway)


PARK_FIELDS = [
    ("origin_id", "LONG", None, "ObjectID of the origin"),
    ("dest_id", "LONG", None, "ObjectID of the destination"),
    ("rank", "SHORT", None, "Rank (1 = fastest)"),
    ("leg", "TEXT", 8, "Part of the trip (Drive or Walk)"),
    ("parking", "TEXT", 40, "Parking key (source and id)"),
    ("name", "TEXT", 255, "Parking name"),
    ("capacity", "LONG", None, "Parking spaces"),
    ("minutes", "DOUBLE", None, "Time of this part (min)"),
    ("meters", "DOUBLE", None, "Distance of this part (m)"),
    ("total_min", "DOUBLE", None, "Time of the drive and the walk (min)"),
    ("end_gap", "DOUBLE", None, "Straight distance from the end of this part to its goal (m)"),
]


def _matrix(nd, mode, starts, goals, cutoff=None):
    """{(start, goal): minutes} between points {id: shape}."""
    od = arcpy.nax.OriginDestinationCostMatrix(nd)
    od.travelMode = mode
    od.timeUnits = arcpy.nax.TimeUnits.Minutes
    od.lineShapeType = arcpy.nax.LineShapeType.NoLine
    if cutoff is not None:
        od.defaultImpedanceCutoff = cutoff
    kinds, columns = arcpy.nax.OriginDestinationCostMatrixInputDataType, ["Name", "SHAPE@"]
    rows = _solve(od, [(kinds.Origins, columns, [(str(k), v) for k, v in starts.items()]),
                       (kinds.Destinations, columns, [(str(k), v) for k, v in goals.items()])],
                  arcpy.nax.OriginDestinationCostMatrixOutputDataType.Lines,
                  ["OriginName", "DestinationName", "Total_Time"],
                  quiet='No "Destinations" found')       # one per start without a goal in reach; the caller says so
    return {(int(a), int(b)): t for a, b, t in rows}


def _lonlat(shape):
    p = shape.projectAs(arcpy.SpatialReference(4326)).firstPoint
    return p.X, p.Y


def _routes(nd, mode, pairs, starts, goals, cutoff=None):
    """{(start, goal): (minutes, km, shape)} of the routes between the given pairs.

    Closest Facility searches once from each start for all its goals, so it is about 20 times faster than one
    route for each pair. It is asked for every goal: with fewer it could leave out one over a road to avoid.
    """
    cf = arcpy.nax.ClosestFacility(nd)
    cf.travelMode = mode
    cf.travelDirection = arcpy.nax.TravelDirection.ToFacility
    cf.timeUnits = arcpy.nax.TimeUnits.Minutes
    cf.routeShapeType = arcpy.nax.RouteShapeType.TrueShape
    if cutoff is not None:
        cf.defaultImpedanceCutoff = cutoff
    from_, to = ({p[k] for p in pairs} for k in (0, 1))
    cf.defaultTargetFacilityCount = len(to)
    kinds, columns = arcpy.nax.ClosestFacilityInputDataType, ["Name", "ID", "SHAPE@"]
    rows = _solve(cf, [(kinds.Facilities, columns, [(str(k), str(k), goals[k]) for k in sorted(to)]),
                       (kinds.Incidents, columns, [(str(k), str(k), starts[k]) for k in sorted(from_)])],
                  arcpy.nax.ClosestFacilityOutputDataType.Routes,
                  ["IncidentID", "FacilityID", "Total_Minutes", "Total_Kilometers", "SHAPE@"])
    found = {(int(a), int(b)): tuple(values) for a, b, *values in rows}
    return {k: found[k] for k in pairs if k in found}


def park_and_walk(nd, origins, destinations, parking, out_routes, max_walk=10.0, count=1):
    """Solve drive, park and walk from every origin to every destination. Returns (trips found, trips asked).

    The place with the shortest drive and walk together is the best one, not the one nearest to the destination.
    """
    _check_na()
    try:
        _check_outputs(out_routes)
        if not has_fields(parking, K.FIELD_NAMES):
            raise arcpy.ExecuteError("Input Parking must be made by Import Parking")
        columns = ["parking", "name", "capacity"]
        with arcpy.da.SearchCursor(parking, ["OID@", "SHAPE@"] + columns, "usable = 1") as cur:
            lots = {row[0]: (row[1], row[2:]) for row in cur if row[1] is not None}
        if not lots:
            raise arcpy.ExecuteError("Input Parking has no place that a route can end at")
        points = []
        for layer, label in ((origins, "Input Origins"), (destinations, "Input Destinations")):
            with arcpy.da.SearchCursor(layer, ["OID@", "SHAPE@"]) as cur:
                points.append({oid: shape for oid, shape in cur if shape is not None})
            if not points[-1]:
                raise arcpy.ExecuteError(label + " has no points")
        starts, goals = points
        modes = arcpy.nax.GetTravelModes(nd)
        for name in ("Driving", "Walking"):
            if name not in modes:
                raise arcpy.ExecuteError("The network has no travel mode named " + name)
        places = {k: v[0] for k, v in lots.items()}
        _progress("Finding the parking places within a %g-minute walk of %d destinations" % (max_walk, len(goals)))
        # the solver compares its limit with a cost that roads to avoid raise up to 5 times (AVOID_HIGH)
        close = K.close_places({k: _lonlat(v) for k, v in places.items()}, [_lonlat(v) for v in goals.values()], max_walk)
        close = {k: places[k] for k in close}
        walk = {} if not close else {
            k: t for k, t in _matrix(nd, modes["Walking"], close, goals, 5 * max_walk).items() if t <= max_walk}
        near = {k: places[k] for k in sorted({p for p, _ in walk})}
        trips = {}
        if near:
            _progress("Comparing %d parking places for %d origins" % (len(near), len(starts)))
            trips = K.best_places(_matrix(nd, modes["Driving"], starts, near), walk, count)
        _progress("Solving the routes")
        chosen = [(o, d, rank) + row for (o, d), rows in trips.items() for rank, row in enumerate(rows, 1)]
        legs = {}
        for leg, mode, pairs, *how in (
                ("Drive", "Driving", {(o, r[1]) for o, _, _, *r in chosen}, starts, places),
                ("Walk", "Walking", {(r[1], d) for _, d, _, *r in chosen}, places, goals, 5 * max_walk)):
            legs[leg] = _routes(nd, modes[mode], pairs, *how) if pairs else {}
        rows, unsolved = [], 0
        for o, d, rank, total, p, _, _ in chosen:
            for leg, pair, goal in (("Drive", (o, p), places[p]), ("Walk", (p, d), goals[d])):
                if pair not in legs[leg]:
                    unsolved += 1
                    continue
                minutes, km, shape = legs[leg][pair]
                rows.append((o, d, rank, leg) + tuple(lots[p][1]) + (
                    minutes, km * 1000.0, total, _gap(goal, shape, "lastPoint"), shape))
        _write_features(out_routes, "POLYLINE", PARK_FIELDS, arcpy.Describe(nd).spatialReference, rows)
        asked = len(starts) * len(goals)
        _msg("%d of %d trips have a parking place; written to %s" % (len(trips), asked, out_routes))
        if len(trips) < asked:
            arcpy.AddWarning("%d trips have no parking place within a %g-minute walk of the destination that a car can "
                             "reach" % (asked - len(trips), max_walk))
        if unsolved:
            arcpy.AddWarning("%d routes were not solved and are missing in the result" % unsolved)
        return len(trips), asked
    finally:
        arcpy.CheckInExtension("Network")


def _gap(point, line, end):
    """Straight distance in meters between a point and one end of a route."""
    if line is None or line.pointCount == 0:
        return None
    tip = arcpy.PointGeometry(getattr(line, end), line.spatialReference).projectAs(point.spatialReference)
    return point.angleAndDistanceTo(tip, "GEODESIC")[1]


# ---------------------------------------------------------------------------
# 7. Routing services
# ---------------------------------------------------------------------------

def describe_network(nd):
    """The facts about a network dataset that routing services depend on."""
    d = arcpy.Describe(nd)
    attrs = [{"name": a.name, "usage": a.usageType, "units": a.units} for a in d.attributes]
    modes = []
    for name, m in arcpy.nax.GetTravelModes(nd).items():
        modes.append({"name": name, "type": getattr(m, "type", ""), "impedance": m.impedance,
                      "time": m.timeAttributeName, "distance": m.distanceAttributeName})
    return {"geodatabase": True, "directions": bool(d.supportsDirections),
            "time_zone": d.timeZoneAttributeName, "attributes": attrs, "travel_modes": modes,
            "optimizations": list(getattr(d, "optimizations", []) or [])}


def check_routing_readiness(nd):
    """Report what Publish Routing Services would refuse. Returns the list of errors."""
    errors = []
    for level, code, text in R.readiness(describe_network(nd)):
        label = "%s %s" % (level, code) if code else level
        if level == "ERROR":
            arcpy.AddError("%s: %s" % (label, text))
            errors.append(text)
        else:
            arcpy.AddWarning("%s: %s" % (label, text))
    if not errors:
        _msg("%s meets the requirements of ArcGIS Enterprise routing services." % nd)
    else:
        _msg("Rebuild the network with Create OSM Network Dataset (this version adds directions, "
             "a hierarchy and a time zone), then run this tool again.")
    return errors


def _gdb_of(nd):
    path = nd
    while path and not path.lower().endswith((".gdb", ".sde")):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    if not path or not path.lower().endswith((".gdb", ".sde")):
        raise ValueError("Choose a network in a file geodatabase or an enterprise database connection.")
    return path


def _publish_suite(client, fields, config_file, log):
    with P.uploaded(client, config_file, log) if config_file else nullcontext() as upload:
        if upload:
            fields["configFile"] = json.dumps({"itemID": upload.item})
        P.run_job(upload, lambda: client.submit(fields), client.job_url, lambda job: client.wait(job, log=_msg), log)


def publish_routing_services(nd, out_folder, server_url=None, portal_url=None, username=None, password=None,
                             datastore_id=None, datastore_folder=None, network_path=None,
                             service_folder="Routing", solvers=R.DEFAULT_SOLVERS, copy_data=False, *,
                             mode=P.SUITE, service_name="OSM_Routing", data_mode=None, overwrite=False,
                             preview=False, validate=False, validation_points=None, config_file=None):
    """Validate a local deployment plan, then execute only the selected operation."""
    suite, offline, check_only = mode == P.SUITE, mode == P.SD, mode == P.CHECK
    if mode not in (P.SUITE, P.MAP, P.SD, P.CHECK):
        raise ValueError("Choose a supported publishing mode.")
    if overwrite and mode != P.MAP:
        raise ValueError("Overwrite is available only when publishing a standalone routing service.")
    if (validate or config_file) and offline:
        raise ValueError("Validation and advanced settings require a publishing target.")
    if copy_data and not suite:
        raise ValueError("Copy to the data store folder applies only to the Enterprise suite.")
    data_mode = data_mode or (P.COPY if offline else P.REFERENCE)
    if data_mode not in (P.COPY, P.REFERENCE) or (suite and data_mode != P.REFERENCE):
        raise ValueError("The Enterprise suite requires a registered data store.")
    reference = data_mode == P.REFERENCE
    if check_only and (config_file or preview):
        raise ValueError("Validation only cannot publish, preview or configure a service.")
    if check_only or validate:
        validation_points = service_checks.validate_points(validation_points)
    if not offline or service_folder:
        P.identifier(service_folder)
    if not suite:
        P.service_identifier(service_name)
    if server_url:
        server_url = R.endpoint(server_url)
    if portal_url:
        portal_url = R.endpoint(portal_url)
    settings = P.configuration(config_file, suite)
    if not check_only and not nd:
        raise ValueError("Select a network dataset.")
    if not check_only and check_routing_readiness(nd):
        raise arcpy.ExecuteError("The network dataset is not ready for routing services.")
    remote = bool(server_url and username and password and (not suite or (portal_url and datastore_id)))
    if (check_only or (mode == P.MAP and not preview) or (validate and not preview)) and not remote:
        raise ValueError("Provide the server URL, credentials and, for Enterprise routing, Portal and data store item.")
    lines = ["Mode: " + mode]
    if not offline:
        target_name = "NetworkAnalysis" if suite else service_name
        url = (server_url or "<server URL>") + "/rest/services/" + service_folder + "/" + target_name + "/NAServer"
        lines.append("Network analysis endpoint: " + url)
    if check_only:
        lines.append("Validation only. No publication or overwrite.")
    elif suite:
        gdb = _gdb_of(nd)
        path = P.network_path(nd, gdb, datastore_folder, network_path, copy_data)
        if copy_data:
            target = os.path.join(datastore_folder, os.path.basename(gdb))
            if arcpy.Exists(target) or os.path.exists(target):
                raise ValueError("Data store destination already exists. Use the registered source or choose an empty target.")
            lines.append("Copy the file geodatabase to " + target)
        fields = R.publish_request(datastore_id or "<data store item ID>", path, service_folder, solvers)
        lines += ["Changes Portal Directions and Routing utility services when published.",
                  "Data store path: " + path, "Solvers: " + ", ".join(solvers),
                  "POST <server URL>/rest/services/%s/submitJob" % R.PUBLISH_TASK]
        lines.extend("%s=%s" % item for item in fields.items())
        if gdb.lower().endswith(".gdb"):
            lines.append(R.portal_steps(path, datastore_folder or "<registered folder>", service_folder))
        else:
            lines.append("Use a registered database data store item and the qualified path above.")
    else:
        lines += ["Service name: " + service_name, "Network data: " + data_mode,
                  "Route, ClosestFacility, ServiceArea and ODCostMatrix. No change to Portal utility services.",
                  "Verify the registration and the actual server source before refreshing. Stop affected services first."
                  if reference else "Copied network. Source edits need an overwrite or a new publication."]
        if offline:
            lines.append("Stage a local .sd only. No upload.")
        else:
            lines.append("Overwrite the existing service. Save its definition and data first."
                         if overwrite else "Create a new service. Refuse an existing name.")
    if settings:
        lines.append("Advanced settings: " + ("Esri routing properties file" if suite else json.dumps(settings)))
    if validate or check_only:
        lines.append("Validate published services using the supplied WGS84 locations.")
    for line in lines:
        _msg(line)
    if preview:
        _msg("Local preview only. No server, registration or target checks. No files written.")
        return None

    os.makedirs(out_folder, exist_ok=True)
    if offline:
        return routing_service_definition(nd, out_folder, service_name, reference, service_folder)

    report = os.path.join(out_folder, "routing_services_request.txt" if suite else "routing_service_result.txt")

    def save(message, show=_msg):
        lines.append(message)
        show(message)
        with open(report, "w", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")

    if remote:
        client = R.Client(portal_url, server_url)
        client.sign_in(username, password, require_long_token=suite)
    if suite and copy_data:
        _progress("Copying the file geodatabase to the specified data store folder")
        with arcpy.EnvManager(overwriteOutput=False):
            arcpy.management.Copy(gdb, target)
    if not remote:
        save("No publication. Complete the Enterprise connection and data store settings to publish.")
        return report

    save("Checking the live service." if check_only else "Preparing publication.")
    if suite:
        arcpy.AddWarning("Publishing standard services changes the organization's routing utility settings.")
        _publish_suite(client, fields, config_file, save)
        save("Published Enterprise routing services.")
    elif not check_only:
        expected = P.target(client, service_folder, service_name, overwrite)
        with tempfile.TemporaryDirectory(prefix="routing-") as stage:
            sd = routing_service_definition(nd, stage, service_name, reference, service_folder,
                                            standalone_server=not portal_url)
            deployed = P.publish_map(client, sd, service_folder, service_name, reference, overwrite, settings,
                                     log=save, network_name=os.path.basename(nd), expected=expected)
        save("Network data on the server: %s in %s. byReference=%s"
             % (deployed["dataset"], deployed["server"], deployed["byReference"]))
        if reference and not deployed["same_location"]:
            save("Not verified: the manifest does not list the same database location for the publisher and "
                 "the server. Confirm that the data store registration maps to the server location above.",
                 arcpy.AddWarning)
    if check_only or validate:
        try:
            results = service_checks.validate(client._post, url, validation_points,
                                              solvers if suite else service_checks.MAP_SOLVERS, enterprise=suite)
        except ValueError as exc:
            save("Validation failed. Inspect the existing service before retrying. " + str(exc))
            raise
        save("Validation: " + json.dumps(results, sort_keys=True))
    return report


NA_LAYERS = (
    ("Route", "MakeRouteAnalysisLayer"),
    ("ClosestFacility", "MakeClosestFacilityAnalysisLayer"),
    ("ServiceArea", "MakeServiceAreaAnalysisLayer"),
    ("ODCostMatrix", "MakeODCostMatrixAnalysisLayer"),
)


def _blank_project(work):
    """A copy of the blank project that ArcGIS Pro ships, so the user's open project is left alone."""
    # ArcGIS Pro ships a blank project with its routing services tools.
    blank = os.path.join(arcpy.GetInstallInfo()["InstallDir"], "Resources", "ArcToolBox", "Services",
                         "routingservices", "data", "Blank.aprx")
    if not os.path.exists(blank):
        raise arcpy.ExecuteError("Run this tool inside ArcGIS Pro (no blank project found at %s)." % blank)
    path = os.path.join(work, "routing_service.aprx")
    arcpy.mp.ArcGISProject(blank).saveACopy(path)
    return arcpy.mp.ArcGISProject(path)


def _enable_naserver(sddraft):
    """Turn on the Network Analysis (NAServer) capability in a service definition draft."""
    import xml.dom.minidom as dom
    doc = dom.parse(sddraft)
    found = False
    for ext in doc.getElementsByTagName("SVCExtension"):
        if ext.getElementsByTagName("TypeName")[0].firstChild.data == "NAServer":
            ext.getElementsByTagName("Enabled")[0].firstChild.data = "true"
            found = True
    if not found:
        raise arcpy.ExecuteError("The service definition draft has no NAServer extension.")
    with open(sddraft, "w", encoding="utf-8") as f:
        doc.writexml(f)


def routing_service_definition(nd, out_folder, service_name="OSM_Routing", reference=False, service_folder=None,
                               standalone_server=False):
    """Stage the four NAServer layers offline. The original three arguments still produce a copy."""
    P.service_identifier(service_name)
    if service_folder:
        P.identifier(service_folder)
    _check_na()
    try:
        out_folder = os.path.abspath(out_folder)
        os.makedirs(out_folder, exist_ok=True)
        work = tempfile.mkdtemp(prefix="osm2network_sd_")
        try:
            return _stage_map(nd, work, out_folder, service_name, reference, service_folder, standalone_server)
        finally:
            # Release local layer references before trying to remove the temporary geodatabase.
            scratch = os.path.join(work, "analysis.gdb")
            if arcpy.Exists(scratch):
                arcpy.management.ClearWorkspaceCache(scratch)
            shutil.rmtree(work, ignore_errors=True)
    finally:
        arcpy.CheckInExtension("Network")


def _stage_map(nd, work, out_folder, service_name, reference, service_folder, standalone_server):
    aprx = _blank_project(work)
    m = aprx.createMap(service_name)
    for layer in m.listLayers():
        m.removeLayer(layer)
    default_mode = arcpy.Describe(nd).defaultTravelModeName or None
    scratch = os.path.join(work, "analysis.gdb")
    arcpy.management.CreateFileGDB(work, "analysis.gdb")
    with arcpy.EnvManager(workspace=scratch, scratchWorkspace=scratch, overwriteOutput=True):
        for layer_name, tool in NA_LAYERS:
            _progress("Adding the %s layer" % layer_name)
            kwargs = {}
            if tool == "MakeServiceAreaAnalysisLayer":
                # Exact by default: generalized polygons use the hierarchy (Esri, Make
                # Service Area Analysis Layer), so they can differ from the true reachable
                # area. Requests can still ask for generalized polygons, which are 6.5-10
                # times faster (docs/performance.md).
                kwargs["polygon_detail"] = "STANDARD"
            res = getattr(arcpy.na, tool)(nd, layer_name, default_mode, **kwargs)
            m.addLayer(res.getOutput(0))
    try:
        m.addDataFromPath(nd)  # the network dataset layer serves the locate operation
    except Exception as e:
        arcpy.AddWarning("Network dataset layer not added: %s" % e)
    aprx.save()  # the sharing draft reads the saved map; an unsaved one looks empty

    if standalone_server:
        draft = arcpy.sharing.CreateSharingDraft("STANDALONE_SERVER", "MAP_SERVICE", service_name, m)
    else:
        draft = m.getWebLayerSharingDraft("FEDERATED_SERVER", "MAP_IMAGE", service_name)
    draft.offline = True
    if reference and not standalone_server:
        draft.offlineTarget = "ENTERPRISE_11"
    if hasattr(draft, "pooling"):
        draft.pooling.type = "DEDICATED"
    capability = getattr(getattr(draft, "extension", None), "networkAnalysis", None)
    if capability is not None:
        capability.isEnabled = True
    draft.copyDataToServer = not reference
    if service_folder:
        draft.serverFolder = service_folder
    draft.summary = "Routing on an OpenStreetMap network dataset (OSM2Network)"
    draft.credits = "OpenStreetMap contributors, ODbL"
    sddraft = os.path.join(work, service_name + ".sddraft")
    draft.exportToSDDraft(sddraft)
    if capability is None:
        _enable_naserver(sddraft)  # Older ArcGIS Pro releases lack the public sharing property.
    sd = os.path.join(out_folder, service_name + ".sd")
    _progress("Staging " + sd)
    staged = os.path.join(work, service_name + ".sd")
    arcpy.server.StageService(sddraft, staged)
    shutil.move(staged, sd)
    _msg("Staged %s (%s)." % (sd, P.REFERENCE if reference else P.COPY))
    return sd


# ---------------------------------------------------------------------------
# Data-quality report
# ---------------------------------------------------------------------------

def quality_report(osm_file, out_issues=None, out_report=None):
    """Report name, speed-limit, lane and one-way coverage, connectivity, crossing, turn restriction
    and one-way direction problems.

    Writes the issues as points (WGS 84) to out_issues and the report as
    Markdown to out_report when given. Returns the summary dict.
    """
    from . import quality as Q
    _check_outputs(out_issues, files=[out_report])
    _progress("Reading OSM ways and nodes")
    es, tags, barriers = Q.build_inputs(osm_file, log=_msg)
    if not es:
        raise arcpy.ExecuteError("No routable roads found in " + osm_file)
    _progress("Reading turn restrictions")
    relations = Q.read_restrictions(osm_file)
    _progress("Checking the roads")
    summary, issues = Q.analyze(es, tags, restrictions=relations, barriers=barriers)
    c = summary["coverage_pct"]
    _msg("Driving network: %.1f km. Named %.1f%%, Arabic name %.1f%%, English name %.1f%%, maxspeed %.1f%%, "
         "lanes %.1f%%, oneway tagged or implied %.1f%% (major roads %.1f%%)."
         % (summary["car_km"], c["named"], c["name_ar"], c["name_en"], c["maxspeed"], c["lanes"], c["oneway"],
            summary["major_oneway_tagged_pct"]))
    for mode, r in summary["connectivity"].items():
        _msg("%s: %.1f%% of edges in the main network, %d edges (%.1f km) outside it"
             % (mode.capitalize(), r["main_pct"], r["outside_edges"], r["outside_km"]))
        _msg("%s: largest-component filter would retain %d of %d edges, accounting for %d closed barrier nodes."
             % (mode.capitalize(), r["retained_edges"], r["edges"], r["closed_barrier_nodes"]))
    _msg("Driving dead ends: %d. Near misses: %d." % (summary["dead_ends"], summary["near_misses"]))
    x, r, t = summary["crossings"], summary["restrictions"], summary["trips"]
    _msg("Roads crossing on the same level without a shared node: %d between driving roads, %d others."
         % (x["car"], x["other"]))
    _msg("Turn restrictions: %d (%d via a node, %d via a way): %d structurally valid, %d invalid, %d outside."
         % (r["total"], r["via_node"], r["via_way"], r["valid"], r["invalid"], r["outside"]))
    _msg("Predicted turn features before ArcGIS linking: %d before filtering, %d with the largest-component "
         "filter. Audit by mode before filtering: %s."
         % (r["generated_turns"], r["retained_turns"], r["status_counts"]))
    _msg("Trips timed both ways: %d; %d take more than %g x longer one way (%d one-way roads to review)."
         % (t["pairs"], t["flagged"], t["ratio"], t["suspect_ways"]))
    _msg("Issues: " + ", ".join("%s %d" % kv for kv in sorted(summary["issue_counts"].items())))
    if out_report:
        text = Q.to_markdown(summary, "OSM data quality: " + os.path.basename(osm_file))
        open(out_report, "x").close()       # from here on the file is ours to remove
        with _undo_on_error(file=out_report), open(out_report, "w", encoding="utf-8") as f:
            f.write(text)
        _msg("Report written to " + out_report)
    if out_issues:
        with _undo_on_error(file=out_report):
            _write_features(out_issues, "POINT", [
                ("issue", "TEXT", 32, "Issue"), ("osm_id", "DOUBLE", None, "OSM id (way, or relation for restriction_invalid)"),
                ("highway", "TEXT", 32, "Highway class (restriction value for restriction_invalid)"),
                ("detail", "TEXT", 255, "Detail")], arcpy.SpatialReference(4326), (
                    (i["issue"], float(i["osm_id"]), i["highway"], i["detail"][:255], (i["lon"], i["lat"])) for i in issues),
                "SHAPE@XY")
        _msg("%d issues written to %s" % (len(issues), out_issues))
    return summary


# ---------------------------------------------------------------------------
# Historical traffic (hourly profiles per weekday, see traffic.py)
# ---------------------------------------------------------------------------

def has_traffic(gdb):
    """True if the geodatabase holds the traffic profiles table made by this toolbox."""
    return arcpy.Exists(os.path.join(gdb, T.TRAFFIC_PROFILES_TABLE))


def _owns_traffic(nd, roads):
    """True if the traffic tables of the geodatabase belong to this network.

    The tables have fixed names, so a second network in the same geodatabase
    must leave them alone. The join rows name their road feature class; an empty
    table (an update that failed halfway) leaves only the network's definition.
    """
    gdb = os.path.dirname(os.path.dirname(roads))
    join = os.path.join(gdb, T.TRAFFIC_JOIN_TABLE)
    if not has_traffic(gdb) or not arcpy.Exists(join):
        return False
    with arcpy.da.SearchCursor(join, ["EdgeFCID"]) as cur:
        for (fcid,) in cur:
            return fcid == _edge_fcid(roads)
    return bool(arcpy.Describe(nd).supportsHistoricalTrafficData)


def _traffic_tables(gdb, profiles, replace=True):
    """Create the profiles table (rows from traffic.profiles, one per weekday) and an empty join table.

    Field layout from Esri's "Historical traffic" help: SpeedFactor_HHMM slice
    fields, contiguous from first to last, and a join table with EdgeFCID,
    EdgeFID, EdgeFrmPos, EdgeToPos, a base travel time and PROFILE_1..7
    (Sunday..Saturday). Replaces existing tables. Returns their paths.
    """
    prof = os.path.join(gdb, T.TRAFFIC_PROFILES_TABLE)
    join = os.path.join(gdb, T.TRAFFIC_JOIN_TABLE)
    for t in (prof, join):
        if arcpy.Exists(t):
            if not replace:
                raise arcpy.ExecuteError("Table already exists: " + t)
            arcpy.management.Delete(t)

    _progress("Writing the traffic profiles")
    arcpy.management.CreateTable(gdb, T.TRAFFIC_PROFILES_TABLE)
    slice_fields = T.traffic_slice_fields()
    arcpy.management.AddFields(prof, [[f, "FLOAT"] for f in slice_fields] + [["ProfileName", "TEXT", "", 64]])
    with arcpy.da.InsertCursor(prof, slice_fields + ["ProfileName"]) as cur:
        for _, name, factors in profiles:   # profile k is the k-th row (ObjectID k)
            cur.insertRow([float(x) for x in factors] + [name[:64]])

    arcpy.management.CreateTable(gdb, T.TRAFFIC_JOIN_TABLE)
    arcpy.management.AddFields(join, [["EdgeFCID", "LONG"], ["EdgeFID", "LONG"], ["EdgeFrmPos", "DOUBLE"],
                                      ["EdgeToPos", "DOUBLE"], [T.TRAFFIC_BASE_FIELD, "DOUBLE"]]
                               + [[f, "SHORT"] for f in T.TRAFFIC_PROFILE_FIELDS])
    return prof, join


def _edge_fcid(roads):
    """The join table's EdgeFCID: the geodatabase ID (DSID) of the roads feature class.

    Esri: "Identifies the feature class that the street feature is stored in."
    BuildNetwork rejects other values ("Invalid EdgeFCID field value"). It is
    not the network source ID, though the two are equal in Esri's tutorial data.
    """
    return arcpy.Describe(roads).DSID


def _check_traffic_owner(gdb, roads):
    """A join in a shared workspace must not point to a different road source."""
    fcid = _edge_fcid(roads)
    with arcpy.da.SearchCursor(os.path.join(gdb, T.TRAFFIC_JOIN_TABLE), ["EdgeFCID"]) as cursor:
        if any(row[0] != fcid for row in cursor):
            raise arcpy.ExecuteError("Traffic join references another road source. Check the shared geodatabase.")


def _check_traffic_source(template, gdb, roads, sources):
    with open(template, encoding="utf-8-sig") as f:
        try:
            _, linked = T.upgrade_sources(f.read(), [_plain(source) for source in sources])
        except ValueError as exc:
            raise arcpy.ExecuteError(str(exc)) from exc
    if not linked or not has_traffic(gdb) or not arcpy.Exists(os.path.join(gdb, T.TRAFFIC_JOIN_TABLE)):
        raise arcpy.ExecuteError("Traffic tables do not match this network. Check the shared geodatabase before refresh.")
    _check_traffic_owner(gdb, roads)


def _fill_traffic_join(nd, roads):
    """(Re)write the join table rows: one per allowed direction on non-ferry roads.

    Ferries keep their crossing times. Other driving edges get the profile for each weekday
    (traffic.week_ids) and, as base speed, the km/h that gives its free-flow
    DriveTime over its length (a base travel time field is ignored by Pro 3.8:
    the evaluator then uses the fallback everywhere). Rows are deleted with a cursor, since a table that participates in a
    network dataset cannot be deleted (ERROR 001919).
    """
    from . import traffic as TR
    gdb = os.path.dirname(os.path.dirname(roads))
    join = os.path.join(gdb, T.TRAFFIC_JOIN_TABLE)
    fcid = _edge_fcid(roads)
    week = list(TR.week_ids())
    fields = ["EdgeFCID", "EdgeFID", "EdgeFrmPos", "EdgeToPos", T.TRAFFIC_BASE_FIELD] + list(T.TRAFFIC_PROFILE_FIELDS)
    _progress("Assigning the traffic profiles to drivable roads")
    n = 0
    with _editing(gdb):
        with arcpy.da.UpdateCursor(join, ["OID@"]) as cur:
            for _ in cur:
                cur.deleteRow()
        source_fields = ["OID@", "car_ok", "oneway", "car_min", "SHAPE@", "highway"]
        names = {f.name.lower() for f in arcpy.ListFields(roads)}
        if {"ft_delay", "tf_delay"} <= names:
            source_fields.extend(["ft_delay", "tf_delay"])
        with arcpy.da.SearchCursor(roads, source_fields) as src, \
                arcpy.da.InsertCursor(join, fields) as cur:
            for oid, ok, ow, minutes, shape, highway, *delays in src:
                if ok != 1 or not minutes or not shape or highway == "ferry":
                    continue
                # the evaluator divides the Length attribute by this speed, so use the same length: free flow then
                # equals DriveTime. Length is on the ellipsoid; SHAPE@LENGTH is not (0.611 of it in Web Mercator at 52 N).
                meters = shape.getLength("PRESERVE_SHAPE", "METERS")
                if not meters:
                    continue
                for direction, start, end, delay in (("FT", 0.0, 1.0, delays[0] if delays else 0),
                                                      ("TF", 1.0, 0.0, delays[1] if delays else 0)):
                    if ow in (direction, "B"):
                        kph = meters * 0.06 / (minutes + (delay or 0) / 60.0)
                        cur.insertRow([fcid, oid, start, end, kph] + week)
                        n += 1
    _msg("Traffic: %d edge directions use the daily profiles (EdgeFCID %d)" % (n, fcid))
    return n


def _points(layer, label):
    """([(OID, x, y), ...], WKT of the coordinate system) of a point layer, honouring its selection."""
    sr = arcpy.Describe(layer).spatialReference
    if not sr or sr.name == "Unknown":
        raise arcpy.ExecuteError("%s have no coordinate system." % label)
    with arcpy.da.SearchCursor(layer, ["OID@", "SHAPE@XY"]) as cur:
        rows = [(oid, xy) for oid, xy in cur]
    points = [(oid, xy[0], xy[1]) for oid, xy in rows if xy and None not in xy]
    if len(points) < len(rows):
        arcpy.AddWarning("%s: %d without a location left out." % (label, len(rows) - len(points)))
    if not points:
        raise arcpy.ExecuteError("%s have no points." % label)
    return points, sr.exportToString()


def solve_od_matrix(nd, origins, destinations, out_table, mode=od_matrix.DEFAULT_MODE,
                    workers=od_matrix.DEFAULT_WORKERS, cutoff=None, destination_count=None):
    """Write the exact cost of every origin-destination pair to a table. Returns the number of pairs."""
    _check_na()
    try:
        _check_outputs(out_table, table=True)
        network = arcpy.Describe(nd).catalogPath
        if mode not in arcpy.nax.GetTravelModes(network):
            raise arcpy.ExecuteError("The network has no travel mode named %s." % mode)
        start, start_sr = _points(origins, "Origins")
        end, end_sr = _points(destinations, "Destinations")
        count = od_matrix.worker_count(workers, len(start))
        job = {"network": network, "mode": mode, "origins": start, "origins_sr": start_sr, "destinations": end,
               "destinations_sr": end_sr, "cutoff": cutoff, "destination_count": destination_count}
        _progress("Solving %d x %d pairs in %d processes" % (len(start), len(end), count))
        t = time.time()
        # By default a cancel ends a tool at the current line and the processes would go on. See
        # https://doc.esri.com/en/arcgis-pro/latest/arcpy/geoprocessing_and_python/understanding-cancellation-behavior-in-script-tools.html
        auto_cancel, arcpy.env.autoCancelling = arcpy.env.autoCancelling, False
        try:
            parts, notes = od_matrix.run_parts(job, count, lambda: arcpy.env.isCancelled)
        except RuntimeError as ex:
            raise arcpy.ExecuteError(str(ex)) from None
        finally:
            arcpy.env.autoCancelling = auto_cancel
        for note in notes[:20]:
            arcpy.AddWarning(note)
        if len(notes) > 20:
            arcpy.AddWarning("%d more solver messages." % (len(notes) - 20))
        table = od_matrix.merge(parts, start)
        if not len(table):
            raise arcpy.ExecuteError("No origin reaches a destination.")
        _msg("%d of %d pairs solved (%.1f s)" % (len(table), len(start) * len(end), time.time() - t))
        arcpy.da.NumPyArrayToTable(table, out_table)
        _msg("Table written to " + out_table)
        return len(table)
    finally:
        arcpy.CheckInExtension("Network")
