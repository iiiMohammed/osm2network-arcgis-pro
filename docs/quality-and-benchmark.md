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
  (several only for `no_exit`), one `via` node or one or more `via` ways, and `from` and `to` ways
  that start or end at the via node ("otherwise split it"). A broken relation is ignored by
  routers, so the turn it forbids is allowed. Relations whose ways are not in the extract (cut by
  its edge) are counted as outside and not checked; restrictions via a way are counted, but their
  geometry is not checked. The issue point is the via node and `osm_id` is the relation id.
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

The extracts are pinned so that results only change when the code changes. For each city, the
data job cuts the roads in its bounding box out of a Geofabrik extract and stores them as an
asset of the `bench-data-<date>` pre-release. Later runs download that asset. To add a city, add
a row to `benchmarks/cities.csv` (name, Geofabrik URL, bounding box, speed profile, trips, bands).
The next run cuts its extract; then generate its CSV with `generate` and commit it. To move to
newer data, change `DATA_TAG` in `.github/workflows/benchmark.yml`, let the run build it, then
rebaseline the CSVs.

The quality report and benchmark summary appear on the workflow run page. The issue list and the
per-trip results are attached as artifacts.
