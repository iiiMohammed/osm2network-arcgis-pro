# -*- coding: utf-8 -*-
"""OSM2Network: OpenStreetMap to Network Dataset for ArcGIS Pro.

Python toolbox. Add it to a Pro project from the Catalog pane
(Toolboxes > Add Toolbox) and run the tools from the Geoprocessing pane.
"""
import datetime
import importlib
import os
import sys

import arcpy

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import osm2network  # noqa: E402
from osm2network import publishing as pub, service_checks  # noqa: E402
from osm2network import confidence, fieldmap, gaps, meets, merge, obstacles, osmwrite, parcels, pathmatch, shift  # noqa: E402
from osm2network import arcgis_ops, edges, lines, od_matrix, parking, quality, routing_services, rules, stations  # noqa: E402
from osm2network import changes, edits, gps, routewatch, snapshot, template, traffic  # noqa: E402

# Pick up code edits without restarting Pro (Refresh the toolbox in Catalog).
for _m in (rules, edges, fieldmap, osmwrite, confidence, gaps, meets, obstacles, parcels, pathmatch, shift, merge, quality,
           stations, parking, lines, gps, traffic, template, routing_services, pub, service_checks, od_matrix, routewatch,
           changes, edits, snapshot, arcgis_ops):
    importlib.reload(_m)


def _param(name, label, datatype, direction="Input", required=True, category=None, derived=False):
    ptype = "Derived" if derived else ("Required" if required else "Optional")
    return arcpy.Parameter(name=name, displayName=label, datatype=datatype,
                           parameterType=ptype, direction=direction, category=category)


def _announce(output, *path):
    """Name a derived output before the run. In ModelBuilder the next tool is not ready, and is skipped, without it."""
    output.value = os.path.join(*path) if all(path) else None


def _refuse_existing(*outputs, files=(), **rules):
    """An error in the validation, because ArcGIS Pro deletes an existing output before a tool runs."""
    problems = arcgis_ops.output_problems([p.valueAsText for p in outputs], [p.valueAsText for p in files],
                                          validating=True, **rules)
    for p in (*outputs, *files):
        if p.valueAsText in problems:
            p.setErrorMessage(problems[p.valueAsText])


def _osm_file_param(label="Input OSM File"):
    p = _param("in_osm_file", label, "DEFile")
    p.filter.list = ["pbf", "osm"]
    return p


def _keep_connected_param():
    p = _param("keep_connected", "Keep Only the Largest Connected Network", "GPBoolean", required=False)
    p.value = True
    return p


def _speed_profile_param():
    p = _param("speed_profile", "Car Speed Profile", "GPString", required=False)
    p.filter.type = "ValueList"
    p.filter.list = sorted(rules.SPEED_PROFILES)
    p.value = rules.DEFAULT_PROFILE
    return p


def _urban_density_param():
    p = _param("urban_density", "Slow Untagged Roads in Urban Areas", "GPBoolean", required=False)
    p.value = rules.URBAN_DENSITY_DEFAULT
    return p


def _levels_param():
    p = _param("use_levels", "Use Endpoint Levels", "GPBoolean", required=False)
    p.value = True
    return p


def _traffic_param():
    p = _param("traffic_profiles", "Traffic Profiles (CSV)", "DEFile", required=False)
    p.filter.list = ["csv"]
    return p


def _traffic_value(p):
    return p.valueAsText or None


def _driving_side_param():
    p = _param("driving_side", "Driving Side", "GPString", required=False)
    p.filter.type = "ValueList"
    p.filter.list = list(template.DRIVING_SIDES)
    p.value = "Right"
    return p


def _time_zone_param():
    p = _param("time_zone", "Time Zone", "GPString", required=False)
    p.filter.type = "ValueList"
    p.filter.list = arcgis_ops.windows_time_zones()
    p.value = arcgis_ops.DEFAULT_TIME_ZONE
    return p


def _station_types_param():
    p = _param("station_types", "Station Types", "GPString", required=False)
    p.multiValue = True
    p.filter.type = "ValueList"
    p.filter.list = list(stations.TYPES)
    p.values = list(stations.TYPES)
    return p


class Toolbox(object):
    def __init__(self):
        self.label = "OSM2Network"
        self.alias = "osm2network"
        self.description = ("Build ArcGIS Pro network datasets with Driving, Walking and "
                            "Cycling travel modes from OpenStreetMap data. Version %s."
                            % osm2network.__version__)
        self.tools = [CreateOSMNetworkDataset, UpdateOSMNetworkDataset, CheckOSMNetwork, SaveTestRoutes,
                      CompareTestRoutes, CheckOSMDataQuality,
                      MergeStreetsWithOSM, ImportOSMStations, ImportOSMTransitLines, OrderStopsAlongLines,
                      FindNearestStations, ImportParking, DriveParkAndWalk,
                      CheckStreetsWithGPSTracks, ApplyGPSRepairs,
                      DownloadOSMExtract, ImportOSMRoads, AddOSMAttributeIndexes,
                      BuildOSMNetworkDataset, PublishOSMRoutingServices, SolveODCostMatrix]


class ImportParking(object):
    def __init__(self):
        self.label = "Import Parking"
        self.description = ("Writes the parking places of an OSM file and of your own layer as points that a car can "
                            "reach and leave on foot. Use them with Drive, Park and Walk.")
        self.category = "Parking"
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        out = _param("out_parking", "Output Parking", "DEFeatureClass", direction="Output")
        own = _param("in_parking", "Your Parking Layer (optional)", "GPFeatureLayer", required=False)
        own.filter.list = ["Point", "Multipoint", "Polyline", "Polygon"]
        name = _param("name_field", "Name Field", "Field", required=False)
        spaces = _param("capacity_field", "Parking Spaces Field", "Field", required=False)
        for field in (name, spaces):
            field.parameterDependencies = [own.name]
        spaces.filter.list = ["Short", "Long", "Float", "Double", "Text"]
        return [osm, out, own, name, spaces]

    def updateMessages(self, parameters):
        _refuse_existing(parameters[1])

    def execute(self, parameters, messages):
        arcgis_ops.import_parking(*[p.valueAsText for p in parameters])


