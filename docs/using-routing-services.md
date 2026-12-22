# Using the routing services: exact and fast requests

This page is for people and apps that **call** a routing service published from an OSM2Network
network (see [Publish routing services](publish-routing-services.md) for publishing). It explains
the travel modes, which settings are exact and which trade accuracy for speed, what each costs
in time and accuracy, and how to ask for each one in a REST request.

## The rule: exact by default

Every default of the network and of the services gives the exact result: the route, cost matrix
or service area that the network's costs and restrictions really give. Settings that make a
solve faster but can change the result are never the default. A client asks for them in its
request when it wants the speed and accepts the difference.

Two settings change results:

| Setting | Exact (default) | Fast (on request) | Why the fast one can differ |
|---|---|---|---|
| Hierarchy | off | on | The solver searches mostly higher-order roads, which "may result in a solution with a slightly higher cost" ([Hierarchy](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/hierarchy.htm)) |
| Service area polygon detail | standard | generalized | "Generalized polygons will be created using the hierarchy present in the network data source to produce results quickly" ([GenerateServiceAreas](https://developers.arcgis.com/rest/services-reference/enterprise/routing/serviceArea-service-job/)) |

See [Performance](performance.md) for solver timings. A newer extract or upgraded network
can change results. After [updating a published network](publish-routing-services.md#update-a-published-network),
locate stops again from coordinates before comparing routes.

## Travel modes

New networks have nine travel modes. Older services may advertise a smaller set. Only **Driving With Hierarchy** uses the hierarchy.

| Travel mode | Optimizes | Hierarchy | Use it for |
|---|---|---|---|
| Driving | DriveTime (minutes) | no | Car routes, matrices and service areas (default mode) |
| Driving Distance | Length (meters) | no | Shortest car route by distance |
| Driving Avoiding Highways | DriveTime | no | Alternative route that avoids limited access roads |
| Driving With Hierarchy | DriveTime | **yes** | Fast car solves, especially large OD cost matrices |
| Walking | WalkTime | no | Pedestrians |
| Cycling | BikeTime | no | Bicycles |
| Driving Strict | DriveTime | no | Driving to a verified public entrance |
| Walking Strict | WalkTime | no | Walking without restricted access |
| Cycling Strict | BikeTime | no | Cycling without restricted access |

With historical traffic, driving time modes use `TravelTime`. Check the modes advertised
by the deployed service before selecting one by name. [Strict access](data-model.md#strict-access)
changes which roads and gates are traversable. It does not validate stop placement.

Restrictions, U-turn policy and speeds of each mode: [Data model](data-model.md).

![Travel modes returned by the service: only Driving With Hierarchy uses the hierarchy](images/svc-travel-modes.png)

A client can list the modes of a service:

- Map service with network analysis (Option B): `GET .../NAServer/Route/retrieveTravelModes?f=json`
- ArcGIS Enterprise routing services (Option A): the `GetTravelModes` task of the
  `NetworkAnalysisUtilities` service.

## What the fast settings cost and save

Measured in ArcGIS Pro 3.8 with `arcpy.nax`, one new solver per request on a network dataset
layer (as a service solves), Driving, p50 in milliseconds. Full method and p90 values:
[Performance](performance.md#solving).

| Request | Exact | Fast | Speed-up | Result difference (fast vs exact) |
|---|---|---|---|---|
| Route, Al Khobar | 58 | 44 (hierarchy) | 1.3 x | 0 to +0.9% travel time on average |
| Route, Riyadh | 58 | 45 (hierarchy) | 1.3 x | 0 to +0.9% |
| OD cost matrix 25 x 25, Al Khobar | 7,003 | 698 (hierarchy) | 10 x | +0.3% travel time on average |
| OD cost matrix 25 x 25, Riyadh | 21,776 | 887 (hierarchy) | 25 x | +2.6% travel time on average |
| Closest facility, Riyadh | 98 | 180 (hierarchy) | slower | do not use the hierarchy |
| Service area 5/10/15 min, Al Khobar | 600 (standard) | 91 (generalized) | 6.6 x | polygon outline differs; on a live server the 15 min area was 40% larger |
| Service area 5/10/15 min, Riyadh | 1,188 (standard) | 124 (generalized) | 9.6 x | polygon outline differs |

The exact solve finds the cheapest result, so a fast route or matrix cell costs the same or
more. The hierarchy pays off most for large OD cost matrices; for single routes the
gain is small, and for closest facility over short distances it is slower.

## Requests

Replace `https://gis.example.com/server/rest/services/...` with your service URL. Coordinates
are `x,y` in WGS 84 (`4326`); add `&token=...` when the service is secured. A travel mode is
passed as the JSON object that `retrieveTravelModes` or `GetTravelModes` returns for it, not by
name alone.

When a request sets `travelMode`, the service takes the hierarchy, impedance, restrictions and
U-turn policy from that travel mode and ignores `useHierarchy` and the other separate settings
(Esri: the value "is overridden when you pass in travelMode",
[Route /solve](https://developers.arcgis.com/rest/services-reference/enterprise/routing/route-service-direct/)).
So, to switch the hierarchy on or off, **pick the travel mode**; set `useHierarchy` only in a
request without `travelMode`.

### Option B: map service with network analysis (NAServer)

Each request runs on one NAServer layer. Without `travelMode` the layer's own settings apply,
which the toolbox publishes exact (Driving, no hierarchy, standard service area polygons).
Esri: "The default value for each parameter is based on the layer setting when the map service
is published"
([OD cost matrix: direct request](https://developers.arcgis.com/rest/services-reference/enterprise/od-cost-matrix-sync-services/)).

Route, exact (layer defaults):

```text
GET https://gis.example.com/server/rest/services/OSM_Routing/NAServer/Route/solve
    ?stops=50.2083,26.2794;50.1971,26.3021
    &returnDirections=true
    &f=json
```

Route, fast (hierarchy):

```text
GET .../NAServer/Route/solve
    ?stops=50.2083,26.2794;50.1971,26.3021
    &travelMode={...Driving With Hierarchy...}
    &f=json
```

OD cost matrix, fast (hierarchy, no lines):

```text
POST .../NAServer/OriginDestinationCostMatrix/solveODCostMatrix
    origins=50.2083,26.2794;50.1971,26.3021
    destinations=50.2150,26.2701;50.1890,26.3105
    travelMode={...Driving With Hierarchy...}
    outputLines=esriNAOutputLineNone
    f=json
```

Service area, fast (generalized polygons). On a map service the polygon detail is the
`outputPolygons` parameter, with `esriNAOutputPolygonSimplified` and
`esriNAOutputPolygonDetailed`
([Service area: direct request](https://developers.arcgis.com/rest/services-reference/enterprise/service-area-sync/));
there is no `polygonDetail` parameter (a service ignores it). Tested on ArcGIS Server, the
three ArcGIS Pro polygon details map to these requests:

| ArcGIS Pro polygon detail | NAServer request |
|---|---|
| Standard (the published default) | `outputPolygons=esriNAOutputPolygonSimplified` (or nothing) |
| Generalized (fast) | `outputPolygons=esriNAOutputPolygonSimplified&useHierarchy=true`, or `travelMode` = Driving With Hierarchy |
| High | `outputPolygons=esriNAOutputPolygonDetailed` |

```text
GET .../NAServer/ServiceArea/solveServiceArea
    ?facilities=50.2083,26.2794
    &defaultBreaks=5,10,15
    &useHierarchy=true
    &f=json
```

Esri documents that detailed polygons with the hierarchy fail; on ArcGIS Server the request
succeeded and ignored the hierarchy (same result as detailed polygons without it).

### Tested on ArcGIS Server

The Al Khobar network was published as a service definition (Option B) on a test ArcGIS Server
site and each request sent 10 times after one warm-up request (p50, server side plus network):

| Request | p50 | Result |
|---|---|---|
| Layer defaults | | every layer `useHierarchy=false`; default travel mode Driving; service area `esriNAOutputPolygonSimplified`, breaks 5, 10, 15 |
| Route ~10 km, no `travelMode` | 95 ms | 13.90 min |
| Route, `travelMode` = Driving | 97 ms | 13.90 min |
| Route, `travelMode` = Driving With Hierarchy | 58 ms | 13.90 min |
| Route, `useHierarchy=true` | 59 ms | 13.90 min |
| 190 random routes, hierarchy vs exact | | 3 differ; mean +0.024%, max +1.97% |
| OD cost matrix 25 x 25, Driving | 662 ms | exact |
| OD cost matrix 25 x 25, Driving With Hierarchy | 334 ms | mean +0.031%, max +7.07% per cell |
| Service area, Standard | 134 ms | 898 vertices |
| Service area, Generalized | 74 ms | 416 vertices; outer 15 min area 46.6 km² against 33.4 km² |
| Service area, High | 1,176 ms | 8,977 vertices |

The images below are drawn from the service's own responses (route and polygon geometry).

![The route with the largest difference among 190: exact Driving 14.11 min, Driving With Hierarchy 14.39 min](images/svc-route-exact-vs-hierarchy.png)

![Service areas 5, 10 and 15 minutes: standard (exact) and generalized (fast)](images/svc-sa-standard-vs-generalized.png)

![Service areas 5, 10 and 15 minutes: standard and high detail](images/svc-sa-polygon-detail.png)

So a client switches between exact and fast per request, without republishing. Generalized
service areas can cover noticeably more area than standard ones (here +40% for the 15 minute
break), because the hierarchy search reaches out along main roads.

### Option A: ArcGIS Enterprise routing services (GPServer)

The routing services published by *Publish Routing Services* are geoprocessing tasks
(`.../Routing/NetworkAnalysis/GPServer/<task>/submitJob`, and `execute` on
`NetworkAnalysisSync`). Their parameters have underscores:

| Task | Fast option |
|---|---|
| FindRoutes | `travel_mode` = Driving With Hierarchy |
| GenerateOriginDestinationCostMatrix | `travel_mode` = Driving With Hierarchy |
| FindClosestFacilities | (not recommended, see the table above) |
| GenerateServiceAreas | `polygon_detail=Generalized` (default `Standard`), or `travel_mode` = Driving With Hierarchy |

`use_hierarchy` applies only when `travel_mode` is `Custom`: "the value is overridden when
travel_mode is set to any value other than Custom"
([GenerateServiceAreas](https://developers.arcgis.com/rest/services-reference/enterprise/routing/serviceArea-service-job/)).

```text
POST https://gis.example.com/server/rest/services/Routing/NetworkAnalysis/GPServer/GenerateOriginDestinationCostMatrix/submitJob
    origins={"features":[{"geometry":{"x":50.2083,"y":26.2794}}],"spatialReference":{"wkid":4326}}
    destinations={"features":[{"geometry":{"x":50.2150,"y":26.2701}}],"spatialReference":{"wkid":4326}}
    travel_mode={...Driving With Hierarchy...}
    f=json
```

Esri's description of the *Use Hierarchy* setting of these tasks adds that with a custom travel
mode the hierarchy is used anyway between points more than 50 miles (80.46 km) apart, even when
it is turned off
([GenerateOriginDestinationCostMatrix, sample server](http://sampleserver6.arcgisonline.com/arcgis/rest/services/NetworkAnalysis/SanDiego/GPServer/GenerateOriginDestinationCostMatrix)).
Use a named travel mode (Driving) rather than `Custom` for exact long-distance results.

## In ArcGIS Pro

The same choices exist in ArcGIS Pro's analysis layers: pick the travel mode in the layer's
**Travel Settings**, and for a service area set **Polygon Detail** (Standard, Generalized, High)
in the layer's **Output Geometry** settings
([Service area analysis layer](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/service-area-analysis-layer.htm)).
In Python, `arcpy.nax` solvers take `travelMode` and, for service areas, `polygonDetail`
([ServiceArea](https://pro.arcgis.com/en/pro-app/latest/arcpy/network-analyst/servicearea.htm)).

```python
import arcpy
nd = r"C:\GIS\AlKhobar\AlKhobar.gdb\OSM\OSM_ND"
arcpy.nax.MakeNetworkDatasetLayer(nd, "nd")
modes = arcpy.nax.GetTravelModes("nd")

od = arcpy.nax.OriginDestinationCostMatrix("nd")
od.travelMode = modes["Driving With Hierarchy"]   # fast; modes["Driving"] is exact
od.lineShapeType = arcpy.nax.LineShapeType.NoLine

sa = arcpy.nax.ServiceArea("nd")
sa.travelMode = modes["Driving"]
sa.polygonDetail = arcpy.nax.ServiceAreaPolygonDetail.Generalized   # fast; Standard is exact
```

## References

- Esri: [Hierarchy](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/hierarchy.htm)
- Esri: [Travel modes](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/travel-modes.htm)
- Esri REST: [Route /solve](https://developers.arcgis.com/rest/services-reference/enterprise/routing/route-service-direct/),
  [Service area direct request](https://developers.arcgis.com/rest/services-reference/enterprise/service-area-sync/),
  [OD cost matrix direct request](https://developers.arcgis.com/rest/services-reference/enterprise/od-cost-matrix-sync-services/),
  [GenerateServiceAreas job](https://developers.arcgis.com/rest/services-reference/enterprise/routing/serviceArea-service-job/)
