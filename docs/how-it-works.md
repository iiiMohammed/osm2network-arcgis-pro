# How it works

```
 .osm.pbf / .osm
       │  2. Import OSM Roads
       │     • read highway and route=ferry ways and their nodes (built-in reader)
       │     • decide car / foot / bicycle access and direction per way
       │     • split ways at shared nodes and compute speed and time per edge
       │     • optional: close each mode outside its largest connected network
       │     • project lines as they are written to the output coordinate system
       ▼
 OSM\Roads  (feature class)
       │  3. Add OSM Attribute Indexes
       ▼
       │  4. Build OSM Network Dataset
       │     • create a plain network and export Pro's own template XML
       │       (clear the workspace cache first and check the export)
       │     • add costs, restrictions and travel modes to that XML
       │     • create the network from the new template and build it
       ▼
 OSM\OSM_ND (network dataset, Driving / Walking / Cycling)
       │  Check OSM Network
       ▼
 random test routes per travel mode
```

**Create OSM Network Dataset** runs steps 2, 3 and 4 in one go.

**Update OSM Network Dataset** recalculates road speeds and travel times using the selected
profile. By default it recreates the network from its existing template, preserving its path,
turn evaluators and travel modes. Enterprise geodatabases also support an
[In place update](enterprise-geodatabases.md). Use Create in a new geodatabase to adopt new
turn settings.

## Why a template round trip?

ArcGIS Pro has no simple Python API for adding evaluators and travel modes to a network
dataset, but it can create a network from an XML template. The XML schema changes between Pro
releases, so instead of shipping a fixed template the tool asks the running Pro to export a
template for a plain network on your roads, edits that XML, and builds the real network from it.
The output always matches the Pro version you run.

## Largest connected network

Each travel mode is a directed graph: edge end points are nodes, and an edge can be driven in the
directions its `oneway` (cars) or `bike_oneway` (bicycles) field allows; walking ignores
direction. The tool finds the strongly connected components of each graph with an iterative
Tarjan algorithm and keeps the largest. Every edge with an end outside it gets `car_ok`,
`foot_ok` or `bike_ok` set to 0 and an empty time for that mode, so the network's restrictions
close it for that mode only. Turn the option off to keep every edge open as tagged.

## Coordinate system

If you leave **Coordinate System** empty, the tool picks the WGS 84 UTM zone at the center of the
data. For an area that spans several UTM zones, choose a suitable projected system yourself.
Travel times and `length_m` are computed geodesically from the original coordinates, so they do
not depend on the projection.

## Performance

The built-in readers are pure Python, so no extra packages are needed in ArcGIS Pro. They read
a city extract such as Al Khobar (about 5 MB) in a few seconds. Large countries take minutes and several GB of
memory; clip your extract to the area you need (for example with `osmium extract`) to keep runs
short.

## Credits

The [speed profiles](data-model.md#speeds) use OSRM defaults, Valhalla density rules and
OpenStreetMapSpeeds measurements.

OpenStreetMap data is © OpenStreetMap contributors and available under the
[Open Database License](https://www.openstreetmap.org/copyright). Networks you build from it are
derived databases: keep the attribution when you share or publish them.
