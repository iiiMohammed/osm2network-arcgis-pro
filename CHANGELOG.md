# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed
- Update OSM Network Dataset in an enterprise geodatabase rebuilds the network by default, as in
  a file geodatabase: it unregisters versioning, recreates the network from its own template,
  builds it in full and registers it again (Riyadh on PostgreSQL: 16 minutes, routes identical).
  The old in-place reload (row-by-row delete in an edit session; over 45 minutes for the delete
  alone on Riyadh) stays available as the In place method for services that cannot stop.
- Results are exact by default: no speed setting may change them. The Driving, Driving Distance
  and Driving Avoiding Highways travel modes no longer use the hierarchy, and the service
  definition from Publish OSM Routing Services makes standard service area polygons again.
  The faster settings stay available: **Driving With Hierarchy** (which replaces Driving
  Without Hierarchy) and generalized polygons on request.
- Create and Update write the roads straight into the projected feature class: the insert cursor
  projects the WGS 84 geometry, so the scratch feature class, the Project tool and (in Update on
  a file geodatabase) the Append tool are gone. Schema fields are added with one Add Fields call
  per feature class. Riyadh (Pro 3.8): Create 118 s -> 100 s, Update 142 s -> 120 s.

### Fixed
- Turn restrictions on long road segments now link to the network. A turn's first and last
  vertex were the middle of the segment next to the junction; on a segment a few hundred meters
  long that point, interpolated in longitude/latitude, lies more than the XY tolerance off the
  projected edge, so Build Network reported "could not be snapped to a network edge" (4 of
  1,620 restrictions in Saudi Arabia). The vertices are now 1 m from the junction.
- Check OSM Data Quality no longer fails on a turn restriction whose only member is a via node
  off the roads (found on the whole of Saudi Arabia).

### Changed
- Every speed and turn delay value now comes from a published source. **Saudi Arabia** car
  speeds are OpenStreetMapSpeeds' measured speeds for Saudi Arabia (rural, suburban or urban by
  road density, with link and roundabout speeds), applied as Valhalla does; **Generic** is the
  OSRM car profile (0.8 × `maxspeed`, `maxspeed=none` 140 km/h). Removed values without a
  source: the per-class speed ceilings, the 0.92 factor from 100 km/h, the 25 km/h roundabout
  limit and the road-class turn delays (turns are now right 2 s, left 7 s, straight 0 s and
  U-turn 20 s on every road, as in OSRM). The `motorway` zone code default is 130 km/h (OSRM).
- Update OSM Network Dataset is much faster on file geodatabases. It saves the network's own
  template, deletes the network dataset, empties the roads, barriers and turns with Truncate
  Table and recreates the network from the template with the same name before one full build.
  Before, it deleted every road row by row in an edit session and then rebuilt the whole
  extent incrementally (Riyadh, 329k edges: 71 minutes).
- Create and Update build the network once when there are no turn restrictions; the second,
  full build only runs to link turns.
- Create removes its temporary template folder when it finishes.
- Measurements and the reasoning for each default: [Performance](docs/performance.md).

### Fixed
- Publish OSM Routing Services no longer fails with ERROR 000647 when the output folder is a
  relative path.

### Changed
- Create and Update read OSM files and prune islands faster, with identical output: node lookup
  by binary search instead of `np.isin`, and strongly connected components with
  `scipy.sparse.csgraph` (shipped with ArcGIS Pro; the pure-Python search is the fallback).
  Python stages for the Riyadh benchmark extract: 24.7 s -> 13.4 s.
- The barrier field for the OSM `access` tag is now `osm_access` (`ACCESS` is reserved in Oracle).
  Update OSM Network Dataset still fills networks made by 0.1.x, which call it `access`.
- An intermediate dataset that cannot be deleted (locked by another process) now gives a warning
  instead of failing the tool.
- User guide: new ArcGIS Pro 3.8 screenshots of the current tools on Al Khobar (Time Zone, Car
  Speed Profile and Check OSM Data Quality are now visible), updated run numbers and route
  results, the Time Zone and Car Speed Profile parameters, and the Driving Distance travel mode.