class DriveParkAndWalk(object):
    def __init__(self):
        self.label = "Drive, Park and Walk"
        self.description = ("Finds for each trip the parking place with the shortest drive and walk together, and "
                            "saves both routes.")
        self.category = "Parking"
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        origins = _param("in_origins", "Input Origins", "GPFeatureLayer")
        destinations = _param("in_destinations", "Input Destinations", "GPFeatureLayer")
        places = _param("in_parking", "Input Parking", "GPFeatureLayer")
        for p in (origins, destinations, places):
            p.filter.list = ["Point"]
        out = _param("out_routes", "Output Routes", "DEFeatureClass", direction="Output")
        walk = _param("max_walk", "Longest Walk (minutes)", "GPDouble", required=False)
        walk.value = 10
        n = _param("parking_count", "Parking Places per Trip", "GPLong", required=False)
        n.filter.type = "Range"
        n.filter.list = [1, 20]
        n.value = 1
        return [nd, origins, destinations, places, out, walk, n]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateMessages(self, parameters):
        _refuse_existing(parameters[4])
        walk = parameters[5]
        if walk.value is not None and walk.value <= 0:
            walk.setErrorMessage("Enter a number above 0.")

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.park_and_walk(*[v.valueAsText for v in p[:5]], float(p[5].value or 10), int(p[6].value or 1))


def _new_street_class_param():
    p = _param("street_class", "Class of Missing Streets", "GPString", required=False)
    p.filter.type = "ValueList"
    p.filter.list = sorted(rules.OSRM_SPEEDS)
    p.value = "residential"
    return p


def _repaired_osm_param(required):
    p = _param("out_osm_file", "Output Repaired OSM File", "DEFile", direction="Output", required=required)
    p.filter.list = ["pbf", "osm"]
    return p


def _check_osm_copy(source, target):
    """Say on the output file why it cannot be a copy of the input file."""
    a, b = source.valueAsText, target.valueAsText
    if a and b:
        if osmwrite.same_file(a, b):
            target.setErrorMessage("Choose another file. The input file is never changed.")
        elif a.lower().endswith(".pbf") != b.lower().endswith(".pbf"):
            target.setErrorMessage("Use the type of the input file: .osm.pbf or .osm.")


class CheckStreetsWithGPSTracks(object):
    def __init__(self):
        self.label = "Check Streets With GPS Tracks"
        self.description = ("Compares the streets of an OSM file with recorded drives: your own GPX files or "
                            "point layer, or the image positions of Mapillary with your own access token. "
                            "Shows which streets drives confirm, proposes repairs, and repairs a copy of the file if you "
                            "turn that on.")
        self.category = "GPS Tracks"
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        gpx = _param("in_gpx", "Your GPS Tracks (GPX)", "DEFile", required=False)
        gpx.multiValue = True
        gpx.filter.list = ["gpx"]
        points = _param("in_points", "Your Track Points (optional)", "GPFeatureLayer", required=False)
        points.filter.list = ["Point"]
        when = _param("time_field", "Time Field", "Field", required=False)
        trip = _param("trip_field", "Trip Field (optional)", "Field", required=False)
        vehicle = _param("vehicle_field", "Vehicle or Driver Field (optional)", "Field", required=False)
        for field in (when, trip, vehicle):
            field.parameterDependencies = [points.name]
        token = _param("mapillary_token", "Mapillary Access Token (optional)", "GPStringHidden", required=False)
        extent = _param("mapillary_extent", "Mapillary Extent (optional)", "GPExtent", required=False)
        since = _param("oldest_date", "Oldest Track Date", "GPDate", required=False)
        since.value = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(730)
        least = _param("min_drives", "Fewest Drives for a Repair", "GPLong", required=False)
        least.filter.type = "Range"
        least.filter.list = [2, 5]
        least.value = 2
        streets = _param("out_streets", "Output Driven Streets (optional)", "DEFeatureClass", direction="Output",
                         required=False)
        repairs = _param("out_repairs", "Output Proposed Repairs (optional)", "DEFeatureClass", direction="Output",
                         required=False)
        repair = _param("repair_streets", "Repair the Streets", "GPBoolean", required=False)
        repair.value = False
        out = _repaired_osm_param(False)
        cls = _new_street_class_param()
        out.enabled = cls.enabled = False
        return [osm, gpx, points, when, trip, vehicle, token, extent, since, least, streets, repairs, repair, out, cls]

    def updateParameters(self, parameters):
        p = {q.name: q for q in parameters}
        for name in ("time_field", "trip_field", "vehicle_field"):
            p[name].enabled = bool(p["in_points"].value)
        p["mapillary_extent"].enabled = bool(p["mapillary_token"].value)
        p["street_class"].enabled = bool(p["repair_streets"].value)
        # keep a file that is still set within reach: ArcGIS Pro would delete it also when it is not used
        p["out_osm_file"].enabled = p["street_class"].enabled or bool(p["out_osm_file"].value)

    def updateMessages(self, parameters):
        p = {q.name: q for q in parameters}
        own = p["in_gpx"].value or p["in_points"].value
        _refuse_existing(p["out_streets"], p["out_repairs"], files=[p["out_osm_file"]])
        if p["in_osm_file"].value and not own and not p["mapillary_token"].value:
            p["in_gpx"].setErrorMessage("Give your own GPS tracks, a Mapillary access token, or both.")
        if p["in_points"].value and not p["time_field"].value:
            p["time_field"].setErrorMessage("Choose the field with the date and time of the points.")
        if p["repair_streets"].value:
            if not p["out_osm_file"].value:
                p["out_osm_file"].setErrorMessage("Choose the file for the repaired copy, or turn off Repair the Streets.")
            _check_osm_copy(p["in_osm_file"], p["out_osm_file"])
            if not own and p["mapillary_token"].value:
                p["repair_streets"].setWarningMessage(
                    "Repairs need your own GPS tracks. Proposals that rest on Mapillary only are listed for "
                    "correction in OpenStreetMap.")

    def execute(self, parameters, messages):
        p = {q.name: q for q in parameters}
        box, extent, token = None, p["mapillary_extent"].value, (p["mapillary_token"].valueAsText or "").strip()
        if token and extent:
            if extent.spatialReference and extent.spatialReference.name not in ("", "Unknown"):
                extent = extent.projectAs(arcpy.SpatialReference(4326))
            box = (extent.XMin, extent.YMin, extent.XMax, extent.YMax)
        points = None
        if p["in_points"].value:
            points = (p["in_points"].value,) + tuple(
                p[name].valueAsText or None for name in ("time_field", "trip_field", "vehicle_field"))
            if not points[1]:
                raise arcpy.ExecuteError("Choose the field with the date and time of the track points.")
        arcgis_ops.check_with_gps(
            p["in_osm_file"].valueAsText, [str(f) for f in p["in_gpx"].values or []], token or None, box,
            p["oldest_date"].value, p["out_streets"].valueAsText, p["out_repairs"].valueAsText,
            p["out_osm_file"].valueAsText if p["repair_streets"].value else None,
            p["street_class"].valueAsText or "residential", points, p["min_drives"].value or 2)


