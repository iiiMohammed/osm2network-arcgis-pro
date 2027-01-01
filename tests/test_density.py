"""Road density (Valhalla's method, osm2network/density.py)."""
import math
import os

import numpy as np

from osm2network import density as D
from osm2network import edges as E

AMS = os.path.join(os.path.dirname(__file__), "data", "amsterdam-centre-roads.osm.pbf")


def _grid(n, step_deg, lon0=50.0, lat0=26.0, highway="residential"):
    """A square street grid of n x n nodes, step_deg apart."""
    ids, lons, lats, ways = [], [], [], []
    for j in range(n):
        for i in range(n):
            ids.append(j * n + i + 1)
            lons.append(lon0 + i * step_deg)
            lats.append(lat0 + j * step_deg)
    for j in range(n):
        ways.append((j + 1, {"highway": highway}, [j * n + i + 1 for i in range(n)]))
        ways.append((1000 + j, {"highway": highway}, [i * n + j + 1 for i in range(n)]))
    return ways, np.array(ids, np.int64), np.array(lons), np.array(lats)


def test_dense_grid_is_urban_and_sparse_grid_is_rural():
    dense = D.relative_density(*_grid(81, 0.001))      # streets ~100 m apart: ~20 km/km2
    sparse = D.relative_density(*_grid(10, 0.01))      # ~1 km apart: ~2 km/km2
    assert dense[40 * 81 + 40] > D.URBAN_DENSITY         # centre node, 4 km from the edges
    assert dense[0] < dense[40 * 81 + 40]                 # less road around a corner
    assert sparse.max() <= D.URBAN_DENSITY


def test_paths_do_not_count():
    assert D.relative_density(*_grid(40, 0.001, highway="footway")).max() == 0


def test_matches_a_literal_port_of_valhalla():
    ways, ids, lons, lats = E.read_osm(AMS, log=lambda *_: None)
    rel = D.relative_density(ways, ids, lons, lats)
    node_len = np.zeros(len(ids))
    ix = {int(n): k for k, n in enumerate(ids)}
    for _, t, refs in ways:
        if D.is_density_road(t):
            for a, b in zip(refs, refs[1:]):
                if a in ix and b in ix:
                    ia, ib = ix[a], ix[b]
                    d = E.haversine(lons[ia], lats[ia], lons[ib], lats[ib])
                    node_len[ia] += d
                    node_len[ib] += d
    cell = {}
    for k in range(len(ids)):
        c = (int((lons[k] + 180) * 1e7) >> 14, int((lats[k] + 90) * 1e7) >> 14)
        cell[c] = cell.get(c, 0.0) + node_len[k]
    lat_deg = 2000 / 110567.0
    for k in range(0, len(ids), 211):
        cx, cy = int((lons[k] + 180) * 1e7) >> 14, int((lats[k] + 90) * 1e7) >> 14
        lat_cos = math.cos(math.radians((cy + 0.5) * D.CELL_DEG - 90))
        xn, yn = math.ceil(lat_deg / lat_cos / D.CELL_DEG), math.ceil(lat_deg / D.CELL_DEG)
        cells = [(cx + i, cy + j) for i in range(-xn, xn + 1) for j in range(-yn, yn + 1) if i * i + j * j <= xn * yn]
        size = D.CELL_DEG * 110567.0 / 1000
        dens = sum(cell.get(c, 0.0) for c in cells) * 0.0005 / (size * size * lat_cos * len(cells))
        assert rel[k] == min(math.floor(dens * 0.7 + 0.5), 15)


def test_urban_density_slows_only_untagged_edges():
    ways, ids, lons, lats = _grid(81, 0.001, highway="tertiary")
    ways.append((5000, {"highway": "tertiary", "maxspeed": "40"}, [1, 2]))
    idx = {n: i for i, n in enumerate(E.FIELD_NAMES)}
    on = {(e.values[0], e.ends): e.values[idx["car_kph"]] for e in E.build_edges(ways, ids, lons, lats)}
    off = {(e.values[0], e.ends): e.values[idx["car_kph"]]
           for e in E.build_edges(ways, ids, lons, lats, urban_density=False)}
    assert set(off.values()) == {40.0, 32.0}
    assert 32.0 in on.values() and round(40 * 0.8, 2) in on.values()
    tagged = [k for k in on if k[0] == 5000]
    assert all(on[k] == off[k] == 32.0 for k in tagged)
    # a street that the user opens for cars needs the area later
    assert {e.area for e in E.build_edges(ways, ids, lons, lats)} == {"rural", "urban"}
    assert {e.area for e in E.build_edges(ways, ids, lons, lats, urban_density=False)} == {"rural"}


def test_saudi_speed_does_not_depend_on_density(monkeypatch):
    def fail(*_):
        raise AssertionError("density is not needed")
    monkeypatch.setattr(D, "relative_density", fail)
    nodes = np.arange(1, 6)
    ways = [(9, {"highway": "primary", "maxspeed": "80"}, nodes)]
    edges = list(E.build_edges(ways, nodes, nodes * 0.001, np.zeros(5), split_at=[2, 3, 4],
                               profile="Saudi Arabia", urban_density=True))
    assert [e.values[E.FIELD_NAMES.index("car_kph")] for e in edges] == [66] * 4
    assert all(e.values[E.FIELD_NAMES.index("maxspeed_kph")] == 80 for e in edges)
