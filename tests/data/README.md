# Test data

| File | What it is |
|---|---|
| `tiny.osm` | A hand-written OSM XML file for the edge and reader unit tests |
| `quality-checks.osm` | A hand-written OSM XML file for the crossing, turn restriction and one-way checks of the data-quality report |
| `exit-signs.osm` | A hand-written OSM XML file with a signed motorway exit, for the exit sign tests |
| `base_template_pro37.xml` | A network dataset template exported by ArcGIS Pro 3.7, for the template tests |
| `amsterdam-centre-roads.osm.pbf` | The `highway` ways of central Amsterdam and their nodes, for the reader, edge and real-data tests and the ArcGIS Pro smoke test |
| `amsterdam-two-via-ways.osm` | [Restriction 11067270](https://www.openstreetmap.org/relation/11067270) with two via ways and a legal detour for the ArcGIS Pro test |
| `amsterdam-car-ferry.osm` | [Ferry 690687300](https://www.openstreetmap.org/way/690687300), a seven-minute tolled crossing and both road approaches |

The small Amsterdam XML fixtures are filtered from the
[BBBike regional extract](https://download.bbbike.org/osm/bbbike/Amsterdam/Amsterdam.osm.pbf)
dated 19 December 2026. They retain original IDs, geometry, member order and selected
routing tags. Unrelated features, metadata and other restrictions are omitted. Use them
for isolated regression tests only. Map data © OpenStreetMap contributors,
[ODbL 1.0](https://www.openstreetmap.org/copyright).

## Why Amsterdam

The tests need real data where the tags the toolbox reads are filled in, so that each rule is
exercised. Eight city extracts (BBBike, 12 December 2026) were compared by the share of streets
(`motorway` to `living_street`) that carry each tag, and the share of all road ways with access,
foot or bicycle tags or cycling infrastructure:

| City | maxspeed | oneway | access, foot, bicycle | cycling infrastructure |
|---|---|---|---|---|
| Amsterdam | 98.8% | 41.7% | 25.9% | 12.0% |
| Utrecht | 98.9% | 33.6% | 29.5% | 11.2% |
| Karlsruhe | 78.4% | 23.6% | 22.4% | 8.6% |
| Copenhagen | 76.7% | 34.5% | 19.4% | 15.6% |
| Zurich | 67.8% | 25.9% | 21.5% | 6.3% |
| Freiburg | 61.7% | 20.0% | 20.4% | 8.6% |
| Muenster | 58.3% | 17.0% | 29.7% | 10.7% |
| Al Khobar | 3.6% | 28.9% | 0.6% | 0.2% |

Amsterdam leads on maxspeed and oneway, which set car speeds and directions, and has dense
contraflow cycling and pedestrian-only streets. In the clipped centre, maxspeed is on 99.9% of
streets and oneway on 71.5%.

The file was made with:

```
osmium extract -b 4.86,52.355,4.93,52.385 -s smart Amsterdam.osm.pbf -o centre.osm.pbf
osmium tags-filter centre.osm.pbf w/highway -o amsterdam-centre-roads.osm.pbf
```

It has 10,400 routable ways that become 18,982 network edges.

Map data © OpenStreetMap contributors, available under the
[Open Database License](https://www.openstreetmap.org/copyright).

- `traffic_test.csv`: an artificial traffic profile for tests only (speed factor 0.5 at
  17:00 every day, free flow otherwise). It is not data about any real place.
