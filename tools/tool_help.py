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
_TYPES = ("The kinds of transport to include. Metro, Train, Light rail and tram (also monorail) and Bus; "
          "all of them by default. A station of two kinds is kept when one of them is chosen.",
          'List of strings, for example ["Metro", "Train"]. Default: all.')
_GDB = ("An existing geodatabase to write to: a file geodatabase (create one in the Catalog pane: "
        "right-click a folder > New > File Geodatabase) or an enterprise geodatabase connection "
        "(.sde) whose user can create feature datasets. In an enterprise geodatabase the feature "
        "dataset is registered as traditional versioned once the network is built.", None)
_FDS = ("The feature dataset that holds the roads and the network dataset. Default: OSM.", None)
_SR = ("The projected coordinate system of the feature dataset. Leave it empty to use the UTM zone at "
       "the center of the data, which gives correct lengths in meters. When the feature dataset holds your own "
       "layers, the roads take its coordinate system.",
       "Spatial reference. None (default) picks the UTM zone at the center of the data.")
_OVERWRITE = ("Replace the roads that this toolbox made in the feature dataset, and the networks built on them. "
              "Your own layers in it stay where they are. The tool stops before it deletes anything when your data uses "
              "the roads or has the name of a layer that the tool writes. In a file geodatabase, values that you edited "
              "and streets that you deleted in the roads stay so, and the layer Roads_Edits lists all edits. "
              "When unchecked (the default), the tool stops instead of replacing existing data.", None)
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
            "The tool stops when ArcGIS Pro has unsaved edits in any layer. Save or discard them first.",
            "Do not edit in ArcGIS Pro while the tool runs: ArcGIS Pro can drop the edit without a message.",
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
            "In a file geodatabase, values that you edited by hand in the roads and streets that you deleted stay so. "
            "The layer Roads_Edits lists all edits and says which ones need a look or could not be put back.",
            "Refresh existing network keeps the current network definition and travel modes. "
            "Choose an upgrade for exit signs, endpoint levels, source keys, strict travel modes, directional signal "
            "costs, ferry directions or longer turn restrictions.",
            "For either upgrade, check Preview Upgrade and run the tool first. Review the proposed "
            "changes and blockers in the messages. Clear Preview Upgrade to apply the changes.",
            "Upgrade current network requires a backup folder. The tool checks the backup before "
            "changing the network. Create upgraded copy leaves the original network unchanged.",
            "Refresh (Rebuild) and Upgrade current network stop before any change when your own data uses the "
            "network's junctions, or when a layer of the network has attachments, enabled attribute rules or a "
            "composite relationship class, or belongs to a topology.",
            "Before replacing the current network, stop only services that use it and close maps "
            "and other connections to its sources. If a schema lock remains, check the dataset "
            "named in the message. Keep the data store registered with ArcGIS Server. The tool "
            "does not stop, start or republish services.",
            "Except for a preview, the tool stops when ArcGIS Pro has unsaved edits in any layer. Save or discard them first.",
            "Do not edit in ArcGIS Pro while the tool runs: ArcGIS Pro can drop the edit without a message.",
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
                           "report the counts. It must be a new name.", None),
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
    "SaveTestRoutes": {
        "summary": "Solves a fixed set of trips and saves their routes, to compare with after the network is updated.",
        "usage": [
            "Run it before you update a network or merge streets into it. After the update, Compare Test Routes solves "
            "the same trips again and shows what changed.",
            "Your own trips are the best test: draw one line from the start to the end of each trip that matters, such "
            "as fire station to hospital. Only the two ends of a line count, not its shape.",
            "Without your own trips, the tool picks random ones between roads that the travel mode may use, over short "
            "and long distances.",
            "Only roads that a trip uses are watched. Use more trips to cover more roads.",
            "To accept the changes after an update, run this tool on the updated network with the saved test routes as "
            "Your Trips and a new output name. They keep their names, travel modes and ends.",
            "The tool never replaces data, also when overwriting is allowed: the output must be a new name.",
            "Save the result in a geodatabase, outside the feature dataset of the network: a layer in it can stop "
            "the network from being created again.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["test routes", "monitoring", "quality", "regression", "update"],
        "params": {
            "in_network": ("The network dataset before the update.", None),
            "out_routes": ("The new line feature class to write, with one route per trip and travel mode.", None),
            "in_trips": ("A line layer with one line per trip, drawn from its start to its end, or the result of an "
                         "earlier run of this tool. Leave it empty to use random trips.", None),
            "name_field": ("The field with the name of each trip. Not used for the result of an earlier run.", None),
            "travel_modes": ("The travel modes to solve each trip with: Driving (default), Walking or Cycling. Saved test "
                             "routes keep their own.",
                             'List of strings: "Driving" (default), "Walking", "Cycling".'),
            "trip_count": ("How many random trips to make for each travel mode (1 to 2000). Default: 200.", None),
            "seed": ("The random seed that picks the trips. The same seed on the same network gives the same trips. "
                     "Default: 1.", None),
        },
        "examples": [(
            "SaveTestRoutes example (stand-alone script)",
            "Saves 200 random driving trips before an update.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'gdb = r"C:\\GIS\\Riyadh\\Riyadh.gdb"\n'
            'arcpy.osm2network.SaveTestRoutes(gdb + r"\\OSM\\OSM_ND", gdb + r"\\TestRoutes")\n',
        )],
    },
    "CompareTestRoutes": {
        "summary": "Solves saved test routes again after an update and shows which trips changed, and where.",
        "usage": [
            "Broken: the trip has no route any more. End moved: it now starts or ends more than 50 m away, because the "
            "street there is gone or closed. Slower and Faster: the time changed by at least both limits, also when an end "
            "moved but most of the change is on another part. Other way: about the same time over other roads.",
            "A change is not always a mistake: a new bridge makes trips faster. The tool shows where to look, and you "
            "decide.",
            "Output Changes has two lines per trip: the stretch of the old route (part = Before) and of the new route "
            "(After) with the largest part of the change.",
            "Output Places has one point for all the trips that changed on the same stretch, those with the most trips "
            "first. For a road that was lost or became slower, the tool solves short trips along the old route to find "
            "the spot. It is a lead, not a proof: look at stretch_m to see how long the stretch is. A broken trip whose "
            "cause was not found has no place number, and a warning counts them. A trip that lost two roads is shown at "
            "the first one, so compare again after a repair.",
            "In a script or model, use Trips to Check and Broken Trips to stop before a bad network is published.",
            "Times are without traffic at a time of day.",
            "The tool never replaces data, also when overwriting is allowed: use new output names for each comparison.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["test routes", "monitoring", "quality", "regression", "update"],
        "params": {
            "in_network": ("The network dataset after the update.", None),
            "in_routes": ("The routes written by Save Test Routes before the update. Lines that were drawn into them "
                          "later are left out: run Save Test Routes on them first.", None),
            "out_changes": ("The new line feature class to write, with the stretches that changed.", None),
            "out_places": ("The new point feature class to write, with the places to check.", None),
            "min_percent": ("Report a trip as slower or faster when its time changed by at least this share, and as "
                            "going another way when this share of its route is new. Default: 10.", None),
            "min_minutes": ("Report a trip as slower or faster only when its time also changed by at least this many "
                            "minutes, so that short trips do not stand out. Default: 1.", None),
            "check_count": ("The number of trips that are broken, slower, faster or end at another street.", None),
            "broken_count": ("The number of trips without a route.", None),
        },
        "examples": [(
            "CompareTestRoutes example (stand-alone script)",
            "Updates a network and stops when a test route broke.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'gdb = r"C:\\GIS\\Riyadh\\Riyadh.gdb"\n'
            'nd = gdb + r"\\OSM\\OSM_ND"\n'
            'arcpy.osm2network.SaveTestRoutes(nd, gdb + r"\\TestRoutes")\n'
            'arcpy.osm2network.UpdateOSMNetworkDataset(nd, r"C:\\GIS\\Riyadh\\new.osm.pbf")\n'
            'result = arcpy.osm2network.CompareTestRoutes(\n'
            '    nd, gdb + r"\\TestRoutes", gdb + r"\\Changes", gdb + r"\\Places")\n'
            'if int(result.getOutput("broken_count")):\n'
            '    raise SystemExit("Some trips have no route any more")\n',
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
            "out_table": ("The table to write, for example in a file geodatabase. In a folder, end its name with .csv. It "
                          "must be a new name.", None),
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
                           "write the report to the messages. It must be a new name.", None),
            "out_report": ("A Markdown (.md) or text (.txt) file to save the report to. It must be a new name.", None),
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
    "MergeStreetsWithOSM": {
        "summary": "Adds the streets of your own layer that OpenStreetMap does not have, and your street names, "
                   "to a copy of an OpenStreetMap file.",
        "usage": [
            "Use it when your city or company has newer streets or better names than OpenStreetMap. Then use the "
            "output file as the OSM file of Create OSM Network Dataset or Update OSM Network Dataset.",
            "A street that both sources have keeps the OpenStreetMap geometry, class and direction. It takes your name "
            "and speed limit. Turn restrictions, signals and barriers of OpenStreetMap stay as they are. The Saudi "
            "Arabia speed profile does not use speed limits.",
            "To set the driving time yourself, map a field with the speed that cars really drive, in km/h, to "
            "average_speed. Every speed profile uses that speed as it is, on new streets and on streets of "
            "OpenStreetMap. Do not map a speed limit to it: times would be too short.",
            "A street that only you have is added and joined to the streets it meets. It never opens a new junction "
            "on a bridge, in a tunnel or on a motorway or trunk road.",
            "A street of yours that OpenStreetMap has only as a way for walking or cycling is not added. The place is "
            "in the review points.",
            "Footbridges, crossings and footpaths are added for walking only. Map their values to footbridge, "
            "crossing or footway. The ends of a footbridge or crossing join the nearest way for walking up to 15 m "
            "away, and a footbridge does not join the road below it. A line without a class counts as a street: "
            "leave such footpaths out with a definition query, or put them in a layer of their own and choose "
            "footway under Class of Streets Without a Class.",
            "One line of yours can stand for both sides of a divided road. The two sides, their directions and the "
            "U-turns of OpenStreetMap are kept.",
            "A new street that stops short of the street it points at is joined to it, up to 10 m away, when no car could "
            "reach it otherwise or when it is one-way. Any other loose end may be a real dead end, so the join is only "
            "suggested. A join never crosses another street or a median, and never meets a bridge, a tunnel, a motorway "
            "or a trunk road. It is not made through a wall, building, railway or water that OpenStreetMap has there. "
            "Ends within 3 m of a street count as drawn on it.",
            "Add your land parcels to keep joins off private land. A building plot stops cars and walkers, a park or a "
            "passage stops cars only, and a street stops nobody. Across a parcel without a known use a join is only "
            "suggested. A passage without a path is in the review points.",
            "Turn on Move Streets off Plots and Sidewalks when new streets of yours are drawn some metres off and "
            "your plots or sidewalks are not. A new street that runs up to 3 m deep over them is moved to the middle of the free "
            "strip between the two sides, and its junctions move with it. Streets that OpenStreetMap has, bridges, tunnels and "
            "paths stay. Each street moved sideways by 1 m or more is in the review points.",
            "The tool works out how likely each match with an OpenStreetMap street is, from the distance, the angle, the "
            "length, the name, the class and your other lines. A match below 50% gives OpenStreetMap neither a name "
            "nor a speed. A line with such a match on more than half of its known part is in the review points.",
            "When you choose your layer, the tool proposes which field holds the name, class, direction and speed "
            "limit, and what your values mean in OpenStreetMap. Check both tables before you run it. Values without "
            "an OSM value are listed as warnings.",
            "Look at the review points with priority 1 first: streets that are not connected, ends that nearly meet "
            "another street and gaps in one of the two sources. Fix them in your layer and run the tool again "
            "with new output names.",
            "When you update OpenStreetMap data, run this tool again on the new file with the same layer and a "
            "new output name. The ids of added streets are negative and can change from run to run.",
            "The result is a derived work of OpenStreetMap. If you publish it, the Open Database License (ODbL) "
            "applies to it. Do not upload the file to OpenStreetMap.",
        ],
        "tags": ["OpenStreetMap", "conflation", "merge", "streets", "own data", "names"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "in_streets": ("Your street layer: a line feature class or shapefile in any coordinate system. Lines "
                           "more than 3 km from every street of the OSM file are left out.", None),
            "out_osm_file": ("The merged copy to write: a new file of the same type as the input, .osm.pbf or .osm. The "
                             "input file is never changed.", None),
            "field_map": ("Which of your fields holds the value of an OSM key. For example highway: your street "
                          "class, name:ar: the Arabic name. Remove a row to ignore that field.",
                          "A list of [OSM key, field name]. When it is left out, the tool uses its own proposal."),
            "value_map": ("What each of your values means in OpenStreetMap, for the class, direction, bridge and "
                          "tunnel fields. Direction: yes is one-way along the line, -1 is one-way against it, no is "
                          "two-way. Choose (ignore) for a value that says nothing. Codes with a description "
                          "in the geodatabase are shown by their description.",
                          "A list of [OSM key, your value, OSM value]."),
            "default_class": ("The OpenStreetMap class of new streets that have no class in your layer. The default "
                              "is residential. For a layer that holds only footbridges, choose footbridge.", None),
            "street_names": ("Use my names (the default): your names replace the names in OpenStreetMap. Keep OSM "
                             "names: your names only fill in where OpenStreetMap has none.", None),
            "out_streets": ("A line feature class (WGS 84) for the streets that were added, to look at them on the "
                            "map. It must be a new name.", None),
            "out_review": ("A point feature class (WGS 84) for the places to check, with a priority and what to do. "
                           "It must be a new name.", None),
            "loose_ends": ("What to do with the end of a new street that points at another street up to 10 m away. Join "
                           "where the network needs it (the default): when no car could reach the street otherwise, or "
                           "when it is one-way. Join all: also ends that may be real dead ends, for a layer that you know "
                           "stops short of its junctions. Do not join: only suggest.", None),
            "out_links": ("A line feature class (WGS 84) with the link from each loose end to the street ahead, up to 25 m. "
                          "status says whether it was joined or is only suggested, and reason says why. "
                          "It must be a new name.", None),
            "in_parcels": ("Polygons of land parcels. A loose end is not joined to a street across a parcel that cars, or "
                           "walkers for a footpath, cannot cross. The parcels must line up with OpenStreetMap: the tool does "
                           "not move them.", None),
            "parcel_use_field": ("The field with the land use of the parcels. Without it every parcel has an unknown use, and "
                                 "joins across parcels are only suggested.", None),
            "parcel_uses": ("What each land use means: Building plot, Park, Passage for walking, Street or Unknown. The tool "
                            "proposes it from the words in the value. Correct it where needed.", None),
            "shift_streets": ("Move your new streets that run over building plots or sidewalks into the free strip between "
                              "them. Off by default. Your layer is not changed.", None),
            "in_sidewalks": ("Polygons of the sidewalks beside your streets, in their right place on "
                             "OpenStreetMap. Only used to move streets. Leave out medians and paths through parks.", None),
        },
        "examples": [(
            "MergeStreetsWithOSM example (stand-alone script)",
            "Merges a city layer into an extract and builds the network from the result.",
            _IMPORT +
            'arcpy.osm2network.MergeStreetsWithOSM(\n'
            '    r"C:\\GIS\\City\\city.osm.pbf", r"C:\\GIS\\City\\City.gdb\\Streets",\n'
            '    r"C:\\GIS\\City\\city_merged.osm.pbf",\n'
            '    [["highway", "ROAD_CLASS"], ["name", "STREET_NAME"]],\n'
            '    [["highway", "Arterial", "primary"], ["highway", "Local", "residential"]],\n'
            '    out_review=r"C:\\GIS\\City\\City.gdb\\Review")\n'
            'arcpy.osm2network.CreateOSMNetworkDataset(\n'
            '    r"C:\\GIS\\City\\city_merged.osm.pbf", r"C:\\GIS\\City\\City.gdb", "OSM", "OSM_ND")\n',
        )],
    },
    "ImportOSMStations": {
        "summary": "Writes the metro, train, tram and bus stations of an OpenStreetMap file, with their "
                   "entrances and bus stops, as points.",
        "usage": [
            "The points are the destinations for Find Nearest Stations. You can also use them with any "
            "Network Analyst tool: select access_pt = 1 for the points that a route should end at.",
            "A station with mapped entrances is reached at the entrances, because its own point can lie "
            "on an underground platform. A station without them is reached at its own point.",
            "An entrance belongs to the station in its public_transport=stop_area relation. Without a "
            "relation it belongs to the nearest station of a fitting kind within 300 m. The link and "
            "station_m fields show which rule was used and how far the station is.",
            "Entrances that are exits only, and stations tagged as disused or abandoned, are left out. "
            "A station mapped both as an area and as a node inside it counts once.",
            "The result is as complete as OpenStreetMap: many cities miss bus stops. Lines and "
            "timetables are not read.",
            "No network dataset or extension is needed. An extract that was filtered to roads has no "
            "stations; use the original one.",
        ],
        "tags": ["public transport", "metro", "train", "bus", "station", "OpenStreetMap"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "out_stations": ("The point feature class to write (WGS 84). It must be a new name.", None),
            "station_types": _TYPES,
        },
        "examples": [(
            "ImportOSMStations example (stand-alone script)",
            "Writes the metro and train stations of an extract.",
            _IMPORT +
            'arcpy.osm2network.ImportOSMStations(\n'
            '    r"C:\\GIS\\Riyadh\\riyadh.osm.pbf", r"C:\\GIS\\Riyadh\\Riyadh.gdb\\Stations", ["Metro", "Train"])\n',
        )],
    },
    "ImportOSMTransitLines": {
        "summary": "Writes the metro, train, tram and bus lines of an OpenStreetMap file, with their stops in "
                   "travel order.",
        "usage": [
            "Each direction of a line is one feature, from its type=route relation. master_id is the same "
            "for the directions of one line.",
            "Output Line Stops has one point per line and stop, and stop_order counts from 1. The station "
            "field holds the same key as in the result of Import OSM Stations, so stations shared by "
            "several lines can be found with it.",
            "Lines have no times. OpenStreetMap has the course of a line, not its timetable.",
            "The result is as complete as OpenStreetMap. Many bus lines have streets but no stops; the "
            "messages say how many. ways_missing and stops_missing count what lies outside the file.",
            "No network dataset or extension is needed. Use the original extract: one that was filtered "
            "to roads has no lines.",
        ],
        "tags": ["public transport", "metro", "train", "bus", "line", "route", "OpenStreetMap"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "out_lines": ("The line feature class to write (WGS 84), in a geodatabase: a shapefile cuts the field names. "
                          "It must be a new name.", None),
            "out_line_stops": ("The point feature class for the stops of each line (WGS 84). It must be a new name.", None),
            "station_types": _TYPES,
        },
        "examples": [(
            "ImportOSMTransitLines example (stand-alone script)",
            "Writes the metro lines of an extract and their stops.",
            _IMPORT +
            'gdb = r"C:\\GIS\\Riyadh\\Riyadh.gdb"\n'
            'arcpy.osm2network.ImportOSMTransitLines(\n'
            '    r"C:\\GIS\\Riyadh\\riyadh.osm.pbf", gdb + r"\\Metro_Lines", gdb + r"\\Metro_Stops", ["Metro"])\n',
        )],
    },
    "OrderStopsAlongLines": {
        "summary": "Puts the stops of your own transit data in travel order along its lines.",
        "usage": [
            "Use it for data from a transit agency that has lines and stops but no usable stop sequence. For "
            "lines in OpenStreetMap, use Import OSM Transit Lines.",
            "Each direction of a line must be one feature, drawn in the direction of travel. If the line "
            "number is the same in both directions, also choose the direction field.",
            "A stop is placed on the line that its fields name when it lies within 60 m of it. It is also placed "
            "on other lines that pass within 30 m in about the same direction (45 degrees), because such data "
            "often names one line per stop. recorded is 0 for these.",
            "Where a line goes out and back on one street, the driving side tells which pass the stop is for.",
            "A line that calls twice at one stop gets it once. Check loops on the map.",
        ],
        "tags": ["public transport", "bus", "stop order", "sequence", "line"],
        "params": {
            "in_lines": ("The lines, one feature per direction.", None),
            "line_fields": ("The fields that identify a line, such as line number and direction.", None),
            "in_stops": ("The stops. Each names one line.", None),
            "stop_line_fields": ("The fields of the stops with the same values as Line Fields, in the same order.",
                                 None),
            "out_line_stops": ("The point feature class to write (WGS 84), with one point per line and stop. "
                               "It must be a new name.", None),
            "stop_name_field": ("The field with the stop name, to copy to the result.", None),
            "driving_side": ("The side of the road that buses drive on, where the stops are. Default: Right.",
                             'String. "Right" (default) or "Left".'),
        },
        "examples": [(
            "OrderStopsAlongLines example (stand-alone script)",
            "Orders bus stops along lines that are identified by number and direction.",
            _IMPORT +
            'gdb = r"C:\\GIS\\City\\City.gdb"\n'
            'arcpy.osm2network.OrderStopsAlongLines(\n'
            '    gdb + r"\\Bus_Lines", ["line", "direction"], gdb + r"\\Bus_Stops", ["line", "direction"],\n'
            '    gdb + r"\\Bus_Line_Stops", "stop_name")\n',
        )],
    },
    "FindNearestStations": {
        "summary": "Finds the nearest stations of each origin on foot, by car or by bicycle, and saves the "
                   "routes to them.",
        "usage": [
            "The nearest station is the one with the shortest travel time on the network, not in a "
            "straight line. Each station appears once per origin, with its best entrance.",
            "The routes avoid private roads where they can, like every route of the travel mode.",
            "By car, the route ends on the road nearest to the entrance or stop. The tool does not look "
            "for parking; Drive, Park and Walk does.",
            "origin_gap and end_gap give the straight distance between the route and the origin or the "
            "station. A large value means that OpenStreetMap has no road or path there, and that part "
            "is not in the travel time.",
            "The travel time ends at the entrance or stop. Walking inside the station and waiting are "
            "not included.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["public transport", "nearest station", "closest facility", "walking", "access"],
        "params": {
            "in_network": ("A network dataset made by this toolbox.", None),
            "in_origins": ("The points to start from, such as homes, schools or districts. Selected features "
                           "or a layer filter limit the points used.", None),
            "in_stations": ("The points written by Import OSM Stations.", None),
            "out_routes": ("The line feature class to write. It must be a new name. origin_id holds the "
                           "ObjectID of the origin and rank is 1 for the nearest station.", None),
            "travel_mode": ("How people get to the station: Walking (default), Driving or Cycling.",
                            'String. "Walking" (default), "Driving" or "Cycling".'),
            "station_count": ("How many different stations to find for each origin (1 to 100). Default: 1.", None),
            "max_minutes": ("Leave out stations that take longer to reach than this many minutes. Empty "
                            "(the default) sets no limit.", None),
            "station_types": _TYPES,
        },
        "examples": [(
            "FindNearestStations example (stand-alone script)",
            "Finds the 3 nearest metro stations within a 20-minute walk of each home.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'gdb = r"C:\\GIS\\Riyadh\\Riyadh.gdb"\n'
            'arcpy.osm2network.FindNearestStations(\n'
            '    gdb + r"\\OSM\\OSM_ND", gdb + r"\\Homes", gdb + r"\\Stations", gdb + r"\\ToMetro",\n'
            '    "Walking", 3, 20, ["Metro"])\n',
        )],
    },
    "ImportParking": {
        "summary": "Writes the parking places of an OpenStreetMap file and of your own layer as points that a car "
                   "can reach and leave on foot.",
        "usage": [
            "The points are the parking places of Drive, Park and Walk. The network is not changed.",
            "Give your own layer to add places that OpenStreetMap does not have. It can hold points, lines or areas. "
            "A place that both have is written once, with your name and number of spaces.",
            "A point lies where routes end: on a road inside the area, else at its mapped entrance, else on the nearest "
            "road within 50 m. The reached and gap_m fields show which rule was used and how far the place is.",
            "Places that are private or have no road near them are written with usable = 0. Drive, Park and Walk leaves "
            "them out. Places for customers count as usable.",
            "Use a definition query or a selection to leave out places of your layer, for example those for staff.",
            "Use the OSM file that the network was made from, but not one that was filtered to roads: it has no "
            "parking places. No network dataset or extension is needed.",
        ],
        "tags": ["parking", "car park", "park and ride", "OpenStreetMap", "own data"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "out_parking": ("The point feature class to write (WGS 84). It must be a new name.", None),
            "in_parking": ("Your parking places as points, lines or areas, in any coordinate system. For a car park "
                           "with one way in, a point at the entrance is best.", None),
            "name_field": ("The field of your layer with the name of the parking place.", None),
            "capacity_field": ("The field of your layer with the number of parking spaces.", None),
        },
        "examples": [(
            "ImportParking example (stand-alone script)",
            "Writes the parking places of OpenStreetMap and of a city layer.",
            _IMPORT +
            'arcpy.osm2network.ImportParking(\n'
            '    r"C:\\GIS\\City\\city.osm.pbf", r"C:\\GIS\\City\\City.gdb\\Parking",\n'
            '    r"C:\\GIS\\City\\City.gdb\\CarParks", "NAME", "SPACES")\n',
        )],
    },
    "DriveParkAndWalk": {
        "summary": "Finds for each trip the parking place with the shortest drive and walk together, and saves both "
                   "routes.",
        "usage": [
            "Every origin is a trip to every destination. The best parking place can be a little farther from the "
            "destination when it is much faster to drive to.",
            "The result has two lines for each trip and parking place: leg is Drive or Walk. total_min is the time of "
            "both together.",
            "The time to look for a free space and to park is not included. The tool does not know whether a place is "
            "full. Set Parking Places per Trip above 1 to see the next best places.",
            "A definition query on the parking layer limits the places, for example capacity >= 50 or fee = 'no'.",
            "end_gap is the straight distance from the end of a line to the parking place or the destination. A large "
            "value means that OpenStreetMap has no road or path there.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["parking", "car park", "driving", "walking", "park and walk"],
        "params": {
            "in_network": ("A network dataset made by this toolbox.", None),
            "in_origins": ("The points where the trips start. Selected features or a layer filter limit the points "
                           "used.", None),
            "in_destinations": ("The points where the trips end, such as shops, clinics or offices.", None),
            "in_parking": ("The points written by Import Parking.", None),
            "out_routes": ("The line feature class to write. It must be a new name. origin_id and dest_id hold "
                           "the ObjectID of the origin and the destination, and rank is 1 for the fastest place.", None),
            "max_walk": ("Leave out parking places that are a longer walk from the destination than this many minutes. "
                         "Default: 10.", None),
            "parking_count": ("How many parking places to save for each trip (1 to 20). Default: 1.", None),
        },
        "examples": [(
            "DriveParkAndWalk example (stand-alone script)",
            "Finds the 3 best parking places for each trip from the homes to the clinics.",
            _IMPORT + 'arcpy.CheckOutExtension("Network")\n'
            'gdb = r"C:\\GIS\\City\\City.gdb"\n'
            'arcpy.osm2network.DriveParkAndWalk(\n'
            '    gdb + r"\\OSM\\OSM_ND", gdb + r"\\Homes", gdb + r"\\Clinics", gdb + r"\\Parking", gdb + r"\\Trips",\n'
            '    10, 3)\n',
        )],
    },
    "CheckStreetsWithGPSTracks": {
        "summary": "Compares the streets of an OpenStreetMap file with recorded drives, shows which streets they "
                   "confirm, and proposes repairs.",
        "usage": [
            "Use your own tracks as GPX files or as a point layer, the positions of Mapillary images, or several of them. "
            "Every track point needs a time.",
            "A point layer can come from a vehicle tracking system or from your own street-level images. For a folder of "
            "photos, run Geotagged Photos To Points first and choose DateTime as the Time Field. The order in time gives "
            "the direction, so no direction field is needed. Do not use a layer made from Mapillary here: it "
            "is not your own data, and its terms apply.",
            "Your own tracks help most. Mapillary covers main roads well but few local streets: in Riyadh it had drives on "
            "65% of the motorway length and on less than 1% of the residential streets (December 2026).",
            "A drive proves that a street exists and is open in the driven direction. A street without a drive is not wrong, "
            "it is only not confirmed.",
            "Only drives by car count: a tenth of the recording must reach 25 km/h, and slow parts of two minutes are "
            "left out. One day of your own tracks is one "
            "drive, or one drive per vehicle when you choose the Vehicle or Driver Field.",
            "Three repairs are proposed, each from two drives or more: a one-way street with the wrong direction, a missing "
            "link where a street just ends, and a missing street. Look at them before you use them.",
            "Turn on Repair the Streets to write a copy of the OSM file with the sure proposals. To choose them yourself, "
            "leave it off and run Apply GPS Repairs on the proposals that you select. The input file is never changed.",
            "Repairs are applied only where your own tracks support them. The Mapillary terms do not allow use in connection "
            "with real-time navigation or route guidance, but they allow editing OpenStreetMap. The field edit_url opens "
            "the place in the OpenStreetMap editor.",
            "More drives per repair give fewer proposals, but not better ones: in a test on Riyadh with streets damaged on "
            "purpose, 9% of the proposed missing streets were wrong with 2 drives and 13% to 16% with 3 to 5, while 5 "
            "drives found only a fifth of the streets that 2 drives found. Look at the proposals in any case.",
            "Old tracks can follow roads that were rebuilt since. Keep Oldest Track Date recent.",
            "No network dataset or extension is needed. Name Mapillary (CC BY-SA 4.0) as the source when you share results "
            "made with it.",
        ],
        "tags": ["GPS", "GPX", "tracks", "Mapillary", "data quality", "OpenStreetMap", "repair"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "in_gpx": ("GPX files of drives by car, with a time on every point. A point every second is best. They are read on "
                       "your computer and are not sent anywhere.", None),
            "in_points": ("Your own track points, for example from vehicles or street-level cameras. They are read on your "
                          "computer and are not sent anywhere. A selection or a layer filter limits them.", None),
            "time_field": ("The date and time of each point: a date field, a text such as 2026-01-31T08:00:00Z, or seconds or "
                           "milliseconds since 1970. Needed with a point layer. Without a time zone it is read as UTC. "
                           "Shapefile date fields hold no time of day.", None),
            "trip_field": ("What tells one recording from another, for example a trip or a sequence of images. Choose it when "
                           "the layer has several at the same time.", None),
            "vehicle_field": ("What tells the vehicles or drivers apart. Two vehicles on one street on one day are then two "
                              "drives. The values are never written.", None),
            "mapillary_token": ("The client token of your own application. Register it for free at "
                                "https://www.mapillary.com/dashboard/developers. It is sent only to tiles.mapillary.com. "
                                "Leave it empty to use only your own tracks.", None),
            "mapillary_extent": ("The area in which to read Mapillary. The default is the area of the OSM file. One run reads "
                                 "up to 5,000 tiles, about 150 by 150 km near Riyadh.", None),
            "oldest_date": ("Older track points are left out. The default is two years ago.", None),
            "min_drives": ("How many drives a repair needs, from 2 (default) to 5. They must be of one source: your own "
                           "tracks and Mapillary are counted apart.", None),
            "out_streets": ("The driven streets as lines, with the number of drives in and against the permitted direction "
                            "and the day of the last one. It must be a new name.", None),
            "out_repairs": ("The proposed repairs as lines, drawn in the driven direction. sure = 1 means that nothing "
                            "speaks against the proposal; note tells what does. It must be a new name.", None),
            "repair_streets": ("Write a copy of the OSM file with the sure proposals that your own tracks support.",
                               "Boolean. True writes the repaired copy to out_osm_file. False (default) only checks."),
            "out_osm_file": ("The repaired copy: a new file of the same type as the input file. Use it to create or update "
                             "the network dataset.", None),
            "street_class": ("The road class of missing streets and links. It sets their default speed.", None),
        },
        "examples": [(
            "CheckStreetsWithGPSTracks example (stand-alone script)",
            "Checks a city with two recorded drives and writes a repaired copy.",
            _IMPORT +
            'arcpy.osm2network.CheckStreetsWithGPSTracks(\n'
            '    r"C:\\GIS\\City\\city.osm.pbf", r"C:\\GIS\\Drives\\monday.gpx;C:\\GIS\\Drives\\tuesday.gpx",\n'
            '    out_streets=r"C:\\GIS\\City\\City.gdb\\Driven", out_repairs=r"C:\\GIS\\City\\City.gdb\\Repairs",\n'
            '    repair_streets=True, out_osm_file=r"C:\\GIS\\City\\city-repaired.osm.pbf")\n',
        )],
    },
    "ApplyGPSRepairs": {
        "summary": "Writes a copy of an OpenStreetMap file with the proposed repairs that you accept.",
        "usage": [
            "The input is the Output Proposed Repairs of Check Streets With GPS Tracks. Select the proposals to apply, or "
            "set a definition query. Without either, all of them are applied, also those that are not sure.",
            "You may edit the lines and the fields drives and back before. A line with back = 0 becomes one-way in the "
            "direction in which it is drawn, and one with drives = 0 in the other direction.",
            "Proposals that rest on Mapillary only are left out, because its terms do not allow use in connection with route "
            "guidance. Correct them in OpenStreetMap with edit_url instead.",
            "Use the same OSM file that was checked. It is never changed.",
        ],
        "tags": ["GPS", "tracks", "repair", "OpenStreetMap"],
        "params": {
            "in_osm_file": _OSM_FILE,
            "in_repairs": ("The proposed repairs. Selected features or a layer filter limit the proposals used.", None),
            "out_osm_file": ("The repaired copy: a new file of the same type as the input file. Use it to create or update "
                             "the network dataset.", None),
            "street_class": ("The road class of missing streets and links. It sets their default speed.", None),
        },
        "examples": [(
            "ApplyGPSRepairs example (stand-alone script)",
            "Applies only the wrong directions.",
            _IMPORT +
            'layer = arcpy.management.MakeFeatureLayer(\n'
            '    r"C:\\GIS\\City\\City.gdb\\Repairs", "accepted", "kind = \'wrong direction\'")\n'
            'arcpy.osm2network.ApplyGPSRepairs(\n'
            '    r"C:\\GIS\\City\\city.osm.pbf", layer, r"C:\\GIS\\City\\city-repaired.osm.pbf")\n',
        )],
    },
    "DownloadOSMExtract": {
        "summary": "Downloads an OpenStreetMap extract (.osm.pbf) from a URL.",
        "usage": [
            "Get the link of a country or region extract from a site such as Geofabrik "
            "(download.geofabrik.de). The default URL is the small Monaco extract, useful for a "
            "first test.",
            "It connects only to the URL you enter.",
            "Large extracts take a while to download. To work on one city, clip a country extract "
            "with osmium first (see the user guide).",
        ],
        "tags": ["download", "Geofabrik", "extract", "OpenStreetMap"],
        "params": {
            "url": ("The address of the extract. It must start with https:// or http://.", None),
            "out_file": ("Where to save the downloaded file (.osm.pbf). It must be a new name.", None),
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
            "The tool stops when ArcGIS Pro has unsaved edits in any layer. Save or discard them first.",
            "Do not edit in ArcGIS Pro while the tool runs: ArcGIS Pro can drop the edit without a message.",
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
            "The tool stops when ArcGIS Pro has unsaved edits in any layer. Save or discard them first.",
            "Do not edit in ArcGIS Pro while the tool runs: ArcGIS Pro can drop the edit without a message.",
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
            "A network dataset with the same name in the same feature dataset is replaced when it is built on these roads "
            "alone. The tool stops before that when your own data uses its junctions.",
            "The tool stops when ArcGIS Pro has unsaved edits in any layer. Save or discard them first.",
            "Do not edit in ArcGIS Pro while the tool runs: ArcGIS Pro can drop the edit without a message.",
            "Requires the Network Analyst extension.",
        ],
        "tags": ["build", "network dataset", "travel modes"],
        "params": {
            "in_roads": ("The road feature class written by Import OSM Roads. The network dataset is "
                         "created in its feature dataset.", None),
            "network_name": _ND_NAME,
            "out_template": ("An XML file to save the network dataset template to. Optional. It must be a new name.", None),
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
