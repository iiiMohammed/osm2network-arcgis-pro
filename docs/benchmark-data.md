# Reproducing the city benchmarks

Use the same 1,500 origin–destination (OD) pairs and profiles across both series. Keep the
60-trip Amsterdam fixture separate. The [OD benchmark](quality-and-benchmark.md) measures
changes to the driving graph and edge costs. It omits turn restrictions, turn delays and
observed traffic. The counts below describe the source and model, without establishing
real-world accuracy or proving enforcement in a routing service.

## Frozen regression inputs (v1)

The Benchmark workflow has read-only repository access. It downloads the existing
`bench-data-2026-12-19` release assets and verifies the SHA-256 of each PBF, the city catalog
and the OD files against `benchmarks/v1.json`. A missing or altered file fails the job. CI
keeps the existing quality report, OD gate and result artifacts. Preparation, rebaselining
and data publication are separate operations. This workflow cannot create a release or
replace missing assets.

Run these commands from a source checkout with the GitHub CLI and Python. Use a fresh
directory for each dataset.

~~~sh
mkdir -p work/v1
gh release download bench-data-2026-12-19 -p '*.osm.pbf' -D work/v1
python tools/benchmark_data.py verify --series v1 --data work/v1
~~~

The original highway-only cuts can omit entire restriction relations or ferry ways.
Keep them unchanged to compare code revisions. For a data comparison, hold the code,
OD files and profiles constant and switch between v1 and v2.

## Buffered local inputs (v2)

`benchmarks/v2.json` records dated [Geofabrik](https://download.geofabrik.de/) source URLs,
the common replication timestamp, source and result hashes, per-city buffers, source
inventory and replay environment. The catalog's `-latest` URLs are descriptive only.
Download the named snapshots once into `work/sources` using the original filenames.
Retain a copy of the exact bytes since dated downloads can expire. If a file is unavailable,
use a verified copy or prepare a separately reviewed series. Map data ©
[OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL 1.0.

Preparation runs offline with osmium-tool 1.19.1 and the Python package osmium 4.4.0.
Use a local filesystem supporting hard links. Verification alone uses the standard library.
The checksums cover the encoded PBF bytes, so changes in the encoder or compression
library can cause a mismatch even for equivalent objects. Investigate before changing a pin.

~~~sh
python tools/benchmark_data.py prepare --series v2 --sources work/sources --data work/v2
python tools/benchmark_data.py verify --series v2 --data work/v2
python tools/benchmark_data.py prepare --series v2 --control narrow --sources work/sources --data work/narrow
python tools/benchmark_data.py prepare --series v2 --control wide --sources work/sources --data work/wide
~~~

Add `--city riyadh` to prepare or verify one city. Each prepared file is installed only
after validation. Existing inputs are never overwritten. No v2 assets are uploaded.

1. Verify each parent hash and epoch. [Merge](https://docs.osmcode.org/osmium/latest/osmium-merge.html)
   Washington, DC with Maryland and Virginia from that epoch. DC alone left seven missing
   way references. The Gulf cities share one parent.
2. [Filter](https://docs.osmcode.org/osmium/latest/osmium-tags-filter.html) for `w/highway`,
   `w/route=ferry` and `r/type=restriction`, retaining referenced objects. Expand the original
   evaluation rectangle by the recorded approximate distance on each side using 111 km
   per degree of latitude and the cosine of the midpoint latitude for longitude.
3. Use a [smart extract](https://docs.osmcode.org/osmium/latest/osmium-extract.html)
   with `-S types=restriction`. Require [`osmium check-refs -r`](https://docs.osmcode.org/osmium/latest/osmium-check-refs.html)
   to succeed for the full result and the core re-extracted at the original bounds.
4. Independently scan the unfiltered parent. Include via nodes in the core and via ways
   touching it, including segments crossing the rectangle without an interior vertex.
   When a relation has no via, consider its direct node and way members. Compare complete
   relation IDs, ordered member references, roles and tags. Check ferry way IDs, ordered
   node references and tags. This detects complete omissions that leave no dangling
   references. Objects absent from the regional parent cannot be audited by this method.
5. Verify the inventory, core PBF and buffered PBF digests. All three widths must yield
   the same core bytes. The inventory also counts nonstandard restriction types and ferry
   relations separately. These counts do not create additional traversable ferry lines.

## Paired replay

Use Python 3.11.18, NumPy 2.4.6 and SciPy 1.17.1 to repeat the reference run. Use the
`profile` in `benchmarks/cities.csv` for each city. Repeat the command for each directory,
writing a separate JSON file per run. Keep `--gate` and the expected ranges unchanged.

~~~sh
python tools/od_benchmark.py check --osm work/v2/riyadh.osm.pbf \
  --od benchmarks/od/riyadh.csv --profile "Saudi Arabia" --json work/od-v2-riyadh.json --gate
~~~

At revision `324b436`, all 1,500 trips solved in each series. In v1 all 1,500 fell within
the original time ranges. In v2 the count was 1,499. London pair 33 was faster than its
range. Both series passed the per-city gates and each flagged 20 trips for review.

The table counts objects in the original rectangles. Conditional-only restrictions are
included in the restriction column. The final column counts pairs with changed travel
time between the 2 km and 5 km buffers.

| City | Restrictions | Conditional only | Ferry ways | Wider buffer (km) | Changed times |
|---|---:|---:|---:|---:|---:|
| Al Khobar | 88 | 0 | 0 | 10 | 3 |
| Riyadh | 331 | 0 | 0 | 10 | 0 |
| Dubai | 4,886 | 1 | 22 | 10 | 0 |
| London | 2,747 | 13 | 29 | 7.5 | 2 |
| Berlin | 1,030 | 0 | 2 | 5.25 | 0 |
| Washington, DC | 3,248 | 548 | 7 | 10 | 0 |
| Singapore | 110,546 | 33 | 34 | 10 | 0 |
| Cairo | 60 | 0 | 3 | 10 | 2 |
| **Total** | **122,936** | **595** | **97** | | **7** |

Across all eight cores the independent inventory also found 38 ferry relations and two
nonstandard restriction relations. All supported core restrictions and ferry ways matched.
The 5 km cuts retained complete references. Repeating the replay against the wider cuts
gave identical minutes, kilometres and reported snap distances for all 1,500 IDs.
The 10 km cuts for London and Berlin failed reference checks, so those comparisons use
the smaller verified widths shown above. Re-evaluate the buffer for each new city,
snapshot and set of pairs. The observed stability applies only to the tested cases.
