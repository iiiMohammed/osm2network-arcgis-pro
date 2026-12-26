"""Time the Merge Streets With OSM engine on a whole city, without ArcGIS.

    python tools/merge_benchmark.py riyadh.osm.pbf

The user layer is made from the OSM file itself: every street, each one moved by up to 3 m, a third of them
without a direction. 10% of the streets are then taken out of OSM, so the merge has to add them again. The run
is the same every time. It prints the seconds and a fingerprint of the whole result (network and report): a
change that only makes the merge faster keeps the fingerprint that the version before it has on the same machine.
"""
import argparse
import hashlib
import math
import os
import random
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from osm2network import edges, merge  # noqa: E402


def quiet(*_):
    pass


def layer(ways, ids, lons, lats, metres, missing):
    """(the user's streets, the ways that stay in OSM)."""
    rng, at = random.Random(1), {i: (x, y) for i, x, y in zip(ids.tolist(), lons.tolist(), lats.tolist())}
    kx, user, keep = 111320.0 * math.cos(math.radians(float(np.median(lats)))), [], []
    for way in ways:
        _, tags, refs = way
        line = [at[r] for r in refs if r in at] if tags.get("highway") in merge.CAR else []
        if len(line) > 1:
            angle, far = rng.uniform(0, 2 * math.pi), metres * rng.random()
            dx, dy = far * math.cos(angle) / kx, far * math.sin(angle) / 110574.0
            drop = {"oneway"} if rng.random() < 0.3 else set()
            user.append(([(x + dx, y + dy) for x, y in line],
                         {k: tags[k] for k in ("highway", "name", "oneway") if k in tags and k not in drop}))
            if rng.random() < missing:
                continue
        keep.append(way)
    return user, keep


def fingerprint(result):
    ways, ids, lons, lats, report = result
    got = hashlib.sha256(repr(ways).encode())
    for v in (ids, lons, lats):
        got.update(np.asarray(v).tobytes())
    with np.printoptions(precision=17, threshold=sys.maxsize):
        got.update(repr(sorted(report.items())).encode())
    return got.hexdigest()[:16]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("osm", help="an .osm.pbf file")
    p.add_argument("--metres", type=float, default=3.0, help="how far the streets are moved at most")
    p.add_argument("--missing", type=float, default=0.1, help="share of the streets taken out of OSM")
    p.add_argument("--join", default="needed", choices=("needed", "all", "none"))
    a = p.parse_args()
    ways, ids, lons, lats = edges.read_osm(a.osm, log=quiet, extra_tags=merge.WAY_TAGS)[:4]
    user, keep = layer(ways, ids, lons, lats, a.metres, a.missing)
    start = time.perf_counter()
    result = merge.merge(keep, ids, lons, lats, user, merge.Options(join=a.join), log=quiet)
    print("%d streets merged with %d OSM ways in %.0f s, %d new pieces, fingerprint %s"
          % (len(user), len(keep), time.perf_counter() - start, result[4]["new"], fingerprint(result)))


if __name__ == "__main__":
    main()
