# Publish routing services

This guide turns a network dataset made by OSM2Network into routing services on ArcGIS
Enterprise, so that Map Viewer directions, the analysis tools in Map Viewer and ArcGIS Pro, and
your own apps can route on OpenStreetMap data. The examples use Al Khobar, Saudi Arabia.

There are two ways to publish. Pick one:

| | ArcGIS Enterprise routing services (recommended) | Service definition (.sd) |
| --- | --- | --- |
| What you get | Every standard routing service: Route, Closest Facility, Service Area, OD Cost Matrix, Location-Allocation, Vehicle Routing Problem (async and sync), Last Mile Delivery and the routing utilities | One map service with the network analysis capability (NAServer layers: Route, Closest Facility, Service Area, OD Cost Matrix) |
| Portal utility services | Filled in automatically | You enter the four NAServer URLs yourself; the GPServer entries stay empty |
| Map Viewer directions and analysis tools | Work | Directions only |
| Needs | ArcGIS Enterprise 11.0 or later, a federated ArcGIS Server site | Any ArcGIS Server site |

Both need the **Network Analyst** extension licensed on the ArcGIS Server site, and the network
must be built with this version of the toolbox (it adds what routing services need: driving
directions, a hierarchy and a time zone).

## Before you start

1. Build the network with **Create OSM Network Dataset** and set **Time Zone** to the zone of
   your data. For Al Khobar choose `Arab Standard Time` (UTC+3, no daylight saving).

   ```python
   arcpy.osm2network.CreateOSMNetworkDataset(
       r"C:\GIS\AlKhobar\al-khobar.osm.pbf", r"C:\GIS\AlKhobar\AlKhobar.gdb",
       "OSM", "OSM_ND", None, False, True, "Arab Standard Time")
   ```

   A network made by an older version of the toolbox has no directions or time zone. Build it
   again; **Update OSM Network Dataset** keeps the schema it has and does not add them.

2. Run **Publish OSM Routing Services** once with only **Input Network Dataset** and **Output
   Folder** set. It checks the network the way ArcGIS Enterprise does and lists any problem as an
   error with Esri's message code (for example `ERROR 30055` when directions are missing). With no
   portal details it publishes nothing and writes `routing_services_request.txt`: the network's
   path in the data store, the REST request, and the portal steps below.

The checks:

| Code | Requirement | How the toolbox meets it |
| --- | --- | --- |
| 30055 | The network supports directions | Street names from `name`, then `ref`; `RoadClass` from `highway` |
| 30253 | At least one travel mode | Driving, Walking, Cycling |
| 30266, 30267 | A time cost and a distance cost | `DriveTime`, `WalkTime`, `BikeTime` (minutes), `Length` (meters) |
| 30353 | A time zone attribute | `TimeZoneID`, pointing at the `TimeZones` table |
| 30358 | A travel mode with a time and a distance attribute | Every travel mode |
| 30271 (warning) | `TruckTravelTime` | OpenStreetMap has no truck network: do not use the *Truck Time* impedance |

## Option A: ArcGIS Enterprise routing services

The services read the network from a folder on the server, so the file geodatabase must be on
every machine of the ArcGIS Server site, at the same path, and registered with the portal as a
folder data store item.

1. **Copy the geodatabase to the server.** Copy `AlKhobar.gdb` to a folder on each ArcGIS Server
   machine, for example `D:\RoutingData\AlKhobar.gdb`. If that folder is shared with your
   computer, the tool can copy it for you: set **Data Store Folder** to the share and turn on
   **Copy the Geodatabase to the Data Store Folder**.
2. **Register the folder.** In the portal, go to **Content** > **New item** > **Data store** >
   **Folder**, enter the server's path (`D:\RoutingData`), and pick the server site that will host
   the services. Open the new item and copy its ID from the URL (`id=...`).
