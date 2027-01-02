# User guide

This guide takes you from a fresh ArcGIS Pro project to a routable network dataset, then shows
how to check it, use it and keep it up to date. The screenshots show ArcGIS Pro 3.8 and an
extract of Al Khobar, Saudi Arabia. Earlier dialogs may show fewer options.

- [Before you start](#before-you-start)
- [Step 1. Download the toolbox](#step-1-download-the-toolbox)
- [Step 2. Add the toolbox to your project](#step-2-add-the-toolbox-to-your-project)
- [Step 3. Get OpenStreetMap data](#step-3-get-openstreetmap-data)
- [Step 4. Create a file geodatabase](#step-4-create-a-file-geodatabase)
- [Step 5. Create the network dataset](#step-5-create-the-network-dataset)
- [Step 6. Check the network](#step-6-check-the-network)
- [Step 7. Solve a route](#step-7-solve-a-route)
- [Step 8. Update the network with newer data](#step-8-update-the-network-with-newer-data)
- [Optional: run the stages one by one](#optional-run-the-stages-one-by-one)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)

## Before you start

| You need | Notes |
|---|---|
| ArcGIS Pro 3.x | Tested on 3.7 and 3.8 |
| A geodatabase | A file geodatabase, or an enterprise geodatabase in PostgreSQL, SQL Server or Oracle (see [Tested geodatabases](#tested-geodatabases)) |
| Network Analyst extension | Needed to create, update and check the network. Importing roads works without it |
| License level | Basic for a file geodatabase, Standard or Advanced for an enterprise geodatabase (see [Licensing](#licensing)) |
| An OpenStreetMap extract | `.osm.pbf` (recommended) or `.osm` XML. Start with a small area |
| A local folder for your data | The examples use `C:\GIS` |

The toolbox needs no extra Python packages and no other software. It uses the internet only in the
optional **1. Download OSM Extract** tool, and in **Check Streets With GPS Tracks** when you give a Mapillary token.

### Tested geodatabases

| Geodatabase | DBMS and version | Geodatabase release | ArcGIS Pro | Create | Check | Refresh |
|---|---|---|---|---|---|---|
| File geodatabase | (none) | (file) | 3.8 | Passed | Passed | Passed |
| File geodatabase | (none) | (file) | 3.7 | Passed (Monaco) | Passed (Monaco) | Not tested |
| Enterprise | PostgreSQL 18.7 with PostGIS 3.7.0 | 12.2 | 3.8 | Passed | Passed | Passed |
| Enterprise | Microsoft SQL Server 2022 (16.0, CU27) | 12.2 | 3.8 | Passed | Passed | Passed |
| Enterprise | Oracle AI Database 26ai Free (23.26.3) | 12.2 | 3.8 | Passed | Passed | Passed |

The Refresh column covers the original Update workflow. The two upgrade actions are
separate workflows. See [Enterprise geodatabases](enterprise-geodatabases.md).

### Licensing

| Tool | Network Analyst | ArcGIS Pro level, file geodatabase | ArcGIS Pro level, enterprise geodatabase |
|---|---|---|---|
| Check OSM Data Quality | no | Basic | Standard to save the problems in it |
| Merge Streets With OSM | no | Basic | Standard to save the new streets and review points in it |
| 1. Download OSM Extract | no | Basic | (writes a file) |
| 2. Import OSM Roads | no | Basic | Standard |
| 3. Add OSM Attribute Indexes | no | Basic | Basic |
| 4. Build OSM Network Dataset, Create OSM Network Dataset | yes | Basic | Standard |
| Update OSM Network Dataset | yes | Basic | Standard |
| Check OSM Network | yes | Basic | Standard to save the routes in it |
| Publish OSM Routing Services | yes | Basic | Basic |
| Solve OD Cost Matrix in Parallel | yes | Basic | Standard to save the table in it |

Where these come from in the Esri documentation:

- The **Network Analyst** extension is required at every license level by
  [Create Network Dataset](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/create-network-dataset.htm),
  [Create Network Dataset From Template](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/create-network-dataset-from-template.htm),
  [Build Network](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/build-network.htm) and
  [Dissolve Network](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/dissolve-network.htm). The toolbox also needs it to solve
  routes (Check OSM Network) and to share network analysis services. The tools that need it are
  turned off in ArcGIS Pro when the extension is not available.
- **Standard** (or Advanced) is required to create or delete feature classes, feature datasets,
  tables or other items in an enterprise geodatabase
  ([ArcGIS Pro license levels](https://pro.arcgis.com/en/pro-app/latest/get-started/license-levels.htm), "Create enterprise geodatabases and modify schema"), and by
  [Register As Versioned](https://pro.arcgis.com/en/pro-app/latest/tool-reference/data-management/register-as-versioned.htm) (Basic: No), which Create and
  Update use in an enterprise geodatabase. In a file geodatabase every tool runs with Basic.
- **Publishing** also needs the Network Analyst extension licensed on the ArcGIS Server site that
  hosts the services ([Publish routing services](https://enterprise.arcgis.com/en/server/latest/develop/windows/publishing-routing-services.htm));
  see [Publish routing services](publish-routing-services.md).

Testing used ArcGIS Pro Advanced with Network Analyst. The Basic and Standard columns follow the
Esri licensing pages above and have not been run separately.

## Step 1. Download the toolbox

1. Click the green **Download** button at the top of the
   [README](../README.md), or open the repository's **Releases** page and download the latest
   `osm2network-arcgis-pro-<version>.zip` from **Assets**.
   You can also use **Code** > **Download ZIP** on the repository page to get the current
   development version.
2. Extract the ZIP to a local folder, for example `C:\GIS`. You get:

   ```
   C:\GIS\osm2network-arcgis-pro-0.8.0
   ├── OSM2Network.pyt      the toolbox you add to ArcGIS Pro
   ├── osm2network\         the code the toolbox uses: keep it next to the .pyt
   ├── docs\                this guide and the reference pages
   ├── README.md
   └── CHANGELOG.md ...
   ```

Keep `OSM2Network.pyt` and the `osm2network` folder together. Moving the `.pyt` on its own
breaks the toolbox.

## Step 2. Add the toolbox to your project

1. Open or create an ArcGIS Pro project.
2. In the **Catalog** pane, right-click **Toolboxes** and choose **Add Toolbox**.

   ![Toolboxes context menu with Add Toolbox](images/install-add-toolbox-menu.png)

3. Browse to the extracted folder, select **OSM2Network.pyt** and click **OK**.

   ![Add Toolbox dialog with OSM2Network.pyt selected](images/install-add-toolbox-browse.png)

4. ArcGIS Pro asks whether you trust the Python toolbox. Click **Yes** if you got it from a source
   you trust. Tick *Consider the file safe and do not ask again* if you do not want to see the
   question every time the project opens.

   ![ArcGIS Pro asks to trust the Python toolbox](images/install-trust-prompt.png)

5. Expand **OSM2Network.pyt**. The main tools are at the top level; the four stages of the
   process are under **Step by step**.

   ![OSM2Network toolbox expanded in the Catalog pane](images/install-toolbox-in-catalog.png)

| Tool | Use it to |
|---|---|
| **Create OSM Network Dataset** | Build a new network dataset from an OSM file. This is the tool most people need |
| **Update OSM Network Dataset** | Refresh roads, upgrade the current network or create an upgraded copy |
| **Check OSM Network** | Solve random test routes and report how many succeed |
| **Solve OD Cost Matrix in Parallel** | Find the exact time and distance between many origins and destinations |
| **Step by step** > 1 to 4 | Run the same process one stage at a time |

Every tool has built-in help, like the ArcGIS Pro system tools: in a tool's dialog, hover over
or click the **(i)** icon next to the tool name or next to a parameter to read what it does, its
default and how to use it. Keep the `OSM2Network*.pyt.xml` files next to `OSM2Network.pyt`: they
hold that help.

![The (i) help of the Input OSM File parameter in Create OSM Network Dataset](images/tool-help-parameter.png)

To add the toolbox to every new project, right-click it in Catalog and choose
**Add To All New Projects**.

## Step 3. Get OpenStreetMap data

Pick one:

- **Download a ready extract.** [Geofabrik](https://download.geofabrik.de/) publishes daily
  extracts per continent, country and region. Download the `.osm.pbf` file for your area.
- **Use the toolbox.** Open **Step by step** > **1. Download OSM Extract**, paste the URL of an
  extract and choose where to save it.

  ![Download OSM Extract dialog](images/tool-1-download-osm-extract.png)

Size matters: a city or a small country takes seconds, a large country can take many minutes and
several GB of memory. If you only need part of a country, clip the extract first, for example
with `osmium extract`.

The examples in this guide use Al Khobar: the Geofabrik GCC States extract
(`https://download.geofabrik.de/asia/gcc-states-latest.osm.pbf`) clipped to the city with
`osmium extract -b 50.15,26.20,50.25,26.33`, about 5 MB, saved as
`C:\GIS\AlKhobar\al-khobar.osm.pbf`. The project and its geodatabase are
`C:\GIS\AlKhobar\AlKhobar.aprx` and `C:\GIS\AlKhobar\AlKhobar.gdb`.

## Step 4. Create a file geodatabase

The network is written to a file geodatabase that must already exist. Use the project's default
geodatabase, or create one: in **Catalog**, right-click **Databases** (or a folder) and choose
**New File Geodatabase**.

![Databases context menu with New File Geodatabase](images/setup-new-file-geodatabase.png)

Use one geodatabase per network. Feature class names are unique across a whole file geodatabase,
so two imports cannot share one.

Keep the geodatabase on a local disk. In a shared network folder each step of ArcGIS Pro can take many times longer, so
make the network locally and copy the finished geodatabase to the folder.

You can also write to an enterprise geodatabase (PostgreSQL, SQL Server or Oracle) through a
database connection file (`.sde`). See [Enterprise geodatabases](enterprise-geodatabases.md).

## Step 5. Create the network dataset

1. Double-click **Create OSM Network Dataset**.
2. Fill in the parameters:

   ![Create OSM Network Dataset dialog](images/tool-create-osm-network-dataset.png)

   | Parameter | What to enter |
   |---|---|
   | Input OSM File | Your `.osm.pbf` or `.osm` file |
   | Output Geodatabase | The geodatabase from step 4 |
   | Feature Dataset Name | Default `OSM` |
   | Network Dataset Name | Default `OSM_ND` |
   | Coordinate System | Leave empty to use the WGS 84 UTM zone at the center of your data, or pick a projected coordinate system. Your own layers in the feature dataset keep its system |
   | Overwrite Existing Feature Dataset | Tick to replace an earlier run in the same geodatabase |
   | Keep Only the Largest Connected Network | Leave ticked. It stops routes from failing on small isolated pieces of road. See [how it works](how-it-works.md#largest-connected-network) |
   | Time Zone | The Windows time zone of the roads, for example `Arab Standard Time` for Saudi Arabia. Times of day in analyses are read in this time zone. Default `UTC` |
   | Car Speed Profile | `Generic` (default) uses 80% of the tagged speed limit or a road class default. `Saudi Arabia` uses [measured speeds by road class](data-model.md#speeds), even on roads with `maxspeed` |
   | Driving Side | Choose **Right** (default) or **Left** for the whole network. This determines which [turns cross oncoming traffic](data-model.md#network-dataset). |
   | Traffic Profiles (CSV) | Leave empty for time-independent speeds. For [historical traffic](traffic-profiles.md), use a file geodatabase, set the roads’ time zone and supply 168 hourly values, one for each hour of the week. |
   | Slow Untagged Roads in Urban Areas | In `Generic`, leave this checked to reduce speeds on untagged urban roads. `Saudi Arabia` does not use it. See [Urban density](data-model.md#urban-density) |

3. Click **Run**. When the tool finishes, the network dataset is added to the map.

   ![The new network dataset on the map with the run details](images/run-create-result.png)

4. Click **View Details** > **Messages** to see what the tool did. For Al Khobar (with
   the Saudi Arabia speed profile): 6,036 OSM ways became 18,419 network edges, and the whole
   run took about 26 seconds.

   ![Messages of Create OSM Network Dataset](images/run-create-messages.png)

The geodatabase now holds the feature dataset with the roads, the network dataset and its
junctions:

![Catalog showing AlKhobar.gdb with the OSM feature dataset](images/run-create-catalog.png)

| Item | What it is |
|---|---|
| `OSM` | Feature dataset in the chosen projected coordinate system |
| `Roads` | One line per network edge, with OSM attributes, access, direction and travel times |
| `OSM_ND` | The network dataset with the Driving, Walking, Cycling and Driving Distance travel modes |
| `OSM_ND_Junctions` | Junctions created when the network was built |

Every field and rule is described in [data-model.md](data-model.md).

## Step 6. Check the network

1. Double-click **Check OSM Network**.
2. Set **Input Network Dataset** to the network from step 5. Optionally set **Output Routes** to
   save the test routes as a line feature class.

   ![Check OSM Network dialog](images/tool-check-osm-network.png)

3. Click **Run**. The tool picks random points on the edges each travel mode may use and solves a
   route between each pair. On Al Khobar all 150 routes solve:

   ![Check OSM Network messages: 50 of 50 routes solved for each travel mode](images/run-check-messages.png)

   With **Output Routes** set, the routes are drawn on the map:

   ![Test routes drawn on the Al Khobar network](images/run-check-map.png)

A few failures on a large area are normal (for example ferries or private roads at the edge of
the extract). Many failures usually mean the extract is clipped badly or *Keep Only the Largest
Connected Network* was turned off.

## Step 7. Solve a route

The network works with every Network Analyst solver: Route, Service Area, Closest Facility,
OD Cost Matrix, Location-Allocation and Vehicle Routing Problem.

**In ArcGIS Pro**

1. On the **Analysis** tab, open **Network Analysis** > **Network Data Source** and select the
   `OSM_ND` network dataset (or its layer in the map).
2. Choose **Network Analysis** > **Route**. A Route layer is added to the map.
3. On the **Route Layer** tab, set **Mode** to **Driving**, **Walking** or **Cycling** (or
   **Driving Distance** for the shortest instead of the fastest car route).
4. Click **Create Features** and add two or more stops on the map.
5. Click **Run**.

Routes between the Khobar Water Tower and Al-Rashed Mall, one per travel mode:

| Driving | Walking | Cycling |
|---|---|---|
| ![Driving route](images/map-route-driving.png) | ![Walking route](images/map-route-walking.png) | ![Cycling route](images/map-route-cycling.png) |
| 9.5 min, 8.87 km | 81.0 min, 6.75 km | 27.9 min, 6.97 km |

**In Python** (the Python window in Pro, or `propy.bat`):

```python
import arcpy

nd = r"C:\GIS\AlKhobar\AlKhobar.gdb\OSM\OSM_ND"
route = arcpy.nax.Route(nd)
route.travelMode = arcpy.nax.GetTravelModes(nd)["Walking"]
# add stops with route.insertCursor(arcpy.nax.RouteInputDataType.Stops, ...)
result = route.solve()
print(result.solveSucceeded)
```

**As a service:** share the network dataset as a routing service on ArcGIS Enterprise. Follow
Esri's documentation for your Enterprise version.

### Find the nearest station

1. Run **Stations** > **Import OSM Stations** on the same OSM file. Use the original extract: one
   that was filtered to roads has no stations.
2. Run **Stations** > **Find Nearest Stations** with the network, your origin points and the
   stations. Choose the travel mode, how many stations to find and, if you like, a time limit.

Each route ends at the best entrance of the station, or at the bus stop. Check `origin_gap` and
`end_gap` in the result: a large value means that OpenStreetMap has no road or path there. The
rules are in the [data model](data-model.md#stations).

### Show the lines of the stations

Run **Stations** > **Import OSM Transit Lines** on the same OSM file. It writes each direction of a
line, and the stops of each line in travel order. Join its stops to the stations with the `station`
field to see which lines serve a station. The lines have no times.

If OpenStreetMap has no stops for your bus lines and you have the agency's lines and stops, run
**Stations** > **Order Stops Along Lines** on them. Each direction must be one line, drawn in the
direction of travel.

### Drive, park and walk

1. Run **Parking** > **Import Parking** on the same OSM file, not one that was filtered to roads. If
   you have your own parking layer (points, lines or areas), add it: your places are added to those of
   OpenStreetMap, and a place that both have is written once.
2. Look at the points with `usable` = 0. They are private, or no road is near them.
3. Run **Parking** > **Drive, Park and Walk** with the network, your origins, your destinations and the
   parking points. Choose the longest walk and how many places to save for each trip.

Each trip has a line for the drive and one for the walk, and `total_min` is the time of both. The time
to look for a free space is not included. The rules are in the [data model](data-model.md#parking).

### Confirm and repair streets with GPS tracks

If you have recorded drives, compare the streets with them before you create or update the network.
To [add your own streets](#add-your-own-streets) too, do that first and check the merged file.

1. Run **GPS Tracks** > **Check Streets With GPS Tracks** with the OSM file and your GPX files. Every
   point needs a time.
   Tracks in a point layer work too, for example from your vehicles or your own street-level images: choose
   the layer and its **Time Field**, and the fields that tell trips and vehicles apart if it has them.
2. To add Mapillary, [register an application](https://www.mapillary.com/dashboard/developers) and give its
   client token. Mapillary has few drives on local streets, so your own tracks help more.
3. Look at **Output Driven Streets** (what the drives confirm) and **Output Proposed Repairs**.
4. Turn on **Repair the Streets** to write a copy of the OSM file with the proposals that have `sure` = 1.
   To choose them yourself, select proposals and run **Apply GPS Repairs**.
5. Run the check again on the repaired copy: an added street can show the next gap.
6. Create or update the network from the repaired copy.

Repairs that rest on Mapillary only are not applied, because of its [terms](https://www.mapillary.com/terms).
Open `edit_url` and correct the street in OpenStreetMap: everyone gets the repair, and you get it with your
next extract. The rules are in the [data model](data-model.md#gps-tracks).

### Add your own streets

Does your city have newer streets, or better names, than OpenStreetMap? Merge them into the OSM
file before you create or update the network. To try it first, follow the
[worked example](merge-your-streets.md) with two small files of open data.

1. Run **Merge Streets With OSM**. Choose the OSM file, your street layer and a new output file.
2. The tool fills in **Field Mapping** and **Value Mapping** with a proposal. For example it maps
   your class field to `highway`, and your value `Arterial` to `primary`. Correct what is wrong and
   choose `(ignore)` for values that say nothing.
3. Give a feature class for **Output Review Points** and, if you like, **Output New Streets**, and
   run the tool.
4. Look at the review points with `priority` 1. The `advice` field says what to do. Fix your layer
   and run the tool again, with new output names, until you are satisfied.
5. Use the output file in **Create OSM Network Dataset** or **Update OSM Network Dataset**.

How it decides:

- A street in both sources keeps the OpenStreetMap line, class, direction and turn restrictions. It
  takes your name and speed limit. The Saudi Arabia speed profile does not use speed limits.
- To set the driving time yourself, map the field with the speed that cars really drive (km/h) to
  `average_speed`. Every speed profile uses it as it is. Do not map a speed limit to it: times would
  be too short. A street gets one speed for both directions, unless each direction is its own line in
  OpenStreetMap.
- A street only in your layer is added and joined to the streets it meets, but never to the middle
  of a bridge, a tunnel, a motorway or a trunk road.
- A new street that stops short of the street it points at is joined to it, up to 10 m away, when no car
  could reach it otherwise or when it is one-way: a one-way street cannot end nowhere. Any other loose
  end may be a real dead end, with a wall or a gate, so the link is only suggested. **Output Links of
  Loose Ends** draws every link with its `status`, `gap_m` and `reason`. If you know that your layer stops
  short of its junctions, choose `Join all`. A link never crosses a street or a median, also when your
  street already stops in the middle of a divided road, and never meets
  a bridge, a tunnel, a motorway or a trunk road. The end of your own motorway or trunk road is only
  suggested too. A wall, building, railway or water that
  OpenStreetMap has in between stops the join, and `reason` names it for gaps up to 10 m. Ends within 3 m of a street count as
  drawn on it and are always joined. Many walls are not in OpenStreetMap,
  so look at the joins before you rely on them.
- **Your Land Parcels** makes this safer where you have them. Choose the field with the land use, and check
  the use that the tool proposes for each value:

  | Use | Join for cars | Join for walking |
  |---|---|---|
  | Building plot | no | no |
  | Park | no | yes |
  | Passage for walking | no | yes |
  | Street | yes | yes |
  | Unknown | only suggested | only suggested |

  Without a land use field every parcel is `Unknown`. In many layers the land of a street is a parcel
  too, so nothing is joined there without a land use. A passage without a path, in OpenStreetMap or in your
  layer, is listed as `passage without a path`; no path is added by itself. The parcels must lie in the
  right place on OpenStreetMap: the tool does not move them.
- **Move Streets off Plots and Sidewalks** is for a layer whose new streets are drawn some metres beside
  their true place. It needs building plots, **Your Sidewalks**, or both, that lie in the right place on
  OpenStreetMap. First the tool aligns your layer with OpenStreetMap as always. A new street that still
  runs up to 3 m deep over them (2 m for a service road) is moved to the middle of the free strip between
  the two sides, plots first and then sidewalks. Its junctions move with it, and an end that meets an
  OpenStreetMap street slides along that street. A street also stays when its move would take it across a
  building, water, wall or railway of OpenStreetMap that it did not cross before, or would change which
  streets meet. To be sure of that, the tool merges several times and compares the finished network with
  the one without the move, so this option makes the merge some 5 to 8 times slower. A difference that is
  left is listed as `junction changed by the move`. Nothing moves when there is no strip between two
  sides, when another street already runs in it, in your layer or in OpenStreetMap, or when the street is
  deeper on a plot: then the plot may be the wrong one. Streets that OpenStreetMap has, bridges, tunnels
  and paths stay. Your layer is not changed. Each street that moved sideways by 1 m or more is listed as
  `moved off plots or sidewalks`, with the metres. A street that is off but touches no plot or sidewalk
  is not noticed. The two sides of a divided road stay as well. Where open ground lies between the street
  and the plots across it, up to some 20 m wide, the middle may not be the true place: check those review
  points first.
- Every match with an OpenStreetMap street gets a probability from the distance, the angle, the length, the
  name, the class and your other lines. The tool learns from your layer what each sign is worth. Below 50% your name
  and speed are not used. A line with such a match on more than half of its known part is in the review points.
- One line in the middle of a divided road stands for both sides. The U-turns of OpenStreetMap stay. A new
  street that ends on that line is joined to the side it comes from, so that it opens no median, and the
  place is listed for review. At junctions of several one-way roads, check the new streets yourself.
- A street of yours that OpenStreetMap has as a pedestrian street, or that lies right on a footpath or
  cycle path, is not added. It would let cars through. The place is in the review points.
- Without a direction field, a new street is open in both directions.
- Footbridges, crossings and footpaths can be in the same layer or in one of their own: map their value
  to `footbridge`, `crossing` or `footway` in **Value Mapping**. They are for walking and never open a road
  to cars. A line without a class counts as a street, so choose `footbridge`, `crossing` or
  `footway` under **Class of Streets Without a Class** for a layer that holds only those.
- Each end of a footbridge or crossing joins the nearest way for walking, up to 15 m away, and the loose
  end of a footpath up to 5 m. A footbridge does not join the road below it. An end with nothing to join
  is in the review points.
- Streets more than 3 km from every street of the OSM file are left out, so a layer of the whole
  country works with a city file.

The better your lines are drawn, the better the result. With lines within about 1 m of the true
street, most routes match a complete network. Lines that are 3 m off, or that stop short of the
junctions, leave more gaps to review.

When you get newer OpenStreetMap data, run the tool again on the new file with the same layer and a new output name. The
merged file is derived from OpenStreetMap: if you publish it, the
[ODbL](https://opendatacommons.org/licenses/odbl/) applies. Do not upload it to OpenStreetMap.

## Step 8. Update the network with newer data

Open **Update OSM Network Dataset**. Select **Network Dataset to Update** and a **New OSM File**
covering the same area. Use the original speed profile, urban speed setting and connected
network option unless you intend to change how the tool calculates speeds or access.

### Choose an update action

New imports store the OSM node identifiers and endpoint levels. **Use Endpoint Levels**
is on by default in Create and Build. Clear it only to reproduce horizontal endpoint
connectivity. When upgrading an older network, Preview lists the new fields and modes.
Upgrading a current network retains its choice of connectivity. Refreshing an old network
keeps its original costs and schema. Build on pre-0.7 roads also retains legacy behavior.

Before replacing any roads, [export a segment snapshot](data-model.md#segment-history)
if the network supports it. Compare public entrances, stop
locations and both reachable and prohibited movements after any change. Confirm
the service still references the same source, stop affected readers for exclusive
maintenance, keep the data store registered and use the recovery copy if validation fails.
A copied service needs its own data update.

| Update Action | When to use it | What changes |
|---|---|---|
| **Refresh existing network** (default) | The roads changed and the network definition still fits | Replaces OSM data at the same path and keeps the existing definition and travel modes |
| **Upgrade current network** | You need new fields, modes or turn slots at the existing path | Checks a recovery backup, upgrades the definition and reloads the OSM data |
| **Create upgraded copy** | You want to compare results before switching over | Writes the upgraded network in a separate geodatabase and leaves the original in place |

All three actions load roads, barriers and turn restrictions from the extract into the
destination. For local edits to those rows, see [Your own edits](#your-own-edits).
For [historical traffic](traffic-profiles.md#updating-roads-and-profiles), keep the destination in
a file geodatabase.

**Refresh existing network** requires no new parameters in existing scripts. In an enterprise geodatabase,
**Enterprise Geodatabase Update Method** selects [Rebuild or In place](enterprise-geodatabases.md#updating)
for this action only. Both methods replace source rows. Keep a tested backup before refreshing.
Use [Preview Publish](publish-routing-services.md#before-you-start) before deployment.
For an independent service, use **Reference Registered Data** to keep the server on a
registered workspace. Choose **Validate existing standalone service** after refresh
to check four solvers without publishing again.

For published networks, follow the [service maintenance steps](publish-routing-services.md#update-a-published-network)
before running the tool. Click **Run**, review the messages and run **Check OSM Network**.

### Preview and apply an upgrade

1. Select either upgrade action. Check **Preview Upgrade** and click **Run**. Read
   **View Details > Messages** for the proposed changes and blockers. Preview reads the network
   and extract without writing data or producing an output network. Both destination fields
   can be left blank during preview.
2. Check compatibility. An upgrade requires a compatible network created by OSM2Network 0.2.0
   or later with the road, barrier and turn sources and the standard `RoadClass` evaluators.
   The tool preserves compatible travel modes, including custom modes. If the source is
   incomplete or `RoadClass` is customized, use **Create OSM Network Dataset** in a new
   geodatabase and review the customizations separately.
3. Clear **Preview Upgrade** and prepare the destination.
   - **Create upgraded copy** requires **Target Geodatabase**. Select an empty `.gdb` or an
     `.sde` connection to a dedicated empty owner schema in a separate workspace. Another
     connection to the same workspace does not qualify. The tool can read the source without
     an exclusive lock.
   - **Upgrade current network** requires **Backup Folder**. Select an existing writable
     folder outside the geodatabase. Close maps, tables and other readers and stop only
     services using this network. Follow the [enterprise requirements](enterprise-geodatabases.md#upgrading)
     for ownership, versions and database backups.
4. Click **Run**. Review warnings, run **Check OSM Network** on the result and compare known
   routes and service areas. Check a ferry or restricted turn where applicable. For an upgraded
   copy, point clients to it only after validation. The tool does not switch services or maps.

The following example previews a copy without selecting a destination. Adjust the paths
and profile to match the network.

```python
import arcpy

arcpy.ImportToolbox(r"C:\GIS\osm2network-arcgis-pro-0.8.0\OSM2Network.pyt")
plan = arcpy.osm2network.UpdateOSMNetworkDataset(
    r"C:\GIS\AlKhobar\AlKhobar.gdb\OSM\OSM_ND",
    r"C:\GIS\AlKhobar\alkhobar-new.osm.pbf",
    speed_profile="Saudi Arabia",
    update_action="Create upgraded copy",
    preview_upgrade=True,
)
print(plan.getMessages())
```

For a copy, set `preview_upgrade=False` and supply `target_gdb`. To upgrade at the current
path, use `update_action="Upgrade current network"` with `backup_folder` after previewing
that action. Keep the original positional arguments and pass the new options by keyword.

### Compare routes before and after

An update can close a street or cut a bridge without any error. Fixed trips show it:

1. Before the update, run **Test routes** > **Save Test Routes**. Give a line layer with one line from the
   start to the end of each trip that matters to you, or leave it empty for 200 random trips. Save the
   result in a geodatabase, outside the feature dataset of the network.
2. Update the network, or create it again from a merged file.
3. Run **Test routes** > **Compare Test Routes** with the updated network and the saved routes.

| `change` | Meaning |
|---|---|
| Broken | The trip has no route any more |
| End moved | The trip now starts or ends more than 50 m away: the street there is gone or closed. If the time changed mostly on another part of the trip, it is Slower or Faster instead |
| Slower, Faster | The time changed by at least **Smallest Change (%)** and **Smallest Change (minutes)** |
| Other way | The time did not reach both limits (10% and 1 minute unless you change them), but at least that percentage of the route is on other roads |

**Output Places** has one point for all the trips that changed on the same stretch. Start with the point
that has the most trips. A trip that lost two roads is shown at the first one, so compare again after a repair.
Where two roads run less than 10 m apart, the point can be a block away from the cause: look at the streets around it too.
**Output Changes** has the old and the new stretch of each trip. A change is not
always a mistake, so look at the place before you repair anything. If the changes are right, run **Save
Test Routes** again with the saved routes as **Your Trips** and a new output name. That is the new starting
point. Each run needs [new output names](#output-names).

A trip that fits no row of the table is not listed. To see every change, also a short detour around a closed
street, set both limits close to zero.

Only roads that a trip uses are watched. How the comparison works and how well it finds a cause is in
[Data quality](quality-and-benchmark.md#test-routes-on-your-own-network).

### Recover a previous network

**Refresh existing network** removes the network while it writes the new roads. If the run is stopped in that time (ArcGIS
Pro is closed or the computer restarts), the network is missing and the roads can be incomplete. In a file geodatabase
the network definition is then in `<geodatabase>.gdb_<network>_recovery.xml` beside the geodatabase. Run
[Create Network Dataset From Template](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/create-network-dataset-from-template.htm)
with that file and the feature dataset, then run the update again. The file is deleted when an update or a new network
succeeds.

If that does not work, or there is no such file, make the network again:

1. Copy the layers that you want to keep to a new geodatabase first, also **Roads** when you edited it, and
   **Roads_Edits** and **Roads_Original**, which bring [your edits](#your-own-edits) back. Copy **Roads_Drawn** too when it is
   there: it has the lines of the streets that you drew. Keep these names, outside any feature dataset.
   Give the copy of **Roads** another name, such as **Roads_saved**. ArcGIS Pro can add the copies to your map: remove them
   there, or the next step stops. If **Roads** cannot be copied, go on with the other layers. A failed **Overwrite** can make a damaged feature dataset
   unreadable.
2. Run **Create OSM Network Dataset** with **Overwrite Existing Feature Dataset**. If it names an empty layer that the
   stopped run left, such as **Roads_Barriers**, delete that layer and run it again.
3. If the tool fails or refuses for any reason, create the network in the new geodatabase and leave the damaged one. This is
   also the way when it says that ArcGIS Pro did not delete the network or the old layers completely, that
   `<network>_Junctions` already exists, or after ERROR 030168. Edits that you
   made after the run failed are only in your copy of **Roads**: make them again.

The damaged network can still be listed after a stopped run. Then the tools show other errors, such as 000229, 030060 or "No
line source found", and the same steps help.

**Upgrade current network** creates a unique subfolder under **Backup Folder** with the
original network definition (`network.xml`) and a built, verified file geodatabase
(`recovery.gdb`) before changing the source. XML alone contains no source rows.
Choose a folder without `.gdb` in its name, because ArcGIS Pro can refuse to copy into it.
Keep the entire folder. It does not contain **Roads_Drawn**, saved test routes or your other layers: they stay in your
geodatabase, so keep it until you have copied them. To go back, copy `recovery.gdb` to the place where you want to work
and use the network in it. For enterprise data, the database administrator also needs a
tested native database backup.

There is no automatic rollback. If an upgrade fails after changes begin, keep affected
services stopped. Preserve the messages and the recovery folder. Restore a copy in a
separate scratch workspace or have the database administrator restore the database to
an isolated instance first. Check source counts, travel modes and known routes before
the owner restores the working network and reopens access.

## Optional: run the stages one by one

**Create OSM Network Dataset** runs stages 2 to 4 for you. Run them yourself when you want to
review or change the roads before the network is built, for example to fix attributes or remove
areas.

| Tool | What it does | Network Analyst |
|---|---|---|
| **1. Download OSM Extract** | Downloads an OSM file from a URL | no |
| **2. Import OSM Roads** | Reads the OSM file and writes the `Roads` feature class | no |
| **3. Add OSM Attribute Indexes** | Indexes the fields the network reads | no |
| **4. Build OSM Network Dataset** | Creates and builds the network dataset with costs, restrictions and travel modes | yes |

![Import OSM Roads dialog](images/tool-2-import-osm-roads.png)

![Add OSM Attribute Indexes dialog](images/tool-3-add-osm-attribute-indexes.png)

![Build OSM Network Dataset dialog](images/tool-4-build-osm-network-dataset.png)

**4. Build OSM Network Dataset** can also save the network template XML (*Save Template As*). You
can review it, or reuse it with Esri's **Create Network Dataset From Template** tool.

## Your own edits

The toolbox writes `Roads`, `Roads_Barriers` and `Roads_Turns` again each time you create the network with **Overwrite
Existing Feature Dataset** or run **Update OSM Network Dataset**. In a file geodatabase it keeps what you edited in the roads:

- The table `Roads_Original` at the root of the geodatabase is a compressed record of what the toolbox wrote. Do not edit or
  delete it: the tool compares the roads with it to find your edits.
- Do not rename `Roads`: the record goes with the name. After a rename the tool warns that it has no record, saves the old layers
  whole and does not put your edits back.
- Changed values, deleted streets and the values in fields that you added go into the new roads, before the tool looks for
  the largest connected network and builds the turns. The other values of a street still follow OpenStreetMap.
- The tool finds a street by its OSM way and the OSM nodes at its ends. So it also finds one that OpenStreetMap has cut,
  joined to another street, drawn the other way around or given another way id, also when only a part of it got another id. An
  edit on a street that OpenStreetMap joined to one with another way id is only listed.
- A car speed that you change in `car_kph` also changes `car_min`, which the network reads, unless you edited `car_min`
  yourself. A new `name` also changes `name_ar` and `name_en` where these only repeat the name.
- A time that you typed (`car_min`, `walk_min`, `bike_min`) is kept as a speed. When OpenStreetMap changes the length of the street,
  the time and `mine` change with it.
- When you open a street for another direction or mode, the tool computes its time. It does not add the delay of a signal or
  sign that OpenStreetMap gives for that direction only: type it in `ft_delay` or `tf_delay`.
- Streets that you draw in `Roads` are not put back. The tool collects them with their values in the layer `Roads_Drawn` at the root of
  the geodatabase. Run [Merge Streets With OSM](merge-your-streets.md) on this layer and the original OSM file, and update the network
  with the new file: that tool connects them to the streets that they meet. Do the same with each newer OSM file: an update with a
  file that they were not merged into leaves them out. Fields such as
  `car_ok` and `foot_ok` do not come along: set them in `Roads` after the update. When a drawn street replaces one that you
  deleted, delete its `added` row in `Roads_Edits` after the merge. Until then, or until you delete it once
  more, the deleted street stays. When a run fails and
  you change the line of a drawn street before the next run, `Roads_Drawn` has both lines: delete the old one.
- **Create upgraded copy** does not collect drawn streets. They stay in the network that you copied, and the tool says how many.
- Edits in `Roads_Signposts` and its streets table are lost without a message: the tool always writes them from OpenStreetMap.
- Moved lines are not put back. The street has the line of OpenStreetMap again, and `Roads_Edits` keeps yours.
- Values on a piece of a street that you cut are saved but not put back. A value that all
  pieces have counts for the whole street. When OpenStreetMap has cut a street, a delay or ferry time that you gave to the
  whole street is not put back, because nobody knows which piece it belongs to. An edited
  barrier or turn layer is saved whole, with `_Edited_` and the time in its name.
- A street that you deleted stays in the network while lines that you drew or changed lead from one of its ends to the other,
  up to 10 m beside them (less for a street shorter than 40 m). For example, you merged two streets, or drew the street again. Without it, the network would have a
  gap, because your lines are not in it.
- When you delete all streets at once, the next run loads them again from OpenStreetMap, with the edits of earlier runs.
- Values in a Blob, Raster or Timestamp Offset field that you added are not put back. The tool saves the old roads whole and says so.
- In a field of yours that has a default value, a street without a value gets the default in the new roads.
- When you turn the line of a one-way street around (Flip Line), its direction is the edit. The line itself stays as in
  OpenStreetMap, and so does a turned street without a one-way direction.
- [Merge Streets With OSM](merge-your-streets.md) numbers the streets of your layer, and their junctions with
  OpenStreetMap streets, again each time. An edit on such a street, or on the part of an OpenStreetMap street that begins or
  ends at such a junction, comes back only when the numbers and the place are the same in the new file. Otherwise it is
  `not in the network`: make it again.
- The tool does not take an empty value in a field that the network needs, for example `highway` or `oneway`,
  or the time of a mode that is open. It does not take negative times and delays either.
  `oneway` and `bike_oneway` are `FT` (along the line), `TF` (against it) or `B` (both), in capitals.
- A street that ArcGIS Pro only cut in two, where you [snapped a new street to
  it](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/network-dataset-street-editing.html), is not an edit.

Edits reach your routes only after you run
[Build Network](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/build-network.htm) or the next update.
Before the next update, a street that you draw needs its access (`car_ok`, `foot_ok`, `bike_ok` = 1) and also the minutes of each
open mode (`car_min`, `walk_min`, `bike_min`): without a time, it costs 0 minutes and draws routes to it. In the same way, a new
`car_kph` changes `car_min` only in the next update, so type `car_min` too when you need it earlier.

Save or discard your edits and close the map before you run a tool. The tools that replace roads stop at the start when there
are unsaved edits, in any layer of the project. Do not edit in ArcGIS Pro while a tool runs: ArcGIS Pro can drop the edit without
a message, also in another layer, and the tool can miss one that you save.

All edits are in the layer `Roads_Edits` at the root of the geodatabase. `field`, `original` and `mine` name the edited field
and hold both values. New and deleted streets have all their values in one text. The field `state` says what became of the edit:

| `state` | Meaning | What to do |
|---|---|---|
| `in the network` | Your value is in the new roads | Nothing |
| `now in OSM too` | OpenStreetMap has your value now, and the street follows it from here on. A name or time that would follow another edit of yours (`name`, `car_kph`, `car_ok`) keeps your value while that edit and this row are there. Look at it after the next update, and type it once more if it changed | Nothing |
| `in the network, but OSM changed it too` | Your value won. `osm_now` holds the other one | Compare them. Delete the row to keep yours, or type the value of `osm_now` in the roads |
| `changed again by the tool` | A later step replaced your value. For example, a street that you opened for cars is not connected to the largest car network | Connect the street in OpenStreetMap, or turn off **Keep Only the Largest Connected Network** |
| `the run did not finish` | The tool stopped before the new network was complete | Run it again before you edit more. If that fails, follow [Recover a previous network](#recover-a-previous-network) |
| `not in the network` | The street is gone from the file, or the edit cannot be put back yet | The tool tries again in each run. Delete the row to give the edit up |

To take an edit back, type the old value in `Roads` again. To take a deletion back, delete its row in `Roads_Edits`: the next
run puts the street of OpenStreetMap back. To keep your values without a review when OpenStreetMap changes the
same field, set `keep_edit` to 1 on the street in `Roads`.

A network from an earlier version has no such record, so nobody can tell its edits from OpenStreetMap values. The first time, the
tool saves its old layers whole, with `_Before_` and the time in their names. To keep streets that you edited in such a network,
add a short integer field `keep_edit` to its `Roads` first and set it to 1 on them: they keep all their values, also an empty
name, number (`ref`) or posted speed (`maxspeed_kph`). When you turned the line of such a street (Flip Line), change `oneway` as
well: without a record the tool cannot see it. This needs a network
that has the fields `from_node`, `to_node` and `way_pos`. In one without them the tool never keeps edits and saves the old
layers each time: [upgrade it](#choose-an-update-action) first. **Create upgraded copy** puts the edits of the roads into the copy and leaves the
original network as it is. In an enterprise geodatabase edits are not kept, and the tools warn about it: copy the
layers yourself first. An upgraded copy that goes from a file geodatabase to an enterprise one gets the edits, but no `Roads_Edits`.

## Output names

A tool where you name an output layer, table or file never replaces data, also when overwriting is allowed in the
geoprocessing options. Choose a new name for each run, or delete the old result first. With overwriting allowed,
ArcGIS Pro deletes an existing output before a tool starts, so a run that fails would leave you with neither the old
nor the new result. Do not let another program make a layer with the same name at the moment a tool starts: ArcGIS Pro
can delete it before the tool can refuse. The networks have their own options: **Overwrite Existing Feature Dataset**
and **Update OSM Network Dataset**. The first replaces only the roads that this toolbox made
and the networks that are built on them alone, also one that you made or changed yourself. Your own layers in the feature dataset stay where they are, and the new roads take its coordinate system.
When your data uses the roads (a topology, a relationship class or a network with your own sources), or has the name of
a layer that the tool writes, the tool stops before it deletes anything and names the data. In an enterprise geodatabase
it also stops when the feature dataset holds your own layers. **Build OSM Network Dataset** replaces a network dataset of the same name when
it is built on these roads alone. Build stops first when your own data uses the junctions of the old network. So does Update when it
makes the network again (**Rebuild** and **Upgrade current network**). It also stops when a layer of the network has attachments,
attribute rules or a composite relationship class, or belongs to a topology. **Create upgraded copy** works then, but
these additions stay in the source and are not in the copy.
In an enterprise geodatabase, Build also stops when the feature dataset is registered as versioned: use Update instead.

Save your edits and remove the old network, the layers that use it (such as a Route layer) and its roads from all maps of
the project before you use **Overwrite**, build a network again, or run **Refresh existing network** or **Upgrade current
network**. While one is on a map, the tool stops and names it, or it names a schema lock. It then changes nothing. No tool replaces the time zone, traffic or signpost tables while
another network uses them.

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| The tools are not listed, or the toolbox shows a red mark | `OSM2Network.pyt` was moved away from the `osm2network` folder, or you answered **No** to the trust question. Extract the whole ZIP again, then remove and add the toolbox |
| The tool is greyed out or says it is not licensed | The Network Analyst extension is not available. Check **Project** > **Licensing**, or ask your ArcGIS administrator |
| `already exists` when creating | The geodatabase already has a network from an earlier run. Tick **Overwrite Existing Feature Dataset** or use a new geodatabase |
| `exists. This tool never replaces data` | Choose a new [output name](#output-names), or delete the old result first |
| The network is gone or damaged after a run that was stopped | Follow [Recover a previous network](#recover-a-previous-network) |
| ERROR 000732: the geodatabase does not exist | Create the file geodatabase first (step 4) |
| `was not created by OSM2Network (missing fields: ...)` | **Update** only works on networks made by this toolbox. Use **Create** for other networks |
| Update fails because data is locked | Check the named source. Close maps, tables and edit sessions and stop only services that use it. Keep the data store registered. Retry once the lock is released |
| Many routes fail in **Check OSM Network** | Keep *Keep Only the Largest Connected Network* ticked, and use an extract that covers your whole area of interest |
| The run is slow or runs out of memory | The extract is too large. Clip it to the area you need |

If a problem stays, open an issue with the full tool messages (**View Details** > **Messages** >
copy), your ArcGIS Pro version and the extract you used.

## FAQ

**Does it work offline?** Yes. Only **1. Download OSM Extract** uses the internet, to the URL you
give it, and **Check Streets With GPS Tracks**, to `tiles.mapillary.com` when you give a token.

**Which ArcGIS Pro versions are supported?** 3.x. The network is created from a template that
your own ArcGIS Pro exports at run time, so it follows the schema of the version you run.

**Are turn restrictions or traffic included?** The toolbox imports [turn restrictions](data-model.md#turn-restrictions)
through a node or a sequence of ways. If **Update** reports that the existing turn source
has too few edge slots, [preview an upgrade](#preview-and-apply-an-upgrade). The toolbox applies delays
at traffic controls. In a file geodatabase, you can add
[historical traffic](traffic-profiles.md) from a CSV. The toolbox does not include live traffic.

**Can routes use ferries?** Yes, when the extract contains [ferry ways](data-model.md#ferries)
connected to the roads on both shores. Include `route=ferry` if you filter the input.
The crossing time excludes waiting. For ferry directions on a compatible 0.2.0 network,
[preview an upgrade](#preview-and-apply-an-upgrade).

**Can I change the speeds?** Yes. Default speeds per road class are in
[`osm2network/rules.py`](../osm2network/rules.py). Change them and run **Create** or **Update**
again.

**Can I share networks built from OpenStreetMap?** Yes, with attribution: they are derived from
OpenStreetMap data, © OpenStreetMap contributors, under the
[Open Database License](https://www.openstreetmap.org/copyright).
