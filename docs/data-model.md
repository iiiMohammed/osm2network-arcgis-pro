# Data model

## Output geodatabase

```
<your>.gdb
├── TimeZones                table, one row: the network's time zone (when set)
├── OSM_DailyProfiles        hourly speed factors by day (with historical traffic)
├── OSM_Roads_DailyProfiles  road directions linked to profiles (with historical traffic)
├── Roads_Signposts_Streets  road edges of each exit sign (file geodatabase)
├── Roads_Original           compressed record of the roads, barriers and turns as the toolbox wrote them (file geodatabase)
├── Roads_Edits              your edits and what became of them (file geodatabase, when there are any)
├── Roads_Drawn              the streets that you drew in Roads (file geodatabase, when there are any)
└── OSM                      feature dataset (projected coordinate system)
    ├── Roads                line feature class, one feature per edge
    ├── Roads_Barriers       point feature class, barrier nodes on the roads (junction source)
    ├── Roads_Turns          turn feature class, restricted turns (turn source)
    ├── Roads_Signposts      line feature class, exit signs for directions (file geodatabase)
    └── OSM_ND               network dataset
```

In an enterprise geodatabase the names are qualified by the owner (for example
`OWNER.Roads`) and the feature dataset is registered as traditional versioned, see
[Enterprise geodatabases](enterprise-geodatabases.md).

Names in *italics* below are tool defaults; you can change the feature dataset and network names.

## Roads fields

