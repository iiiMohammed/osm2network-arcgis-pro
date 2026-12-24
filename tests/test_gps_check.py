"""tools/gps_check.py on a synthetic city: drives with a known speed on a known network."""
import importlib.util
import json
import os

import pytest

from osm2network import rules

ROOT = os.path.join(os.path.dirname(__file__), "..")
spec = importlib.util.spec_from_file_location("gps_check", os.path.join(ROOT, "tools", "gps_check.py"))
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

STEP = 1 / G.METERS_PER_DEG   # one metre in degrees, on the equator


def _osm(path, extra=""):
    """A 6 km primary road to the east along the equator, a node every 1 km, and a parallel road."""
    nodes = "".join('<node id="%d" lon="%.8f" lat="0"/>' % (i + 1, i * 1000 * STEP) for i in range(7))
    nodes += "".join('<node id="%d" lon="%.8f" lat="%.8f"/>' % (i + 11, i * 1000 * STEP, 500 * STEP) for i in range(7))

    def way(n, refs):
        return '<way id="%d">%s<tag k="highway" v="primary"/></way>' % (n, "".join('<nd ref="%d"/>' % r for r in refs))
    ways = way(1, range(1, 8)) + way(2, range(11, 18)) + way(3, (1, 11)) + way(4, (7, 17))
    path.write_text("<osm>%s%s%s</osm>" % (nodes, extra, ways), encoding="utf-8")
    return str(path)


def _gpx(path, positions):
    """positions: metres to the east, one per second, or None for a missing point."""
    points = "".join(
        '<trkpt lat="0" lon="%.9f"><time>2026-01-01T%02d:%02d:%02dZ</time></trkpt>' % (
            m * STEP, t // 3600, t // 60 % 60, t % 60)
        for t, m in enumerate(positions) if m is not None)
    path.write_text('<gpx xmlns="http://www.topografix.com/GPX/1/0"><trk><trkseg>%s</trkseg></trk></gpx>' % points,
                    encoding="utf-8")
    return str(path)


def _run(tmp_path, positions, extra=""):
    out = tmp_path / "out.json"
    code = G.main([_gpx(tmp_path / "a.gpx", positions), "--osm", _osm(tmp_path / "a.osm", extra), "--json", str(out)])
    return code, json.loads(out.read_text())


@pytest.mark.parametrize("factor", [1.0, 0.5])
def test_ratio_is_network_time_over_driven_time(tmp_path, factor):
    ms = rules.car_speed({"highway": "primary"}, "Saudi Arabia") / 3.6 * factor
    code, s = _run(tmp_path, [100 + ms * t for t in range(int(5700 / ms))])
    assert code == 0 and s["windows"] == 4 and s["skipped"] == 0
    assert s["profiles"]["Saudi Arabia"]["ratio"] == pytest.approx(factor, rel=0.02)
    generic = rules.car_speed({"highway": "primary"}) / rules.car_speed({"highway": "primary"}, "Saudi Arabia")
    assert s["profiles"]["Generic"]["ratio"] == pytest.approx(factor / generic, rel=0.02)


@pytest.mark.parametrize("direction, share", [(None, 1), ("forward", 1), ("backward", 0)])
def test_signal_delay_is_added_in_its_direction(tmp_path, direction, share):
    ms = 66 / 3.6
    drive = [100 + ms * t for t in range(int(1400 / ms))]   # one window, past the node at 1 km
    tag = '<tag k="traffic_signals:direction" v="%s"/>' % direction if direction else ""
    signal = '<node id="2" lon="%.8f" lat="0"><tag k="highway" v="traffic_signals"/>%s</node>' % (1000 * STEP, tag)
    plain, with_signal = _run(tmp_path, drive)[1], _run(tmp_path, drive, signal)[1]
    seconds = plain["hours"] * 3600
    for name, delay in (("Saudi Arabia", 20), ("Generic", 2)):
        added = with_signal["profiles"][name]["ratio"] - plain["profiles"][name]["ratio"]
        assert added * seconds == pytest.approx(delay * share, abs=0.1)


def test_gap_parking_and_other_roads_are_left_out(tmp_path):
    ms = 20.0
    # a gap in the middle of a 1.6 km drive leaves two parts shorter than a window
    drive = [100 + ms * t for t in range(80)]
    assert _run(tmp_path, drive[:35] + [None] * 10 + drive[45:])[0] == 1
    # standing for more than five minutes
    assert _run(tmp_path, drive[:30] + [drive[30]] * 400 + drive[30:])[1]["windows"] == 0
    # driving back and forth is not the network's route
    there = [100 + ms * t for t in range(40)]
    code, s = _run(tmp_path, there + there[::-1] + there)
    assert code == 1 and s["windows"] == 0


def test_no_turning_round_where_only_two_roads_meet(tmp_path):
    ways, ids, lons, lats = G.E.read_osm(_osm(tmp_path / "a.osm"), log=lambda *_: None)
    net = G.Network(ways, ids, lons, lats, {"Generic": []}, ["Generic"])
    assert all(j != i for i, following in enumerate(net.next) for j, _ in following)
    start, end = net.snap((500, 0), 90), net.snap((400, 0), -90)
    assert start and end and net.route(start, end, 3600) is None