### Added
- Check OSM Data Quality (and `tools/od_benchmark.py quality`) checks more: the share of driving
  km whose direction is tagged or implied (`oneway=*`, `junction=roundabout`, `highway=motorway`,
  as on the OSM wiki page Key:oneway), roads that cross on the same level without a shared node
  (Key:layer), turn restriction relations with an unknown value, wrong member count or a from/to
  way that does not end at the via node (Relation:restriction), and random trips timed both ways
  where one direction takes more than twice as long (one-way roads on the faster route are listed
  to review). New issue types: `crossing_no_node`, `crossing_no_node_other`,
  `restriction_invalid`, `oneway_suspect`.
- **Driving Side** parameter (Right, Left) on Create OSM Network Dataset and 4. Build OSM Network
  Dataset: with Left, the right and left turn delays swap (left-hand traffic, as in OSRM).
- More maxspeed zone codes from the OSM wiki "Default speed limits" table: `GB:nsl_single`,
  `GB:nsl_dual`, `GB:nsl_restricted`, `GB:motorway`, `DE:*`, `FR:*`; a zone code in
  `maxspeed:type` or `source:maxspeed` is read when `maxspeed` has no number.
- **Slow Untagged Roads in Urban Areas** (Create, Update and 2. Import OSM Roads; on by default):
  Valhalla's road density method. Road density within 2 km decides which areas are urban; there
  roads without `maxspeed` get Valhalla's urban share of their class default speed (primary 0.76,
  secondary 0.82, tertiary 0.80, ...). Tagged speed limits are unchanged. Median OD benchmark
  drive times: Cairo +19%, Al Khobar +11%, Washington +7%, Dubai +5%, Riyadh +5%; London, Berlin,
  Singapore and Amsterdam, where most roads have `maxspeed`, under +0.1%. The OD CSVs are
  rebaselined. Adds about 0.5 s to the Python stage for Riyadh. See `docs/data-model.md`.
- The Benchmark workflow covers cities in several countries (`benchmarks/cities.csv`): Al Khobar,
  Riyadh, Dubai, London, Berlin, Washington DC, Singapore and Cairo. Each city has its own
  pinned extract, speed profile and OD file.
