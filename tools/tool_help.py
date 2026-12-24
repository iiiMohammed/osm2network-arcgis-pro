"""Help text for every tool and parameter of OSM2Network.pyt.

ArcGIS Pro shows this text in the tool dialog (the (i) icon next to the tool
and next to each parameter) and on the tool's help page. tools/build_help.py
turns it into the OSM2Network.<Tool>.pyt.xml files next to the toolbox.

Each tool has: summary, usage (list of paragraphs), tags, params
({name: (dialog help, Python help)}; when the Python help is None the dialog
help is used for both) and examples ([(title, description, code)]).
Plain text only; a blank line starts a new paragraph.
"""

TOOLBOX = {
    "summary": "Build ArcGIS Pro network datasets with Driving, Walking and Cycling travel modes "
               "from OpenStreetMap data, check them, update them from newer data and publish them "
               "as routing services.",
    "tags": ["OpenStreetMap", "OSM", "network dataset", "Network Analyst", "routing", "travel modes"],
}

_IMPORT = (
    'import arcpy\n'
    'arcpy.ImportToolbox(r"C:\\GIS\\osm2network-arcgis-pro\\OSM2Network.pyt")\n'
)

_OSM_FILE = ("The OpenStreetMap file to read: an .osm.pbf extract (for example from Geofabrik) or an "
             ".osm XML file. Start with a city or a small region; a large country takes longer and "
             "needs several GB of memory.", None)
_KEEP = ("Keep only the largest connected network for each travel mode. When checked (the default), "
         "roads that a travel mode cannot reach from the main network (islands and one-way traps) are "
         "closed to that mode, before strict access and turn restrictions. These restrictions can still prevent a route. "
         "Uncheck it to keep every road open as tagged in OpenStreetMap.",
         "Boolean. True (default) closes, per travel mode, the roads outside its largest strongly "
         "connected network. False keeps every road as tagged.")
_PROFILE = ("Generic uses 80% of the tagged speed limit or a default speed per road class from OSRM. "
            "Saudi Arabia estimates speed from OpenStreetMapSpeeds measurements by road "
            "class, even where a speed limit is tagged. Both profiles keep the limit in maxspeed_kph.",
            'String. Choose "Generic" (default) or "Saudi Arabia".')
_URBAN = ("In Generic, lower the default speed of roads without a maxspeed tag in urban areas. "
          "For example, urban primary roads use 76% of the class default. Uncheck to use the "
          "class default everywhere. Saudi Arabia does not use it.",
          "Boolean. True (default) reduces speeds on untagged urban roads in Generic. "
          "False disables this adjustment. Saudi Arabia ignores this setting.")
_LEVELS = ("Separate coincident road endpoints by OSM node identity, considering layer, bridge and tunnel tags. "
           "Shared ramp nodes remain connected. Uncheck to use horizontal endpoint coincidence only. "
           "Requires roads imported with version 0.7 or later.",
           "Boolean. True (default) uses endpoint levels on current roads. False uses horizontal coincidence.")
_TRAFFIC = ("Typical time-of-day traffic for the Driving travel mode, from a CSV that you supply. Leave it "
            "empty (the default) for free-flow times. The CSV has the columns day (Sunday..Saturday), hour "
            "(0..23, local time) and speed_factor (0 to 1, observed speed / free-flow speed), or congestion_pct "
            "(extra travel time in percent) instead of speed_factor; every day and hour must be present. The "
            "network gets a time-aware TravelTime cost, so a route with a departure time uses the factor of "
            "that hour on that weekday. Ferry crossings keep their own times. Set the Time Zone too, "
            "because the hours are local. Use only traffic data that you are licensed to use; the toolbox "
            "ships none. A template is in examples/traffic_profile_template.csv.",
            "File. Path of a .csv profile file, or empty.")
_TZ = ("The time zone of the roads, as a Windows time zone name. It is stored in the network's time "
       "zone table, so times of day in analyses (and routing services) are read in local time. "
       "Default: UTC.", None)
_SIDE = ("The side of the road that traffic keeps to. Right (the default) for most countries; Left for "
         "countries such as the United Kingdom, Japan, Australia and India. With Left the turn delays "
         "of right and left turns are swapped, because the turn across oncoming traffic is then the "
         "right turn.",
         "String. Right (default) or Left.")
