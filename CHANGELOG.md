# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.8.0] - 2027-01-01

### Added
- **Create**, **Import** and **Update** keep the edits that you made by hand in the roads. Changed values, deleted streets
  and fields that you added go into the new roads, also when OpenStreetMap has cut, joined or turned the street. The layer
  `Roads_Edits` lists every edit and what became of it, and marks the ones where OpenStreetMap changed the same value. Moved
  lines are only listed there. Streets that you drew are collected in the layer `Roads_Drawn` for Merge Streets With OSM. See
  [Your own edits](docs/user-guide.md#your-own-edits). File geodatabases only.
- **Save Test Routes** and **Compare Test Routes** solve the same trips before and after an update. They show
  which trips broke, became slower or faster, take another way or end at another street, and the places that
  explain it. A script can stop before a bad network is published.
- **Merge Streets With OSM** adds the streets of your own layer that OpenStreetMap does not have,
  and your street names, to a copy of an OSM file. It proposes how your fields and values map to
  OpenStreetMap, does not add streets twice, and writes the places to check as points. A
  [worked example](docs/merge-your-streets.md) with open data shows every step. Map a field to `average_speed` to
  drive a street at your own speed with every speed profile. Footbridges, crossings and footpaths of
  your layer are added for walking and joined to the paths and streets around them. A new street
  that stops short of the street it points at is joined to it where the network needs it, unless
  OpenStreetMap has a wall, building, railway or water in between, and the other loose ends are suggested in
  a layer of links. Land parcels with their use can keep joins off plots, parks and passages, and show
  passages where a path may be missing. Every match gets a probability. An unsure one
  changes no name or speed and is listed for review. **Move Streets off Plots and Sidewalks** (off by default) moves
  new streets that run over building plots or sidewalks into the free strip between them.
- **Import Parking** writes the parking places of OpenStreetMap and of your own layer as points on
  the road where a car reaches them. **Drive, Park and Walk** finds for each trip the place with the
  shortest drive and walk together and saves both routes.
- **Check Streets With GPS Tracks** compares the streets of an OSM file with your own drives (GPX files
  or a point layer), or with the image positions of Mapillary and your own access token. It shows which
  streets drives confirm and proposes repairs: wrong one-way directions, missing links and missing streets.
  You choose how many drives a repair needs. Turn on **Repair the Streets** to write a repaired copy, or choose the proposals yourself with **Apply GPS Repairs**.
- **Merge Streets With OSM** keeps the time of the last edit of the ways that it changes.
- **Solve OD Cost Matrix in Parallel** finds the exact time and distance between all origins and
  destinations. It shares the origins between processes and gives the results of one solve.
- Driving directions show exit numbers, route numbers and destinations from the OSM `destination`,
  `destination:ref`, `destination:street` and `junction:ref` tags, in Arabic and English where OSM has
  both. File geodatabases only. Upgrade an existing network to add them.
- **Import OSM Transit Lines** writes metro, train, tram and bus lines with their stops in
  travel order. There are no timetables in OSM, so lines have no times.
- **Order Stops Along Lines** puts the stops of your own transit data in travel order, for data
  without a usable stop sequence.
- **Import OSM Stations** writes metro, train, tram and bus stations, their entrances and bus
  stops as points. **Find Nearest Stations** finds the nearest ones of each origin on foot, by
  car or by bicycle and saves the routes. A station with mapped entrances is reached at its
  best entrance, and counts once even if it is mapped twice.
- Groundwork for public transit, not yet a tool: `osm2network/gtfs.py` checks a GTFS timetable
  and clips it to one area, and `tests/arcgis/transit_trial.py` builds a separate transit
  network in ArcGIS Pro and compares it with the timetable. Walking inside stations takes
  time there; Esri's tutorial template makes it free.
- `tools/gps_check.py` compares the travel times of both speed profiles with your own GPX tracks.

### Changed
- Tools where you name an output layer, table or file never replace data, also when overwriting is allowed in ArcGIS Pro. They
  stop before they start and ask for a new name. Scripts and models that write to the same name each time must delete
  the old result first or use a new name. Two outputs of one run need their own names.
- **Overwrite Existing Feature Dataset** replaces only the roads that this toolbox made and the networks built on
  them alone. Your own layers in the feature dataset stay.
- **Saudi Arabia** car speeds no longer drop in cities. The profile uses the OpenStreetMapSpeeds
  `rural` table everywhere instead of choosing a slower table by road density. Against 3.7 hours
  of public GPS drives, network times were 53% too long in both Al Khobar and Riyadh, and are now
  within about 5% on average. The sample is small. Run **Update OSM Network Dataset** to get the new
  speeds in an existing network. **Generic** is unchanged.

### Fixed
- **Solve OD Cost Matrix in Parallel** and **Import OSM Transit Lines** say before they start when a folder cannot hold the
  result. A table in a folder needs the ending `.csv` or `.txt`.
- **Build OSM Network Dataset** and **Update OSM Network Dataset** check more before they replace a network.
- **Create**, **Import**, **Add OSM Attribute Indexes**, **Build** and **Update** stop before they start when ArcGIS Pro has
  unsaved edits in any layer.
- **Create** and **Import** with Overwrite, **Build** and **Update** stop before they change anything when the old network, its
  roads or a route layer on it is on an open map. Before, ArcGIS Pro could delete the old network only in part.
- **Upgrade current network** works in an area without a motorway or trunk road.
- When an update of a file geodatabase is stopped halfway, the definition of the network stays in a file beside the
  geodatabase, and the next run says how to restore the network.
- In ModelBuilder a tool after **Create**, **Update**, **Import**, **Add OSM Attribute Indexes** or **Build** is ready to run
  before the network exists. Before, the model skipped it and still ended as succeeded.
- Points and lines can be written to a shapefile when they have empty values.
- Crossings, kerbs and gates on footpaths are closed to cars, and points on roads a mode cannot
  use are closed to that mode. Before, a driving stop could be placed on such a point,
  away from any driving road.

## [0.7.0] - 2026-12-24

Not published on its own. Version 0.8.0 is the first release with these changes.

### Added
- Directed segment exports and a read-only comparison of two road snapshots.
- Endpoint levels for coincident crossings, separate strict travel modes for driving,
  walking and cycling, and source fields for access, street names and ferry times.
- ArcGIS Pro controls for ramps, gates, bilingual directions and one-way ferries,
  plus a fixed-arrival local benchmark for four solvers.

### Changed
- Allocate directional control delays to the relevant approach. Close signals along one road
  share one delay per direction, also where the way is split between or at the signals.
  Legacy refresh retains the existing definition.
- At a gate, `bicycle` takes priority over `vehicle`.
- **Update OSM Network Dataset** reads the road fields once instead of once per field.
- Preview and upgrade support the new fields and modes while preserving the original
  travel modes and checking custom evaluators before replacement.

## [0.6.1] - 2026-12-23

### Fixed
- Publishing keeps following a job when a status check fails briefly, such as an HTTP 502.
  It deletes the uploaded service definition or suite configuration file only after the job
  is known to have ended. Otherwise it keeps the upload and reports the job ID, the job
  status URL and the upload ID.
- When the server refuses a publication request, for example with HTTP 403, the uploaded file
  is deleted and no longer reported as used by a job that may still be running. If the delete
  fails, for example because the token expired, the message names the upload and its URL.
- The report no longer calls the network source verified from its name and `byReference`
  alone. It shows the dataset and database location in the server manifest and warns when
  that location differs from the publisher's or cannot be compared. A different owner in
  the same database is an error.
- A `no_entry` relation with a missing approach, or a `no_exit` relation with a missing exit,
  keeps its other movements. Before, one road outside the extract or not routable dropped
  the whole relation. The report lists the missing movement.
- Two mandatory turns at the two ends of one road segment both apply. Version 0.6.0 dropped the
  second one, because ArcGIS cannot store U-turns at both ends of one edge. Now only that
  U-turn is left out and reported.
- A turn restriction stays in force for cars and bicycles when only the value for another
  vehicle type is unknown, such as `restriction:hgv=none`.
- **Update OSM Network Dataset** refreshes networks made by version 0.1.x again. Before, it
  emptied the roads and then failed because they lack newer fields such as `car_prv`.
- The **In place** update of an enterprise geodatabase saves the deleted and the new rows
  together. Before, a failure after the delete left the tables empty.
- Updating a network leaves the traffic tables of another network in the same geodatabase alone.
- Bicycles follow `oneway:bicycle=yes` and `oneway:bicycle=-1`.
- Gates tagged `access=emergency`, `military`, `bus`, `psv` or `taxi` are closed to cars and
  bicycles, as roads with these values already were. Walkers can pass those for buses and taxis.
- Two connected nodes less than 1 cm apart no longer interrupt the road.
- **Copy the Geodatabase to the Data Store Folder** accepts a network path below the
  registered root when the copy goes into a subfolder.
- Service validation accepts the numeric informative message types of network analysis
  services. Warnings and errors still fail the check.

## [0.6.0] - 2026-12-22

### Added
- Multiple approaches on `no_entry` and multiple exits on `no_exit` in XML and PBF extracts.
- A prebuild turn audit with reasons by movement and mode, barrier-aware connectivity
  before and after filtering, and optional exact entrance checks in the quality CLI.
- A reproducible buffered benchmark preparation workflow and ArcGIS Pro movement tests
  for create, refresh and restore.

### Changed
- Import and quality checks share relation validation and turn construction. An
  otherwise continuous turn beyond the 50-edge limit stops replacement of road data.
- Benchmark CI reads pinned assets and verifies their checksums. Preparing new extracts
  and publishing them are separate operations.

## [0.5.0] - 2026-12-22

### Added
- [Publish OSM Routing Services](docs/publish-routing-services.md) can preview a
  deployment locally, publish an independent network analysis service and check
  a live service without changing the organization's routing defaults.
- Choose registered data or a packaged copy. Independent publication verifies the
  network's actual source, supports explicit overwrite from Server 11.5 and accepts
  instance and timeout settings.
- The standard Enterprise workflow accepts registered database items, qualified
  network paths and an Esri routing services configuration file.
- Optional validation solves Route, Service Area, Closest Facility and OD Cost Matrix
  and checks advertised geoprocessing tasks for the Enterprise suite.

## [0.4.0] - 2026-12-21

### Added
- [Update OSM Network Dataset](docs/user-guide.md#step-8-update-the-network-with-newer-data)
  can upgrade a compatible network from 0.2.0 or later at its existing path or create an
  upgraded copy in a separate workspace. **Preview Upgrade** reports changes and blockers
  without writing data.
- Upgrades add ferry directions to legacy `RoadClass` evaluators and expand turn capacity
  as needed while preserving compatible travel modes. Upgrading the current network
  requires a [recovery backup](docs/user-guide.md#recover-a-previous-network).
- Added [maintenance steps for published networks](docs/publish-routing-services.md#update-a-published-network)
  covering registered sources, copied data and service checks.

### Changed
- The existing Update workflow is now called **Refresh existing network**. It remains the
  default and keeps the original parameter order and network definition. **Rebuild** and
  **In place** are enterprise refresh methods.

## [0.3.0] - 2026-12-21

For full [ferry directions](docs/data-model.md#ferries) and
[multiedge turns](docs/data-model.md#turn-restrictions), use **Create** in a new geodatabase.
Update preserves the existing template and stops before replacing data if a turn needs
more edge slots than the existing source provides.

### Added
- Route over [ferry ways](docs/data-model.md#ferries) with mode access, crossing times and
  ferry directions. Road traffic profiles leave ferry times unchanged.
- Import [turn restrictions through one or more ways](docs/data-model.md#turn-restrictions).
  Update checks turn capacity before replacing existing roads.
- Read more [OSM speed codes](docs/data-model.md#country-speed-codes) for Germany, France
  and Russia when calculating road speed limits and travel times.

### Changed
- Check source schema locks before Rebuild unregisters or deletes a network.
  Reject unknown update methods before making changes.
- Documented Driving Side for Create and Build and verified turn delays in the generated
  network template with and without traffic profiles.
- Clarified which traffic controls add delays and how to use [historical traffic](docs/traffic-profiles.md)
  in file geodatabases, including what happens when roads are updated.
- The release badge in the README now shows the latest GitHub release automatically.

## [0.2.0] - 2026-12-21

Choose a [car speed profile](docs/data-model.md#speeds) when creating or updating a network.
Update refreshes the road speeds and keeps the existing network template. To use the new turn
delays and travel modes, [create a new network](docs/user-guide.md#step-8-update-the-network-with-newer-data)
in a separate geodatabase and check your routes before switching over.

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
- **Slow Untagged Roads in Urban Areas** applies Valhalla's urban speed factors to
  untagged roads in Generic. Saudi Arabia uses road density regardless of this setting.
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
  OSM Network Dataset and 2. Import OSM Roads.
- Private roads (`access=private|destination|delivery|customers|permit|residents`) are now open
  but avoided (`Avoid Private Roads` restrictions, usage avoid high), so addresses inside gated
  compounds can be reached while routes do not cut through them. New fields `car_prv`,
  `foot_prv`, `bike_prv`.
- **Driving Distance** travel mode (shortest path by car).
- **Turn delays** on `DriveTime` use the Turn Category evaluator across all road classes.
  For right-hand traffic, right turns add 2 s, left turns 7 s, U-turns 20 s and straight
  movements 0 s.
- Pedestrian squares (`highway=pedestrian` + `area=yes`) are walked along their outline.
- Barriers closed to a mode cut that mode's network in **Keep Only the Largest Connected
  Network**, so the roads behind a locked gate are closed instead of left unreachable.

### Changed
- Update OSM Network Dataset in an enterprise geodatabase rebuilds the network by default, as in
  a file geodatabase: it unregisters versioning, recreates the network from its own template,
  builds it in full and registers it again (Riyadh on PostgreSQL, about 17 minutes, identical routes).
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
- **Saudi Arabia** now uses measured OpenStreetMapSpeeds values for rural, suburban and
  urban roads, including links, service roads and roundabouts. A tagged speed limit remains
  available in `maxspeed_kph`. It does not override the measured speed.
- **Generic** uses OSRM road class defaults or 80% of the tagged speed. For `maxspeed=none`,
  the result is 112 km/h (80% of 140). The default for an unknown country's motorway zone
  is 130 km/h before reduction. See [Speeds](docs/data-model.md#speeds).
- The regression benchmark now uses these profiles for the same 1,500 trips. Median modelled
  speeds changed from 59.7 to 44.1 km/h in Riyadh and from 53.7 to 43.9 km/h in Al Khobar.
- Update OSM Network Dataset is much faster on file geodatabases. It saves the network's own
  template, deletes the network dataset, empties the roads, barriers and turns with Truncate
  Table and recreates the network from the template with the same name before one full build.
  Before, it deleted every road row by row in an edit session and then rebuilt the whole
  extent incrementally (Riyadh, 329k edges: 71 minutes).
- Create and Update build the network once when there are no turn restrictions; the second,
  full build only runs to link turns.
- Create removes its temporary template folder when it finishes.
- Measurements and the reasoning for each default: [Performance](docs/performance.md).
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
- Private gates (`access=private|destination|...`) are open but avoided, like private roads, so
  addresses inside gated compounds can be reached. Locked gates stay closed.
- `maxspeed` parsing supports `50km/h`, knots, multiple values, zone codes, `walk`,
  `none` and directional limits. Generic halves speeds for parking aisles and driveways.
- Access follows the most specific tag (`motorcar` > `motor_vehicle` > `vehicle` > `access`;
  `bicycle` > `vehicle` > `access`). `psv`, `bus`, `taxi`, `emergency`, `military` close a road to
  cars (bus and taxi only for vehicles); `vehicle=no` now closes it to bicycles; `motorroad=yes`
  closes it to walking and cycling; `oneway=reversible` closes it to cars.

### Fixed
- Turn restrictions on long road segments now link to the network. A turn's first and last
  vertex were the middle of the segment next to the junction; on a segment a few hundred meters
  long that point, interpolated in longitude/latitude, lies more than the XY tolerance off the
  projected edge, so Build Network reported "could not be snapped to a network edge" (4 of
  1,620 restrictions in Saudi Arabia). The vertices are now 1 m from the junction.
- Check OSM Data Quality no longer fails on a turn restriction whose only member is a via node
  off the roads (found on the whole of Saudi Arabia).
- Publish OSM Routing Services no longer fails with ERROR 000647 when the output folder is a
  relative path.

### Removed
- Spec Kit scaffolding (`.specify/`, `.claude/`): local tooling, not part of the project.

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

[Unreleased]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.8.0...HEAD
[0.8.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.6.1...v0.8.0
[0.7.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.6.1...fe7d2d7
[0.6.1]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/iiiMohammed/osm2network-arcgis-pro/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/iiiMohammed/osm2network-arcgis-pro/releases/tag/v0.1.0
