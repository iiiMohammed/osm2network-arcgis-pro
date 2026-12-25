# Data quality and the OD benchmark

Two checks tell you how good a network built from OpenStreetMap will be, and whether a change to
the rules makes it better or worse:

1. **Data-quality report**: what the OSM data contains before any network is built.
2. **OD benchmark**: a fixed set of origin-destination (OD) trips whose travel times must stay inside
   expected ranges.

Both run without ArcGIS Pro, in CI and on any machine with Python and numpy. The data-quality report
is also a tool in the toolbox: **Check OSM Data Quality**.

## Data-quality report

```bash
python tools/od_benchmark.py quality --osm khobar.osm.pbf --md report.md --csv issues.csv
```

The report includes car ferries under their own `ferry` class. They contribute to network
connectivity and total driving length. A ferry crossing another line on the water does
not count as a missing road junction.

It reports, for the roads cars may use and weighted by length:

| Measure | Why it matters |
|---|---|
| Named (`name`, `ref`, `name:ar` or `name:en`) | Directions show unnamed roads only as "road" |
| Arabic name (`name:ar`, or `name` in Arabic script) | Arabic directions and search |
| English name (`name:en`, or `name` in Latin script) | English directions and search |
| `maxspeed` (including `maxspeed:forward` and `maxspeed:backward`) | Without it, the speed comes from the road class default, the largest source of ETA error in published studies |
| `lanes` | Input for future speed and capacity rules |
| `oneway` tagged or implied (any `oneway=*` value, `junction=roundabout` or `circular`, `highway=motorway`) | Roads whose direction is not stated are routed as two-way. Shown for all roads and for major roads, where divided roads without one-way tags let routes drive against traffic |

Each measure is reported per road class too. It then checks connectivity and road ends:

- **Islands and one-way traps** per travel mode: the strongly connected parts of the network, the
  share of edges in the largest one, and the edges outside it. Create and Update close those edges
  when *Keep Only the Largest Connected Network* is on.
- **Dead ends** for driving, ignoring ends within 200 m of the extract edge (clipped by the
  extract) and ways tagged `noexit=yes`.
- **Near misses**: a dead end within 5 m of another road with no shared node. This is usually a
  missing junction, which makes routes take long detours.