- Travel modes for alternative routes: **Driving Avoiding Highways** (new restriction **Driving:
  Avoid Limited Access Roads**, avoid medium as in Esri's services; new field `limited`) and
  **Driving With Hierarchy**. `docs/data-model.md` also shows how a service finds an
  alternative to any route with a scaled-cost line barrier; `tests/arcgis/alternatives_test.py`
  checks both in ArcGIS Pro.
- Contributor guide: how to find starter issues (`good first issue`, `help wanted`,
  `no-arcgis-needed`, `needs-arcgis-pro` labels), how changes that need ArcGIS Pro are tested by
  maintainers before merge, and a link to Discussions for questions and ideas.
- Speed benchmark scripts for ArcGIS Pro in `tests/arcgis/`: `perf_build.py` (wall time of each
  Create and Update stage), `perf_solve.py` (Route, Closest Facility, Service Area and OD Cost
  Matrix with documented `arcpy.nax` settings, percentiles over interleaved rounds, hierarchy
  cost vs the exact solution), `perf_variants.py` (Dissolve Network, Compact) and
  `perf_write.py` (feature write and delete methods).

### Removed
- Spec Kit scaffolding (`.specify/`, `.claude/`): local tooling, not part of the project.

### Fixed
- The Release badge in the README is static again (v0.1.1): the automatic badge showed
  "no releases or repo not found" while the repository is private.

### Added
- **Traffic signals, stop and give-way signs and pedestrian crossings** become points in
  `Roads_Barriers` with a car delay per Car Speed Profile: OSRM's values in Generic, signals 20 s
  (HCM level-of-service B/C) in Saudi Arabia. Signal nodes of one divided-road junction share the
  delay. Sources in `docs/data-model.md`.
- Restrictions **Driving: Avoid Unpaved Roads** (in the Driving modes), **Driving: Avoid Toll
  Roads** (for custom modes) and **Walking: Avoid Stairways**. Unpaved roads are also slower (OSRM surface and tracktype speeds).
- Directions in Arabic and English: street names from `name:ar` and `name:en` (fields `name_ar`,
  `name_en` with their language); roundabouts get road class 5.
- **Traffic Profiles** parameter on Create OSM Network Dataset and 4. Build OSM Network Dataset
  (CSV). It adds historical traffic from a profile CSV that you supply (an hourly speed factor or
  congestion level for each weekday; template in `examples/`), and a time-aware `TravelTime` cost
  that the Driving mode uses, so routes with a departure time reflect that hour on that weekday.
  The toolbox ships no traffic data. See `docs/traffic-profiles.md`.
- Enterprise geodatabases (PostgreSQL, SQL Server, Oracle): Create, Update and Check OSM Network
  work with a database connection (`.sde`). Source names are qualified by the owner, the network
  is created on nonversioned data and the feature dataset is then registered as traditional
  versioned so turns can be linked and the roads reloaded. See
  [Enterprise geodatabases](docs/enterprise-geodatabases.md).
- `NOTICE` with the data licences (OpenStreetMap, ODbL) and credits; shipped in the release ZIP.
- `tools/check_public.py`, run by CI on every pull request, fails when files or commit messages
  contain private details (AI session links, private IP addresses, home folders).
- `CLAUDE.md` with the rules for AI coding assistants working on this public repository.
- Built-in help for every tool and parameter, shown in the tool dialog like the ArcGIS Pro system
  tools: summary, usage notes, a description of each parameter, a Python example and tags. The
  text lives in `tools/tool_help.py`; `python tools/build_help.py` writes the
  `OSM2Network*.pyt.xml` files, which ship in the release ZIP. A test fails when a tool or
  parameter has no help or the files are out of date. Checked in ArcGIS Pro 3.8; the user guide
  shows a parameter's help popup.
- **Check OSM Data Quality** tool and `osm2network/quality.py`: coverage of names (Arabic and
  English), maxspeed, lanes and one-way tags per road class, islands and one-way traps per travel
  mode, dead ends and near misses, with issue points to fix in OSM.
- Fixed origin-destination benchmark (`osm2network/odbench.py`, `tools/od_benchmark.py`,
  `benchmarks/od/`). Every pull request checks 60 Amsterdam trips. A **Benchmark** workflow checks
  300 trips each in Al Khobar and Riyadh on pinned extracts. See `docs/quality-and-benchmark.md`.
- **Publish OSM Routing Services** tool: checks a network against the requirements of ArcGIS
  Enterprise routing services, then runs the portal's *Publish Routing Services* task (ArcGIS
  Enterprise 11.0 or later) or writes an offline service definition with the network analysis
  capability. Without portal details it writes the request and the portal steps only.
- Networks now support driving directions (street names from `name` and `ref`, a `RoadClass`
  descriptor), have a `Hierarchy` attribute from the highway class, and get a `TimeZoneID`
  attribute with a one-row `TimeZones` table from the new **Time Zone** parameter of Create OSM
  Network Dataset and 4. Build OSM Network Dataset (default `UTC`).
- Guide: [Publish routing services](docs/publish-routing-services.md).
- Barriers and turn restrictions: OSM `barrier=*` nodes on roads become `Roads_Barriers`, a
  junction source closed per mode (a bollard stops cars, a private gate stops everyone), and
  `type=restriction` relations with a via node become `Roads_Turns`, restricted turns for
  driving and cycling. Update OSM Network Dataset refills both.
- **Car Speed Profile** parameter (Generic, Saudi Arabia) on Create OSM Network Dataset, Update
  OSM Network Dataset and 1. Import OSM Roads.
- Private roads (`access=private|destination|delivery|customers|permit|residents`) are now open
  but avoided (`Avoid Private Roads` restrictions, usage avoid high), so addresses inside gated
  compounds can be reached while routes do not cut through them. New fields `car_prv`,
  `foot_prv`, `bike_prv`.
- **Driving Distance** travel mode (shortest path by car).
- **Turn delays** on `DriveTime` with ArcGIS Pro's Turn Category evaluator: right 2 s, left 7 s
  (12 s onto a major road), U-turn 20 s, by road category from the hierarchy.
