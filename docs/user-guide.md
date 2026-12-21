# User guide

This guide takes you from a fresh ArcGIS Pro project to a routable network dataset, then shows
how to check it, use it and keep it up to date. Every screenshot was taken in ArcGIS Pro 3.8 with
an extract of Al Khobar, Saudi Arabia, following these steps exactly.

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

The toolbox needs no extra Python packages and no other software. Apart from the optional
**1. Download OSM Extract** tool, it does not connect to the internet.

### Tested geodatabases

| Geodatabase | DBMS and version | Geodatabase release | ArcGIS Pro | Create | Check | Update |
|---|---|---|---|---|---|---|
| File geodatabase | (none) | (file) | 3.8 | Passed | Passed | Passed |
| File geodatabase | (none) | (file) | 3.7 | Passed (Monaco) | Passed (Monaco) | Not tested |
| Enterprise | PostgreSQL 18.7 with PostGIS 3.7.0 | 12.2 | 3.8 | Passed | Passed | Passed |
| Enterprise | Microsoft SQL Server 2022 (16.0, CU27) | 12.2 | 3.8 | Passed | Passed | Passed |
| Enterprise | Oracle AI Database 26ai Free (23.26.3) | 12.2 | 3.8 | Passed | Passed | Passed |

Create, Check and Update were run with the Al Khobar extract; every check solved all of its
routes. For enterprise geodatabases see [Enterprise geodatabases](enterprise-geodatabases.md).

### Licensing

| Tool | Network Analyst | ArcGIS Pro level, file geodatabase | ArcGIS Pro level, enterprise geodatabase |
|---|---|---|---|
| Check OSM Data Quality | no | Basic | Standard to save the problems in it |
| 1. Download OSM Extract | no | Basic | (writes a file) |
| 2. Import OSM Roads | no | Basic | Standard |
| 3. Add OSM Attribute Indexes | no | Basic | Basic |
| 4. Build OSM Network Dataset, Create OSM Network Dataset | yes | Basic | Standard |
| Update OSM Network Dataset | yes | Basic | Standard |
| Check OSM Network | yes | Basic | Standard to save the routes in it |
| Publish OSM Routing Services | yes | Basic | Basic |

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
   C:\GIS\osm2network-arcgis-pro-0.1.0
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

5. Expand **OSM2Network.pyt**. The three main tools are at the top level; the four stages of the
   process are under **Step by step**.

   ![OSM2Network toolbox expanded in the Catalog pane](images/install-toolbox-in-catalog.png)