_GDB = ("An existing geodatabase to write to: a file geodatabase (create one in the Catalog pane: "
        "right-click a folder > New > File Geodatabase) or an enterprise geodatabase connection "
        "(.sde) whose user can create feature datasets. In an enterprise geodatabase the feature "
        "dataset is registered as traditional versioned once the network is built.", None)
_FDS = ("The feature dataset that holds the roads and the network dataset. Default: OSM.", None)
_SR = ("The projected coordinate system of the feature dataset. Leave it empty to use the UTM zone at "
       "the center of the data, which gives correct lengths in meters.",
       "Spatial reference. None (default) picks the UTM zone at the center of the data.")
_OVERWRITE = ("Delete and recreate the feature dataset if it already exists. When unchecked (the "
              "default), the tool stops instead of replacing existing data.", None)
_ND_NAME = ("The name of the network dataset. Default: OSM_ND.", None)

TOOLS = {
    "CreateOSMNetworkDataset": {
        "summary": "Creates a ready-to-use network dataset with Driving, Walking and Cycling travel "
                   "modes from an OpenStreetMap file, in one step.",
        "usage": [
            "This tool runs Import OSM Roads, Add OSM Attribute Indexes and Build OSM Network Dataset "
            "in one go. Use the tools in the Step by step toolset if you want to inspect or change the "
            "roads before the network is built.",
            "The result is a feature dataset (default OSM) with a Roads feature class, turn and "
            "barrier feature classes, and a network dataset (default OSM_ND) with DriveTime, WalkTime "
            "and BikeTime costs, one-way and access restrictions, and the Driving, Walking and Cycling "
            "travel modes.",
            "The network is built from a template that the running ArcGIS Pro exports, so it matches "
            "your Pro version.",
            "In an enterprise geodatabase (PostgreSQL, SQL Server, Oracle) the network is created on "
            "nonversioned data, as Create Network Dataset requires, and the feature dataset is then "
            "registered as traditional versioned, the only editing model network datasets support "
            "there, so turns can be linked and Update OSM Network Dataset can reload the roads.",
            "Requires the Network Analyst extension.",
            "The network is derived from OpenStreetMap data: keep the attribution "
            "\"(c) OpenStreetMap contributors\" on maps, layouts and services that use it.",
        ],
        "tags": ["create", "build", "network dataset", "OpenStreetMap"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "out_gdb": _GDB,
            "feature_dataset": _FDS,
            "network_name": _ND_NAME,
            "spatial_reference": _SR,
            "overwrite": _OVERWRITE,
            "keep_connected": _KEEP,
            "time_zone": _TZ,
            "out_network": ("The network dataset that was created and built.", None),
            "speed_profile": _PROFILE,
            "traffic_profiles": _TRAFFIC,
            "driving_side": _SIDE,
            "use_levels": _LEVELS,
            "urban_density": _URBAN,
        },
        "examples": [(
            "CreateOSMNetworkDataset example (stand-alone script)",
            "Creates a network dataset from an OSM extract in an existing file geodatabase.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'arcpy.osm2network.CreateOSMNetworkDataset(\n'
            '    r"C:\\GIS\\AlKhobar\\alkhobar.osm.pbf", r"C:\\GIS\\AlKhobar\\AlKhobar.gdb",\n'
            '    "OSM", "OSM_ND", time_zone="Arab Standard Time", speed_profile="Saudi Arabia")\n',
        )],
    },
    "UpdateOSMNetworkDataset": {
        "summary": "Refreshes roads from OpenStreetMap, upgrades the current network or creates "
                   "an upgraded copy. Preview an upgrade to review changes before writing any data.",
        "usage": [
            "Use an OSM extract covering the same area as the current network. All actions use "
            "the selected car speed profile to calculate travel times.",
            "Refresh existing network keeps the current network definition and travel modes. "
            "Choose an upgrade for endpoint levels, source keys, strict travel modes, directional signal "
            "costs, ferry directions or longer turn restrictions.",
            "For either upgrade, check Preview Upgrade and run the tool first. Review the proposed "
            "changes and blockers in the messages. Clear Preview Upgrade to apply the changes.",
            "Upgrade current network requires a backup folder. The tool checks the backup before "
            "changing the network. Create upgraded copy leaves the original network unchanged.",
            "Before replacing the current network, stop only services that use it and close maps "
            "and other connections to its sources. If a schema lock remains, check the dataset "
            "named in the message. Keep the data store registered with ArcGIS Server. The tool "
            "does not stop, start or republish services.",
            "For a refresh in an enterprise geodatabase, Rebuild needs an exclusive lock and "
            "stops if there are versions other than Default. It unregisters versioning, recreates "
            "the network from its own template and registers the feature dataset as versioned again.",
            "In place refreshes the connection's version in an edit session. Deleting the rows "
            "individually can be slow. Reconcile, post and compress as usual afterwards.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["update", "refresh", "upgrade", "network dataset", "OpenStreetMap"],
        "params": {
            "in_network": ("The network dataset created by Create OSM Network Dataset or Build OSM "
                           "Network Dataset. The tool reads its definition for all three actions.", None),
            "in_osm_file": ("The OpenStreetMap file (.osm.pbf or .osm) to use for the update or preview.", None),
            "keep_connected": _KEEP,
            "out_network": ("The updated network or upgraded copy. A preview produces messages only.", None),
            "speed_profile": _PROFILE,
            "urban_density": _URBAN,
            "update_method": ("Applies only to Refresh existing network in an enterprise geodatabase. "
                              "Rebuild (default) recreates the network from its current definition. "
                              "In place edits the current version and keeps other versions.", None),
            "update_action": ("Refresh existing network (default) reloads data with the current definition. "
                              "Upgrade current network applies the new definition at the same path after "
                              "a backup. Create upgraded copy writes to a separate geodatabase.", None),
            "preview_upgrade": ("Check to report changes and blockers for either upgrade without writing "
                                "data. A preview needs no backup folder. You can preview a copy before "
                                "choosing its target geodatabase. Unchecked by default.", None),
            "target_gdb": ("For Create upgraded copy, choose an empty file geodatabase (.gdb) or a "
                           "dedicated enterprise geodatabase connection (.sde). Optional for a preview.", None),
            "backup_folder": ("An existing folder for the recovery backup. Required only when applying "
                              "Upgrade current network.", None),
        },
        "examples": [(
            "Refresh an existing network",
            "Reloads the roads from a newer extract and keeps the network definition.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'arcpy.osm2network.UpdateOSMNetworkDataset(\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM\\OSM_ND", r"C:\\GIS\\AlKhobar\\alkhobar-new.osm.pbf")\n',
        ), (
            "Preview an upgrade",
            "Reports the proposed changes without modifying the current network.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'result = arcpy.osm2network.UpdateOSMNetworkDataset(\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM\\OSM_ND", r"C:\\GIS\\AlKhobar\\alkhobar-new.osm.pbf",\n'
            '    update_action="Upgrade current network", preview_upgrade=True)\n'
            'print(result.getMessages())\n',
        )],
    },
    "CheckOSMNetwork": {
        "summary": "Solves random routes with each travel mode and reports how many succeed.",
        "usage": [
            "Use it after you create or update a network to confirm that it routes. The messages list "
            "the routes solved out of the routes tried for Driving, Walking and Cycling.",
            "Start and end points are picked at random on roads open to each travel mode; the same "
            "random seed picks the same points, so results can be compared between runs.",
            "Optionally saves the solved routes as a line feature class so you can view them on a map.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["check", "validate", "route", "test"],
        "params": {
            "in_network": ("The network dataset to check.", None),
            "pairs": ("How many random routes to solve for each travel mode (1 to 10000). Default: 50.",
                      None),
            "seed": ("The random seed that picks the start and end points. The same seed gives the "
                     "same points. Default: 42.", None),
            "out_routes": ("A feature class to save the solved routes to. Leave it empty to only "
                           "report the counts.", None),
        },
        "examples": [(
            "CheckOSMNetwork example (stand-alone script)",
            "Solves 100 random routes per travel mode and saves them.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'arcpy.osm2network.CheckOSMNetwork(\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM\\OSM_ND", 100, 42,\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\CheckRoutes")\n',
        )],
    },
    "SolveODCostMatrix": {
        "summary": "Finds the exact travel time and distance from every origin to every destination, "
                   "sharing the work between several processes.",
        "usage": [
            "Each process solves part of the origins against all destinations on the whole network, "
            "so the results equal those of one solve with the same travel mode.",
            "It helps with large matrices. Every process first starts Python and opens the "
            "network, which takes several seconds, so a small matrix can finish sooner with one process.",
            "Each process needs its own memory: about 0.8 GB for a city such as Riyadh and 2.5 GB for "
            "all of Saudi Arabia. Use fewer processes if memory is short.",
            "The output table has OriginOID and DestinationOID (the object IDs of your points), "
            "DestinationRank (1 is the nearest), Total_Minutes and Total_Kilometers. A pair without a "
            "route is left out, and the solver's warnings are shown.",
            "For a much faster but approximate matrix, use the Driving With Hierarchy travel mode.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["OD cost matrix", "parallel", "travel time", "distance", "Network Analyst"],
        "params": {
            "in_network": ("The network dataset to solve on. Do not edit or rebuild it while the tool runs.", None),
            "origins": ("The points to start from. If the layer has a selection, only the selected points "
                        "are used.", None),
            "destinations": ("The points to travel to. If the layer has a selection, only the selected "
                             "points are used.", None),
            "out_table": ("The table to write, for example in a file geodatabase.", None),
            "travel_mode": ("The name of a travel mode of the network, for example Driving or Walking. "
                            "Default: Driving.", None),
            "processes": ("How many processes to use (1 to 32). The tool never starts more than there are "
                          "origins or processor cores. Default: 4.", None),
            "cutoff": ("Leave out destinations beyond this cost: minutes for a travel mode based on "
                       "time, kilometers for one based on distance. Leave it empty for no limit.", None),
            "destination_count": ("Find only this many nearest destinations per origin. Leave it empty "
                                  "to find all of them.", None),
        },
        "examples": [(
            "SolveODCostMatrix example (stand-alone script)",
            "Solves all pairs between two point layers in four processes.",
            _IMPORT + 'arcpy.osm2network.SolveODCostMatrix(\n'
            '    r"C:\\GIS\\Riyadh\\Riyadh.gdb\\OSM\\OSM_ND", r"C:\\GIS\\Riyadh\\Riyadh.gdb\\Depots",\n'
            '    r"C:\\GIS\\Riyadh\\Riyadh.gdb\\Customers", r"C:\\GIS\\Riyadh\\Riyadh.gdb\\TravelTimes",\n'
            '    "Driving", 4)\n',
        )],
    },
    "CheckOSMDataQuality": {
        "summary": "Reports how complete the roads in an OpenStreetMap file are before you build a "
                   "network.",
        "usage": [
            "The report covers names in Arabic and English, speed limits, lanes and one-way tags per "
            "road class, islands and one-way traps, dead ends, roads that stop just short of "
            "another road, roads that cross on the same level without a shared node, turn "
            "restriction relations that routers cannot use, and one-way roads that make a trip take "
            "more than twice as long one way as back.",
            "Connectivity accounts for closed barriers and shows which edges each mode would "
            "retain. Turn checks distinguish relation structure from predicted features. Check "
            "linkage and actual travel separately on the built network.",
            "The checks follow the OpenStreetMap wiki pages Key:oneway, Key:layer and "
            "Relation:restriction. Every point is a candidate to review on the ground or on imagery, "
            "not an automatic fix.",
            "It reads the OSM file only; no network dataset or extension is needed.",
            "Optionally writes each problem as a point (WGS 84) so you can find and fix it in "
            "OpenStreetMap, and the report as a Markdown or text file.",
        ],
        "tags": ["data quality", "completeness", "OpenStreetMap", "report"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "out_issues": ("A point feature class for the problems found. Leave it empty to only "
                           "write the report to the messages.", None),
            "out_report": ("A Markdown (.md) or text (.txt) file to save the report to.", None),
        },
        "examples": [(
            "CheckOSMDataQuality example (stand-alone script)",
            "Checks an extract and saves the problems as points and the report as Markdown.",
            _IMPORT +
            'arcpy.osm2network.CheckOSMDataQuality(\n'
            '    r"C:\\GIS\\AlKhobar\\alkhobar.osm.pbf",\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM_Issues", r"C:\\GIS\\AlKhobar\\quality.md")\n',
        )],
    },
    "DownloadOSMExtract": {
        "summary": "Downloads an OpenStreetMap extract (.osm.pbf) from a URL.",
        "usage": [
            "Get the link of a country or region extract from a site such as Geofabrik "
            "(download.geofabrik.de). The default URL is the small Monaco extract, useful for a "
            "first test.",
            "This is the only tool that opens a network connection; it connects only to the URL you "
            "enter.",
            "Large extracts take a while to download. To work on one city, clip a country extract "
            "with osmium first (see the user guide).",
        ],
        "tags": ["download", "Geofabrik", "extract", "OpenStreetMap"],
        "params": {
            "url": ("The address of the extract. It must start with https:// or http://.", None),
            "out_file": ("Where to save the downloaded file (.osm.pbf).", None),
        },
        "examples": [(
            "DownloadOSMExtract example (stand-alone script)",
            "Downloads the Monaco extract from Geofabrik.",
            _IMPORT +
            'arcpy.osm2network.DownloadOSMExtract(\n'
            '    "https://download.geofabrik.de/europe/monaco-latest.osm.pbf",\n'
            '    r"C:\\GIS\\Monaco\\monaco.osm.pbf")\n',
        )],
    },
    "ImportOSMRoads": {
        "summary": "Reads an OpenStreetMap file and writes a road feature class with access, "
                   "direction and travel-time fields.",
        "usage": [
            "Keeps the ways that cars, pedestrians or bicycles can use, splits them at every "
            "intersection and writes them to a Roads feature class in a new feature dataset. Turn "
            "restrictions and barriers are written next to it.",
            "Reads .osm.pbf and .osm files with built-in readers; nothing has to be installed in "
            "ArcGIS Pro.",
            "Next, run Add OSM Attribute Indexes and Build OSM Network Dataset, or use Create OSM "
            "Network Dataset to do all steps at once.",
        ],
        "tags": ["import", "roads", "OpenStreetMap", "pbf"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "out_gdb": _GDB,
            "feature_dataset": _FDS,
            "spatial_reference": _SR,
            "overwrite": _OVERWRITE,
            "keep_connected": _KEEP,
            "out_roads": ("The road feature class that was written.", None),
            "speed_profile": _PROFILE,
            "urban_density": _URBAN,
        },
        "examples": [(
            "ImportOSMRoads example (stand-alone script)",
            "Imports the roads of an extract into a file geodatabase.",
            _IMPORT +
            'arcpy.osm2network.ImportOSMRoads(\n'
            '    r"C:\\GIS\\AlKhobar\\alkhobar.osm.pbf", r"C:\\GIS\\AlKhobar\\AlKhobar.gdb", "OSM")\n',
        )],
    },
    "AddOSMAttributeIndexes": {
        "summary": "Adds attribute indexes to the road fields that the network reads, which speeds "
                   "up the build.",
        "usage": [
            "Indexes the highway, one-way and access fields of a road feature class written by "
            "Import OSM Roads.",
            "Run it before Build OSM Network Dataset.",
        ],
        "tags": ["index", "roads", "performance"],
        "params": {
            "in_roads": ("The road feature class written by Import OSM Roads.", None),
            "out_roads": ("The same road feature class, with the indexes added.", None),
        },
        "examples": [(
            "AddOSMAttributeIndexes example (stand-alone script)",
            "Adds the indexes to the imported roads.",
            _IMPORT +
            'arcpy.osm2network.AddOSMAttributeIndexes(r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM\\Roads")\n',
        )],
    },
    "BuildOSMNetworkDataset": {
        "summary": "Creates and builds a network dataset on the imported roads with Driving, Walking "
                   "and Cycling travel modes.",
        "usage": [
            "The network has DriveTime, WalkTime and BikeTime costs, one-way and access "
            "restrictions, turn restrictions and barriers from OpenStreetMap, and the Driving, "
            "Walking and Cycling travel modes.",
            "The network is built from a template that the running ArcGIS Pro exports, so it matches "
            "your Pro version. You can save that template as XML to reuse or inspect it.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["build", "network dataset", "travel modes"],
        "params": {
            "in_roads": ("The road feature class written by Import OSM Roads. The network dataset is "
                         "created in its feature dataset.", None),
            "network_name": _ND_NAME,
            "out_template": ("An XML file to save the network dataset template to. Optional.", None),
            "time_zone": _TZ,
            "out_network": ("The network dataset that was created and built.", None),
            "traffic_profiles": _TRAFFIC,
            "driving_side": _SIDE,
            "use_levels": _LEVELS,
        },
        "examples": [(
            "BuildOSMNetworkDataset example (stand-alone script)",
            "Builds the network dataset on imported roads.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'arcpy.osm2network.BuildOSMNetworkDataset(\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM\\Roads", "OSM_ND", time_zone="Arab Standard Time")\n',
        )],
    },
    "PublishOSMRoutingServices": {
        "summary": "Preview, publish or validate routing services for a file or enterprise network dataset.",
        "usage": [
            "Enterprise routing publishes the standard services and changes Portal routing defaults. The "
            "service folder must be empty. Incomplete connection settings produce a request report only, "
            "apart from an explicitly requested geodatabase copy.",
            "Standalone routing service publishes a MapServer with Network Analysis in an existing folder "
            "and leaves organization defaults unchanged. Use a registered source to update without publishing "
            "again. Stop affected services and release locks before a rebuild.",
            "Service definition writes an offline .sd. Validate existing standalone service runs four checks "
            "without staging, overwriting or publishing. Preview Publish is local and writes no files.",
            "Only use trusted HTTPS endpoints. An administrator or publisher needs access to the target "
            "folder, uploads, service properties and manifest. The server requires Network Analyst.",
            "If a publication job stops responding, the tool keeps its upload and reports the job ID. Check "
            "the job on the server before publishing again.",
        ],
        "tags": ["publish", "routing services", "ArcGIS Enterprise", "NAServer", "service definition"],
        "params": {
            "in_network": ("A file or enterprise network dataset. Omit when validating an existing service.", None),
            "publish_mode": ("Choose the Enterprise utility suite, an offline definition, independent publication "
                             "or an existing standalone service check.", None),
            "out_folder": ("Folder for the report or .sd. Preview writes nothing.", None),
            "portal_url": ("Trusted HTTPS Portal base URL. For a nonfederated server leave this blank.", None),
            "server_url": ("Trusted HTTPS server base URL, for example https://gis.example.com/server.", None),
            "username": ("Portal publisher or server account with the required privileges.", None),
            "password": ("Used for this sign-in only. Never written to the report.", None),
            "datastore_id": ("Registered folder item ID for a file geodatabase or database item ID for .sde.", None),
            "datastore_folder": ("Local folder mapped to the server data store for a file geodatabase.", None),
            "copy_data": ("Copy the file geodatabase to a new location in the registered folder. For a subfolder, "
                          "also set the network path from the registered root. Updating the original will not "
                          "change that copy.", None),
            "network_path": ("Relative path starting with /. Preserve qualified database and owner names for .sde.", None),
            "service_folder": ("An empty folder for the utility suite or an existing folder for a standalone service.", None),
            "solvers": ("Enterprise services to publish. Select all for standard clients.", None),
            "service_name": ("Exact independent map service name. Default is OSM_Routing.", None),
            "out_file": ("Publication or validation report, offline .sd, or no file for preview.", None),
            "data_mode": ("Reference Registered Data uses the registered network. Copy All Data packages a snapshot. "
                          "Standalone publication defaults to reference and offline definitions to copy.", None),
            "overwrite_service": ("Replace one existing standalone service with the same name and folder. Requires "
                                  "ArcGIS Server 11.5 or later. Back up the service and data before overwriting.", None),
            "preview_publish": ("Describe local checks, destination and changes without signing in or writing data.", None),
            "validate_services": ("After publishing, solve the selected map analyses and check advertised "
                                  "Enterprise geoprocessing tasks.", None),
            "validation_points": ("Two distinct reachable WGS84 longitude,latitude pairs separated by a space.", None),
            "config_file": ("Use an Esri routingServices properties JSON file for Enterprise. Standalone JSON keys "
                            "are minInstancesPerNode, maxInstancesPerNode, maxWaitTime, maxUsageTime and maxIdleTime "
                            "with timeouts in seconds.", None),
        },
        "examples": [(
            "PublishOSMRoutingServices example (stand-alone script)",
            "Writes a service definition with network analysis to upload to an ArcGIS Server site.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'arcpy.osm2network.PublishOSMRoutingServices(\n'
            '    r"C:\\GIS\\AlKhobar\\AlKhobar.gdb\\OSM\\OSM_ND",\n'
            '    "Service definition with network analysis (.sd)", r"C:\\GIS\\AlKhobar\\publish",\n'
            '    service_name="OSM_Routing")\n',
        )],
    },
}