class ApplyGPSRepairs(object):
    def __init__(self):
        self.label = "Apply GPS Repairs"
        self.description = ("Writes a copy of an OSM file with the proposed repairs that you accept. Select or filter "
                            "the proposals of Check Streets With GPS Tracks first.")
        self.category = "GPS Tracks"
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        repairs = _param("in_repairs", "Proposed Repairs", "GPFeatureLayer")
        repairs.filter.list = ["Polyline"]
        out = _repaired_osm_param(True)
        cls = _new_street_class_param()
        return [osm, repairs, out, cls]

    def updateMessages(self, parameters):
        _refuse_existing(files=parameters[2:3])
        _check_osm_copy(parameters[0], parameters[2])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.apply_gps_repairs(p[0].valueAsText, p[1].value, p[2].valueAsText, p[3].valueAsText or "residential")


class DownloadOSMExtract(object):
    def __init__(self):
        self.label = "1. Download OSM Extract"
        self.description = ("Downloads an OpenStreetMap extract (.osm.pbf) from a URL, "
                            "for example a country or region file from Geofabrik.")
        self.category = "Step by step"
        self.canRunInBackground = True

    def getParameterInfo(self):
        url = _param("url", "Extract URL", "GPString")
        url.value = "https://download.geofabrik.de/europe/monaco-latest.osm.pbf"
        out = _param("out_file", "Output OSM File", "DEFile", direction="Output")
        out.filter.list = ["pbf", "osm"]
        return [url, out]

    def updateMessages(self, parameters):
        _refuse_existing(files=parameters[1:2])

    def execute(self, parameters, messages):
        arcgis_ops.download_extract(parameters[0].valueAsText, parameters[1].valueAsText)


class ImportOSMRoads(object):
    def __init__(self):
        self.label = "2. Import OSM Roads"
        self.description = ("Reads an OpenStreetMap file (.osm.pbf or .osm), keeps the ways that "
                            "cars, pedestrians or bicycles can use, splits them at every "
                            "intersection, and writes a road feature class with access, "
                            "direction and travel-time fields. No extra software is needed.")
        self.category = "Step by step"
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        gdb = _param("out_gdb", "Output Geodatabase", "DEWorkspace")
        gdb.filter.list = ["Local Database", "Remote Database"]
        fds = _param("feature_dataset", "Feature Dataset Name", "GPString")
        fds.value = arcgis_ops.DEFAULT_FDS
        sr = _param("spatial_reference", "Coordinate System", "GPSpatialReference", required=False)
        ow = _param("overwrite", "Overwrite Existing Feature Dataset", "GPBoolean", required=False)
        ow.value = False
        kc = _keep_connected_param()
        out = _param("out_roads", "Output Roads", "DEFeatureClass", direction="Output", derived=True)
        sp = _speed_profile_param()
        ud = _urban_density_param()
        return [osm, gdb, fds, sr, ow, kc, out, sp, ud]

    def updateParameters(self, parameters):
        _announce(parameters[6], parameters[1].valueAsText, parameters[2].valueAsText, arcgis_ops.DEFAULT_ROADS)

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.check_unsaved_edits()
        p[6].value = arcgis_ops.import_osm(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText,
                                           arcgis_ops.DEFAULT_ROADS, p[3].value, bool(p[4].value),
                                           bool(p[5].value), p[7].valueAsText or rules.DEFAULT_PROFILE,
                                           bool(p[8].value))


class AddOSMAttributeIndexes(object):
    def __init__(self):
        self.label = "3. Add OSM Attribute Indexes"
        self.description = ("Adds attribute indexes to the fields that the network reads "
                            "(highway, direction and access), which speeds up the build.")
        self.category = "Step by step"
        self.canRunInBackground = True

    def getParameterInfo(self):
        roads = _param("in_roads", "Input Roads", "DEFeatureClass")
        roads.filter.list = ["Polyline"]
        out = _param("out_roads", "Updated Roads", "DEFeatureClass", direction="Output", derived=True)
        return [roads, out]

    def updateParameters(self, parameters):
        _announce(parameters[1], parameters[0].valueAsText)

    def execute(self, parameters, messages):
        arcgis_ops.check_unsaved_edits()
        parameters[1].value = arcgis_ops.add_indexes(parameters[0].valueAsText)


class BuildOSMNetworkDataset(object):
    def __init__(self):
        self.label = "4. Build OSM Network Dataset"
        self.description = ("Creates and builds a network dataset on the imported roads with "
                            "DriveTime, WalkTime and BikeTime costs, one-way and access "
                            "restrictions, and the Driving, Walking and Cycling travel modes. "
                            "Requires the Network Analyst extension.")
        self.category = "Step by step"
        self.canRunInBackground = True

    def getParameterInfo(self):
        roads = _param("in_roads", "Input Roads", "DEFeatureClass")
        roads.filter.list = ["Polyline"]
        name = _param("network_name", "Network Dataset Name", "GPString")
        name.value = arcgis_ops.DEFAULT_NETWORK
        tmpl = _param("out_template", "Save Template As (optional)", "DEFile",
                      direction="Output", required=False)
        tmpl.filter.list = ["xml"]
        tz = _time_zone_param()
        out = _param("out_network", "Output Network Dataset", "DENetworkDataset", direction="Output", derived=True)
        tr = _traffic_param()
        ds = _driving_side_param()
        levels = _levels_param()
        return [roads, name, tmpl, tz, out, tr, ds, levels]

    def updateParameters(self, parameters):
        _announce(parameters[4], os.path.dirname(parameters[0].valueAsText or ""), parameters[1].valueAsText)

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateMessages(self, parameters):
        _refuse_existing(files=parameters[2:3])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.check_unsaved_edits()
        p[4].value = arcgis_ops.create_network(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText,
                                               p[3].valueAsText or None, _traffic_value(p[5]),
                                               p[6].valueAsText or "Right", p[7].value is not False)


