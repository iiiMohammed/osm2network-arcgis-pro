# OSM2Network: OpenStreetMap to Network Dataset for ArcGIS Pro

<p align="center">
  <a href="https://github.com/iiiMohammed/osm2network-arcgis-pro/releases/latest/download/osm2network-arcgis-pro.zip"><img alt="Download the toolbox (ZIP)" src="https://img.shields.io/badge/Download-Toolbox%20ZIP-2ea44f?style=for-the-badge"></a>
  &nbsp;
  <a href="docs/user-guide.md"><img alt="User guide" src="https://img.shields.io/badge/Read-User%20guide-0969da?style=for-the-badge"></a>
</p>

[![CI](https://github.com/iiiMohammed/osm2network-arcgis-pro/actions/workflows/ci.yml/badge.svg)](https://github.com/iiiMohammed/osm2network-arcgis-pro/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/iiiMohammed/osm2network-arcgis-pro)](https://github.com/iiiMohammed/osm2network-arcgis-pro/releases/latest)
[![ArcGIS Pro](https://img.shields.io/badge/ArcGIS%20Pro-3.x%20%28tested%203.7%20%7C%203.8%29-2c7ac9)](#requirements)
[![Network Analyst](https://img.shields.io/badge/Extension-Network%20Analyst-2c7ac9)](#requirements)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776ab?logo=python&logoColor=white)](#requirements)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078d4)](#requirements)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue)](LICENSE)
[![Data](https://img.shields.io/badge/Data-OpenStreetMap%20%28ODbL%29-7ebc6f?logo=openstreetmap&logoColor=white)](https://www.openstreetmap.org/copyright)

A Python toolbox for ArcGIS Pro that turns an OpenStreetMap extract (`.osm.pbf` or `.osm`) into a
routable **network dataset** with **Driving**, **Walking** and **Cycling** travel modes, ready for
Network Analyst (Route, Service Area, Closest Facility, OD Cost Matrix) and for sharing as a
routing service.

- **Runs inside ArcGIS Pro.** Built-in OSM readers, no Docker, no extra Python packages.
- **Create and update.** Build a network or refresh roads from a newer extract.
  [Preview an upgrade](docs/user-guide.md#preview-and-apply-an-upgrade) to adopt endpoint levels, strict modes,
  directed controls and [segment keys](docs/data-model.md#segment-history). Upgrade at the same path with a recovery backup or
  build a separate copy.
- **Routing rules.** The network uses access tags, one-way streets,
  [turn restrictions](docs/data-model.md#turn-restrictions), [ferry crossings](docs/data-model.md#ferries)
  and [speed profiles](docs/data-model.md#speeds) to estimate travel times.
- **Built for the Pro version you run.** The network is created from a template that your own
  ArcGIS Pro exports, so it follows that version's schema.
- **Checked.** *Check OSM Network* solves random driving, walking and cycling routes and
  reports how many succeed.

![Driving route across Al Khobar on the generated network](docs/images/map-route-driving.png)

## Download and install

1. Click **Download** at the top of this page, or download the ZIP from the latest
   [release](https://github.com/iiiMohammed/osm2network-arcgis-pro/releases/latest)
   (under **Assets**). Use **Code** > **Download ZIP** only for the development version.
2. Extract it to a local folder, for example `C:\GIS`. Keep `OSM2Network.pyt` next to the
   `osm2network` folder.
3. In ArcGIS Pro, open the **Catalog** pane, right-click **Toolboxes**, choose **Add Toolbox** and
   select `OSM2Network.pyt`. Answer **Yes** when Pro asks whether you trust the toolbox.

![OSM2Network toolbox in the Catalog pane](docs/images/install-toolbox-in-catalog.png)

**New to it? Follow the [user guide](docs/user-guide.md).** It walks through every step with
screenshots for installation, import, network creation and routing. See
[Step 8](docs/user-guide.md#step-8-update-the-network-with-newer-data) for updates.

## Contents

- [Requirements](#requirements)
- [Tested geodatabases](#tested-geodatabases)
- [Licensing](#licensing)
- [Quick start](#quick-start)
- [Tools](#tools)
- [Results on Al Khobar](#results-on-al-khobar)
- [What you get](#what-you-get)
- [Use the network](#use-the-network)
- [Limitations](#limitations)
- [Development and contributing](#development-and-contributing)
- [Credits and data licence](#credits-and-data-licence)

## Requirements

| | |
|---|---|
| ArcGIS Pro | 3.x, tested on 3.7 and 3.8 |
| Licence | Basic for a file geodatabase, Standard for an enterprise geodatabase; the **Network Analyst** extension to create, update, build and check the network (see [Licensing](#licensing)) |
| Input | An OpenStreetMap extract, `.osm.pbf` (recommended) or `.osm` XML |
| Disk and memory | A small city needs a few MB. A large country needs several GB of memory; clip the extract to your area first |

## Tested geodatabases

The toolbox writes to a file geodatabase or to an enterprise geodatabase through a database
connection (`.sde`). These combinations were tested with the Al Khobar extract: Create OSM Network
Dataset, Check OSM Network (30 random routes per travel mode, all solved) and Update OSM Network
Dataset followed by another check. The historical Update results cover the default refresh only.

| Geodatabase | DBMS and version | Geodatabase release | ArcGIS Pro | Create | Check | Refresh |
|---|---|---|---|---|---|---|
| File geodatabase | (none) | (file) | 3.8 | Passed | Passed | Passed |
| File geodatabase | (none) | (file) | 3.7 | Passed (Monaco) | Passed (Monaco) | Not tested |
| Enterprise | PostgreSQL 18.7 with PostGIS 3.7.0 | 12.2 | 3.8 | Passed | Passed | Passed |
| Enterprise | Microsoft SQL Server 2022 (16.0, CU27) | 12.2 | 3.8 | Passed | Passed | Passed |
| Enterprise | Oracle AI Database 26ai Free (23.26.3) | 12.2 | 3.8 | Passed | Passed | Passed |

Other DBMS versions and geodatabase releases that ArcGIS Pro supports should work but have not
been tested. In an enterprise geodatabase the feature dataset is registered as traditional
versioned after the first build; see [Enterprise geodatabases](docs/enterprise-geodatabases.md).

## Licensing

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
  see [Publish routing services](docs/publish-routing-services.md).

Testing used ArcGIS Pro Advanced with Network Analyst. The Basic and Standard columns follow the
Esri licensing pages above and have not been run separately.

## Quick start

1. Get an extract for your area, for example from [Geofabrik](https://download.geofabrik.de/)
   (or use **1. Download OSM Extract**). Start small: a city such as Al Khobar is about 5 MB.
2. Create a file geodatabase, or use the project's default one (an enterprise geodatabase
   connection works too, see [Enterprise geodatabases](docs/enterprise-geodatabases.md)).
3. Open **Create OSM Network Dataset**, set **Input OSM File** and **Output Geodatabase**,
   and click **Run**. Leave the other parameters at their defaults.

   ![Create OSM Network Dataset dialog](docs/images/tool-create-osm-network-dataset.png)

4. The network dataset is added to the map. Run **Check OSM Network** on it to confirm that routes
   solve, then use it with any Network Analyst tool.
5. When OpenStreetMap changes, choose **Refresh existing network** in **Update OSM Network
   Dataset** and supply a newer extract. For a published network, first check
   [which services use the data](docs/publish-routing-services.md#update-a-published-network).

## Tools

| Tool | What it does | Network Analyst |
|---|---|---|
| **Create OSM Network Dataset** | Builds a ready-to-use network dataset from an OSM file (runs steps 2 to 4) | yes |
| **Update OSM Network Dataset** | Refreshes roads, upgrades a compatible network at its current path or creates an upgraded copy. Both upgrades support preview | yes |
| **Check OSM Network** | Solves random routes per travel mode and reports the success rate; can save the routes | yes |
| **Test routes** > **Save Test Routes** | Solves a fixed set of trips, your own or random ones, and saves their routes before an update | yes |
| **Test routes** > **Compare Test Routes** | Solves the saved trips again after an update and shows which ones broke, became slower or faster or take another way, and where | yes |
| **Solve OD Cost Matrix in Parallel** | Finds the exact time and distance between all origins and destinations, sharing the origins between processes | yes |
| **Publish OSM Routing Services** | Previews and publishes independent or Portal routing services, stages a .sd or validates an existing NAServer | yes |
| **Check OSM Data Quality** | Reports name (Arabic and English), speed limit, lane and one-way coverage, islands, dead ends, near misses, crossings without a shared node, turn movements by mode, the effect of closed barriers and suspect one-way roads in an OSM file; can save the problems as points | no |
| **Merge Streets With OSM** | Adds the streets of your own layer that OpenStreetMap does not have, and your street names, to a copy of an OSM file; writes the places to check as points | no |
| **Stations** > **Import OSM Stations** | Writes metro, train, tram and bus stations, entrances and bus stops as points | no |
| **Stations** > **Import OSM Transit Lines** | Writes metro, train, tram and bus lines with their stops in travel order (no times) | no |
| **Stations** > **Order Stops Along Lines** | Puts the stops of your own transit data in travel order along its lines | no |
| **Stations** > **Find Nearest Stations** | Finds the nearest stations of each origin on foot, by car or by bicycle and saves the routes | yes |
| **Parking** > **Import Parking** | Writes the parking places of OSM and of your own layer as points that a car can reach and leave on foot | no |
| **Parking** > **Drive, Park and Walk** | Finds for each trip the parking place with the shortest drive and walk together and saves both routes | yes |
| **GPS Tracks** > **Check Streets With GPS Tracks** | Compares the streets of an OSM file with your own drives (GPX or a point layer) or with Mapillary, shows which ones they confirm, proposes repairs and, if you turn it on, repairs a copy of the file | no |
| **GPS Tracks** > **Apply GPS Repairs** | Writes a copy of an OSM file with the proposed repairs that you accept | no |
| **Step by step** > **1. Download OSM Extract** | Downloads an `.osm.pbf` file from a URL | no |
| **Step by step** > **2. Import OSM Roads** | Reads the OSM file and writes a routable road feature class | no |
| **Step by step** > **3. Add OSM Attribute Indexes** | Indexes the fields the network reads | no |
| **Step by step** > **4. Build OSM Network Dataset** | Creates and builds the network dataset with costs, restrictions and travel modes | yes |

Each tool, its parameters and its output are shown step by step in the
[user guide](docs/user-guide.md).

**Keep Only the Largest Connected Network** (on by default in Create, Update and Import):
extracts are clipped at their boundary, and OSM has private or isolated pieces such as garages
and ramps. They leave small islands and one-way traps that a route can enter but never leave.
With this option each mode keeps its largest strongly connected network and the other edges are
marked as not allowed for that mode; the edges stay in the data. On Al Khobar it closes 893 of
18,263 edges for driving, and every test route solves. Details in
[docs/how-it-works.md](docs/how-it-works.md#largest-connected-network).

Result of **Check OSM Network** on Al Khobar:

```
Driving: 50 of 50 routes solved
Walking: 50 of 50 routes solved
Cycling: 50 of 50 routes solved
```

## Results on Al Khobar

The examples use Al Khobar, Saudi Arabia: the Geofabrik GCC States extract clipped to the city
(about 5 MB). 6,022 OSM ways became 18,263 network edges in 14 seconds. Roads drawn by `highway`
class:

![Roads imported from OpenStreetMap, Al Khobar](docs/images/map-roads.png)

One route per travel mode between the Khobar Water Tower and Al-Rashed Mall, solved on the
generated network:

| Driving | Walking | Cycling |
|---|---|---|
| ![Driving route](docs/images/map-route-driving.png) | ![Walking route](docs/images/map-route-walking.png) | ![Cycling route](docs/images/map-route-cycling.png) |
| 7.4 min, 7.55 km | 81.0 min, 6.75 km | 27.7 min, 6.92 km |

Each mode follows its own rules: cars must respect one-way streets and stay on roads open to
them, pedestrians may use footways and steps, and bicycles avoid steps and ride slowly through
pedestrian areas.

## What you get

```
<your>.gdb
└── OSM                 feature dataset, projected coordinate system
    ├── Roads           one line per network edge, with OSM attributes and travel times
    ├── Roads_Barriers  gates, bollards and other barriers, closed per travel mode
    ├── Roads_Turns     turn restrictions (no left turn, only straight on, ...)
    ├── Roads_Signposts exit numbers and destinations for driving directions
    ├── OSM_ND          network dataset
    └── OSM_ND_Junctions
```

| Network attribute | Type | Source |
|---|---|---|
| `Length` | Cost, metres | Edge geometry |
| `DriveTime`, `WalkTime`, `BikeTime` | Cost, minutes | `car_min`, `walk_min`, `bike_min` |
| `Driving: Oneway`, `Cycling: Oneway` | Restriction | `oneway`, `bike_oneway` |
| `Driving: Not Allowed`, `Walking: Not Allowed`, `Cycling: Not Allowed` | Restriction | `car_ok`, `foot_ok`, `bike_ok` on roads and barriers; `car_r`, `bike_r` on turns |

| Travel mode | Impedance | Restrictions | U-turns |
|---|---|---|---|
| Driving (default) | DriveTime | Driving: Oneway, Driving: Not Allowed | At dead ends and intersections |
| Walking | WalkTime | Walking: Not Allowed | Allowed |
| Cycling | BikeTime | Cycling: Oneway, Cycling: Not Allowed | At dead ends and intersections |

Every field, tag rule and default speed is documented in [docs/data-model.md](docs/data-model.md).
How the tools work inside is in [docs/how-it-works.md](docs/how-it-works.md).

## Use the network

- **In ArcGIS Pro:** on the **Analysis** tab, set **Network Analysis** > **Network Data Source**
  to the network dataset, then pick a solver (Route, Service Area, Closest Facility and others)
  and the Driving, Walking or Cycling travel mode. See
  [user guide, step 7](docs/user-guide.md#step-7-solve-a-route).
- **In Python:**

  ```python
  import arcpy
  nd = r"C:\GIS\AlKhobar\AlKhobar.gdb\OSM\OSM_ND"
  route = arcpy.nax.Route(nd)
  route.travelMode = arcpy.nax.GetTravelModes(nd)["Walking"]
  ```

- To model **rush hour** in a file geodatabase, supply a
  [traffic profile CSV](docs/traffic-profiles.md) when you build the network. Set a departure
  date and time when solving with **Driving**.
- **As a service:** choose **Standalone routing service** to publish without changing
  Portal routing defaults. Use **Reference Registered Data** for a network you maintain,
  or **Copy All Data** for a snapshot. **Preview Publish** checks the plan locally.
  **Validate existing standalone service** runs four solves without republishing.
  To configure organization-wide defaults, choose **ArcGIS Enterprise routing services**.
  See [Publish routing services](docs/publish-routing-services.md).
- **Calling the services:** results are exact by default; a request can ask for the faster
  hierarchy (travel mode **Driving With Hierarchy**) or generalized service area polygons. Speed
  and accuracy of each option and example requests for every solver:
  [Using the routing services](docs/using-routing-services.md).

## Limitations

- Cars incur [estimated delays](docs/data-model.md#barriers-and-traffic-control) at traffic
  signals, stop and give-way signs, signalised pedestrian crossings and gates. Unsignalised
  crossings add no delay.
- [Historical traffic](docs/traffic-profiles.md) requires a file geodatabase, a time zone and
  your own hourly CSV. The same daily profile applies across the network. The toolbox does
  not use live traffic or evaluate time-dependent access (`access:conditional`, `opening_hours`).
- [Car speeds](docs/data-model.md#speeds) are estimates. Generic starts from 80% of a parsed
  speed limit or an OSRM road class default. For `maxspeed=none`, Generic starts at 112 km/h.
  Saudi Arabia uses measured speeds by road class, even on tagged roads. Both
  profiles apply surface and track type caps and store the parsed limit in `maxspeed_kph`
  when available.
- **Use Endpoint Levels** separates coincident endpoints with different OSM node IDs.
  Shared nodes connect, including ramps. Incorrect source topology still needs review.
  [Strict modes](docs/data-model.md#strict-access) can leave a destination unreachable.
  Check the located stop against a known public entrance.
- The built-in OSM readers use Python. [Large extracts](docs/performance.md) can take minutes
  to process and use several GB of memory. Clip the extract to your area with `osmium extract`
  if needed.

## Development and contributing

Most of the code is plain Python and is tested without ArcGIS Pro, on the roads of central
Amsterdam in `tests/data`, chosen for the most complete road tags (see
[tests/data/README.md](tests/data/README.md)):

```bash
pip install numpy pytest ruff osmium
ruff check .
pytest
```

Every pull request also routes a fixed set of trips and fails if travel times leave their
expected range. A **Benchmark** workflow does the same on Al Khobar and Riyadh. See
[docs/quality-and-benchmark.md](docs/quality-and-benchmark.md).

The Update dialog tests in `tests/test_update_tool.py` use a simulated ArcPy interface.
The smoke test exercises Create, Check and the default refresh in ArcGIS Pro with Network
Analyst. Run it from a source checkout and look for `PASS`.

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\Scripts\propy.bat" tests\arcgis\smoke_test.py tests\data\amsterdam-centre-roads.osm.pbf %TEMP%\osm2network-smoke
```

Releases are built by GitHub Actions: pushing a tag `vX.Y.Z` that matches
`osm2network.__version__` builds the ZIP with `python tools/build_zip.py` and attaches it to a
GitHub release.

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md). Report security problems as described in
[SECURITY.md](SECURITY.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Credits and data licence

OSM2Network is an independent implementation for ArcGIS Pro. Generic uses defaults from
[OSRM](https://github.com/Project-OSRM/osrm-backend). Saudi Arabia uses
[OpenStreetMapSpeeds](https://github.com/OpenStreetMapSpeeds/schema) measurements. Urban areas and
road classes follow [Valhalla](https://github.com/valhalla/valhalla). See [NOTICE](NOTICE).

Map data in the screenshots and in the test extract is © OpenStreetMap contributors, available
under the [Open Database License](https://www.openstreetmap.org/copyright). Networks you build
from OpenStreetMap are derived databases: keep the attribution when you share or publish them.
Put "© OpenStreetMap contributors" in the Credits of the Roads layer, on maps and layouts, and in
the description of any routing service you publish. A public derived database falls under the
ODbL share-alike terms.

ArcGIS and ArcGIS Pro are trademarks of Esri. This project is not affiliated with or endorsed by
Esri.

OSM2Network is licensed under the [Apache License 2.0](LICENSE).
