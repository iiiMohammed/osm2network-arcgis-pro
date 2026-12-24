# OSM2Network for ArcGIS Pro v0.7.0

[Download the toolbox ZIP](https://github.com/iiiMohammed/osm2network-arcgis-pro/releases/download/v0.7.0/osm2network-arcgis-pro-0.7.0.zip) · [Installation and upgrade guide](https://github.com/iiiMohammed/osm2network-arcgis-pro/blob/v0.7.0/docs/user-guide.md)

This release separates bridges and tunnels from the roads they cross, adds strict travel modes and charges a traffic signal only in the direction it faces. Unzip the archive and add `OSM2Network.pyt` to ArcGIS Pro. The two ZIP assets below have identical contents.

**An existing network gets these features only through an upgrade.** Run **Update OSM Network Dataset** with the preview first, then choose **Upgrade current network**. A plain refresh keeps the old definition. You can also create the network again.

## What is new

- **Levels.** Roads that cross at the same point on different levels no longer connect. Ramps still do.
- **Strict travel modes.** Driving Strict, Walking Strict and Cycling Strict never use private or restricted roads and gates, even when the destination is on one. The existing modes do not change.
- **Directional signals.** A signal, stop or give-way sign with a clear direction delays only the traffic it faces. Signals within 32 m of each other along one road charge one delay per direction, also where the way is split.
- **More source fields** for access, levels, street-name language and ferry crossing time.
- **Snapshot comparison.** `osm2network/lineage.py` compares the road segments of two imports and reports matches, splits, merges and unclear cases. It changes nothing.
- **Parallel routes.** `tools/parallel_routes.py` solves many independent routes with up to four processes.

Also changed: at a gate, `bicycle` takes priority over `vehicle`. All changes are in the [changelog](https://github.com/iiiMohammed/osm2network-arcgis-pro/blob/v0.7.0/CHANGELOG.md).

## Test results

ArcGIS Pro 3.8 with Network Analyst:

| Test | Result |
| --- | --- |
| Levels, strict access, signals, names and ferries | 65 of 65 route cases after Create and after Update |
| Two signals 20 m apart, Saudi Arabia profile | 20 s once per direction, for every way split tried |
| Upgrade of a v0.2.0 network, Riyadh | 341,459 roads, travel modes from 6 to 9 |
| Upgrade of v0.6.0 networks in PostgreSQL, SQL Server, Oracle and a file geodatabase | Passed, with 80 of 80 route cases after the upgrade and after the update |
| **In place** update with a forced failure, on the three enterprise databases | All rows kept |
| Turn restrictions, Riyadh | 243 of 243 turns linked, 28 of 28 tested bans obeyed |
| One service on a live ArcGIS Server | 20 of 20 checks. Route, Closest Facility and OD times match the local solve |
| Smoke test, Al Khobar | 50 of 50 routes per mode after Create, 20 of 20 after Update |

645 automated tests passed on the release commit, and the eight-city benchmark passed.

**Not tested:** **Rebuild** on the three enterprise databases, though the upgrade there uses the same replace and build steps, a failure in the middle of an enterprise upgrade, **Create upgraded copy** into an enterprise geodatabase, and the size of service areas from the live server.

## Known limits

- A turn delay (7 s left, 2 s right) is charged where a road is split at a sharp bend with no other road. Version 0.6.1 does this too. It concerns about 1% of the junctions in Al Khobar and Riyadh.
- Strict modes also block `destination` and `customers` roads. Use the normal modes to reach an address on one.
- The 20 s signal delay of the Saudi Arabia profile is a threshold from the Highway Capacity Manual, not a local measurement.
- Some banned movements through a connecting road are still skipped, because one edge would be inside one turn and at the end of another. The count for v0.6.1 in the Riyadh extract was 11 movements from seven restrictions. It was not repeated for this release, which does not change that code.

## Measured performance

Same computer, ArcGIS Pro 3.8 with Network Analyst and the [Amsterdam centre extract](https://github.com/iiiMohammed/osm2network-arcgis-pro/blob/v0.3.0/tests/data/amsterdam-centre-roads.osm.pbf). Earlier columns keep the original runs of each release. Compare v0.7.0 with v0.6.1 in the paired table, because the two ran under the same conditions.

### Speed

| Operation | v0.1.0 | v0.1.1 | v0.2.0 | v0.3.0 | v0.4.0 | v0.5.0 | v0.6.0 | v0.6.1 | v0.7.0 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Create (s) | 19.88 | 21.18 | 27.99 | 28.56 | 27.23 | 34.61 | 33.68 | 29.96 | **32.13** |
| Update (s) | 103.87 | 100.41 | 44.85 | 47.85 | 47.58 | 50.28 | 52.26 | 48.01 | **28.89** |
| Route (ms) | 24.52 | 22.60 | 28.58 | 28.49 | 28.59 | 30.22 | 31.78 | 30.27 | **29.83** |
| Service Area (ms) | 176.79 | 171.42 | 149.80 | 146.06 | 147.95 | 148.72 | 156.49 | 146.81 | **152.41** |
| Closest Facility (ms) | 31.39 | 30.76 | 33.91 | 33.16 | 34.40 | 34.37 | 37.29 | 33.83 | **33.61** |
| OD Cost Matrix, 25 × 25 (ms) | 104.29 | 100.66 | 184.84 | 177.83 | 177.85 | 183.94 | 187.34 | 180.28 | **181.44** |

### Paired comparison of v0.6.1 and v0.7.0

Run in the order v0.6.1, v0.7.0, v0.7.0, v0.6.1 in one exclusive reservation with no overlapping jobs. Medians of two runs, with both runs in brackets.

| Operation | v0.6.1 | v0.7.0 | Change in time |
| --- | ---: | ---: | ---: |
| Create (s) | 29.42 (29.50 / 29.33) | 32.13 (32.33 / 31.93) | +9.2% |
| Update (s) | 47.59 (47.86 / 47.31) | 28.89 (29.67 / 28.10) | -39.3% |
| Route (ms) | 29.19 (30.31 / 28.08) | 29.83 (30.38 / 29.27) | +2.2% |
| Service Area (ms) | 145.52 (148.11 / 142.92) | 152.41 (151.63 / 153.19) | +4.7% |
| Closest Facility (ms) | 33.23 (35.22 / 31.23) | 33.61 (32.73 / 34.48) | +1.1% |
| OD Cost Matrix, 25 × 25 (ms) | 180.12 (184.95 / 175.30) | 181.44 (180.68 / 182.20) | +0.7% |

Create is slower because it writes 45 road fields instead of 26. Update saves its time before the build, most likely because it now reads the field list once instead of once per field. The updated networks have the same road and barrier counts as new ones. Two runs per version are too few to call the small solve differences a real change.

`tools/parallel_routes.py` solved 300 routes in 89.7 s with one process and 51.7 s with four, with identical results.

### Routing accuracy

| Check | v0.1.0 | v0.1.1 | v0.2.0 | v0.3.0 | v0.4.0 | v0.5.0 | v0.6.0 | v0.6.1 | v0.7.0 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Driving trips solved | 60/60 | 60/60 | 60/60 | 60/60 | 60/60 | 60/60 | 60/60 | 60/60 | **60/60** |
| Times within model range | 58/60 | 58/60 | 44/60 | 44/60 | 44/60 | 44/60 | 44/60 | 44/60 | **45/60** |
| Direction tags matched | 2,510/2,510 | 2,510/2,510 | 2,510/2,510 | 2,510/2,510 | 2,510/2,510 | 2,510/2,510 | 2,510/2,510 | 2,510/2,510 | **2,510/2,510** |
| Speed limits matched | 3,518/3,518 | 3,518/3,518 | 3,518/3,518 | 3,518/3,518 | 3,518/3,518 | 3,518/3,518 | 3,518/3,518 | 3,519/3,519 | **3,519/3,519** |
| Prohibited U-turn | Shortcut (39.56 m) | Shortcut (39.56 m) | Shortcut (39.56 m) | Detour (446.59 m) | Detour (446.59 m) | Detour (446.59 m) | Detour (446.59 m) | Detour (446.59 m) | **Detour (446.59 m)** |
| 7-minute ferry, directions passed | 0/2 | 0/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | **2/2** |

Of the 60 trips, 6 are unchanged, 45 keep their path with a different time (42 faster, 3 slower) and 9 take another path. The new delays at signals, crossings and give-way signs explain all of these differences. The Amsterdam extract contains no turn restrictions. The [model ranges](https://github.com/iiiMohammed/osm2network-arcgis-pro/blob/v0.3.0/docs/quality-and-benchmark.md#where-the-expected-ranges-come-from) come from a simplified edge model. **Real-world ETA accuracy remains unmeasured.**

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the ODbL.