class CreateOSMNetworkDataset(object):
    def __init__(self):
        self.label = "Create OSM Network Dataset"
        self.description = ("Creates a ready-to-use network dataset with Driving, Walking and "
                            "Cycling travel modes from an OpenStreetMap file. Runs Import OSM "
                            "Roads, Add OSM Attribute Indexes and Build OSM Network Dataset "
                            "in one go.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        gdb = _param("out_gdb", "Output Geodatabase", "DEWorkspace")
        gdb.filter.list = ["Local Database", "Remote Database"]
        fds = _param("feature_dataset", "Feature Dataset Name", "GPString")
        fds.value = arcgis_ops.DEFAULT_FDS
        name = _param("network_name", "Network Dataset Name", "GPString")
        name.value = arcgis_ops.DEFAULT_NETWORK
        sr = _param("spatial_reference", "Coordinate System", "GPSpatialReference", required=False)
        ow = _param("overwrite", "Overwrite Existing Feature Dataset", "GPBoolean", required=False)
        ow.value = False
        kc = _keep_connected_param()
        tz = _time_zone_param()
        out = _param("out_network", "Output Network Dataset", "DENetworkDataset", direction="Output", derived=True)
        sp = _speed_profile_param()
        tr = _traffic_param()
        ds = _driving_side_param()
        levels = _levels_param()
        ud = _urban_density_param()
        return [osm, gdb, fds, name, sr, ow, kc, tz, out, sp, tr, ds, ud, levels]

    def updateParameters(self, parameters):
        _announce(parameters[8], *(p.valueAsText for p in parameters[1:4]))

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.check_unsaved_edits()
        p[8].value = arcgis_ops.complete(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText,
                                         p[3].valueAsText, p[4].value, bool(p[5].value), bool(p[6].value),
                                         p[7].valueAsText or None, p[9].valueAsText or rules.DEFAULT_PROFILE,
                                         _traffic_value(p[10]), p[11].valueAsText or "Right", bool(p[12].value),
                                         p[13].value is not False)


class UpdateOSMNetworkDataset(object):
    def __init__(self):
        self.label = "Update OSM Network Dataset"
        self.description = ("Refreshes roads from OpenStreetMap, upgrades the current network or "
                            "creates an upgraded copy. Preview an upgrade to review changes and "
                            "blockers in the messages without writing data.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Network Dataset to Update", "DENetworkDataset")
        osm = _osm_file_param("New OSM File")
        kc = _keep_connected_param()
        out = _param("out_network", "Updated Network Dataset", "DENetworkDataset", direction="Output", derived=True)
        sp = _speed_profile_param()
        ud = _urban_density_param()
        um = _param("update_method", "Enterprise Geodatabase Update Method", "GPString", required=False)
        um.filter.type = "ValueList"
        um.filter.list = [arcgis_ops.UPDATE_REBUILD, arcgis_ops.UPDATE_IN_PLACE]
        um.value = arcgis_ops.UPDATE_REBUILD
        action = _param("update_action", "Update Action", "GPString", required=False)
        action.filter.type = "ValueList"
        action.filter.list = [arcgis_ops.ACTION_REFRESH, arcgis_ops.ACTION_UPGRADE, arcgis_ops.ACTION_COPY]
        action.value = arcgis_ops.ACTION_REFRESH
        preview = _param("preview_upgrade", "Preview Upgrade", "GPBoolean", required=False)
        preview.value = False
        target = _param("target_gdb", "Target Geodatabase", "DEWorkspace", required=False)
        target.filter.list = ["Local Database", "Remote Database"]
        backup = _param("backup_folder", "Backup Folder", "DEFolder", required=False)
        preview.enabled = target.enabled = backup.enabled = False
        return [nd, osm, kc, out, sp, ud, um, action, preview, target, backup]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateParameters(self, parameters):
        method, action, preview, target, backup = parameters[6:]
        choice = action.valueAsText or arcgis_ops.ACTION_REFRESH
        method.enabled = choice == arcgis_ops.ACTION_REFRESH
        # Keep a checked preview visible when switching back to Refresh. Never silently enable writes.
        preview.enabled = choice != arcgis_ops.ACTION_REFRESH or bool(preview.value)
        target.enabled = choice == arcgis_ops.ACTION_COPY
        backup.enabled = choice == arcgis_ops.ACTION_UPGRADE and not preview.value
        path = [parameters[0].valueAsText or ""]
        if choice == arcgis_ops.ACTION_COPY:        # the same names in the target, without an enterprise owner
            dataset, network = os.path.split(path[0])
            path = [target.valueAsText, *(os.path.basename(name).split(".")[-1] for name in (dataset, network))]
        _announce(parameters[3], *([None] if preview.value else path))

    def updateMessages(self, parameters):
        action, preview, target, backup = parameters[7:]
        choice = action.valueAsText or arcgis_ops.ACTION_REFRESH
        nd = parameters[0]
        if nd.valueAsText and not nd.isInputValueDerived():        # in a model an earlier tool can still make it
            missing = arcgis_ops.missing_network(nd.valueAsText)
            if missing:
                nd.setErrorMessage(missing)
        if preview.value:
            if choice == arcgis_ops.ACTION_REFRESH:
                preview.setErrorMessage("Choose an upgrade action to preview, or clear Preview Upgrade to refresh the network.")
        elif choice == arcgis_ops.ACTION_COPY and not target.valueAsText:
            target.setErrorMessage("Select an empty file geodatabase or a dedicated enterprise geodatabase for the copy.")
        elif choice == arcgis_ops.ACTION_UPGRADE and not backup.valueAsText:
            backup.setErrorMessage("Select an existing folder for the backup before upgrading the current network.")

    def execute(self, parameters, messages):
        p = parameters
        action = p[7].valueAsText or arcgis_ops.ACTION_REFRESH
        preview = bool(p[8].value)
        method = p[6].valueAsText if action == arcgis_ops.ACTION_REFRESH else None
        target = p[9].valueAsText if action == arcgis_ops.ACTION_COPY else None
        backup = p[10].valueAsText if action == arcgis_ops.ACTION_UPGRADE and not preview else None
        if not preview:
            arcgis_ops.check_unsaved_edits()
        result = arcgis_ops.update_network(
            p[0].valueAsText, p[1].valueAsText, bool(p[2].value),
            p[4].valueAsText or rules.DEFAULT_PROFILE, bool(p[5].value),
            method=method or arcgis_ops.UPDATE_REBUILD, action=action, preview_upgrade=preview,
            target_gdb=target or None, backup_folder=backup or None)
        if result is not None:
            p[3].value = result


class CheckOSMNetwork(object):
    def __init__(self):
        self.label = "Check OSM Network"
        self.description = ("Solves random routes with each travel mode and reports how many "
                            "succeed. Optionally saves the routes so you can see them on a map.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        n = _param("pairs", "Routes per Travel Mode", "GPLong")
        n.value = 50
        n.filter.type = "Range"
        n.filter.list = [1, 10000]
        seed = _param("seed", "Random Seed", "GPLong", required=False)
        seed.value = 42
        out = _param("out_routes", "Output Routes (optional)", "DEFeatureClass",
                     direction="Output", required=False)
        return [nd, n, seed, out]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateMessages(self, parameters):
        _refuse_existing(parameters[3])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.check_network(p[0].valueAsText, int(p[1].value),
                                 int(p[2].value) if p[2].value is not None else 42,
                                 p[3].valueAsText)


class SaveTestRoutes(object):
    def __init__(self):
        self.label = "Save Test Routes"
        self.description = ("Solves a fixed set of trips, your own or random ones, and saves their routes. Run it before "
                            "you update a network, then run Compare Test Routes after it.")
        self.category = "Test routes"
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        out = _param("out_routes", "Output Test Routes", "DEFeatureClass", direction="Output")
        trips = _param("in_trips", "Your Trips (optional)", "GPFeatureLayer", required=False)
        trips.filter.list = ["Polyline"]
        name = _param("name_field", "Trip Name Field", "Field", required=False)
        name.parameterDependencies = [trips.name]
        modes = _param("travel_modes", "Travel Modes", "GPString", required=False)
        modes.multiValue = True
        modes.filter.type = "ValueList"
        modes.filter.list = ["Driving", "Walking", "Cycling"]
        modes.values = ["Driving"]
        count = _param("trip_count", "Random Trips per Travel Mode", "GPLong", required=False)
        count.filter.type = "Range"
        count.filter.list = [1, 2000]
        count.value = 200
        seed = _param("seed", "Random Seed", "GPLong", required=False)
        seed.value = 1
        return [nd, out, trips, name, modes, count, seed]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateParameters(self, parameters):
        for p in parameters[5:]:
            p.enabled = not parameters[2].value

    def updateMessages(self, parameters):
        _refuse_existing(parameters[1], geodatabase_only=True)

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.save_test_routes(p[0].valueAsText, p[1].valueAsText, p[2].value, p[3].valueAsText,
                                    p[4].values or ["Driving"], int(p[5].value or 200),
                                    int(p[6].value) if p[6].value is not None else 1)


class CompareTestRoutes(object):
    def __init__(self):
        self.label = "Compare Test Routes"
        self.description = ("Solves saved test routes again after a network was updated and shows which trips broke, "
                            "became slower or faster or take another way, and where.")
        self.category = "Test routes"
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        saved = _param("in_routes", "Input Test Routes", "GPFeatureLayer")
        saved.filter.list = ["Polyline"]
        out = _param("out_changes", "Output Changes", "DEFeatureClass", direction="Output")
        places = _param("out_places", "Output Places (optional)", "DEFeatureClass", direction="Output", required=False)
        percent = _param("min_percent", "Smallest Change (%)", "GPDouble", required=False)
        percent.value = 10
        minutes = _param("min_minutes", "Smallest Change (minutes)", "GPDouble", required=False)
        minutes.value = 1
        check = _param("check_count", "Trips to Check", "GPLong", direction="Output", derived=True)
        broken = _param("broken_count", "Broken Trips", "GPLong", direction="Output", derived=True)
        return [nd, saved, out, places, percent, minutes, check, broken]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateMessages(self, parameters):
        _refuse_existing(*parameters[2:4], geodatabase_only=True)
        for p in parameters[4:6]:
            if p.value is not None and p.value <= 0:
                p.setErrorMessage("Enter a number above 0.")

    def execute(self, parameters, messages):
        p = parameters
        p[6].value, p[7].value = arcgis_ops.compare_test_routes(
            p[0].valueAsText, p[1].value, p[2].valueAsText, p[3].valueAsText, float(p[4].value or 10),
            float(p[5].value or 1))


class SolveODCostMatrix(object):
    def __init__(self):
        self.label = "Solve OD Cost Matrix in Parallel"
        self.description = ("Finds the exact travel time and distance from every origin to every "
                            "destination. Shares the origins between several processes to finish sooner.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        origins = _param("origins", "Origins", "GPFeatureLayer")
        destinations = _param("destinations", "Destinations", "GPFeatureLayer")
        for p in (origins, destinations):
            p.filter.list = ["Point"]
        out = _param("out_table", "Output Table", "DETable", direction="Output")
        mode = _param("travel_mode", "Travel Mode", "GPString", required=False)
        mode.value = od_matrix.DEFAULT_MODE
        workers = _param("processes", "Number of Processes", "GPLong", required=False)
        workers.value = od_matrix.DEFAULT_WORKERS
        workers.filter.type = "Range"
        workers.filter.list = [1, od_matrix.MAX_WORKERS]
        cutoff = _param("cutoff", "Cutoff", "GPDouble", required=False)
        nearest = _param("destination_count", "Number of Destinations to Find", "GPLong", required=False)
        return [nd, origins, destinations, out, mode, workers, cutoff, nearest]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateMessages(self, parameters):
        _refuse_existing(parameters[3], table=True)
        for p in parameters[6:8]:
            if p.value is not None and p.value <= 0:
                p.setErrorMessage("Enter a value above 0, or leave it empty.")

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.solve_od_matrix(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText, p[3].valueAsText,
                                   p[4].valueAsText or od_matrix.DEFAULT_MODE, p[5].value,
                                   p[6].value, p[7].value)


class PublishOSMRoutingServices(object):
    MODES = (pub.SUITE, pub.SD, pub.MAP, pub.CHECK)

    def __init__(self):
        self.label = "Publish OSM Routing Services"
        self.description = (
            "Preview or publish an independent routing service, write a service definition, "
            "configure Enterprise routing utility services, or check an existing standalone service.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset", required=False)
        mode = _param("publish_mode", "Publish As", "GPString")
        mode.filter.type = "ValueList"
        mode.filter.list = list(self.MODES)
        mode.value = self.MODES[0]
        folder = _param("out_folder", "Output Folder", "DEFolder")
        ent = "ArcGIS Enterprise"
        portal = _param("portal_url", "Portal URL", "GPString", required=False, category=ent)
        server = _param("server_url", "ArcGIS Server URL", "GPString", required=False, category=ent)
        user = _param("username", "Administrator or Publisher User Name", "GPString", required=False, category=ent)
        pwd = _param("password", "Password", "GPStringHidden", required=False, category=ent)
        ds_id = _param("datastore_id", "Folder or Database Data Store Item ID", "GPString", required=False, category=ent)
        ds_folder = _param("datastore_folder", "Data Store Folder", "DEFolder", required=False, category=ent)
        copy = _param("copy_data", "Copy the Geodatabase to the Data Store Folder", "GPBoolean",
                      required=False, category=ent)
        copy.value = False
        path = _param("network_path", "Network Dataset Path in the Data Store", "GPString",
                      required=False, category=ent)
        svc_folder = _param("service_folder", "Service Folder", "GPString", required=False, category=ent)
        svc_folder.value = "Routing"
        solvers = _param("solvers", "Solvers", "GPString", required=False, category=ent)
        solvers.multiValue = True
        solvers.filter.type = "ValueList"
        solvers.filter.list = list(routing_services.SOLVERS)
        solvers.values = list(routing_services.DEFAULT_SOLVERS)
        sd = "Standalone service or definition"
        name = _param("service_name", "Service Name", "GPString", required=False, category=sd)
        name.value = "OSM_Routing"
        out = _param("out_file", "Output File", "DEFile", direction="Output", derived=True)
        data = _param("data_mode", "Network Data", "GPString", required=False, category=sd)
        data.filter.type = "ValueList"
        data.filter.list = [pub.REFERENCE, pub.COPY]
        overwrite = _param("overwrite_service", "Overwrite Existing Service", "GPBoolean", required=False, category=sd)
        overwrite.value = False
        preview = _param("preview_publish", "Preview Publish", "GPBoolean", required=False)
        preview.value = False
        validate = _param("validate_services", "Validate Published Services", "GPBoolean", required=False)
        validate.value = False
        points = _param("validation_points", "Two WGS84 Stops (lon,lat lon,lat)", "GPString", required=False)
        config = _param("config_file", "Advanced Configuration (JSON)", "DEFile", required=False)
        config.filter.list = ["json"]
        return [nd, mode, folder, portal, server, user, pwd, ds_id, ds_folder, copy, path, svc_folder, solvers,
                name, out, data, overwrite, preview, validate, points, config]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateParameters(self, parameters):
        p = parameters
        mode = p[1].valueAsText
        database = ".sde/" in (p[0].valueAsText or "").lower().replace(chr(92), "/")
        p[0].enabled = mode != pub.CHECK
        for i in (3, 4, 5, 6, 11):
            p[i].enabled = mode != pub.SD
        for i in (7, 8, 9, 10, 12):
            p[i].enabled = mode == pub.SUITE and not (database and i in (8, 9))
        p[13].enabled = mode != pub.SUITE
        p[15].enabled = mode in (pub.SD, pub.MAP)
        if p[15].enabled and not p[15].altered:
            p[15].value = pub.COPY if mode == pub.SD else pub.REFERENCE
        p[16].enabled = mode == pub.MAP
        p[17].enabled = mode != pub.CHECK
        p[18].enabled = p[20].enabled = mode in (pub.SUITE, pub.MAP)
        p[19].enabled = mode == pub.CHECK or (p[18].enabled and bool(p[18].value))

    def updateMessages(self, parameters):
        p = parameters
        mode = p[1].valueAsText
        if mode != pub.CHECK and not p[0].valueAsText:
            p[0].setErrorMessage("Select a network dataset.")
        if mode == pub.SUITE:
            if p[9].enabled and p[9].value and not p[8].valueAsText:
                p[8].setErrorMessage("Set the data store folder to copy the geodatabase to.")
            if p[10].valueAsText and not p[10].valueAsText.startswith("/"):
                p[10].setErrorMessage("Start the relative path with /, for example /Khobar.gdb/OSM/OSM_ND.")
        if p[19].enabled:
            try:
                self._points(p[19].valueAsText)
            except ValueError:
                p[19].setErrorMessage("Enter two distinct reachable WGS84 stops as lon,lat lon,lat.")

    @staticmethod
    def _points(text):
        return service_checks.validate_points([tuple(map(float, pair.split(","))) for pair in (text or "").split()])

    def execute(self, parameters, messages):
        p = parameters
        mode = p[1].valueAsText
        suite = mode == pub.SUITE
        file_store = suite and ".sde/" not in (p[0].valueAsText or "").lower().replace(chr(92), "/")
        validate = mode in (pub.SUITE, pub.MAP) and bool(p[18].value)
        points = self._points(p[19].valueAsText) if validate or mode == pub.CHECK else None
        solvers = list(p[12].values or routing_services.DEFAULT_SOLVERS) if suite else None
        remote = mode != pub.SD
        try:
            p[14].value = arcgis_ops.publish_routing_services(
                p[0].valueAsText, p[2].valueAsText, p[4].valueAsText if remote else None,
                p[3].valueAsText if remote else None, p[5].valueAsText if remote else None,
                p[6].valueAsText if remote else None, p[7].valueAsText if suite else None,
                p[8].valueAsText if file_store else None, p[10].valueAsText if suite else None,
                (p[11].valueAsText or "Routing") if remote else None, solvers, file_store and bool(p[9].value),
                mode=mode, service_name=p[13].valueAsText or "OSM_Routing",
                data_mode=p[15].valueAsText if mode in (pub.MAP, pub.SD) else None,
                overwrite=mode == pub.MAP and bool(p[16].value), preview=mode != pub.CHECK and bool(p[17].value),
                validate=validate, validation_points=points,
                config_file=p[20].valueAsText if mode in (pub.SUITE, pub.MAP) else None)
        except (ValueError, routing_services.RestError) as exc:
            arcpy.AddError(str(exc))
            raise arcpy.ExecuteError(str(exc)) from None


class CheckOSMDataQuality(object):
    def __init__(self):
        self.label = "Check OSM Data Quality"
        self.description = ("Reports how complete the roads in an OSM file are before you build a network: "
                            "names in Arabic and English, speed limits, lanes and one-way tags per road class, "
                            "islands and one-way traps, dead ends, roads that stop just short of another road, "
                            "crossings without a shared node, broken turn restrictions and suspect one-way roads. "
                            "Optionally writes each problem as a point so you can fix it in OpenStreetMap.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        out = _param("out_issues", "Output Issue Points (optional)", "DEFeatureClass",
                     direction="Output", required=False)
        rep = _param("out_report", "Output Report (optional)", "DEFile", direction="Output", required=False)
        rep.filter.list = ["md", "txt"]
        return [osm, out, rep]

    def updateMessages(self, parameters):
        _refuse_existing(parameters[1], files=parameters[2:3])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.quality_report(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText)


class MergeStreetsWithOSM(object):
    NAMES = {"Use my names": "user", "Keep OSM names": "osm"}
    JOIN = {"Join where the network needs it": "needed", "Join all": "all", "Do not join": "none"}

    def __init__(self):
        self.label = "Merge Streets With OSM"
        self.description = ("Adds the streets of your own layer that OpenStreetMap does not have, and your street "
                            "names, to a copy of an OSM file. Streets that both have are not added twice. Use the "
                            "copy to create or update the network dataset.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        streets = _param("in_streets", "Your Streets", "GPFeatureLayer")
        streets.filter.list = ["Polyline"]
        out = _param("out_osm_file", "Output OSM File", "DEFile", direction="Output")
        out.filter.list = ["pbf", "osm"]
        fields = _param("field_map", "Field Mapping", "GPValueTable", required=False)
        fields.parameterDependencies = [streets.name]
        fields.columns = [["GPString", "OSM Key"], ["Field", "Your Field"]]
        fields.filters[0].type = "ValueList"
        fields.filters[0].list = list(fieldmap.KEYS)
        values = _param("value_map", "Value Mapping", "GPValueTable", required=False)
        values.columns = [["GPString", "OSM Key"], ["GPString", "Your Value"], ["GPString", "OSM Value"]]
        values.filters[0].type = values.filters[2].type = "ValueList"
        values.filters[0].list = list(fieldmap.CODED)
        values.filters[2].list = list(fieldmap.VALUES_LIST)
        cls = _param("default_class", "Class of Streets Without a Class", "GPString", required=False)
        cls.filter.type = "ValueList"
        cls.filter.list = list(fieldmap.CLASSES)
        cls.value = "residential"
        names = _param("street_names", "Street Names", "GPString", required=False)
        names.filter.type = "ValueList"
        names.filter.list = list(self.NAMES)
        names.value = "Use my names"
        new = _param("out_streets", "Output New Streets (optional)", "DEFeatureClass", direction="Output", required=False)
        review = _param("out_review", "Output Review Points (optional)", "DEFeatureClass", direction="Output",
                        required=False)
        join = _param("loose_ends", "Loose Ends up to 10 m From a Street", "GPString", required=False)
        join.filter.type = "ValueList"
        join.filter.list = list(self.JOIN)
        join.value = "Join where the network needs it"
        links = _param("out_links", "Output Links of Loose Ends (optional)", "DEFeatureClass", direction="Output",
                       required=False)
        land = _param("in_parcels", "Your Land Parcels (optional)", "GPFeatureLayer", required=False)
        land.filter.list = ["Polygon"]
        use = _param("parcel_use_field", "Land Use Field", "Field", required=False)
        use.parameterDependencies = [land.name]
        uses = _param("parcel_uses", "Land Use Mapping", "GPValueTable", required=False)
        uses.columns = [["GPString", "Your Value"], ["GPString", "Use"]]
        uses.filters[1].type = "ValueList"
        uses.filters[1].list = list(parcels.USES)
        move = _param("shift_streets", "Move Streets off Plots and Sidewalks", "GPBoolean", required=False)
        move.value = False
        walks = _param("in_sidewalks", "Your Sidewalks (optional)", "GPFeatureLayer", required=False)
        walks.filter.list = ["Polygon"]
        return [osm, streets, out, fields, values, cls, names, new, review, join, links, land, use, uses, move, walks]

    def updateParameters(self, parameters):
        land, use, uses = parameters[11:14]
        parameters[15].enabled = bool(parameters[14].value)
        if land.value and use.valueAsText and any(p.altered and not p.hasBeenValidated for p in (land, use)):
            try:
                got = arcgis_ops.suggest_parcel_uses(land.value, use.valueAsText)
                # a script sets the field and the table at once: keep its rows. In the dialog the table that is
                # there already belongs to the field before this one
                mine = {} if uses.hasBeenValidated else {str(v): u for v, u in uses.values or []}
                uses.values = [[v, mine.pop(v, u)] for v, u in got] + [[v, u] for v, u in mine.items()]
            except (RuntimeError, OSError):
                pass        # the layer cannot be read yet; the check of the parameter says why
        streets, fields, values = parameters[1], parameters[3], parameters[4]
        if not streets.value:
            return
        try:
            if streets.altered and not streets.hasBeenValidated and not fields.values:
                fields.values, values.values = arcgis_ops.suggest_streets(streets.value)
            elif fields.altered and not fields.hasBeenValidated and fields.values:
                # another field for the class or direction: propose its values, keep what the user has set
                chosen = {str(k): str(getattr(f, "value", f)) for k, f in fields.values if k and f}
                got = arcgis_ops.suggest_streets(streets.value, chosen)[1]
                mine = {(str(k), str(v)): o for k, v, o in values.values or []}
                known = {(k, v) for k, v, _ in got}
                # a script sets both tables at once: never drop a row, also when the layer has no such value
                values.values = [[k, v, mine.get((k, v), o)] for k, v, o in got] + [
                    [k, v, o] for (k, v), o in mine.items() if k in chosen and (k, v) not in known]
        except (RuntimeError, OSError):
            return      # the layer cannot be read yet; the check of the parameter says why

    def updateMessages(self, parameters):
        _refuse_existing(*parameters[7:9], parameters[10], files=parameters[2:3])
        _check_osm_copy(parameters[0], parameters[2])
        fields, values = self._tables(parameters)
        try:
            fieldmap.from_tables(fields, [])
        except ValueError as e:
            parameters[3].setErrorMessage(str(e))
        else:
            try:
                fieldmap.from_tables(fields, values)
            except ValueError as e:
                parameters[4].setErrorMessage(str(e))
        if parameters[1].value and fields:
            missing = [f for _, f in fields if not arcgis_ops.has_fields(parameters[1].value, [f])]
            if missing:
                parameters[3].setErrorMessage("Your layer has no field %s. Correct the table, or clear it and choose the "
                                              "layer again for a new proposal." % ", ".join(missing))
        if parameters[11].value and not parameters[12].valueAsText:
            parameters[12].setWarningMessage("Without a land use, a loose end is never joined across a parcel. It is only "
                                             "suggested.")
        plots = parameters[11].value and "Building plot" in [u for _, u in parameters[13].values or []]
        if parameters[14].value and not parameters[15].value and not plots:
            parameters[14].setWarningMessage("Nothing will be moved. Add land parcels with a land use of Building plot, or "
                                             "your sidewalks.")

    @staticmethod
    def _tables(p):
        return ([[str(k), str(getattr(f, "value", f))] for k, f in p[3].values or [] if k and f],
                [[str(k), str(v), str(o or "")] for k, v, o in p[4].values or [] if k])

    def execute(self, parameters, messages):
        p = parameters
        fields, values = self._tables(p)
        arcgis_ops.merge_streets(p[0].valueAsText, p[1].value, p[2].valueAsText, fields or None, values or None,
                                 p[5].valueAsText or "residential", self.NAMES.get(p[6].valueAsText, "user"),
                                 p[7].valueAsText, p[8].valueAsText, self.JOIN.get(p[9].valueAsText, "needed"),
                                 p[10].valueAsText, p[11].value, p[12].valueAsText,
                                 [[str(v), str(u or "Unknown")] for v, u in p[13].values or [] if v],
                                 bool(p[14].value), p[15].value)


class ImportOSMStations(object):
    def __init__(self):
        self.label = "Import OSM Stations"
        self.description = ("Reads metro, train, tram and bus stations, their entrances and bus stops from an "
                            "OSM file and writes them as points. Use them with Find Nearest Stations.")
        self.category = "Stations"
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        out = _param("out_stations", "Output Stations", "DEFeatureClass", direction="Output")
        types = _station_types_param()
        return [osm, out, types]

    def updateMessages(self, parameters):
        _refuse_existing(parameters[1])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.import_stations(p[0].valueAsText, p[1].valueAsText, p[2].values or stations.TYPES)


class ImportOSMTransitLines(object):
    def __init__(self):
        self.label = "Import OSM Transit Lines"
        self.description = ("Reads metro, train, tram and bus lines from an OSM file and writes them with their "
                            "stops in travel order. There are no timetables in OSM.")
        self.category = "Stations"
        self.canRunInBackground = True

    def getParameterInfo(self):
        osm = _osm_file_param()
        out = _param("out_lines", "Output Lines", "DEFeatureClass", direction="Output")
        stops = _param("out_line_stops", "Output Line Stops", "DEFeatureClass", direction="Output")
        types = _station_types_param()
        return [osm, out, stops, types]

    def updateMessages(self, parameters):
        _refuse_existing(*parameters[1:3])
        _refuse_existing(parameters[1], long_names=True)

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.import_lines(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText, p[3].values or stations.TYPES)


class OrderStopsAlongLines(object):
    def __init__(self):
        self.label = "Order Stops Along Lines"
        self.description = ("Puts the stops of your own transit data in travel order along its lines, for data "
                            "without a usable stop sequence.")
        self.category = "Stations"
        self.canRunInBackground = True

    def getParameterInfo(self):
        lines_in = _param("in_lines", "Input Lines", "GPFeatureLayer")
        lines_in.filter.list = ["Polyline"]
        line_fields = _param("line_fields", "Line Fields", "Field")
        line_fields.multiValue = True
        line_fields.parameterDependencies = ["in_lines"]
        stops_in = _param("in_stops", "Input Stops", "GPFeatureLayer")
        stops_in.filter.list = ["Point"]
        stop_fields = _param("stop_line_fields", "Line Fields of the Stops", "Field")
        stop_fields.multiValue = True
        stop_fields.parameterDependencies = ["in_stops"]
        out = _param("out_line_stops", "Output Line Stops", "DEFeatureClass", direction="Output")
        name = _param("stop_name_field", "Stop Name Field", "Field", required=False)
        name.parameterDependencies = ["in_stops"]
        side = _driving_side_param()
        return [lines_in, line_fields, stops_in, stop_fields, out, name, side]

    def updateMessages(self, parameters):
        _refuse_existing(parameters[4])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.order_line_stops(p[0].valueAsText, p[1].valueAsText.split(";"), p[2].valueAsText,
                                    p[3].valueAsText.split(";"), p[4].valueAsText, p[5].valueAsText,
                                    p[6].valueAsText or "Right")


class FindNearestStations(object):
    def __init__(self):
        self.label = "Find Nearest Stations"
        self.description = ("Finds the nearest metro, train, tram or bus stations of each origin on an OSM "
                            "network, on foot, by car or by bicycle, and saves the routes to them. A station "
                            "with mapped entrances is reached at its best entrance.")
        self.category = "Stations"
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        origins = _param("in_origins", "Input Origins", "GPFeatureLayer")
        origins.filter.list = ["Point"]
        st = _param("in_stations", "Input Stations", "GPFeatureLayer")
        st.filter.list = ["Point"]
        out = _param("out_routes", "Output Routes", "DEFeatureClass", direction="Output")
        mode = _param("travel_mode", "Travel Mode", "GPString", required=False)
        mode.filter.type = "ValueList"
        mode.filter.list = ["Walking", "Driving", "Cycling"]
        mode.value = "Walking"
        n = _param("station_count", "Stations per Origin", "GPLong", required=False)
        n.filter.type = "Range"
        n.filter.list = [1, 100]
        n.value = 1
        cut = _param("max_minutes", "Maximum Travel Time (minutes)", "GPDouble", required=False)
        types = _station_types_param()
        return [nd, origins, st, out, mode, n, cut, types]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateMessages(self, parameters):
        _refuse_existing(parameters[3])

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.nearest_stations(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText, p[3].valueAsText,
                                    p[4].valueAsText or "Walking", int(p[5].value or 1), p[6].value,
                                    p[7].values or stations.TYPES)