| Field | Type | Meaning |
|---|---|---|
| `osm_id` | Double | OSM way id the edge comes from |
| `highway` | Text | OSM `highway` class or `ferry` for a [ferry crossing](#ferries) |
| `name` | Text | OSM `name` |
| `ref` | Text | OSM `ref` (road number) |
| `oneway` | Text | Allowed car direction relative to the line: `FT` (with the line), `TF` (against), `B` (both) |
| `bike_oneway` | Text | Same for bicycles; honours `oneway:bicycle=yes`, `-1` and `no`, and contra-flow `cycleway=opposite*` |
| `maxspeed_kph` | Double | Parsed OSM `maxspeed` in km/h (`mph`/`knots` converted, lowest of a `;` list, zone codes such as `SA:urban` or `GB:nsl_single`, else lower of `maxspeed:forward/backward`, else a zone code in `maxspeed:type` or `source:maxspeed`), empty if not tagged. See [country speed codes](#country-speed-codes) |
| `car_kph` | Double | Car speed used (see [Speeds](#speeds)) |
| `car_ok`, `foot_ok`, `bike_ok` | Short | 1 if the mode may use the edge. With **Keep Only the Largest Connected Network**, 0 also for edges outside that mode's largest connected network |
| `car_prv`, `foot_prv`, `bike_prv` | Short | 1 if the edge is private for that mode (`private`, `destination`, `delivery`, `customers`, `permit`, `residents`): usable, but avoided |
| `length_m` | Double | Geodesic length in metres |
| `car_min`, `walk_min`, `bike_min` | Double | Travel time in minutes; empty when the mode is not allowed |
| `roundabout` | Short | 1 on `junction=roundabout` (road class 5 in directions) |
| `unpaved` | Short | 1 when `surface` is in the unpaved group of the [OSM wiki Key:surface](https://wiki.openstreetmap.org/wiki/Key:surface) or `tracktype` is grade2-grade5. Car speed is capped by surface and tracktype as in the [OSRM car profile](https://github.com/Project-OSRM/osrm-backend/blob/c694f3e9cf8c389b7fe20fdc3740ca91aca91618/profiles/car.lua) (`surface_speeds`, `tracktype_speeds`: gravel 40 km/h, earth 20, sand 20, mud 10, grade3 30, ...) |
| `toll` | Short | 1 on `toll=yes` |
| `limited` | Short | 1 on a limited access road: `highway=motorway`, `motorway_link`, or `motorroad=yes` ([OSM wiki: Key:motorroad](https://wiki.openstreetmap.org/wiki/Key:motorroad)) |
| `name_ar`, `name_en` | Text | Street names for directions: `name:ar` / `name:en`, each falling back to `name` |
| `lang_ar`, `lang_en` | Text | `ar` and `en`, the language of those names for directions |

In a file geodatabase `Roads` also has `keep_edit` (Short), empty until you set it to 1 to
[keep your edits](user-guide.md#your-own-edits) of the street when OpenStreetMap changes.

### Endpoint levels

Create and Build use [elevation fields](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/understanding-connectivity.htm)
by default on current roads. `osm_layer`, `osm_bridge` and `osm_tunnel` preserve source hints.
The logical levels `f_elev` and `t_elev` apply at the digitized endpoints. Barrier points use
`elevation`. All approaches to a shared OSM node agree on its level, including a ramp between
two levels. Distinct node IDs at the same written XY get distinct levels even if hints tie.
These integers describe local connectivity. They have no physical height units. The audit
reports coincident positions, transitions, conflicts, invalid hints and orphan barriers.
Inspect unexpected counts and check projected coordinates and tolerance. Source gaps,
incorrectly shared nodes and projection-induced coincidences can still change connectivity.

### Segment history

Each road stores `from_node` and `to_node` as text to preserve full node IDs and `way_pos` as
the zero-based start vertex in its OSM way. Export once before and once after a refresh.
Use the ArcGIS Pro Python environment from the unzipped toolbox directory. Name each
snapshot uniquely, for example with the input digest and import settings. Use new CSV paths.
Streets that you drew have no OSM identifiers. They are left out, and the export prints how many.

```sh
python -m osm2network.lineage export "C:\GIS\City.gdb\OSM\Roads" first first.csv
python -m osm2network.lineage export "C:\GIS\City.gdb\OSM\Roads" second second.csv
python -m osm2network.lineage compare first.csv second.csv changes.csv
```

A directional record contains snapshot, way ID, oriented nodes, `FT` or `TF` and position.
Both physical directions are listed independently of legal access. Matching compares way and
oriented endpoints, so a changed ObjectID or an extra interior vertex does not break a match.
The report marks reversed digitization, splits and merges on contiguous same-way chains,
additions, removals and ambiguous cases. Review changed way IDs separately. No local edit,
traffic profile or permission is transferred. Retain the original snapshot and recovery copy.

### Strict access

`car_access`, `foot_access` and `bike_access` record the most specific access tags on roads and
controls. An empty tag is distinct from explicit permission. Driving Strict, Walking Strict
and Cycling Strict set their own Avoid Private Roads [restriction usage](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/restriction-attributes.htm)
to Prohibited. This blocks flagged private, destination, permit, customers, residents and
delivery access even at a destination. Normal modes keep their avoidance preference.
Driving still discourages unpaved roads separately. No mode confers a legal right of entry.

Locate the stop on the public approach to a verified entrance. Inspect the [located inputs](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/locating-analysis-inputs.htm)
including source, position along the road, side and distance to the network. A successful
solve to another road is a location error. If both stops locate correctly and the only
crossing requires permission, a strict solve should return no route.

For names, `ar_source` and `en_source` identify the original language tag, plain `name` fallback
or missing value. No translation is inferred. On ferries, `crossing_min` records the allocated
crossing time, `crossing_src` distinguishes duration from speed and `interval_min` stores a
parseable service interval. `wait_min` stays null when the boarding wait is unknown.
A headway is not a measured wait. Relations without a routable way add no crossing.

## Which ways are kept

A way needs a `highway` tag or `route=ferry` and at least one allowed mode. Areas (`area=yes`) are
left out, except pedestrian squares (`highway=pedestrian|footway|platform` + `area=yes`), which are
walked (and cycled, pushing) along their outline.

The most specific access tag wins: for cars `motorcar`, then `motor_vehicle`, `vehicle`,
`access`; for bicycles `bicycle`, then `vehicle`, `access`; for walking `foot`, then `access`.

| Value of that tag | Effect |
|---|---|
| `no`, `agricultural`, `forestry`, `emergency`, `military`, `use_sidepath` | closed to the mode |
| `psv`, `bus`, `taxi` | closed to cars and bicycles (bus and taxi roads); walking is not affected |
| `private`, `destination`, `delivery`, `customers`, `permit`, `residents` | open but **avoided**: routes can start or end there (addresses in gated compounds), but do not cut through (`*_prv` fields, `Avoid Private Roads` restrictions) |
| `yes`, `designated`, `permissive`, `official` | open, even on a class the mode does not use by default |

| Mode | Allowed on | Also closed by |
|---|---|---|
| Driving | `motorway` to `service` classes, incl. `_link` roads and `living_street` | `service=emergency_access`, `oneway=reversible` |
| Walking | all car classes except motorways, plus `footway`, `pedestrian`, `path`, `steps`, `track`, `cycleway`, `bridleway`, `corridor`, `platform`; any way with `foot=yes` | `motorroad=yes` (expressways) unless `foot=yes` |
| Cycling | all car classes except motorways, plus `cycleway`, `path`, `track`; any way with `bicycle=yes`. Pushing (6 km/h) on `footway`, `pedestrian`, `platform`, `corridor`, pedestrian squares and `bicycle=dismount` | `motorroad=yes` unless `bicycle=yes` |

## Ferries

A [`route=ferry` way](https://wiki.openstreetmap.org/wiki/Tag:route%3Dferry) connects to
the road network at shared OSM nodes. The toolbox keeps its name, direction and toll
tags. It skips areas and incomplete crossings with missing nodes. A route tagged only on a
relation does not add a crossing.

- **Access.** A bare ferry permits all three modes. The access keys above apply, including
  private access. Without specific vehicle permission, a ferry tagged for pedestrians
  or bicycles does not imply car access. This includes `ferry=footway`, `pedestrian`,
  `path`, `cycleway`, `steps` and `bridleway`. A [road class](https://wiki.openstreetmap.org/wiki/Key:ferry)
  such as `ferry=secondary` retains car access unless denied. Check the operator's rules
  when mode tags are missing.
- **Crossing time.** A positive [`duration`](https://wiki.openstreetmap.org/wiki/Key:duration)
  gives the time for the entire way, in minutes or hours and minutes with optional seconds
  (`7`, `00:07`, `1:15:30`, `48:00`). Each split edge gets a share proportional to its
  length. All allowed modes use the same time. Missing, zero or invalid values use
  **5 km/h**, the [OSRM ferry default](https://github.com/Project-OSRM/osrm-backend/blob/c694f3e9cf8c389b7fe20fdc3740ca91aca91618/profiles/car.lua).
  Neither car speed profile, urban density nor road congestion changes this time.
  It excludes waiting, boarding and service schedules.
- **Directions.** The output `highway` value is `ferry`. The
  [directions descriptor](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/setting-directions.html)
  uses `RoadClass` 4. The separate hierarchy level is 3. **Refresh existing network** retains
  the original evaluator. An [upgrade](user-guide.md#preview-and-apply-an-upgrade) updates
  both travel directions of the standard legacy evaluator to assign class 4 to ferries.
  Custom `RoadClass` evaluators require separate review.

## Speeds

Car speeds come from a **Car Speed Profile** (a parameter of Create OSM Network Dataset, Update
OSM Network Dataset and 2. Import OSM Roads). The speed tables are in [`osm2network/rules.py`](../osm2network/rules.py).

A street with a driving speed from your own layer
([Merge Streets With OSM](user-guide.md#add-your-own-streets), key `average_speed`) is driven at that
speed with every profile, whatever its class, limit, area or surface. The merged file keeps it in the
tag `osm2network:speed`. Values below 1 or above 200 km/h are ignored and listed as warnings.

**Generic** uses speed defaults from the OSRM car profile
([`profiles/car.lua`](https://github.com/Project-OSRM/osrm-backend/blob/c694f3e9cf8c389b7fe20fdc3740ca91aca91618/profiles/car.lua)):
a tagged `maxspeed` gives **0.8 × maxspeed** (`speed_reduction`), `maxspeed=none` 140 km/h
× 0.8, and a way without `maxspeed` the class default below (slower in urban areas, see
[Urban density](#urban-density)). `service=parking_aisle|driveway|alley|drive-through` is halved
(the toolbox applies OSRM's `service_penalties` to speed). Generic has no extra road-class or roundabout cap.

| `highway` | Generic default (km/h) |
|---|---|
| motorway | 90 |
| motorway_link | 45 |
| trunk | 85 |
| trunk_link | 40 |
| primary | 65 |
| primary_link | 30 |
| secondary | 55 |
| secondary_link | 25 |
| tertiary | 40 |
| tertiary_link | 20 |
| unclassified | 25 |
| residential | 25 |
| living_street | 10 |
| service | 15 |

**Saudi Arabia** uses measured speeds from
[OpenStreetMapSpeeds](https://github.com/OpenStreetMapSpeeds/schema/blob/c9c6872d5ec656f5d290944b44eb1a103ed539fa/default_speeds.json) (`default_speeds.json`,
the `SA` entry, MIT licence), with the road classes of
[Valhalla's speed assigner](https://github.com/valhalla/valhalla/blob/266e7d5da262cba675e2170904cc20e8c14b9a5e/src/mjolnir/speed_assigner.h).

1. The speed is the value of the `rural` table for the Valhalla road class (`living_street` is a
   residential road, `service` and other roads are class 7): a driveway, alley, parking aisle or
   drive-through value for those `service` roads; for links, the *exiting* value when the link is
   signposted (`destination`, `destination:ref`, `destination:street`, `destination:ref:to`,
   `junction:ref`) and the *turning* value otherwise; the roundabout value on `junction=roundabout`;
   otherwise the road value. For a missing Saudi value the toolbox uses the corresponding
   world value.
2. A tagged `maxspeed` does not change the speed, as in Valhalla, where the configured speed
   replaces the speed from `maxspeed`.
3. The same table applies everywhere, also in cities. OpenStreetMapSpeeds has slower `suburban` and
   `urban` tables too, which versions up to 0.7.0 selected by road density. Real drives in
   Al Khobar and Riyadh were much faster than those tables: see
   [Check travel times against GPS tracks](quality-and-benchmark.md#check-travel-times-against-gps-tracks).

| `highway` | km/h |
|---|---|
| motorway | 113 |
| trunk | 85 |
| primary | 66 |
| secondary | 47 |
| tertiary | 34 |
| unclassified | 27 |
| residential, living_street | 17 |
| service | 14 |

Links, roundabouts and service roads have their own rows in `rules.MEASURED_SPEEDS`.
Both profiles then apply the OSRM surface and tracktype caps. Add a
country by adding its OpenStreetMapSpeeds entry to `MEASURED_SPEEDS` and a name to
`SPEED_PROFILES`.

### Country speed codes

The toolbox recognises selected [OSM speed codes](https://wiki.openstreetmap.org/wiki/Key:maxspeed#Implicit_maxspeed_values)
for SA, GB, DE, FR and RU. A numeric `maxspeed` takes priority over a zone in `maxspeed:type` or
`source:maxspeed`. For example, `maxspeed=130` with `maxspeed:type=RU:motorway` gives
`maxspeed_kph=130`. With only the zone code, the field holds 110.

- [Germany](https://wiki.openstreetmap.org/wiki/Key:maxspeed:type#Germany) uses `DE:zone20` (20 km/h),
  `DE:zone30` and `DE:bicycle_road` (30 km/h). For `DE:living_street` the toolbox estimates
  walking speed at 6 km/h, as for `maxspeed=walk`. The speed code does not grant vehicle access.
- [France](https://wiki.openstreetmap.org/wiki/Key:maxspeed:type#France) uses `FR:zone30` (30 km/h).
- [Russia](https://wiki.openstreetmap.org/wiki/RU:Key:maxspeed) uses `RU:urban` (60 km/h),
  `RU:rural` (90 km/h), `RU:motorway` (110 km/h) and `RU:living_street` (20 km/h).

### Urban density

In **Generic**, with **Slow Untagged Roads in Urban Areas** (a parameter of Create OSM Network Dataset, Update
OSM Network Dataset and 2. Import OSM Roads, on by default) roads without `maxspeed` are slower in
built-up areas. This is Valhalla's method ([`docs/docs/concepts/speeds.md`](https://github.com/valhalla/valhalla/blob/master/docs/docs/concepts/speeds.md),
"Road density adjustment"; code in `src/mjolnir/graphenhancer.cc` and `src/mjolnir/speed_assigner.h`):

1. Every road segment adds its length to both of its nodes. Roads are the car road classes,
   their links and `service` roads, but not living streets, driveways, parking aisles,
   drive-throughs, tracks or paths (Valhalla's `NodeRoadlengths`).
2. Nodes fall into grid cells of 2^14 × 10^-7 degrees (about 180 m north-south). The density of a
   cell is the road length in all cells within 2 km divided by their area, in km per km²
   (`BuildDensityIndex`). The relative density is round(0.7 × density), at most 15.
3. A node is urban when its relative density is above 8 (`kMaxRuralDensity`), that is from
   about 12 km of road per km².
4. An edge whose first node is urban and whose way has no `maxspeed` gets its class default ×
   the factor below: Valhalla's urban speed for the road class (`urban_rc_speed`) over its
   default speed (`lua/graph.lua` `default_speed`). Untagged `motorway_link`, `trunk_link` and
   `primary_link` get 0.8 / 0.85 (`kRampDensityFactor` / `kRampFactor`). The surface and tracktype caps still apply.

| `highway` | Factor | Valhalla urban / default (km/h) |
|---|---|---|
| motorway | 0.85 | 89 / 105 |
| trunk | 0.81 | 73 / 90 |
| primary | 0.76 | 57 / 75 |
| secondary | 0.82 | 49 / 60 |
| tertiary | 0.80 | 40 / 50 |
| unclassified | 0.88 | 35 / 40 |
| residential | 0.86 | 30 / 35 |
| service | 0.80 | 20 / 25 |
| motorway_link, trunk_link, primary_link | 0.94 | 0.8 / 0.85 |

Living streets and `service=parking_aisle|driveway|alley|drive-through` keep their speed (Valhalla
gives them fixed speeds). Roads near the edge of the extract have less road around them, so they
count as less dense: use an extract a few km larger than the area you route in.

Walking is 5 km/h and cycling 15 km/h (6 km/h when pushing).

## Network dataset

| Attribute | Kind | Units | Source |
|---|---|---|---|
| `Length` | Cost | Meters | shape length (from Pro's default template) |
| `DriveTime` | Cost | Minutes | Edge time from `car_min`, [junction delays](#barriers-and-traffic-control) from `junction_s` and directional edge delays and turn delays from the Turn Category evaluator |
| `TravelTime` | Cost | Minutes | Optional [historical traffic](traffic-profiles.md) adjusts edge times by day and hour. Junction and turn delays stay fixed. Without a solve time, the evaluator uses `DriveTime` for edges. |
| `WalkTime` | Cost | Minutes | `walk_min` |
| `BikeTime` | Cost | Minutes | `bike_min` |
| `Driving: Oneway` | Restriction | | `oneway` |
| `Driving: Not Allowed` | Restriction | | `car_ok` |
| `Walking: Not Allowed` | Restriction | | `foot_ok` |
| `Cycling: Oneway` | Restriction | | `bike_oneway` |
| `Cycling: Not Allowed` | Restriction | | `bike_ok` |
| `Driving: Avoid Private Roads` | Restriction (avoid high, ×5) | | `car_prv` |
| `Walking: Avoid Private Roads` | Restriction (avoid high, ×5) | | `foot_prv` |
| `Cycling: Avoid Private Roads` | Restriction (avoid high, ×5) | | `bike_prv` |
| `Driving: Avoid Unpaved Roads` | Restriction (avoid high, ×5) | | `unpaved` |
| `Driving: Avoid Toll Roads` | Restriction (avoid medium, ×2) | | `toll`; in no travel mode by default, add it to a custom one |
| `Driving: Avoid Limited Access Roads` | Restriction (avoid medium, ×2, Esri's default) | | `limited`; used by Driving Avoiding Highways |
| `Walking: Avoid Stairways` | Restriction (avoid high, ×5) | | `highway=steps` |
| `RoadClass` | Descriptor | | `highway`: 4 ferry, 5 roundabout, 2 motorway/trunk, 3 links, 6 primary/secondary, 1 other (used by directions) |
| `Hierarchy` | Hierarchy | | `highway`: 1 motorway/trunk, 2 primary/secondary, 3 other (links take their road's level) |
| `TimeZoneID` | Descriptor | | constant 1, the row of the `TimeZones` table (only when a time zone is set) |

**Turn delays.** The ArcGIS Pro Turn Category evaluator adds fixed delays to `DriveTime`
and, when present, `TravelTime`.
For right-hand traffic the toolbox uses 2 s for right turns and 7 s for left turns. These
approximate [OSRM's car turn model](https://github.com/Project-OSRM/osrm-backend/blob/c694f3e9cf8c389b7fe20fdc3740ca91aca91618/profiles/car.lua#L605-L654)
at a 90° junction, including the wait for oncoming traffic on a left turn. Straight movements
add 0 s. For U-turns the toolbox uses the fixed 20 s `u_turn_penalty`. Each category has
the same delay across all road classes. Walking and cycling have no turn delays.
Driving Distance minimises length, so turn delays do not affect its distance cost.

Known limit: ArcGIS applies these delays at [every transition between two adjacent edges](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/turn-category-evaluator.html).
Where a road is split at a sharp bend with no other road, driving through the bend therefore
costs a left or right turn delay. In the Riyadh test extract this concerns about 1% of the junctions.

Set **Driving Side** in Create or Build for the whole network. The default is **Right**.
For **Left**, the toolbox swaps left and right delay values because a right turn crosses
oncoming traffic. Straight movements and U-turns keep their delays. The
[ArcGIS Pro Turn Category evaluator](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/turn-category-evaluator.html)
classifies movements by angle and road category. The toolbox supplies the delays in those
categories when it builds the template. It does not infer the side from individual
[OSM driving_side tags](https://wiki.openstreetmap.org/wiki/Key:driving_side).
All update actions preserve the driving side. To change sides, use Create or Build.

Directions read street names from `name_ar` (Arabic), then `name_en` (English), then `ref`;
each name carries its language, so directions in Arabic or English pick the matching name. The **Time Zone** parameter writes a
one-row `TimeZones` table (field `MSTIMEZONE`, a Windows time zone name such as
`Arab Standard Time`) at the root of the geodatabase; all networks in one geodatabase share it.
A network with another time zone needs another geodatabase, or must be the only network there.
Only **Driving With Hierarchy** uses the hierarchy; every other mode solves exactly, and the
hierarchy is there for that mode and for clients and services that ask for it.

The table shows the defaults without a [traffic profile CSV](traffic-profiles.md). With a CSV,
**Driving**, **Driving Avoiding Highways** and **Driving With Hierarchy** minimise `TravelTime`.
**Driving Distance** still minimises `Length` and uses `TravelTime` as its time attribute.

| Travel mode | Type | Impedance | Restrictions | U-turns | Hierarchy |
|---|---|---|---|---|---|
| Driving | Automobile | DriveTime | Driving: Oneway, Driving: Not Allowed, Driving: Avoid Private Roads, Driving: Avoid Unpaved Roads | at dead ends and intersections | no |
| Driving Distance | Automobile | Length (time: DriveTime) | as Driving | at dead ends and intersections | no |
| Walking | Walk | WalkTime | Walking: Not Allowed, Walking: Avoid Private Roads, Walking: Avoid Stairways | allowed | no |
| Cycling | Other | BikeTime | Cycling: Oneway, Cycling: Not Allowed, Cycling: Avoid Private Roads | at dead ends and intersections | no |
| Driving Avoiding Highways | Automobile | DriveTime | as Driving, plus Driving: Avoid Limited Access Roads | at dead ends and intersections | no |
| Driving With Hierarchy | Automobile | DriveTime | as Driving | at dead ends and intersections | yes |

Esri's own driving modes use the hierarchy ([ArcGIS Pro: Travel modes](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/travel-modes.htm)),
which is faster but "may result in a solution with a slightly higher cost"
([Hierarchy](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/hierarchy.htm)).
This toolbox keeps results exact by default: Driving, Driving Distance and Driving Avoiding
Highways solve without it, and **Driving With Hierarchy** offers the faster solve. Avoid usage values follow Esri's scale (avoid high 5,
avoid medium 2).

### Alternative routes

Two modes give a different route between the same points, as the travel modes of ArcGIS Online
do ([Configure travel modes](https://doc.esri.com/en/arcgis-online/latest/reference/travel-modes.html)):
**Driving Avoiding Highways** uses Esri's *Avoid Limited Access Roads* restriction, and
**Driving With Hierarchy** prefers higher-order streets, as Esri's hierarchy modes do, which
often gives a route along main roads that differs from the exact one.

A routing service can also find an alternative to any route without changes to the network:
solve again with the first route as a **scaled-cost line barrier** (`BarrierType` 1, for example
`ScaledTimeFactor` 3), which makes the streets of the first route slower, so the solver looks
for another way ([ArcGIS Pro: Route input data types, LineBarriers](https://pro.arcgis.com/en/pro-app/latest/arcpy/network-analyst/route-input-data-types.htm)).
The reported time of that route includes the scaling on streets it still shares with the first.
`tests/arcgis/alternatives_test.py` checks both approaches in ArcGIS Pro.

## Exit signs

Driving directions name the exit and its destinations when OSM has them, for example
"Take exit 12 on the right to N 7 / Harbour Road toward Port / Airport". The signs are in Esri's
[signpost schema](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/signposts.html):
`Roads_Signposts` holds the text and `Roads_Signposts_Streets` the road edges of each sign.

| Signpost field | OSM source |
|---|---|
| `ExitName` | `junction:ref` of the road that leaves, else `ref` of the `highway=motorway_junction` node when a link leaves a road that is not a link |
| `Branch0`-`Branch9` | `destination:ref` (class 1, route number), then `destination:street` (class 0) |
| `Toward0`-`Toward9` | `destination` |

- The text is read as the OSM wiki defines it for [Key:destination](https://wiki.openstreetmap.org/wiki/Key:destination)
  and [Key:junction:ref](https://wiki.openstreetmap.org/wiki/Key:junction:ref): the plain key on
  one-way roads, `:forward` and `:backward` on two-way roads, and `;` between names.
- Arabic and English names come from `destination:lang:ar` and `destination:lang:en` (also seen as
  `destination:ar` and `destination:en`), with their language set. When one of them is missing, the plain
  value is kept without a language.
- A sign belongs to one approach and the road that leaves. It is written only where the driver
  has another way out besides a U-turn.
- Signs per lane (`destination:lanes`) and `destination_sign` relations are not used.
- A sign appears only where ArcGIS gives a turn instruction. On Dubai in ArcGIS Pro 3.8, 22 of 25 sampled
  signs were in the directions; the other three routes had no turn instruction at the sign.
- Coverage depends on OSM. In the pinned benchmark extracts of 19 December 2026 the tool writes 3,288 signs
  in Dubai, 1,081 in Berlin, 249 in Riyadh and 9 in Al Khobar.
- Exit signs need a file geodatabase. An existing network gets them with **Upgrade current
  network** or **Create upgraded copy**. **Refresh existing network** reloads them if it has them.

## Barriers and traffic control

OSM nodes on a road tagged `barrier=*`, or `highway=traffic_signals|stop|give_way|crossing`,
become points in `Roads_Barriers`, and the roads are split there so each point sits on an edge
end. The `Not Allowed` restriction of a mode stops at a point whose `*_ok` field is 0, the
`Avoid Private Roads` restrictions avoid one whose `*_prv` field is 1, and `junction_s`
adds to `DriveTime` and, when enabled, `TravelTime`. A strict mode prohibits flagged gates.

| Field | Meaning |
|---|---|
| `osm_id`, `barrier`, `osm_access` | OSM node id and tags (`osm_access` is the `access` tag; networks made by 0.1.x call this field `access`, which Oracle does not allow) |
| `car_ok`, `foot_ok`, `bike_ok` | 1 when the mode may pass and a road at the point allows it |
| `control` | `traffic_signals`, `inferred_signals`, `stop`, `give_way`, `crossing`, `crossing_signals`, or empty |
| `car_prv`, `foot_prv`, `bike_prv` | 1 at a private gate: passable, but avoided |
| `delay_s` | Legacy junction delay in seconds, retained for older networks |
| `junction_s` | Junction charge in seconds after allocating directional costs |
| `control_dir`, `control_state` | Tagged direction and resolution status |

| Barrier | Car | Walk | Bicycle |
|---|---|---|---|
| `gate`, `lift_gate`, `swing_gate`, `toll_booth`, `border_control`, `entrance`, `height_restrictor`, other | yes | yes | yes |
| `bollard`, `block`, `jersey_barrier`, `kerb`, `chain`, `cycle_barrier`, `bus_trap`, `motorcycle_barrier`, `planter`, `rope`, `log`, `spikes`, `sump_buster` | no | yes | yes |
| `stile`, `turnstile`, `full-height_turnstile`, `kissing_gate` | no | yes | no |
| `fence`, `wall`, `debris`, `yes` | no | no | no |

Node tags override the table: `access=no|emergency|military|...` or `locked=yes` closes the
barrier to all modes, `access=bus|psv|taxi` closes it to cars and bicycles,
`access=private|destination|...` keeps it open but avoided (a gated compound, so addresses
inside can be reached), `access=yes` opens it unless it is locked, and `motor_vehicle`/`motorcar`/`vehicle`,
`foot` and `bicycle` set each mode, also at a locked gate that walkers can pass beside. A `kerb=lowered|flush|no` and a `bollard=rising` let every mode
through.

A barrier closed to a mode also cuts that mode's network when **Keep connected** is on, so the
roads behind a locked gate are closed to that mode instead of becoming an unreachable island.

A point is also closed to a mode when none of its roads allows that mode, for example a crossing on a
footpath for cars. Stops are [not placed on junctions that the travel mode
restricts](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/locating-analysis-inputs.html),
so a driving stop does not land on a point that no driving road reaches. A stop farther from a usable
road than the search tolerance is reported as unlocated.

**Delays** (seconds) come with the **Car Speed Profile**:

| Node | Generic | Saudi Arabia |
|---|---|---|
| `highway=traffic_signals` | 2 | 20 |
| `highway=stop` | 2 | 2 |
| `highway=give_way` | 1 | 1 |
| `highway=crossing` (zebra, marked, uncontrolled) | 0 | 0 |
| `crossing=traffic_signals` (pedestrian lights) | 2 | 20 |
| gates (`gate`, `lift_gate`, `toll_booth`, `border_control`, ...) | 60 | 60 |

Sources:

- Generic is the OSRM car profile: traffic signals 2 s, stop 2 s, give way 1 s
  ([profiles/lib/obstacles.lua](https://github.com/Project-OSRM/osrm-backend/blob/master/profiles/lib/obstacles.lua)),
  gates 60 s (`barrier_penalties` in
  [profiles/car.lua](https://github.com/Project-OSRM/osrm-backend/blob/c694f3e9cf8c389b7fe20fdc3740ca91aca91618/profiles/car.lua)),
  nothing at an unsignalised crossing.
- A signalised pedestrian crossing is delayed like a traffic signal, as in BRouter's car profile
  ([OSM wiki: Tag:crossing=traffic_signals](https://wiki.openstreetmap.org/wiki/Tag:crossing%3Dtraffic_signals)).
- Saudi Arabia signals: 20 s, the level-of-service B/C boundary of HCM control delay at
  signalised intersections ([FHWA Traffic Signal Timing Manual, Table 3-3](https://ops.fhwa.dot.gov/publications/fhwahop08024/chapter3.htm)).

Cars pay an unambiguous [directional signal](https://wiki.openstreetmap.org/wiki/Key:traffic_signals:direction)
on the arriving edge, using `ft_delay` or `tf_delay` in seconds. ArcGIS prorates an edge
cost on a partial traversal. A gate can still contribute a separate junction delay.
Signals along one road, each at most 32 m from the one before, share one delay per direction,
also where the way is split. A road is followed through a split when only two ways end
there, or only two with the same name. Opposing heads are independent. A shared or unsupported direction retains a junction charge
for review. A direction with no matching car approach adds no signal delay.
Legacy definitions retain the older proximity-based `delay_s` allocation.

The code can also infer signals where trunk, primary or secondary roads cross with no control
tagged (`inferred_signals`), but it is off in every profile: no routing engine documents this,
so it stays off until the OD benchmark shows that it improves travel times.

## Turn restrictions

The toolbox reads [OSM restriction relations](https://wiki.openstreetmap.org/wiki/Relation:restriction)
with one `via` node or a chain of `via` ways. Normally each relation has one
`from` and one `to` way. A `no_entry` may have several approaches and a `no_exit`
may have several exits. The importer checks membership before expanding each legal
pair into movements. When one approach or exit is missing from the extract or is not
routable, the other pairs still apply. It builds turn features in `Roads_Turns` after splitting the roads.

- A `no_*` rule prohibits the specified movement. At a node, a `no_u_turn` can start and end
  on the same edge. Across a median, the turn includes all connecting edges in travel order.
- An `only_*` rule prohibits other exits from the approach, including a U-turn back onto the
  approach. For a chain, each later exit is blocked only for traffic that followed the
  corresponding part of the chain from that approach. The rule does not close the connecting
  roads to traffic arriving from elsewhere.

`restriction:motorcar`, `restriction:bicycle` and `except` select the affected modes
(`car_r` and `bike_r`). Walking ignores these turns.

[ArcGIS Pro multiedge turns](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/turns-in-the-network-dataset.html)
must form a connected chain. The toolbox orders edges by connectivity and inserts a vertex
inside each straight two-point connector for geometry matching. Interior edges may be shared but cannot also be exterior edges.
A reversal onto an interior edge cannot be encoded as another exit. Two turns cannot have the
same first and last edges, so of the U-turns at both ends of one edge only the first is
encoded; the other exits of both restrictions still apply. Incomplete, ambiguous
or conflicting chains are skipped. Check the tool messages for counts. The [quality report](quality-and-benchmark.md)
checks node and way movements before connectivity filtering. A generated feature
still needs to link to the intended road edges and pass a solve on the built network.

New turn sources use [five edge slots by default](https://doc.esri.com/en/arcgis-pro/latest/tool-reference/network-analyst/create-turn-feature-class.html)
and expand at creation to fit longer turns, up to 50 edges. A continuous turn requiring
more than 50 slots stops import or update of a turn source before road data is
replaced. Check the relation and split points in the source extract. After
[Update By Geometry](https://doc.esri.com/en/arcgis-pro/latest/tool-reference/network-analyst/update-by-geometry.html)
the toolbox checks the edge IDs up to each feature's `edge_count`, then rebuilds the network.
**Refresh existing network** keeps the existing capacity and stops before replacing data
if the extract needs more slots. Older two-edge networks still accept two-edge turns.
An [upgrade](user-guide.md#preview-and-apply-an-upgrade) adds the `edge_count` field if
missing and widens the turn source as needed without reducing its existing capacity.

## Stations

**Import OSM Stations** writes one point per station, entrance and stop:

| Kind | OSM tags |
|---|---|
| `station` | [`railway=station`](https://wiki.openstreetmap.org/wiki/Tag:railway%3Dstation), `railway=halt` or `amenity=bus_station`, as a node or an area (its centre) |
| `entrance` | [`railway=subway_entrance`](https://wiki.openstreetmap.org/wiki/Tag:railway%3Dsubway_entrance) and [`railway=train_station_entrance`](https://wiki.openstreetmap.org/wiki/Tag:railway%3Dtrain_station_entrance) |
| `stop` | `railway=tram_stop` and [`highway=bus_stop`](https://wiki.openstreetmap.org/wiki/Tag:highway%3Dbus_stop) |

- **Types.** [`station=*`](https://wiki.openstreetmap.org/wiki/Key:station) gives the type;
  without it, tags such as `subway=yes` do. A railway station without them is a train station, as the wiki says.
- **Where routes end.** `access_pt` is 1 for the points a route can end at. A station with
  entrances is reached only at them, because its node may lie on an underground platform
  ([Metro Mapping](https://wiki.openstreetmap.org/wiki/Metro_Mapping)).
- **Which station an entrance belongs to.** The one in its `public_transport=stop_area` relation.
  Without a relation, the nearest station of a fitting type within 300 m, the distance used by the
  [metro validator](https://github.com/mapsme/subways) that the wiki links to. `link` shows the
  rule and `station_m` the distance.
- **One station, many objects.** In some cities each entrance building is also tagged as a metro
  station. A metro station outside every `stop_area` relation is left out when a metro station that
  has one lies within 200 m: such a relation has
  [one station object only](https://wiki.openstreetmap.org/wiki/Metro_Mapping). The distance was measured in Riyadh, where all such parts are within
  200 m and real stations at least 450 m apart. The tool reports how many it leaves out.
- **Left out.** Entrances for leaving only (`entrance=exit` or the role `exit_only`), stations with
  `disused=yes` or `abandoned=yes`, and station areas that hold a node of the same station.
  Stations mapped as multipolygon relations, and platforms without a `highway=bus_stop` or
  `railway=tram_stop`, are not read.

**Import OSM Transit Lines** writes one line per
[`type=route`](https://wiki.openstreetmap.org/wiki/Buses) relation, which is one direction of a line,
and one point per stop of a line:

- **Types.** `route=subway`, `train`, `light_rail`, `tram`, `monorail`, `funicular`, `bus` and
  `trolleybus`. [`route=railway`](https://wiki.openstreetmap.org/wiki/Tag:route%3Drailway) is the
  track, not a service, and is not read.
- **Order.** `stop_order` is the order of the stops in the relation, which is the travel order. A
  stop listed both as a stopping point and as a platform counts once.
- **Getting on and off.** `can_board` and `can_alight` are 0 for the roles `stop_exit_only` and
  `stop_entry_only`, usually the last and first stop.
- **Station.** The `station` key comes from the stop's `stop_area` relation, or else is the nearest
  station of the same type within 200 m. A stop without a station keeps its own key.
- **Cut lines.** `ways_missing` and `stops_missing` count the members outside the file.

**Order Stops Along Lines** projects each stop on its line and sorts by the distance along it. The
limits (60 m to the stop's own line, 30 m and 45 degrees to other lines) were checked on Riyadh's
official bus data of 2024, with 117 lines and 3,010 stops: 99% of the steps along a street follow the
stop numbers.

**Find Nearest Stations** solves a Closest Facility analysis to these points. An origin's nearest
points can all be entrances of one station, so the analysis asks for enough points to always
include the requested number of stations, and keeps the best entrance of each. The solver picks
points by a cost that is raised on roads to avoid
([Restriction attributes](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/restriction-attributes.htm)),
so it can leave out a station that is faster to reach over a private road. A second solve without
the Avoid restrictions finds such stations, and the ranking is by real travel time. `minutes` ends at
the entrance or stop: walking inside the station and waiting are not included. `origin_gap` and
`end_gap` are the straight distances that the route does not cover.

## Parking

**Import Parking** writes one point per parking place. It reads
[`amenity=parking`](https://wiki.openstreetmap.org/wiki/Tag:amenity%3Dparking) as a way, a multipolygon
or a node, and [`amenity=parking_entrance`](https://wiki.openstreetmap.org/wiki/Tag:amenity%3Dparking_entrance).
An entrance in an area, or within 5 m of it, belongs to that area. Any other entrance is a place of its own.

- **Where routes end.** The middle of an area can be nearer to a street behind a wall than to its own way
  in. The point is therefore on a road inside the area, a service road first (`reached` = `inside`).
  Without one it is on the road nearest to the mapped entrance (`entrance`), or else nearest to the place
  (`road`). Only connected roads for cars and people on foot count. 50 m is the farthest; the value is a
  choice of this tool. `gap_m` is the distance from the place to the point.
- **Who may park.** `usable` is 0 for the [`access`](https://wiki.openstreetmap.org/wiki/Key:access) values
  `private`, `no`, `permit`, `employees`, `residents`, `delivery`, `military`, `agricultural` and `forestry`,
  and for places without a road. `customers` and places without the tag are used.
- **Your own layer.** Your place and one of OpenStreetMap are the same when the middle of one lies in the
  area of the other, or when two points are within 30 m. Your name and number of spaces count, and
  OpenStreetMap fills in the rest.

**Drive, Park and Walk** solves two cost matrices: on foot from the parking places to the destinations up to
the longest walk, and by car from the origins to those places. For each trip it takes the place with the
smallest sum. Looking for a free space, parking and fees are not part of the time.

## GPS tracks

**Check Streets With GPS Tracks** compares recorded drives with the streets that are open to cars. The
limits below are choices of this tool, not values of OpenStreetMap, Esri or Mapillary.

- **Which recordings count.** A recording is a drive when a tenth of its steps reach 25 km/h. Parts that stay
  below that for two minutes are left out, because they may be a walk. Recordings are cut where 30 seconds or
  150 m are missing.
- **What one drive is.** One Mapillary user on one day is one drive, and so is one day of your own tracks, or of
  one vehicle when your point layer has a field for it. A day ends with a pause of three hours, not at midnight.
  A pause of half an hour ends a trip, and each trip is checked alone for whether it was by car.
  On a day with tracks that name no vehicle, such as GPX files, all your own tracks are one drive, because they
  may be the same drive twice.
- **Large files.** Distances are true to scale where most of your drives are. Five degrees farther north or south they
  are off by about 5% in Saudi Arabia and 15% in Norway. For drives in distant regions, run the tool once for each.
- **How many drives.** A repair needs 2 drives, or up to 5 if you choose so with **Fewest Drives for a Repair**.
  The table shows what that changes, with 360 directions turned around and 360 streets removed in Riyadh.
  All of them had two Mapillary drives or more. More drives find less, and the share of wrong lines does not
  fall. All wrong directions had a note, so none was sure. So the default is 2, and the notes below matter more than the count.

  | Fewest drives | Turned directions found | Wrong ones | Removed streets found | Lines more than 10 m off |
  |---|---|---|---|---|
  | 2 | 112 | 8 | 109 | 18 of 193 |
  | 3 | 53 | 4 | 54 | 13 of 103 |
  | 4 | 31 | 1 | 34 | 9 of 65 |
  | 5 | 23 | 1 | 22 | 7 of 45 |
- **On a street.** A step is on a street within 18 m and 30 degrees, in a permitted direction. Only when
  there is none is it compared with the closed direction.
- **Wrong direction.** At least half of a one-way street, and at least 60 m of it, has two drives or more against
  it on the same stretch, 8 m or less beside it, and there is no drive in its direction since the first of them. Roundabouts are left out.
  The street is turned, not opened both ways: if it is open both ways in reality, change it by hand.
- **Missing link.** Two drives or more go on from the end of a street to another street of the same level,
  up to 40 m away. Motorways, trunk roads and their links get no new junction.
- **Missing street.** Two drives or more follow the same line for 60 m, mostly more than 20 m from every
  street. The line lies in the middle of the drives. An end joins the street there only when two drives go on
  from one to the other, because the new street may pass over it or end at a barrier. Otherwise the line ends more than 10 m from it. It joins no motorway, trunk road, link of these, bridge or tunnel. Points more than 60 m apart do not count here or for links: the car may have turned
  between them.
- **Sure or not.** `sure` is 0, and `note` says why, in these cases:
  - OSM has roadworks there, or all drives are of one Mapillary user.
  - The street of a wrong direction, or a street at one end of a missing link, was edited in OpenStreetMap after the
    last drive.
  - The street with the missing link goes on as a way that is closed to cars, or fewer than two drives, or
    less than half of them, came along it and were on it where no other street explains their positions.
  - The missing link saves less than 60 m, crosses a railway or another street, or lies along a ferry line. The link may
    be a bridge or tunnel.
  - Some vehicles may go against the direction of the one-way street, for example buses, or cars at some hours.
  - The new street follows one that is closed to cars, a ferry line, a railway or a busway, or lies in a car park. The
    same holds for a missing link.
  - The new street passes the end of a bridge or tunnel, or crosses a railway or a motorway, trunk, primary or secondary road. The drives do not tell
    whether it runs over or under it.
  - The one-way street is a motorway, trunk, primary or secondary road, the drives lie more than 3 m to one side of
    it, or a street closed to cars runs beside it. The drives may then have been on its other carriageway. A missing
    carriageway up to about 7 m away can still go unnoticed.
  - A street beside the new one was edited in OpenStreetMap after the last drive, so it may have been moved. OSM
    keeps the time of the points apart: a street that was only moved is not noticed.
  - Fewer than two of the drives reached 25 km/h there in a recording that has a twentieth of its steps at 40 km/h
    or more. They may have been walks or bicycle rides.
  - An end of the new street lies within 10 m of a street that too few drives went on to.
  - The new street meets no street, or only one at one end, unless three drives or more used it in both directions.
  - The new street goes more than 100 m away from every street, and the streets within 1 km lie on one side only. It
    may be past the edge of the extract, where every street seems to be missing.
  - Two drives followed the new street or link, but not two in the same direction, or its parts were driven in
    different directions.
  - Cars get from one end of the new street to the other along streets that are less than a tenth longer, in every
    direction that it is open in.
- **Applying.** A street is turned so that it runs as its line is drawn, so a repair that is already in the file
  changes nothing. An end that you moved joins a street up to 10 m away, and a warning counts the
  ends that meet none. It joins the nearest place on that street, and an existing junction only within 3 m. Beside the
  junction of a one-way street, some turns can then be missing, so draw the end on the junction. A line within 10 m of
  a street between the same two junctions counts as already in the file, also when that street is one-way the other way.
  A new street gets a junction with every street for cars that it crosses on the ground or passes within 3 m, also with
  other new ones. Change the line, or leave the proposal out, where it runs over or under one.
- **Direction of what is added.** A new street or link is open only in the directions that have enough drives, two
  or the number you chose, and that were driven all along it. A new
  street with one end that was driven in both is open in both, because who drives in must come out. A one-way
  part of up to about 35 m at its end can go unnoticed.
- **Mapillary.** The tool reads the image positions of the
  [`mly1_public` vector tiles](https://www.mapillary.com/developer/api-documentation), which are the original
  GPS positions. The computed positions are map-matched, so they would not be independent of a map. No image is
  downloaded and no user id is written. The [terms](https://www.mapillary.com/terms) exclude use in connection
  with real-time navigation or route guidance and allow editing OpenStreetMap, so only proposals that your own
  tracks support are applied to a file. The positions are CC BY-SA 4.0.

**How good are the proposals?** The table above comes from the Mapillary drives of Riyadh (2014 to 2026). Streets
with two drives were damaged in a copy of the OSM file and the proposals compared with the original. Of the
missing streets, 3 were marked as sure, and all of them were right. The lines that are off lie mostly beside a
parallel street, where a drive cannot tell them apart. The test covers mainly larger roads, because few local
streets have drives. In a second test, 12,800 simulated drives on the streets of central Amsterdam, with drifting
GPS errors of 3, 5 and 8 m, led to no sure repair. Real errors between tall buildings can be larger, and old tracks
can follow a road that was moved since, so look at the sure repairs too.

## Not included (yet)

- Conditional turn restrictions.
- Live traffic. The toolbox supports [historical traffic](traffic-profiles.md) in file
  geodatabases only.
- Surveyed heights and slope costs.
- Vehicle dimension or weight limits (`maxheight`, `maxweight`, ...).
- `access:conditional`, `opening_hours` and other time-dependent access rules.

Ideas and pull requests for these are welcome; see [CONTRIBUTING.md](../CONTRIBUTING.md).
