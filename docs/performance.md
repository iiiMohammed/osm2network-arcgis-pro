# Performance

Measured in ArcGIS Pro 3.8 on one desktop PC with the pinned extracts of the
[OD benchmark](quality-and-benchmark.md) (Al Khobar: 118,143 edges; Riyadh: 328,780 edges) and
the scripts in `tests/arcgis/` (`perf_build.py`, `perf_solve.py`, `perf_variants.py`,
`perf_write.py`). Times are wall-clock seconds or milliseconds; they depend on the machine, so
compare rows, not absolute values.

The historical Update timings on this page cover refreshing road data. They do not measure
the [upgrade actions](user-guide.md#choose-an-update-action) or recovery backup creation.

## Targets

Each target is a limit. When a change could slow down one of these, measure before and after it on the same
machine and put both numbers in the pull request. Over the target: fix it, or say there why the limit has to
move. To make something faster, write the new, lower target here first, then work until the measurement meets it.

| What | Baseline | Target | Command |
|---|---|---|---|
| Read Al Khobar and check its 300 test routes, no ArcGIS | 9 s (2026-12-25, 4-core Linux container) | at most 15 s | `python tools/od_benchmark.py check --osm khobar.osm.pbf --od benchmarks/od/khobar.csv --profile "Saudi Arabia" --gate` |
| Merge a layer of 109,133 streets with the Riyadh file, no ArcGIS | 185 s (2026-12-26, 4-core Linux container; 374 s before) | at most 230 s | `python tools/merge_benchmark.py riyadh.osm.pbf` |
| Create the Riyadh network | 100 s; 113 s with the record of the edits | at most 135 s (120 s before the record) | `tests/arcgis/perf_build.py` |
| Update the Riyadh network | 120 s; 143 s with the edits | at most 170 s (145 s before the edits) | `tests/arcgis/perf_build.py` |
| Route, 1 stop pair, Riyadh | 90 ms p90 | at most 110 ms p90 | `tests/arcgis/perf_solve.py` |
| OD cost matrix 25 x 25 with hierarchy, whole country | 2.0 s p90 | at most 2.5 s p90 | `tests/arcgis/perf_solve.py` |

A faster result counts only when the routes stay correct: the test-route check above must still pass.
The merge benchmark prints a fingerprint of its whole result: a change that is only meant to make the merge faster
must keep the fingerprint of `main`, measured on the same machine.

## Building and updating the network

| Riyadh, 328,780 edges | Create | Update, before | Update, now |
|---|---|---|---|
| Read OSM, split ways, speeds, connected network (before the faster reader) | 22 s | 24 s | |
| Write edges, project, barriers and turns | 42 s | 39 s | |
| Indexes, network dataset from the template | 9 s | | |
| Delete the old roads (row by row, edit session) | | ~3,000 s | |
| Append the new roads | | 296 s | 14 s |
| Build Network | 72 s (two builds) | 867 s (incremental over the whole extent) | 38 s (one build) |
| Geodatabase size after Update | | 181 -> 358 MB | 195 -> 195 MB |
| **Total** | **152 s** (now 118 s) | **4,252 s** | **142 s** |

Al Khobar (118,143 edges): Update 856 s before, 77 s now; Create 60 s.

Since then the roads are written straight into the projected feature class (Riyadh: Create
118 s -> 100 s, Update 142 s -> 120 s; Al Khobar: Create 60 s -> 49 s, Update 77 s -> 69 s).
Ways to write 327,652 Riyadh edges into a projected feature class, and to empty the roads of a
network dataset:

| Method | Riyadh |
|---|---|
| WKT into a WGS 84 scratch feature class, then Project (before) | 40.6 s |
| `SHAPE@` polylines in WGS 84, projected by the insert cursor | 107.1 s |
| `SHAPE@JSON` with `spatialReference` 4326, projected by the insert cursor (now) | 40.4 s, identical coordinates |
| Delete every road row by row in an edit session (Update before) | 2,914 s |
| Delete Rows tool on a network source | 2,939 s |
| Truncate Table on a network source | not allowed (ERROR 001395) |

To find the [edits of the user](user-guide.md#your-own-edits), the tools need a record of the roads as they were written.
Ways to make and to use one with 330,416 Riyadh edges and 45 fields (2026-12-27, each the slower of two runs):

| Method | Riyadh |
|---|---|
| Copy Features | 13.1 s, 88 MB |
| Copy | 12.2 s, 88 MB |
| Export Features | 18.5 s, 88 MB |
| Copy Rows, without lines | 10.6 s, 67 MB |
| Read all fields and lines with a search cursor | 3.6 s |
| Read them with `TableToArrowTable` | 13.3 s |
| Compare the roads with a full copy, row by row | 14.4 s |

So the record is a table with compressed columns (`snapshot.py`), made from one read of the roads. It adds 21 MB.

What finding and recording the edits costs, in 4 pairs of runs without and with it (330,416 Riyadh edges, 2026-12-27):

| | Without | With | Median difference in a pair |
|---|---|---|---|
| Create | 161 to 184 s | 176 to 207 s | 13 s (0 to 41 s) |
| Update | 148 to 162 s | 162 to 192 s | 23 s (0 to 37 s) |

The steps themselves took 11 to 14 s in Create and 22 to 28 s in Update. Most of that is reading all roads: once in Create,
twice in Update. Without this, Update would lose the edits, so the two targets moved up by the median difference. The same PC
was slower on this day than when the baselines were measured, also without the record (Update 115 s in one round and 146 s in the
next, with the same code). The cause is not known; the CPU load was the same in all runs. So runs on it can miss the targets without
a change in the code: compare pairs.

The insert cursor "projects automatically" when a geometry's spatial reference differs from the
feature class
([InsertCursor](https://pro.arcgis.com/en/pro-app/latest/arcpy/data-access/insertcursor-class.htm)),
so the JSON route removes the scratch feature class and the Project and Append tools at the same
speed.

What changed:

- **Refresh existing network** on a file geodatabase saves the network's own template
  ([Create Template From Network Dataset](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/create-template-from-network-dataset.htm)),
  deletes the network dataset, empties the roads, barriers and turns with
  [Truncate Table](https://pro.arcgis.com/en/pro-app/latest/tool-reference/data-management/truncatetable.htm)
  ("improves performance over row-by-row deletion"; it does not take network datasets, so the
  network is removed first), loads the new roads and creates the network again from the template
  with the same name, then builds it. Before, every road was deleted one by one in an edit
  session and the build then had to rebuild dirty areas covering the whole network. For
  enterprise geodatabases see the [Rebuild and In place methods](enterprise-geodatabases.md#updating).
- **Create and Refresh** build once when the data has no turn restrictions. The second, full build
  is only needed to link turns (Update By Geometry marks no dirty areas).
- **Reading OSM** is faster in Python: node lookup by binary search and strongly connected
  components with `scipy.sparse.csgraph` (Riyadh: 24.7 s to 13.4 s for these stages).

## Solving

Driving, 90 requests per configuration over 3 interleaved rounds, each request a new solver on a
network dataset layer (as a service solves it). p50 / p90 in milliseconds.

| Configuration | Al Khobar | Al Khobar, dissolved | Riyadh |
|---|---|---|---|
| Route, 1 stop pair, no hierarchy | 58 / 99 | 60 / 99 | 58 / 90 |
| Route, no output line | 49 / 89 | 50 / 89 | 48 / 81 |
| Route with hierarchy | 44 / 52 | 50 / 64 | 45 / 53 |
| Route, solver opened on the catalog path instead of a layer | 127 / 170 | 131 / 169 | 130 / 163 |
| Closest Facility, 1 incident, 10 facilities | 70 / 134 | 66 / 125 | 98 / 251 |
| Closest Facility with hierarchy | | | 180 / 260 |
| Service Area 5/10/15 min, standard polygons | 600 / 880 | 476 / 684 | 1,188 / 1,669 |
| Service Area, generalized polygons | 91 / 119 | 81 / 111 | 124 / 166 |
| Service Area, high-detail polygons | 3,519 / 4,997 | 3,199 / 4,702 | 4,997 / 6,711 |
| Service Area, dissolved overlaps | 1,248 / 1,780 | 965 / 1,372 | 2,501 / 3,522 |
| OD Cost Matrix 25 x 25, no lines | 7,003 / 7,185 | 6,924 / 7,127 | 21,776 / 22,877 |
| OD Cost Matrix 25 x 25, hierarchy | 698 / 732 | 864 / 917 | 887 / 924 |

Compacting the geodatabase after an update did not change solve times.

Findings and the defaults that follow from them:

- **Hierarchy** makes OD cost matrices 10 (Al Khobar) to 25 (Riyadh) times faster and cuts the
  slow tail of routes in half. Its results cost on average 0.3-2.6% (OD) and 0-0.9% (Route) more
  than the exact ones. It does not help closest facility over short distances (Riyadh: 180 ms
  with, 100 ms without). Esri: "It
  typically takes less time to compute a solution using a hierarchy"
  ([Hierarchy](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/hierarchy.htm)).
  Because it changes the result, no default travel mode uses it: results stay exact, and the
  **Driving With Hierarchy** mode (or a request with `useHierarchy`) gives the faster solve.
- **Share the origins of an exact OD cost matrix between processes.** On Riyadh (330,416 edges, 25 x 25,
  ArcGIS Pro 3.8, median of 3) all 625 times and distances were identical:

  | Processes | New processes | Already running |
  |---|---|---|
  | 1 | 29.1 s | 23.3 s |
  | 2 | 20.4 s | |
  | 4 | 18.9 s | 12.0 s |

  Each process used about 0.8 GB, and about 2.3 GB on the network of all Saudi Arabia, where one exact
  25 x 25 solve took 335 s. **Solve OD Cost Matrix in Parallel** starts new processes for each run, so
  it pays off on large matrices. Riyadh, whole tool, median of 3:

  | Matrix | 1 process | 2 | 4 |
  |---|---|---|---|
  | 25 x 25 | 28.8 s | 21.3 s | 22.5 s |
  | 100 x 100 | 84.5 s | 51.0 s | 37.9 s |

  On the smaller Al Khobar network 25 x 25 was fastest with one process (12.9 s, one run). Four
  processes were not measured on the national network.
- **Turn delays take about two thirds of an exact OD solve** (Al Khobar, 25 x 25: 6.2 s with the Turn
  Category evaluator, 2.1 s without). Leaving them out changes the results. Defining the same delays with
  3, 6 or 12 categories instead of 20 gave identical results and no gain.
- **Generalized service area polygons** are 6.5 (Al Khobar) to 10 (Riyadh) times faster than
  standard and 38 times faster than high detail. Esri: generalized polygons use the hierarchy "to produce results quickly" and
  barely differ from standard ones on urban street grids
  ([Make Service Area Analysis Layer](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/make-service-area-analysis-layer.htm)).
  Because they use the hierarchy, the service definition written by **Publish OSM Routing
  Services** keeps standard polygons by default; a request can ask for generalized ones.
- **Open the network once.** A solver opened on a network dataset layer is twice as fast as one
  opened on the catalog path, as Esri's
  [network analysis](https://pro.arcgis.com/en/pro-app/latest/arcpy/network-analyst/performing-network-analysis.htm)
  page advises. Services do this already.
- **Dissolve Network** merges edges (Al Khobar -13%, Riyadh -43%) and makes service areas 12-23%
  faster, but does not help routes or closest facility, and its output must live in another
  geodatabase, which Update cannot reload. It is not a default.

## The whole of Saudi Arabia

One OpenStreetMap extract of the whole country (117.7 MB `.osm.pbf`, December 2026):
2,163,001 edges, 1,620 turn restrictions, 15,260 barriers. Every tool was timed with
`tests/arcgis/perf_all_tools.py`, before (code of December 20) and after this round of work.
Peak memory 7.5-9.0 GB.

| Tool | Before (s) | After (s) |
|---|---|---|
| Download OSM Extract | 10.1 | (file reused) |
| Check OSM Data Quality | failed (IndexError) | 271.6 |
| Import OSM Roads | 367.3 | 367.4 |
| Add OSM Attribute Indexes | 11.5 | 10.7 |
| Build OSM Network Dataset | 477.2 | 473.9 |
| Create OSM Network Dataset | 842.3 | 849.0 |
| Check OSM Network | 463.7 | 826.5 |
| Update OSM Network Dataset | 875.0 | 778.1 |
| Publish OSM Routing Services, Enterprise (no portal) | 3.5 | 3.1 |
| Publish OSM Routing Services, .sd | 333.3 (320.5 MB) | 349.2 |

Accuracy: before, 4 of the 1,620 turn restrictions never linked to the network (their first or
last vertex lay off a long projected segment) and were silently ignored; after, all 1,620 link
and the build reports no errors. Check OSM Network takes longer because it now solves through
those turns and the network's other restrictions; its routes are random, so compare runs with
the same seed.

Update stages on the old code (2,163,001 edges): reading the file 77 s, splitting the ways 75 s,
scratch feature class 173 s, Project 92 s, Append 92 s, two builds 391 s, linking turns 17 s. The
scratch feature class, Project and Append are gone now (roads are written straight into the
network's feature class).

Solving on the whole network (Driving, inside ArcGIS Pro, 10 requests per configuration, p50 /
p90):

| Request | Exact | With hierarchy |
|---|---|---|
| Route | 54 / 96 ms | 51 / 82 ms, same cost |
| Closest facility, 10 facilities | 350 / 383 ms | 326 / 360 ms, same cost |
| Service area 5/10/15 min | standard 235 / 1,027 ms | generalized 58 / 124 ms |
| Service area, high detail | 1,806 / 3,943 ms | |
| OD cost matrix 25 x 25 across the country, no lines | about 296 s per request (3 in 10 minutes) | 1.93 / 2.0 s, cost +3.2% on average (max +3.65%) in every request |

Routes and closest facility are fast and exact on the whole country, so the hierarchy brings
nothing there. A nationwide OD cost matrix is the one case where the exact solve is too slow
for a service: ask for **Driving With Hierarchy** when 3% more cost is acceptable, or split the
matrix into regions.
