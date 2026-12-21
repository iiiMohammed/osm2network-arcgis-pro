# -*- coding: utf-8 -*-
"""OSM2Network: OpenStreetMap to Network Dataset for ArcGIS Pro.

Python toolbox. Add it to a Pro project from the Catalog pane
(Toolboxes > Add Toolbox) and run the tools from the Geoprocessing pane.
"""
import importlib
import os
import sys

import arcpy

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import osm2network  # noqa: E402
from osm2network import arcgis_ops, edges, quality, routing_services, rules, template, traffic  # noqa: E402

# Pick up code edits without restarting Pro (Refresh the toolbox in Catalog).
for _m in (rules, edges, quality, traffic, template, routing_services, arcgis_ops):
    importlib.reload(_m)


def _param(name, label, datatype, direction="Input", required=True, category=None, derived=False):
    ptype = "Derived" if derived else ("Required" if required else "Optional")
    return arcpy.Parameter(name=name, displayName=label, datatype=datatype,
                           parameterType=ptype, direction=direction, category=category)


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


class Toolbox(object):
    def __init__(self):
        self.label = "OSM2Network"
        self.alias = "osm2network"
        self.description = ("Build ArcGIS Pro network datasets with Driving, Walking and "
                            "Cycling travel modes from OpenStreetMap data. Version %s."
                            % osm2network.__version__)
        self.tools = [CreateOSMNetworkDataset, UpdateOSMNetworkDataset, CheckOSMNetwork, CheckOSMDataQuality,
                      DownloadOSMExtract, ImportOSMRoads, AddOSMAttributeIndexes,
                      BuildOSMNetworkDataset, PublishOSMRoutingServices]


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

    def execute(self, parameters, messages):
        p = parameters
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

    def execute(self, parameters, messages):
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
        return [roads, name, tmpl, tz, out, tr, ds]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def execute(self, parameters, messages):
        p = parameters
        p[4].value = arcgis_ops.create_network(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText,
                                               p[3].valueAsText or None, _traffic_value(p[5]),
                                               p[6].valueAsText or "Right")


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
        ud = _urban_density_param()
        return [osm, gdb, fds, name, sr, ow, kc, tz, out, sp, tr, ds, ud]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def execute(self, parameters, messages):
        p = parameters
        p[8].value = arcgis_ops.complete(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText,
                                         p[3].valueAsText, p[4].value, bool(p[5].value), bool(p[6].value),
                                         p[7].valueAsText or None, p[9].valueAsText or rules.DEFAULT_PROFILE,
                                         _traffic_value(p[10]), p[11].valueAsText or "Right", bool(p[12].value))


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

    def updateMessages(self, parameters):
        action, preview, target, backup = parameters[7:]
        choice = action.valueAsText or arcgis_ops.ACTION_REFRESH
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

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.check_network(p[0].valueAsText, int(p[1].value),
                                 int(p[2].value) if p[2].value is not None else 42,
                                 p[3].valueAsText)


class PublishOSMRoutingServices(object):
    MODES = ("ArcGIS Enterprise routing services", "Service definition with network analysis (.sd)")

    def __init__(self):
        self.label = "Publish OSM Routing Services"
        self.description = (
            "Checks that a network dataset made by this toolbox meets what ArcGIS Enterprise needs, then "
            "either publishes it as the standard routing services of your portal (Route, Closest Facility, "
            "Service Area, OD Cost Matrix, Location-Allocation, Vehicle Routing Problem and the routing "
            "utilities, registered as the portal's Directions and Routing utility services; ArcGIS "
            "Enterprise 11.0 or later) or writes a service definition (.sd) of a map service with the "
            "network analysis capability that you can upload to any ArcGIS Server site. Without portal "
            "details it writes the request and the portal steps, and publishes nothing.")
        self.canRunInBackground = True

    def getParameterInfo(self):
        nd = _param("in_network", "Input Network Dataset", "DENetworkDataset")
        mode = _param("publish_mode", "Publish As", "GPString")
        mode.filter.type = "ValueList"
        mode.filter.list = list(self.MODES)
        mode.value = self.MODES[0]
        folder = _param("out_folder", "Output Folder", "DEFolder")
        ent = "ArcGIS Enterprise"
        portal = _param("portal_url", "Portal URL", "GPString", required=False, category=ent)
        server = _param("server_url", "Hosting Server URL", "GPString", required=False, category=ent)
        user = _param("username", "Administrator or Publisher User Name", "GPString", required=False, category=ent)
        pwd = _param("password", "Password", "GPStringHidden", required=False, category=ent)
        ds_id = _param("datastore_id", "Folder Data Store Item ID", "GPString", required=False, category=ent)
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
        sd = "Service definition"
        name = _param("service_name", "Service Name", "GPString", required=False, category=sd)
        name.value = "OSM_Routing"
        out = _param("out_file", "Output File", "DEFile", direction="Output", derived=True)
        return [nd, mode, folder, portal, server, user, pwd, ds_id, ds_folder, copy, path, svc_folder, solvers,
                name, out]

    def isLicensed(self):
        return arcpy.CheckExtension("Network") == "Available"

    def updateParameters(self, parameters):
        p = parameters
        enterprise = p[1].valueAsText != self.MODES[1]
        for i in range(3, 13):
            p[i].enabled = enterprise
        p[13].enabled = not enterprise

    def updateMessages(self, parameters):
        p = parameters
        if p[1].valueAsText == self.MODES[0]:
            if p[9].value and not p[8].valueAsText:
                p[8].setErrorMessage("Set the data store folder to copy the geodatabase to.")
            if p[10].valueAsText and not p[10].valueAsText.startswith("/"):
                p[10].setErrorMessage("Use a path relative to the data store that starts with '/', "
                                      "for example /Khobar.gdb/OSM/OSM_ND.")

    def execute(self, parameters, messages):
        p = parameters
        if p[1].valueAsText == self.MODES[1]:
            p[14].value = arcgis_ops.routing_service_definition(p[0].valueAsText, p[2].valueAsText,
                                                                p[13].valueAsText or "OSM_Routing")
            return
        solvers = [v for v in (p[12].values or [])] or list(routing_services.DEFAULT_SOLVERS)
        p[14].value = arcgis_ops.publish_routing_services(
            p[0].valueAsText, p[2].valueAsText, p[4].valueAsText, p[3].valueAsText, p[5].valueAsText,
            p[6].valueAsText, p[7].valueAsText, p[8].valueAsText, p[10].valueAsText,
            p[11].valueAsText or "Routing", solvers, bool(p[9].value))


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

    def execute(self, parameters, messages):
        p = parameters
        arcgis_ops.quality_report(p[0].valueAsText, p[1].valueAsText, p[2].valueAsText)