- Pedestrian squares (`highway=pedestrian` + `area=yes`) are walked along their outline.
- Barriers closed to a mode cut that mode's network in **Keep Only the Largest Connected
  Network**, so the roads behind a locked gate are closed instead of left unreachable.

### Changed
- Private gates (`access=private|destination|...`) are open but avoided, like private roads, so
  addresses inside gated compounds can be reached. Locked gates stay closed.
- A tagged `maxspeed` now gives 0.8 × maxspeed (0.92 from 100 km/h) up to a ceiling per road class. Before, it could
  only lower the class default, so a motorway signed 120 km/h was routed at 90.
- `maxspeed` parsing reads `50km/h`, `knots`, `60;80`, zone codes such as `SA:urban`, `walk`,
  `none` and `maxspeed:forward/backward`. Parking aisles and driveways are driven at half speed,
  roundabouts at most 25 km/h.
- Access follows the most specific tag (`motorcar` > `motor_vehicle` > `vehicle` > `access`;
  `bicycle` > `vehicle` > `access`). `psv`, `bus`, `taxi`, `emergency`, `military` close a road to
  cars (bus and taxi only for vehicles); `vehicle=no` now closes it to bicycles; `motorroad=yes`
  closes it to walking and cycling; `oneway=reversible` closes it to cars.

## [0.1.1] - 2026-12-19

### Added
- Apache License 2.0 (`LICENSE`), included in the release ZIP, with a licence badge in the README.
- Badges at the top of the README: release, ArcGIS Pro versions, Network Analyst, Python,
  platform and data licence.
- Download button at the top of the README. Each release also carries the ZIP under a fixed
  name, `osm2network-arcgis-pro.zip`, so the button always gets the latest version.

- Dependabot keeps the GitHub Actions up to date.
- Issue form links for private security reports and the user guide; supported versions in
  `SECURITY.md`.

### Changed
- The release workflow runs the tests before it publishes, and only its job can write to the
  repository. CI cancels outdated runs and has a 10-minute limit.
- The bug report form lists the current tool names.
- The Release badge shows the latest release automatically.
- The README says where to put the OpenStreetMap attribution.
- Tests and CI use the roads of central Amsterdam (`tests/data/amsterdam-centre-roads.osm.pbf`,
  1 MB, committed) instead of downloading the Monaco extract. Amsterdam had the most complete road
  tags of eight cities compared. New tests check every edge against the tags of its OSM way
  (access per mode, one-way and contraflow cycling, maxspeed, travel times).

## [0.1.0] - 2026-12-19

First release.

### Added
- Python toolbox `OSM2Network.pyt` with seven geoprocessing tools:
  - **Create OSM Network Dataset**: builds a ready-to-use network dataset from an OSM file.
  - **Update OSM Network Dataset**: reloads the roads of a network made by the toolbox from a
    newer OSM file and rebuilds it, keeping its name, attributes and travel modes.
  - **Check OSM Network**: solves random routes per travel mode and reports the success rate.
  - Step by step: **1. Download OSM Extract**, **2. Import OSM Roads**,
    **3. Add OSM Attribute Indexes** and **4. Build OSM Network Dataset**.
- Built-in readers for `.osm.pbf` and `.osm` files; nothing to install in ArcGIS Pro.
- Network template with DriveTime, WalkTime and BikeTime costs, one-way and access restrictions,
  and the Driving, Walking and Cycling travel modes, built from a template that the running
  ArcGIS Pro exports.
- **Keep Only the Largest Connected Network** option (on by default): each travel mode is closed
  on edges outside its largest strongly connected network, so random routes on the Al Khobar
  example solve 150 of 150.
- Downloadable ZIP attached to each GitHub release, built by `tools/build_zip.py`.
- User guide with a screenshot of every step, README, and reference pages for the data model and
  the internals.
- Unit tests (OSM readers, tag rules, edges, connected-network filter, template builder against a
  template exported by ArcGIS Pro 3.7, ZIP build), an ArcGIS Pro smoke test covering create,
  check and update, and GitHub Actions CI.

[Unreleased]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/releases/tag/v0.1.0