- **Crossings without a shared node**: two roads whose lines cross with no node there. Roads that
  meet at grade must share a node; roads that pass over or under each other must say so with
  `layer=*` and `bridge=*`, `tunnel=*` or `covered=*`
  ([Key:layer](https://wiki.openstreetmap.org/wiki/Key:layer)). Pairs on different layers, or
  where only one is a bridge, tunnel or covered, are left out, and so are highway areas
  (`area=yes`). Without the node, routes cannot turn there; without the bridge tag, the map is
  wrong. Counted separately for two driving roads (`crossing_no_node`) and the rest, such as a
  footway across a road (`crossing_no_node_other`).
- **Turn restrictions**: every `type=restriction` relation is counted (also per 100 driving km)
  and checked against [Relation:restriction](https://wiki.openstreetmap.org/wiki/Relation:restriction):
  a value from the list on that page, one `from` way (several only for `no_entry`), one `to` way
  (several only for `no_exit`), one `via` node or one or more `via` ways. Import and quality
  use the same checks for membership, direction and continuity. The report distinguishes a
  malformed relation from one with missing routable ways (which can also reflect road filtering).
  A `no_entry` or `no_exit` that lacks only some of its approaches or exits counts as valid; the
  missing movements are listed as issues. An unknown value makes a relation malformed only when
  no other value in it is usable.
  Conditional rules are reported separately. The report checks the full edge set before the
  largest-component filter. Mode access, filtering and ArcGIS linkage can affect the final turns.
- **Suspect one-way roads**: 200 random driving trips of 0.5 to 5 km (straight line) are timed in
  both directions, without turn delays. On a correct network the two times are close; when one
  direction takes more than twice as long, a one-way tag in the wrong direction, or on a road
  that is two-way, is the usual cause. Each one-way road on the faster route that the slower
  direction cannot use is written as `oneway_suspect`, since one of them forces the detour. These
  are candidates only: divided roads with median U-turns can also give a large difference, so
  check the direction on the ground or on imagery (the `oneway` values are on
  [Key:oneway](https://wiki.openstreetmap.org/wiki/Key:oneway)). The factor of two is a review
  threshold chosen for this report, not an OSM rule.

The issue points (`major_no_maxspeed`, `major_unnamed`, `car_island_or_trap`, `near_miss`,
`crossing_no_node`, `crossing_no_node_other`, `restriction_invalid`, `oneway_suspect`) show
where to fix the data in OpenStreetMap. Fix them from local knowledge or survey only, never by
copying from Google Maps or other commercial maps.

### Review movements and entrances

```bash
python tools/od_benchmark.py quality --osm city.osm.pbf --json audit.json --entrances entries.csv
```

Read `restrictions.audit` in the JSON for the input SHA-256, relation ID, members, mode,
status and reason. The source count, expanded movement count and number of distinct
turn features can differ. One relation may name several approaches, and several modes
may share a feature. Compare `generated_turns` (before filtering) with `retained_turns`
(with the largest-component filter). Check `Roads_Turns` after linking and test the movement in both
directions on the built network.

The optional entrance file uses the exact header `id,mode,way,node`. For example,
`A,car,11,4` asks whether node 4 is an endpoint of way 11 for driving. Use a unique ID
per mode (`car`, `foot`, `bike`). The check never substitutes a nearby road. Inspect
`connectivity.<mode>.entrances` for a missing endpoint, excluded mode, closed barrier,
no round-trip component, an edge outside the main component or a retained edge.
Connectivity uses the same split points and barrier rules as import. If no component
contains a reversible trip, the filter preserves the original access flags. Retention
alone cannot establish door-to-door access or account for every turn.

### Validate the built network

With ArcGIS Pro and Network Analyst, run `propy tests/arcgis/phase_a.py work` from
the repository using a new work folder. Review `work/phase_a_result.json`. The test
checks traversed roads and costs after creation, a refresh with a missing restriction,
a reversed one-way and a changed speed, and restoration of the original input. It also
checks permitted alternatives, a bicycle exception and a gate beside a parallel road.
Use `tests/arcgis/via_way_test.py` for multi-edge traversals. These tests are separate
from the edge-only benchmark below.

## OD benchmark

A benchmark is a CSV in `benchmarks/od/`:

| Column | Meaning |
|---|---|
| `id`, `band` | Trip number and straight-line distance band |
| `o_lon`, `o_lat`, `d_lon`, `d_lat` | Origin and destination (WGS 84) |
| `crow_km` | Straight-line distance |
| `base_min`, `base_km` | Baseline drive time and distance |
| `min_min`, `max_min` | Expected range in minutes |
| `source` | `baseline` (range = 0.8 to 1.25 x baseline) or `measured` (range from real drives) |
| `note` | Free text, for example "U-turn across a divided road" |

```bash
python tools/od_benchmark.py generate   --osm khobar.osm.pbf --od benchmarks/od/khobar.csv --pairs 300
python tools/od_benchmark.py check      --osm khobar.osm.pbf --od benchmarks/od/khobar.csv --gate
python tools/od_benchmark.py rebaseline --osm khobar.osm.pbf --od benchmarks/od/khobar.csv
```

Pass the same `--profile` (car speed profile, as in the toolbox) to every command for one CSV.
`--urban-density on|off` matches the toolbox's Slow Untagged Roads in Urban Areas parameter
(default `on`, as in the toolbox).
The Saudi CSVs use `--profile "Saudi Arabia"`, Amsterdam uses the default `Generic`.

`generate` picks random trips between driving nodes, with the same number in each straight-line
band (0.5-3, 3-10, 10-30 and 30-100 km by default). `check` routes every trip on the edges built by
the toolbox rules. It uses a shortest-time search that respects one-way roads. It does not use turn
delays or turn restrictions, so it measures the edge rules alone. With `--gate` it fails when:

- any trip finds no route, or a trip end is more than 300 m from a driving road;
- fewer than 90% of trips are inside their range;
- the median of new time / baseline time moves more than 3%.

The report also shows the result per band, the worst trips, and implausible trips (average speed
outside 5-130 km/h or a route more than 4 times the straight-line distance).

### When a change moves travel times on purpose

A change to speeds or access rules is meant to move times. Run `rebaseline` and commit the CSV in
the same pull request, so reviewers see how much every trip moved. Rows with `source=measured`
keep their range and only get a new baseline.

### Where the expected ranges come from

The ranges start as a regression baseline: the toolbox's own time, 0.8 to 1.25 x. They catch
mistakes and unintended changes. They do not prove the times are right. To make them ground
truth, replace a range with times from real drives and set `source=measured`.

Do not store times or routes from Google Maps, or from other commercial routing services, in this
repository. The Google Maps Platform terms forbid caching results and using them to build or
validate other map data (§3.2.3). An internal comparison may publish only aggregate results with
a method others can repeat (§3.2.4).

## Check travel times against GPS tracks

The OD benchmark shows that times changed, not that they are right. To test them, record drives as
GPX (a point every second, with its time) and compare:

```bash
python tools/gps_check.py --osm city.osm.pbf drives/*.gpx
```

1. Each track is split at gaps of more than 5 seconds and cut into windows of 1.2 km driven.
2. The ends of a window are placed on a road within 18 m that runs in the driving direction (30°).
3. The fastest network route between them is found. The window counts only when that route is as long as
   the drive, within 5%, so both took the same roads. Windows with 5 minutes or more standing are left out.
4. For every speed profile, the time on that route is added up with the same turn, signal and gate
   delays as the network dataset, and compared with the driven time, stops included.

The table gives network time divided by driven time (1.00 is perfect, 1.50 is 50% too long), a 95%
interval from resampling whole tracks, the mean error per window and the share within 25%. The tool
does not apply turn restrictions. The distances and limits are choices of this check, not values
from a standard. GPS tracks show where people live and work: keep them out of this repository.

### Results for the Saudi Arabia profile

Public [OpenStreetMap GPS traces](https://wiki.openstreetmap.org/wiki/API_v0.6#Retrieving_GPS_points)
from 2022 to 2026, on the pinned benchmark extracts, 1.2 km windows:

| City | Data | Profile | Network / driven time | 95% interval | Mean error |
|---|---|---|---|---|---|
| Al Khobar-Dammam-Dhahran | 104 windows, 123 km, 1.6 h | Saudi Arabia up to 0.7.0 (tables by density) | 1.53 | 1.36-1.70 | 59% |
| | | **Saudi Arabia now (`rural` table)** | **1.04** | 0.94-1.14 | 24% |
| | | Generic | 1.19 | 1.10-1.28 | 33% |
| Riyadh | 125 windows, 145 km, 2.1 h | Saudi Arabia up to 0.7.0 (tables by density) | 1.53 | 1.36-1.83 | 62% |
| | | **Saudi Arabia now (`rural` table)** | **0.96** | 0.88-1.10 | 28% |
| | | Generic | 1.03 | 0.94-1.08 | 26% |

The values explain why **Saudi Arabia** uses the `rural` table everywhere. Limits of this evidence:

- The data is 3.7 hours from a few drivers, about seven cars in each city, so one driver weighs heavily.
- The windows cover short parts of trips in two cities. Other cities and long trips are untested.
- The table was chosen with the same drives, so a new set of drives is the real test.
- The OpenStreetMapSpeeds values already include some waiting at signals, and the network adds a
  signal delay on top. In this sample that changed the ratio by about 0.01.

## Test routes on your own network

The OD benchmark above guards the toolbox's rules in CI. **Save Test Routes** and **Compare Test Routes**
guard your own network, in ArcGIS Pro, with its turns, signals and barriers:

1. **Save** solves each trip and keeps its two ends, time, distance and route. The route's measures
   ["record the cumulative impedance to reach a given position"](https://doc.esri.com/en/arcgis-pro/latest/tool-reference/network-analyst/make-route-analysis-layer.html).
2. **Compare** solves the same ends on the updated network. Places that both routes pass, within 10 m, are
   matched. The time gained or lost between them shows which part of the trip changed, on a detour as well
   as on the same road at another speed.
3. The stretch reported for a slower or faster trip is the shortest one with 80% of the change. If the whole
   network became slower, that stretch is most of the route.
4. For a broken trip, short trips along its old route are solved to find the part that is lost, in two rounds of
   20 steps.
5. Trips whose stretches share a piece of road get one place. Trips that only cross do not. The shared stretch of
   a lost or slower road is searched again in the same way.

The idea of fixed trips, with the lost and the new part of each route and one notice for all of them,
follows [RouteQA2](https://community.openstreetmap.org/t/150151), which watches OpenStreetMap in Germany.
The limits (50 m, 10 m, 80%, 10% and 1 minute) are choices of this tool, not values from a standard.

How well it finds a cause was simulated without ArcGIS on the pinned extracts: 200 random trips, and one road
at a time that at least 3 of them use was closed, or made 8 times slower. Limits were 5% and half a minute.

| City | Change | Seen | One place for all trips | Distance from the place to the road, median / 75% / largest |
|---|---|---|---|---|
| Al Khobar | 25 roads closed | 24 | 22 of 24 | 8 m / 200 m / 1.3 km |
| Al Khobar | 25 roads slower | 23 | 21 of 23 | 0 m / 0 m / 2.8 km |
| Riyadh | 25 roads closed | 21 | 20 of 21 | 57 m / 348 m / 5.8 km |
| Riyadh | 25 roads slower | 18 | 17 of 18 | 0 m / 141 m / 5.8 km |

The changes that were not seen moved no trip by more than the limits. A place far from the road is
usually a closed road that also closes the roads that only led to it. A new road is located less precisely
(median 192 m in Al Khobar and 186 m in Riyadh), because the old network is gone and cannot be searched.

## Where it runs

| Where | Data | Gate |
|---|---|---|
| `pytest` on every pull request | `tests/data/amsterdam-centre-roads.osm.pbf` and `benchmarks/od/amsterdam-centre.csv` (60 trips) | Yes |
| **Benchmark** workflow: pull requests that change `osm2network/` or `benchmarks/`, every Monday, and on demand | The cities in `benchmarks/cities.csv`: 300 trips each in Al Khobar-Dammam-Dhahran and Riyadh, 150 in each other city | Yes |

The cities cover different driving sides, speed units and tagging conventions, so a rule that
only works for one country shows up:

| City | Why it is in the set |
|---|---|
| Al Khobar-Dammam-Dhahran, Riyadh | The Saudi targets (speed profile `Saudi Arabia`) |
| Dubai | Gulf city outside Saudi Arabia |
| London | Left-hand traffic, speed limits in mph |
| Berlin | Zone speed limits such as `DE:urban` ([OSM wiki, Key:maxspeed](https://wiki.openstreetmap.org/wiki/Key:maxspeed)) |
| Washington, DC | Speed limits in mph |
| Singapore | Left-hand traffic |
| Cairo | Arabic names outside Saudi Arabia |

CI checks the pinned v1 extract and OD digests with read-only access. See
[Benchmark data](benchmark-data.md) for the separate buffered series, source inventory,
negative controls and steps for preparing a new snapshot. Keep the original OD pairs
when comparing snapshots.

The quality report and benchmark summary appear on the workflow run page. The issue list and the
per-trip results are attached as artifacts.