3. **Publish.** Either:
   - **From the toolbox:** in **Publish OSM Routing Services** open **ArcGIS Enterprise** and set
     **Portal URL** (`https://gis.example.com/portal`), **Hosting Server URL**
     (`https://gis.example.com/server`), an administrator or a publisher who can publish web
     tools and server-based layers, the **Folder Data Store Item ID**, and **Network Dataset Path
     in the Data Store** (`/AlKhobar.gdb/OSM/OSM_ND`; the tool works it out when **Data Store
     Folder** is set). Keep **Service Folder** as `Routing` and all solvers on. The tool runs the
     server's *Publish Routing Services* task and shows its messages. It takes several minutes.
     It signs in with the account you enter for this run only; it does not sign ArcGIS Pro in.
   - **From the portal website:** **Organization** > **Settings** > **Utility services** >
     **Directions and Routing** > **Configure routing services** > *A network dataset that I'd
     like to publish*. Choose the data store item and the server, enter the relative path
     `/AlKhobar.gdb/OSM/OSM_ND`, set the service folder to `Routing`, leave every service type on,
     and click **Publish Routing Services**.
4. **Check.** **Organization** > **Settings** > **Utility services** now lists the services under
   *Directions and Routing*. Open Map Viewer, click **Directions**, and route between two places
   in Al Khobar.

Leave **Traffic** (map image layer) empty: it is for live traffic from StreetMap Premium, and
OpenStreetMap has none.

If the portal's maximum token duration is under 120 minutes, raise it while you publish; the
task stops otherwise.

To replace the services later (newer OpenStreetMap data), delete them from **Directions and
Routing** > **Options** > **Delete routing services**, update the network, copy it to the servers
again and publish again. The service URLs stay the same.

## Option B: service definition with network analysis

1. Run **Publish OSM Routing Services** with **Publish As** set to *Service definition with
   network analysis (.sd)* and a **Service Name** such as `OSM_Routing_AlKhobar`. It makes a map
   with Route, Closest Facility, Service Area and OD Cost Matrix layers (default travel mode
   Driving, no hierarchy; Service Area makes standard polygons, so every default is exact; see
   [Using the routing services](using-routing-services.md) for the fast options), turns on the network analysis capability, and writes `OSM_Routing_AlKhobar.sd` with a
   copy of the network inside. It does not connect to any server.
2. Upload the .sd: the **Upload Service Definition** tool in ArcGIS Pro, **ArcGIS Server Manager**
   (**Services** > **Publish Service**), or the server's admin API.
3. To let the portal use it, open **Directions and Routing** > **Configure routing services** >
   *Existing routing services (Advanced)* and enter the NAServer layer URLs, for example
   `https://gis.example.com/server/rest/services/OSM_Routing_AlKhobar/NAServer/Route`
   (and `ClosestFacility`, `ServiceArea`, `ODCostMatrix`). Leave the GPServer entries empty.

## What each portal setting points at

After Option A, the portal fills these in for you. The task publishes into the service folder
(`Routing` here):

| Service in the `Routing` folder | Portal settings it serves |
| --- | --- |
| `NetworkAnalysis` (GPServer) | Analysis tools: Route, Closest facility, Service area, OD cost matrix, Location allocation, Fleet routing, Vehicle routing problem |
| `NetworkAnalysisSync` (GPServer) | Vehicle routing problem (Synchronous) and the other synchronous tools |
| `NetworkAnalysisUtilities` (GPServer) | Routing utilities (Synchronous): travel modes and tool settings for clients |
| `NetworkAnalysis` (MapServer + NAServer) | Network Analysis Services: Route, Closest facility, Service area, OD cost matrix layers |
| Network dataset layer | Feature Layer > Network dataset, used to locate inputs on the network |
| (none) | Traffic: not used with OpenStreetMap |

Snap to roads needs a network in a mobile geodatabase and is not part of this toolbox's output.

## Calling the services

Travel modes, exact and fast options, and example requests for every solver:
[Using the routing services](using-routing-services.md).

## References

- Esri: [Configure routing services](https://enterprise.arcgis.com/en/portal/latest/administer/windows/configure-routing-services.htm)
- Esri: [Publish Routing Services REST task](https://developers.arcgis.com/rest/services-reference/enterprise/publish-routing-services/)
- Esri: [Publish Routing Services utility](https://enterprise.arcgis.com/en/server/latest/develop/windows/publishing-routing-services.htm)
- Esri: [Publish standard routing services from ArcGIS Pro](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/publish-standard-routing-services.htm)
