# Contributing

Thanks for helping! This project turns OpenStreetMap data into ArcGIS Pro network
datasets. Bug reports, OSM tagging fixes, documentation and new features are all welcome.

## Ways to help

- **Report a problem** with the *Bug report* issue form. Include your ArcGIS Pro version,
  the extract you used and the geoprocessing messages.
- **Improve the OSM rules** (speeds, access, one-way handling) in
  [`osm2network/rules.py`](osm2network/rules.py). Explain the OSM tagging you rely on and link the
  OSM wiki page.
- **Improve the docs**: anything that confused you is worth a pull request.
- **Ask a question or share an idea** in
  [Discussions](https://github.com/iiiMohammed/osm2network-arcgis-pro/discussions). Use issues for
  bugs and for work that is ready to be done.

## Finding something to work on

- [`good first issue`](https://github.com/iiiMohammed/osm2network-arcgis-pro/labels/good%20first%20issue):
  small tasks with pointers to the files and clear acceptance criteria.
- [`help wanted`](https://github.com/iiiMohammed/osm2network-arcgis-pro/labels/help%20wanted):
  larger tasks the maintainers would welcome a pull request for. Comment with your plan before you
  start, so work is not done twice.
- [`no-arcgis-needed`](https://github.com/iiiMohammed/osm2network-arcgis-pro/labels/no-arcgis-needed):
  pure Python or docs; `ruff` and `pytest` are enough.
- [`needs-arcgis-pro`](https://github.com/iiiMohammed/osm2network-arcgis-pro/labels/needs-arcgis-pro):
  the change has to be tested inside ArcGIS Pro (see below).

Comment on an issue to say you are working on it.

When an issue does not say how to choose between two goals, [PRODUCT.md](PRODUCT.md) does.

## Project layout

| Path | What it is | Needs ArcGIS? |
|---|---|---|
| `OSM2Network.pyt` | The Python toolbox: tool dialogs and parameters only | yes |
| `osm2network/arcgis_ops.py` | What each tool does with `arcpy` | yes |
| `osm2network/pbf.py`, `osmxml.py` | OSM file readers (standard library only) | no |
| `osm2network/rules.py` | OSM tags to access, direction and speed | no |
| `osm2network/edges.py` | Splits ways into network edges, travel times | no |
| `osm2network/lines.py` | Transit lines and their stop order from OSM route relations | no |
| `osm2network/routewatch.py` | Compares the routes of fixed trips before and after an update | no |
| `osm2network/stations.py` | Stations, entrances and stops from OSM tags | no |
| `osm2network/template.py` | Adds costs, restrictions and travel modes to Pro's network template | no |
| `tests/` | Offline unit tests (pytest) | no |
| `tests/data/base_template_pro37.xml` | Network template exported by ArcGIS Pro 3.7, used by the template tests | no |
| `tests/arcgis/smoke_test.py` | End-to-end test inside ArcGIS Pro: create, check and update | yes |
| `tests/arcgis/output_safety_test.py` | No tool replaces or deletes data that exists. Run it after a change to an output | yes |
| `tools/build_zip.py` | Builds the downloadable release ZIP | no |
| `tools/check_public.py` | Checks files, commit messages, and the pull request title and description for private details (run by CI) | no |
| `tools/tool_help.py`, `tools/build_help.py` | Help text of every tool and parameter, and the script that writes it to the `OSM2Network*.pyt.xml` files that ArcGIS Pro shows in the tool dialog | no |
| `docs/user-guide.md`, `docs/images/` | Step-by-step guide and its screenshots | no |

Keep `arcpy` out of every module except `arcgis_ops.py`, the toolbox and `tests/arcgis/`,
so most of the code can be tested on any machine (and in CI).

## Development setup

You do not need ArcGIS Pro for most changes.

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install numpy pytest ruff osmium
ruff check .
pytest
```

To test inside ArcGIS Pro (needs the Network Analyst extension), from a command prompt:

```bat
"C:\Program Files\ArcGIS\Pro\bin\Python\Scripts\propy.bat" tests\arcgis\smoke_test.py tests\data\amsterdam-centre-roads.osm.pbf %TEMP%\osm2network-smoke
```

It must print `PASS`. While editing the toolbox in Pro, right-click the toolbox in the
Catalog pane and choose **Refresh** to load your changes; the toolbox reloads its modules.

## Try your change

Tests alone do not show that a change works. Before you commit a change to what the toolbox does, run it
and try to break it, from the repository root. The small extracts in `tests/data` are enough: no download is needed.

1. Set up once: `pip install numpy pytest ruff osmium`. Then `ruff check .`, `pytest` and, after you commit, `python tools/check_public.py origin/main HEAD`.
2. **Reading, rules and routing** need no ArcGIS. Run them on real roads and read the report:
   - `python tools/od_benchmark.py quality --osm tests/data/amsterdam-centre-roads.osm.pbf --md <temp>/report.md`
   - `python tools/od_benchmark.py generate --osm tests/data/amsterdam-centre-roads.osm.pbf --od <temp>/od.csv --pairs 30 --seed 1`, before your change
   - the same with `check ... --gate`, after it: a trip that moved must be one you meant to move
3. Try to break it: a truncated `.pbf`, an extract with no roads, a one-way loop, a turn restriction with a missing member, a street with no name. Stopping with a clear error is fine, a silently wrong network is not.
4. **Package**: `python tools/build_zip.py <temp>` and check that your file is in the ZIP.
5. **Tools and `arcgis_ops.py`** need ArcGIS Pro with Network Analyst: run `tests/arcgis/smoke_test.py`, then the changed tool from its dialog. Without ArcGIS Pro, say plainly in the pull request that this was not done. (Last run: 2026-12-27 in ArcGIS Pro 3.8, the test scripts only. NOT RUN: the tools from their dialogs, which need someone at the screen.)
6. Say what you ran and what it showed, including what you did not run. If it did not start, give the error. Passing tests alone are not a check.

If a step here is wrong or missing, fix this section in the same change.

## Changes that need ArcGIS Pro

CI runs `ruff`, `pytest`, the OD benchmark and the privacy check on every pull request, but it
cannot run `arcpy`: ArcGIS Pro and the Network Analyst extension need a licence. So when a pull
request changes the toolbox (`OSM2Network.pyt`), `osm2network/arcgis_ops.py`, the network template
or anything else that only shows up in a built network dataset:

- A maintainer runs the ArcGIS Pro tests in `tests/arcgis/` (at least `smoke_test.py`) on a recent
  ArcGIS Pro release before merging, and notes the Pro version and the result in the pull request.
- You do not need ArcGIS Pro to contribute. If you have it, run the smoke test yourself and say
  which version you used; it makes the review faster.
- Keep as much of the logic as you can in the pure-Python modules, with unit tests, so CI can check
  it.

## Pull requests

1. Fork (or branch), and keep each pull request to one topic.
2. Add or update tests. Pure-Python logic needs a unit test in `tests/`.
3. Run `ruff check .` and `pytest`. If you changed the toolbox or `arcgis_ops.py`, also run the
   ArcGIS smoke test and say which Pro version you used.
4. If you changed speeds, access or anything else that moves travel times, run
   `python tools/od_benchmark.py rebaseline` for each CSV in `benchmarks/od/` and commit the
   result (see [docs/quality-and-benchmark.md](docs/quality-and-benchmark.md)).
5. If you added, renamed or removed a tool or parameter, update its help in `tools/tool_help.py`
   and run `python tools/build_help.py` (the tests fail until the `.pyt.xml` files match).
6. Update `CHANGELOG.md` and the docs.
7. Fill in the pull request template.

## Releases

1. Set `__version__` in `osm2network/__init__.py` and move the `Unreleased` entries in
   `CHANGELOG.md` under the new version.
2. After the change is merged, tag `main` with `vX.Y.Z` (the same version) and push the tag.
3. The `release` workflow checks that the tag matches `__version__`, builds
   `osm2network-arcgis-pro-X.Y.Z.zip` and publishes a GitHub release with the ZIP attached.

Run `python tools/build_zip.py` to build the same ZIP locally in `dist/`.

## Style

- Python 3.9+ syntax (ArcGIS Pro 3.x ships Python 3.9 to 3.11+).
- `ruff` settings live in `pyproject.toml`.
- Tool labels, parameters and messages are in plain English; write messages a GIS user can act on.
- Tests and CI use the roads of central Amsterdam, `tests/data/amsterdam-centre-roads.osm.pbf`,
  for its complete road tags; the user guide and screenshots use Al Khobar. See
  [tests/data/README.md](tests/data/README.md). Keep test data small and public.

## Privacy

Never commit or attach portal URLs, user names, host names, IP addresses, licence information or
non-public data, including in screenshots, logs, commit messages and pull requests. CI runs
`python tools/check_public.py` on the files, the commit messages, and the title and description
of every pull request; run it yourself before you push. It does not read comments.

Only add data that may be redistributed: code is Apache-2.0, and OpenStreetMap-derived data is
ODbL (see [NOTICE](NOTICE)). Do not add figures copied from commercial services.

## Code of conduct

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).