| Tool | Use it to |
|---|---|
| **Create OSM Network Dataset** | Build a new network dataset from an OSM file. This is the tool most people need |
| **Update OSM Network Dataset** | Reload an existing network from a newer OSM file, keeping its name and travel modes |
| **Check OSM Network** | Solve random test routes and report how many succeed |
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
   | Coordinate System | Leave empty to use the WGS 84 UTM zone at the center of your data, or pick a projected coordinate system |
   | Overwrite Existing Feature Dataset | Tick to replace an earlier run in the same geodatabase |
   | Keep Only the Largest Connected Network | Leave ticked. It stops routes from failing on small isolated pieces of road. See [how it works](how-it-works.md#largest-connected-network) |
   | Time Zone | The Windows time zone of the roads, for example `Arab Standard Time` for Saudi Arabia. Times of day in analyses are read in this time zone. Default `UTC` |
   | Car Speed Profile | `Generic` (default) uses 80% of the tagged speed limit or a road class default. `Saudi Arabia` uses [measured speeds by road class and area](data-model.md#speeds), even on roads with `maxspeed` |
   | Driving Side | Choose **Right** (default) or **Left** for the whole network. This determines which [turns cross oncoming traffic](data-model.md#network-dataset). |
   | Traffic Profiles (CSV) | Leave empty for time-independent speeds. For [historical traffic](traffic-profiles.md), use a file geodatabase, set the roads’ time zone and supply 168 hourly values, one for each hour of the week. |
   | Slow Untagged Roads in Urban Areas | In `Generic`, leave this checked to reduce speeds on untagged urban roads. `Saudi Arabia` always uses [road density](data-model.md#urban-density) |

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

## Step 8. Update the network with newer data

**Upgrading an existing network?** Update refreshes road speeds using the selected profile
and preserves the existing network template. To adopt new turn delays and travel modes, run
**Create OSM Network Dataset** in a new geodatabase and check routes before switching over.

To refresh the roads while keeping the existing network settings, follow these steps.

1. Download a newer extract of the **same area** (step 3).
2. Stop any service that uses the network, and close attribute tables or edit sessions on the
   `Roads` feature class.
3. Double-click **Update OSM Network Dataset**.

   ![Update OSM Network Dataset dialog](images/tool-update-osm-network-dataset.png)

   | Parameter | What to enter |
   |---|---|
   | Network Dataset to Update | A network dataset made by this toolbox |
   | New OSM File | The newer `.osm.pbf` or `.osm` file |
   | Keep Only the Largest Connected Network | Leave ticked |
   | Car Speed Profile | The same profile you used when you created the network |
   | Slow Untagged Roads in Urban Areas | The same setting you used when you created the network |

4. Click **Run**. The tool replaces the rows of `Roads` with the roads from the new file, in the
   same coordinate system, and rebuilds the network. The network dataset, its attributes, travel
   modes and path stay the same.

   ![Messages of Update OSM Network Dataset](images/run-update-messages.png)

   The messages report the edge count before and after. In this example the same file was used,
   so both are 18,419; the run took about a minute. The automated test creates a network from
   an older, smaller extract (about half the roads), updates it with the full extract, and checks
   that the edge count grows and every test route still solves.

5. Run **Check OSM Network** again, then restart the services you stopped.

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

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| The tools are not listed, or the toolbox shows a red mark | `OSM2Network.pyt` was moved away from the `osm2network` folder, or you answered **No** to the trust question. Extract the whole ZIP again, then remove and add the toolbox |
| The tool is greyed out or says it is not licensed | The Network Analyst extension is not available. Check **Project** > **Licensing**, or ask your ArcGIS administrator |
| `already exists` when creating | The geodatabase already has a network from an earlier run. Tick **Overwrite Existing Feature Dataset** or use a new geodatabase |
| ERROR 000732: the geodatabase does not exist | Create the file geodatabase first (step 4) |
| `was not created by OSM2Network (missing fields: ...)` | **Update** only works on networks made by this toolbox. Use **Create** for other networks |
| Update fails because data is locked | Stop services that use the network, close attribute tables and edit sessions on `Roads`, then run it again |
| Many routes fail in **Check OSM Network** | Keep *Keep Only the Largest Connected Network* ticked, and use an extract that covers your whole area of interest |
| The run is slow or runs out of memory | The extract is too large. Clip it to the area you need |

If a problem stays, open an issue with the full tool messages (**View Details** > **Messages** >
copy), your ArcGIS Pro version and the extract you used.

## FAQ

**Does it work offline?** Yes. Only **1. Download OSM Extract** uses the internet, and only to
the URL you give it.

**Which ArcGIS Pro versions are supported?** 3.x. The network is created from a template that
your own ArcGIS Pro exports at run time, so it follows the schema of the version you run.

**Are turn restrictions or traffic included?** The toolbox imports [turn restrictions](data-model.md#turn-restrictions)
through a node or a sequence of ways. If **Update** reports that the existing turn source
has too few edge slots, run **Create** in a new geodatabase. The toolbox applies delays
at traffic controls. In a file geodatabase, you can add
[historical traffic](traffic-profiles.md) from a CSV. The toolbox does not include live traffic.

**Can routes use ferries?** Yes, when the extract contains [ferry ways](data-model.md#ferries)
connected to the roads on both shores. Include `route=ferry` if you filter the input.
The crossing time excludes waiting. Use **Create** for ferry directions when upgrading
a network built before 0.3.0.

**Can I change the speeds?** Yes. Default speeds per road class are in
[`osm2network/rules.py`](../osm2network/rules.py). Change them and run **Create** or **Update**
again.

**Can I share networks built from OpenStreetMap?** Yes, with attribution: they are derived from
OpenStreetMap data, © OpenStreetMap contributors, under the
[Open Database License](https://www.openstreetmap.org/copyright).
