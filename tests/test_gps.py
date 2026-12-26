"""Drives on a made-up town: what they confirm, what is proposed and what a repaired file holds."""
from datetime import datetime, timezone
import math

import pytest

from osm2network import edges as E, gps, merge, rules

K = 111320.0


def at(x, y):
    return 46.0 + x / (K * math.cos(math.radians(24.0))), 24.0 + y / 110574.0


# a main street of 1 km with a node every 100 m, a one-way street 300 m north of it, and joins at both ends
NODES = dict([(i, (100.0 * i, 0.0)) for i in range(1, 12)] + [(20 + i, (100.0 * i, 300.0)) for i in range(1, 12)])
MAIN, NORTH = list(range(1, 12)), list(range(21, 32))


def town(path, ways=(), nodes=()):
    ways = {1: (MAIN, {"highway": "secondary"}), 2: (NORTH, {"highway": "tertiary", "oneway": "yes"}),
            3: ([1, 21], {"highway": "tertiary"}), 4: ([11, 31], {"highway": "tertiary"}), **dict(ways)}
    points = {**NODES, **dict(nodes)}
    with open(path, "w", encoding="utf-8") as f:
        f.write("<osm>" + "".join("<node id='%d' lon='%.8f' lat='%.8f'/>" % ((n,) + at(*p)) for n, p in points.items()))
        for w, (refs, tags) in ways.items():
            f.write("<way id='%d'>%s%s</way>" % (w, "".join("<nd ref='%d'/>" % r for r in refs), "".join(
                "<tag k='%s' v='%s'/>" % t for t in tags.items())))
        f.write("</osm>")
    return str(path)


def drive(corners, day=0, driver=None, source=gps.OWN, ms=12.0, aside=0.0):
    """A point per second along the corners (metres)."""
    t, out = 1.79e9 + day * 86400, []
    for (x1, y1), (x2, y2) in zip(corners, corners[1:]):
        n = max(1, int(math.dist((x1, y1), (x2, y2)) / ms))
        for i in range(n):
            t += 1
            out.append((t,) + at(x1 + (x2 - x1) * i / n + aside, y1 + (y2 - y1) * i / n + aside))
    return gps.Track(source, driver, out)


quiet = {"log": lambda *_: None}


def test_drives_confirm_their_direction_and_nothing_else(tmp_path):
    streets, repairs, rep = gps.check(town(tmp_path / "a.osm"), [drive([(110, 0), (1090, 0)])], **quiet)
    assert [(s["osm_id"], s["status"], s["drives"]) for s in streets] == [(1, "confirmed", 1)]
    assert not repairs and rep["with_pct"] > 99 and rep["drives"] == 1
    assert rep["driven_km"] == pytest.approx(1.0, rel=0.01) and rep["street_km"] == pytest.approx(2.6, rel=0.01)


@pytest.mark.parametrize("days, forward, found", [((0, 1), None, True), ((0, 0), None, False), ((0, 1), 2, False),
                                                  ((3, 4), 0, True)])
def test_wrong_direction_needs_two_drives_and_no_later_one_with_it(tmp_path, days, forward, found):
    back = [(1090, 300), (110, 300)]
    tracks = [drive(back, d) for d in days]
    if forward is not None:
        tracks.append(drive(back[::-1], forward))
    path = town(tmp_path / "a.osm")
    _, repairs, _ = gps.check(path, tracks, **quiet)
    assert [(r.kind, r.osm_id, r.sure) for r in repairs] == ([(gps.REVERSE, 2, True)] if found else [])
    if found:
        out = str(tmp_path / "b.osm")
        assert gps.apply_repairs(path, out, repairs, **quiet) == {gps.REVERSE: 1}
        tags = {w[0]: w[1] for w in E.read_osm(out, **quiet)[0]}
        assert rules.oneway(tags[2]) == "TF" and rules.oneway(tags[1]) == "B"
        assert not gps.check(out, tracks[:2], **quiet)[1]


def test_a_missing_street_joins_the_network_in_the_driven_direction(tmp_path):
    path, out = town(tmp_path / "a.osm"), str(tmp_path / "b.osm")
    route = [(110, 0), (550, 0), (550, 300), (1090, 300)]
    tracks = [drive(route, d, aside=a) for d, a in ((0, 2), (1, -2))]
    _, repairs, _ = gps.check(path, tracks, **quiet)
    assert [(r.kind, r.joins, r.sure, r.drives, r.back) for r in repairs] == [(gps.STREET, 2, True, 2, 0)]
    assert all(abs(x - at(550, 0)[0]) * K < 6 for x, _ in repairs[0].coords)
    assert gps.apply_repairs(path, out, repairs, **quiet) == {gps.STREET: 1}
    ways, ids, lons, lats = E.read_osm(out, **quiet)
    new = next(w for w in ways if w[0] < 0)
    assert new[1] == {"highway": "residential", "oneway": "yes"}
    for end, way in ((new[2][0], 1), (new[2][-1], 2)):
        assert end in next(w[2] for w in ways if w[0] == way)
    edges = E.keep_largest_components(E.build_edges(ways, ids, lons, lats), **quiet)
    ix = E.FIELD_NAMES.index
    assert [e.values[ix("car_ok")] for e in edges if e.values[ix("osm_id")] < 0] == [1]


def test_a_street_driven_both_ways_is_open_both_ways(tmp_path):
    path = town(tmp_path / "a.osm", {2: (NORTH, {"highway": "tertiary"})}.items())
    route = [(110, 0), (550, 0), (550, 300), (1090, 300)]
    _, repairs, _ = gps.check(path, [drive(route, 0), drive(route[::-1], 1)], **quiet)
    assert [(r.kind, r.drives, r.back) for r in repairs] == [(gps.STREET, 1, 1)]


@pytest.mark.parametrize("extra, note", [
    ({"highway": "construction"}, "roadworks in OSM"), ({"highway": "footway"}, None)])
def test_roadworks_are_not_a_sure_street(tmp_path, extra, note):
    nodes = {50: (550, 5), 51: (550, 295)}
    path = town(tmp_path / "a.osm", {9: ([50, 51], extra)}.items(), nodes.items())
    route = [(110, 0), (550, 0), (550, 300), (1090, 300)]
    _, repairs, _ = gps.check(path, [drive(route, d) for d in (0, 1)], **quiet)
    assert [(r.note, r.sure) for r in repairs] == [(note, note is None)]


def test_a_gap_at_the_end_of_a_street_is_a_missing_link(tmp_path):
    ways, nodes = {9: ([60, 61], {"highway": "residential"})}, {60: (500, 25), 61: (500, 200)}
    path, out = town(tmp_path / "a.osm", ways.items(), nodes.items()), str(tmp_path / "b.osm")
    route = [(500, 190), (500, 0), (1090, 0)]
    _, repairs, _ = gps.check(path, [drive(route, d, ms=11.5) for d in (0, 1)], **quiet)
    assert [(r.kind, r.osm_id, r.drives, r.back) for r in repairs] == [(gps.LINK, 9, 2, 0)]
    gps.apply_repairs(path, out, repairs, **quiet)
    new = next(w for w in E.read_osm(out, **quiet)[0] if w[0] < 0)
    assert new[2] == [60, 5] and new[1]["oneway"] == "yes"


def test_a_link_beside_roadworks_is_not_sure(tmp_path):
    ways = {9: ([60, 61], {"highway": "residential"}), 8: ([62, 63], {"highway": "construction"})}
    nodes = {60: (500, 25), 61: (500, 200), 62: (520, 20), 63: (600, 40)}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    _, repairs, _ = gps.check(path, [drive([(500, 190), (500, 0), (1090, 0)], d, ms=11.5) for d in (0, 1)], **quiet)
    assert [(r.kind, r.note, r.sure) for r in repairs] == [(gps.LINK, gps.ROADWORKS, False)]


def test_a_street_that_goes_on_closed_to_cars_is_no_sure_link(tmp_path):
    ways = {9: ([60, 61], {"highway": "residential"}), 8: ([60, 5], {"highway": "residential", "access": "no"})}
    path = town(tmp_path / "a.osm", ways.items(), {60: (500, 25), 61: (500, 200)}.items())
    _, repairs, _ = gps.check(path, [drive([(500, 190), (500, 0), (1090, 0)], d, ms=11.5) for d in (0, 1)], **quiet)
    assert [(r.kind, r.note, r.sure) for r in repairs] == [(gps.LINK, gps.CLOSED, False)]


def test_a_link_along_a_closed_street_or_through_a_car_park_is_not_sure(tmp_path):
    street = {9: ([60, 61], {"highway": "residential"})}
    ring = {62: (480, 5), 63: (520, 5), 64: (520, 22), 65: (480, 22)}
    drives = [drive([(500, 190), (500, 0), (1090, 0)], d, ms=11.5) for d in (0, 1)]
    for more, nodes, note in (
            ({8: ([62, 5], {"highway": "residential", "access": "no"})}, {62: (502, 27)}, gps.SHUT),
            ({8: ([62, 5], {"railway": "tram"})}, {62: (502, 27)}, gps.RAIL),
            ({8: ([62, 63, 64, 65, 62], {"amenity": "parking"})}, ring, gps.PARK),
            ({8: ([62, 63], {"highway": "residential", "access": "no"})}, {62: (520, 60), 63: (600, 60)}, None)):
        path = town(tmp_path / "a.osm", {**street, **more}.items(), {60: (500, 25), 61: (500, 200), **nodes}.items())
        assert notes(gps.check(path, drives, **quiet)[1]) == [(gps.LINK, note)]


@pytest.mark.parametrize("oneway, note", [(None, gps.NO_GAIN), ("yes", gps.NO_GAIN), ("-1", None)])
def test_a_street_beside_one_that_is_as_short_is_not_sure(tmp_path, oneway, note):
    tags = {"highway": "residential", **({"oneway": oneway} if oneway else {})}
    path = town(tmp_path / "a.osm", {9: ([5, 25], tags)}.items())
    route = [(110, 0), (530, 0), (530, 300), (1090, 300)]
    _, repairs, _ = gps.check(path, [drive(route, d) for d in (0, 1)], **quiet)
    # 60 m more than the new street of 300 m is a gain; a new street that starts nearer gives none
    assert [(r.kind, r.note) for r in repairs] == [(gps.STREET, None)]
    route = [(500, 0), (500, 60), (525, 90), (525, 210), (500, 240), (500, 300), (1090, 300)]
    _, repairs, _ = gps.check(path, [drive(route, d, ms=11.5) for d in (0, 1)], **quiet)
    assert [r.note for r in repairs if r.kind == gps.STREET] == [note]


@pytest.mark.parametrize("ways, sure", [([1, 1, 1], False), ([1, -1], False), ([1, 1, -1], True)])
def test_a_street_with_one_end_must_be_driven_both_ways(tmp_path, ways, sure):
    route = [(110, 0), (550, 0), (550, 170)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), [drive(route[::w], d) for d, w in enumerate(ways)], **quiet)
    assert [(r.kind, r.joins, r.sure) for r in repairs] == [(gps.STREET, 1, sure)]


def test_a_bridge_over_the_end_of_a_street_is_no_link(tmp_path):
    ways = {9: ([60, 61], {"highway": "residential", "tunnel": "yes", "layer": "-1"})}
    path = town(tmp_path / "a.osm", ways.items(), {60: (500, 25), 61: (500, 200)}.items())
    assert not gps.check(path, [drive([(500, 190), (500, 0), (1090, 0)], d, ms=11.5) for d in (0, 1)], **quiet)[1]


def test_walks_and_other_areas_do_not_count(tmp_path):
    path = town(tmp_path / "a.osm")
    walk = drive([(110, 0), (550, 0), (550, 300)], ms=1.5)
    abroad = drive([(50000, 0), (52000, 0)])
    streets, repairs, rep = gps.check(path, [walk, abroad], **quiet)
    assert not streets and not repairs and rep["by_car"] == 0


def test_own_and_mapillary_drives_do_not_add_up_to_a_proposal(tmp_path):
    back = [(1090, 300), (110, 300)]
    path = town(tmp_path / "a.osm")
    one = [drive(back, 0), drive(back, 1, 7, gps.MAPILLARY)]
    assert not gps.check(path, one, **quiet)[1]
    _, repairs, _ = gps.check(path, one + [drive(back, 2, 8, gps.MAPILLARY)], **quiet)
    assert [(r.source, r.sure) for r in repairs] == [(gps.MAPILLARY, True)]
    _, repairs, _ = gps.check(path, [drive(back, d, 7, gps.MAPILLARY) for d in (0, 1)], **quiet)
    assert [(r.note, r.sure) for r in repairs] == [(gps.ONE_PERSON, False)]


def test_two_files_of_one_day_are_one_drive(tmp_path):
    back = [(1090, 300), (110, 300)]
    streets, repairs, rep = gps.check(town(tmp_path / "a.osm"), [drive(back, 0), drive(back, 0)], **quiet)
    assert rep["drives"] == 1 and not repairs and streets[0]["against"] == 1
    # two vehicles on one day are two drives
    _, repairs, _ = gps.check(str(tmp_path / "a.osm"), [drive(back, 0, n) for n in "ab"], **quiet)
    assert [(r.kind, r.drives, r.sure) for r in repairs] == [(gps.REVERSE, 2, True)]


@pytest.mark.parametrize("least", [2, 3])
def test_the_user_may_ask_for_more_drives(tmp_path, least):
    ways, nodes = {9: ([60, 61], {"highway": "residential"})}, {60: (800, 25), 61: (800, 200)}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    routes = ([(1090, 300), (110, 300)], [(110, 0), (550, 0), (550, 300), (1090, 300)], [(800, 190), (800, 0), (1090, 0)])
    # the first route must not meet drives with the street, so each route is checked alone
    for route, kind in zip(routes, (gps.REVERSE, gps.STREET, gps.LINK)):
        for days, found in ((2, least == 2), (3, True)):
            _, repairs, _ = gps.check(path, [drive(route, d, ms=11.5) for d in range(days)], least=least, **quiet)
            assert [r.kind for r in repairs] == ([kind] if found else [])


def test_read_points():
    t = datetime(2026, 1, 31, 8, 0, 2, tzinfo=timezone.utc)
    same = (t, t.replace(tzinfo=None), "2026-01-31T08:00:02Z", "2026-01-31 11:00:02+03:00", "2026:01:31 08:00:02",
            t.timestamp(), t.timestamp() * 1000, str(int(t.timestamp() * 1000)))
    assert {gps._seconds(v) for v in same} == {t.timestamp()}
    said, first = [], t.timestamp() - 1
    rows = [(t, 46.2, 24, 1, "x"), (first, 46.1, 24, 1, "x"), (t, 46.5, 24, 2, "y"), (first, 46.4, 24, 2, "y"),
            (None, 46, 24, 1, "x"), ("soon", 46, 24, 1, "x"), (t, None, None, 1, "x")]
    tracks = gps.read_points(rows, None, said.append)
    assert [(k.source, k.driver, [p[1] for p in k.points]) for k in tracks] == [
        (gps.OWN, "x", [46.1, 46.2]), (gps.OWN, "y", [46.4, 46.5])]
    assert said == ["3 track points have no usable time or place and were left out"]
    assert not gps.read_points(rows, t.timestamp(), said.append)
    with pytest.raises(ValueError, match="without a time of day"):
        gps.read_points([(datetime(2026, 1, d), 46, 24, None, None) for d in (1, 2)])
    with pytest.raises(ValueError, match="usable time"):
        gps.read_points([(None, 46, 24, None, None)])


@pytest.mark.parametrize("year, sure", [(2020, True), (2030, False)])
@pytest.mark.parametrize("kind", ["osm", "osm.pbf"])
def test_a_street_that_was_edited_since_is_not_sure(tmp_path, year, sure, kind):
    path = town(tmp_path / "a.osm")
    when = datetime(year, 1, 1, tzinfo=timezone.utc)
    if kind == "osm":
        text = (tmp_path / "a.osm").read_text().replace("<way id='2'", "<way id='2' timestamp='%d-01-01T00:00:00Z'" % year)
        (tmp_path / "a.osm").write_text(text)
    else:
        path = _pbf(path, str(tmp_path / "a.osm.pbf"), int(when.timestamp()))
    assert gps._edited(path, {2}) == {2: when.timestamp()}
    _, repairs, _ = gps.check(path, [drive([(1090, 300), (110, 300)], d) for d in (0, 1)], **quiet)
    assert [r.sure for r in repairs] == [sure]
    # a changed way keeps the time of its last edit in OSM
    out = str(tmp_path / ("b." + kind))
    gps.apply_repairs(path, out, repairs, **quiet)
    assert rules.oneway({w[0]: w[1] for w in E.read_osm(out, **quiet)[0]}[2]) == "TF"
    assert gps._edited(out, {2}) == {2: when.timestamp()}


def _pbf(source, target, seconds, extra=(), nodes=()):
    """The file as PBF, with one edit time for all ways."""
    from osm2network import osmwrite as W, pbf
    ways, ids, lons, lats = E.read_osm(source, **quiet)
    field, block, out = W._field, W._way_block(list(ways) + list(extra)), []
    for fn, _, v in pbf._fields(memoryview(block)):
        if fn == 2:
            v = b"".join(field(3, bytes(w) + field(4, field(2, seconds))) for _, _, w in pbf._fields(v))
        out.append(field(fn, v))
    with open(target, "wb") as f:
        f.write(W._blob("OSMHeader", field(4, b"OsmSchema-V0.6") + field(4, b"DenseNodes")))
        f.write(W._blob("OSMData", W._node_block(list(zip(ids.tolist(), lons.tolist(), lats.tolist())) + list(nodes))))
        f.write(W._blob("OSMData", b"".join(out)))
    return target


def test_read_gpx(tmp_path):
    f = tmp_path / "a.gpx"
    f.write_text("<gpx xmlns='http://www.topografix.com/GPX/1/1'><trk><trkseg>"
                 "<trkpt lon='46.2' lat='24'><time>2026-01-01T00:00:02.500Z</time></trkpt>"
                 "<trkpt lon='46.1' lat='24'><time>2026-01-01T00:00:01Z</time></trkpt>"
                 "<trkpt lon='46.3' lat='24'/><trkpt lon='46' lat='24'><time>2019-01-01T00:00:01Z</time></trkpt>"
                 "</trkseg></trk></gpx>", encoding="utf-8")
    said = []
    tracks = gps.read_gpx([str(f)], datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp(), said.append)
    assert [p[1] for p in tracks[0].points] == [46.1, 46.2] and said[0].startswith("1 track points")
    f.write_text("no", encoding="utf-8")
    with pytest.raises(ValueError, match="a.gpx is not a GPX file"):
        gps.read_gpx([str(f)])


def _tile(images, x, y):
    from osm2network.osmwrite import _field, _varint, _zigzag
    keys, values, body = [b"id", b"sequence_id", b"creator_id", b"captured_at"], [], b""
    for n, (lon, lat, t, who) in enumerate(images):
        tx, ty = gps._tile(lon, lat)
        shape = [9, _zigzag(round((tx - x) * 4096)), _zigzag(round((ty - y) * 4096))]
        values += [_field(5, n + 1), _field(1, b"s"), _field(5, who), _field(5, int(t * 1000))]
        tags = b"".join(_varint(v) for k in range(4) for v in (k, 4 * n + k))
        body += _field(2, _field(2, tags) + _field(3, 1) + _field(4, b"".join(_varint(v) for v in shape)))
    layer = _field(1, b"image") + body + b"".join(_field(3, k) for k in keys) + b"".join(_field(4, v) for v in values)
    return _field(3, layer + _field(5, 4096))


def test_read_mapillary():
    images = [(46.7, 24.7, 1.7e9, 5), (46.701, 24.7, 1.7e9 + 5, 5), (46.702, 24.7, 1.5e9, 5)]
    box, asked = (46.7, 24.7, 46.702, 24.7), []
    x, y = gps.tiles_of(box)[0]

    def fetch(i, j):
        asked.append((i, j))
        return _tile(images, x, y) if (i, j) == (x, y) else b""
    tracks = gps.read_mapillary(box, "secret", 1.6e9, lambda *_: None, fetch)
    assert asked == gps.tiles_of(box) and len(tracks) == 1 and tracks[0].source == gps.MAPILLARY
    assert [p[0] for p in tracks[0].points] == [1.7e9, 1.7e9 + 5]
    assert tracks[0].points[0][1:] == pytest.approx((46.7, 24.7), abs=1e-5)
    with pytest.raises(ValueError, match="smaller extent"):
        gps.read_mapillary((30, 10, 60, 40), "secret", fetch=fetch)


def test_the_token_is_not_in_an_error(monkeypatch):
    def refuse(request, timeout):
        raise gps.urllib.error.HTTPError(request.full_url, 403, "no", {}, None)
    monkeypatch.setattr(gps.urllib.request, "urlopen", refuse)
    with pytest.raises(ValueError) as e:
        gps._download(1, 2, "MLY|secret")
    assert "secret" not in str(e.value) and e.value.__cause__ is None and "HTTP 403" in str(e.value)


def test_bounds(tmp_path):
    f = tmp_path / "a.osm"
    f.write_text("<osm><bounds minlat='1' minlon='2' maxlat='3' maxlon='4'/><node id='1' lon='2' lat='1'/></osm>")
    assert gps.bounds(str(f)) == gps.area(str(f)) == (2, 1, 4, 3)
    f.write_text("<osm><node id='1' lon='2' lat='1'/><node id='2' lon='5' lat='4'/></osm>")
    assert gps.bounds(str(f)) is None and gps.area(str(f)) == (2, 1, 5, 4)


BACK = [(1090, 300), (110, 300)]


def test_a_street_cut_by_the_merge_is_turned_on_every_part(tmp_path):
    # both parts keep the id of the way, because their names differ
    path, cut = town(tmp_path / "a.osm"), str(tmp_path / "cut.osm")
    text = open(path, encoding="utf-8").read()
    head, rest = text.split("<way id='2'>")
    way, tail = rest.split("</way>", 1)
    tags = way[way.index("<tag"):]
    parts = [NORTH[:6], NORTH[5:]]
    with open(cut, "w", encoding="utf-8") as f:
        f.write(head + "".join("<way id='2'>%s%s<tag k='name' v='%s'/></way>" % (
            "".join("<nd ref='%d'/>" % r for r in refs), tags, name) for refs, name in zip(parts, "AB")) + tail)
    _, repairs, _ = gps.check(cut, [drive(BACK, d) for d in (0, 1)], **quiet)
    out = str(tmp_path / "b.osm")
    assert gps.apply_repairs(cut, out, repairs, **quiet) == {gps.REVERSE: 1}
    assert [rules.oneway(w[1]) for w in E.read_osm(out, **quiet)[0] if w[0] == 2] == ["TF", "TF"]


def test_repairs_run_as_driven_and_can_be_applied_twice(tmp_path):
    path, once, twice = town(tmp_path / "a.osm"), str(tmp_path / "b.osm"), str(tmp_path / "c.osm")
    tracks = [drive(BACK, d) for d in (0, 1)] + [drive([(110, 0), (550, 0), (550, 300), (400, 300)], d) for d in (0, 1)]
    _, repairs, _ = gps.check(path, tracks, **quiet)
    assert sorted(r.kind for r in repairs) == [gps.STREET, gps.REVERSE]
    turned = next(r for r in repairs if r.kind == gps.REVERSE)
    assert turned.coords[0][0] > turned.coords[-1][0]       # the drives go west
    said = []
    gps.apply_repairs(path, once, repairs, warn=said.append, **quiet)
    assert not said
    assert gps.apply_repairs(once, twice, repairs, warn=said.append, **quiet) == {}
    assert len(said) == 2 and "already run" in said[0] and "already in the file" in said[1]
    assert sorted(map(str, E.read_osm(once, **quiet)[0])) == sorted(map(str, E.read_osm(twice, **quiet)[0]))
    # a two-way street is never closed in one direction by a wrong id
    turned.osm_id = 1
    said.clear()
    assert gps.apply_repairs(path, str(tmp_path / "d.osm"), [turned], warn=said.append, **quiet) == {} and "not turned" in said[0]


def test_a_short_link_in_line_with_its_street_is_not_taken_for_a_street_of_the_file(tmp_path):
    ways, nodes = {9: ([60, 61], {"highway": "residential"})}, {60: (500, 5), 61: (500, 200)}
    path, out = town(tmp_path / "a.osm", ways.items(), nodes.items()), str(tmp_path / "b.osm")
    link = gps.Repair(gps.LINK, gps.OWN, [at(500, 5), at(500, 0)], osm_id=9, drives=2, back=0, joins=2)
    assert gps.apply_repairs(path, out, [link], **quiet) == {gps.LINK: 1}


@pytest.mark.parametrize("kind", ["osm", "osm.pbf"])
def test_new_ids_are_new_in_the_whole_file(tmp_path, kind):
    # a building drawn in an editor, not uploaded: its ids are negative and no street uses them
    path = town(tmp_path / "a.osm", {-1: ([-1, -2, -3, -1], {"building": "yes"})}.items(),
                {-1: (2000, 50), -2: (2020, 50), -3: (2020, 70)}.items())
    if kind == "osm.pbf":
        path = _pbf(path, str(tmp_path / "a.osm.pbf"), 1, extra=[(-1, {"building": "yes"}, [-1, -2, -3, -1])],
                    nodes=[(n,) + at(*p) for n, p in ((-1, (2000, 50)), (-2, (2020, 50)), (-3, (2020, 70)))])
    out = str(tmp_path / ("b." + kind))
    street = gps.Repair(gps.STREET, gps.OWN, [at(550, 0), at(550, 300)], drives=2, back=0, joins=2)
    assert gps.apply_repairs(path, out, [street], **quiet) == {gps.STREET: 1}
    ways = {w[0]: w for w in E._reader(out).read_ways(out, lambda t: True)}
    assert dict(ways[-1][1]) == {"building": "yes"} and list(ways[-1][2]) == [-1, -2, -3, -1]
    assert ways[-2][1]["highway"] == "residential" and "building" not in ways[-2][1]
    ids = [int(i) for block in E._reader(out).read_nodes(out) for i in block[0]]
    assert len(ids) == len(set(ids))


def test_an_end_that_was_moved_a_little_still_joins(tmp_path):
    path, said = town(tmp_path / "a.osm"), []
    for y, joined in ((4, True), (30, False)):
        out = str(tmp_path / ("b%d.osm" % y))
        street = gps.Repair(gps.STREET, gps.OWN, [at(550, y), at(550, 300)], drives=2, back=0, joins=2)
        gps.apply_repairs(path, out, [street], warn=said.append, **quiet)
        ways = {w[0]: w[2] for w in E.read_osm(out, **quiet)[0]}
        assert (ways[-1][0] in ways[1]) == joined and bool(said) == (not joined)


def test_one_drive_across_midnight_is_one_drive(tmp_path):
    path = town(tmp_path / "a.osm")
    late = 86400 - (1.79e9 % 86400) - 45
    one = drive(BACK)
    one.points = [(t + late, x, y) for t, x, y in one.points]
    assert one.points[0][0] // 86400 < one.points[-1][0] // 86400
    _, repairs, rep = gps.check(path, [one], **quiet)
    assert rep["drives"] == 1 and not repairs


def test_a_file_and_a_layer_of_the_same_drive_are_one_drive(tmp_path):
    path = town(tmp_path / "a.osm")
    _, repairs, rep = gps.check(path, [drive(BACK), drive(BACK, 0, "car 1")], **quiet)
    assert rep["drives"] == 1 and not repairs


def test_two_drives_on_two_halves_of_a_street_are_no_two_drives_on_it(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([6, 26], {"highway": "residential"})}.items())
    halves = [drive([(1090, 300), (610, 300)], 0), drive([(590, 300), (110, 300)], 1)]
    assert not gps.check(path, halves, **quiet)[1]
    assert gps.check(path, [drive(BACK, d) for d in (0, 1)], **quiet)[1]


def test_a_walk_after_the_drive_is_no_drive(tmp_path):
    path, tracks = town(tmp_path / "a.osm"), []
    for day in (0, 1):
        car, walk = drive([(110, 0), (1090, 0)] * 2, day), drive(BACK, day, ms=1.4)
        shift = car.points[-1][0] - walk.points[0][0] + 5
        walk.points = [(t + shift, x, y) for t, x, y in walk.points]
        # the walk begins where the car stands
        tracks.append(gps.Track(gps.OWN, None, car.points + walk.points))
    streets, repairs, _ = gps.check(path, tracks, **quiet)
    assert not repairs and {s["osm_id"] for s in streets} == {1}


def test_points_far_apart_prove_no_new_street(tmp_path):
    path, route = town(tmp_path / "a.osm"), [(110, 0), (550, 0), (550, 300), (1090, 300)]
    tracks = [drive(route, d) for d in (0, 1)]
    assert gps.check(path, tracks, **quiet)[1]
    for t in tracks:
        t.points = t.points[::8]        # 96 m
    assert not gps.check(path, tracks, **quiet)[1]


def test_a_street_beside_the_main_road_is_no_sure_link(tmp_path):
    ways, nodes = {9: ([60, 61], {"highway": "service"})}, {60: (700, 12), 61: (300, 12)}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    _, repairs, _ = gps.check(path, [drive([(200, 8), (690, 8), (720, 0), (1090, 0)], d) for d in range(3)], **quiet)
    assert not [r for r in repairs if r.sure]


def test_a_new_street_does_not_join_a_bridge(tmp_path):
    ways = {9: ([60, 61], {"highway": "primary", "bridge": "yes", "layer": "1"})}
    path = town(tmp_path / "a.osm", ways.items(), {60: (400, 170), 61: (700, 170)}.items())
    _, repairs, _ = gps.check(path, [drive([(110, 0), (550, 0), (550, 168)], d) for d in (0, 1)], **quiet)
    assert [(r.kind, r.joins, r.sure) for r in repairs] == [(gps.STREET, 1, False)]


def test_a_street_closed_to_cars_is_no_missing_street(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([5, 25], {"highway": "residential", "access": "no"})}.items())
    _, repairs, _ = gps.check(path, [drive([(110, 0), (500, 0), (500, 300)], d) for d in (0, 1)], **quiet)
    assert [r.note for r in repairs if r.kind == gps.STREET] == [gps.SHUT]


def test_a_diversion_beside_roadworks_does_not_turn_a_street(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([60, 61], {"highway": "construction"})}.items(),
                {60: (100, 320), 61: (1100, 320)}.items())
    _, repairs, _ = gps.check(path, [drive(BACK, d) for d in (0, 1)], **quiet)
    assert [(r.kind, r.note) for r in repairs] == [(gps.REVERSE, gps.ROADWORKS)]


def test_all_bounds_count(tmp_path):
    f = tmp_path / "a.osm"
    f.write_text("<osm><bounds minlat='1' minlon='2' maxlat='3' maxlon='4'/><bounds/>"
                 "<bounds minlat='0' minlon='3' maxlat='2' maxlon='5'/><node id='1' lat='1' lon='3'/></osm>")
    assert gps.bounds(str(f)) == (2, 0, 5, 3)


def test_a_cut_transfer_is_tried_again(monkeypatch):
    from http.client import IncompleteRead
    answers = [IncompleteRead(b"x"), b"tile"]

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            got = answers.pop(0)
            if isinstance(got, Exception):
                raise got
            return got
    monkeypatch.setattr(gps.time, "sleep", lambda _: None)
    monkeypatch.setattr(gps.urllib.request, "urlopen", lambda *a, **k: Answer())
    assert gps._download(1, 2, "secret") == b"tile"


def notes(repairs):
    return [(r.kind, r.note) for r in repairs]


ALONG = [(110, 0), (550, 0), (550, 300), (1090, 300)]
BY_THE_NEW_STREET = [drive(ALONG, d) for d in (0, 1)]


def test_a_few_metres_against_a_street_do_not_turn_it(tmp_path):
    path = town(tmp_path / "a.osm")
    out_of_a_yard = [drive([(1090, 0), (1100, 0), (1100, 300), (1000, 300)], d) for d in (0, 1)]
    halves = [drive([(1090, 300), (600, 300)], d) for d in (0, 1)] + [drive([(560, 300), (110, 300)], d) for d in (2, 3)]
    assert gps.REVERSE not in {r.kind for r in gps.check(path, out_of_a_yard, **quiet)[1]}
    assert not gps.check(path, [halves[0], halves[2]], **quiet)[1]      # nowhere two drives
    assert notes(gps.check(path, halves, **quiet)[1]) == [(gps.REVERSE, None)]


def test_drives_must_go_on_along_the_street_that_a_new_one_joins(tmp_path):
    # the new road goes on over the north street, whose name and level the file does not tell
    over = [(110, 0), (550, 0), (550, 290)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), [drive(over, d) for d in (0, 1)], **quiet)
    assert [(r.kind, r.joins, r.sure) for r in repairs] == [(gps.STREET, 1, False)]


def test_a_slow_drive_may_be_a_walk(tmp_path):
    route = [(550, 0), (550, 300)]
    slow = [gps.Track(gps.OWN, None, [*drive([(110, 0), (550, 0)], d).points,
                                     *((t + 200, x, y) for t, x, y in drive(route + [(600, 300)], d, ms=5.0).points)])
            for d in (0, 1)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), slow, **quiet)
    assert all(not r.sure for r in repairs)


def test_a_ferry_and_a_car_park_relation_are_no_streets(tmp_path):
    ferry = town(tmp_path / "a.osm", {9: ([50, 51], {"route": "ferry"})}.items(),
                 {50: (600, 0), 51: (600, 300)}.items())
    assert notes(gps.check(ferry, BY_THE_NEW_STREET, **quiet)[1]) == [(gps.STREET, gps.FERRY)]
    corners = {50: (400, 20), 51: (700, 20), 52: (700, 280), 53: (400, 280)}
    path = town(tmp_path / "b.osm", {8: ([50, 51, 52], {}), 9: ([50, 53, 52], {})}.items(), corners.items())
    text = open(path).read().replace("</osm>", "<relation id='1'><member type='way' ref='8' role='outer'/>"
                                     "<member type='way' ref='9' role='outer'/><tag k='type' v='multipolygon'/>"
                                     "<tag k='amenity' v='parking'/></relation></osm>")
    open(path, "w").write(text)
    assert notes(gps.check(path, BY_THE_NEW_STREET, **quiet)[1]) == [(gps.STREET, "inside a car park")]


def test_an_empty_vehicle_is_no_vehicle():
    points = [(1.76e9 + k, 46.0, 24.0, "a", " ") for k in range(3)]
    assert [t.driver for t in gps.read_points(points)] == [None]


def test_days_agree_when_only_some_tracks_name_the_vehicle(tmp_path):
    first, second = drive(ALONG), drive(ALONG, driver="7")
    start = 1.79e9 // 86400 * 86400 + 85500      # 23:45, and the second logger starts after midnight
    tracks = [gps.Track(gps.OWN, t.driver, [(start + dt + (p[0] - t.points[0][0]),) + p[1:] for p in t.points])
              for t, dt in ((first, 0), (second, 1200))]
    _, repairs, rep = gps.check(town(tmp_path / "a.osm"), tracks, **quiet)
    assert rep["drives"] == 1 and not repairs


def test_times_with_any_fraction(tmp_path):
    want = datetime(2026, 5, 1, 10, 0, 0, tzinfo=timezone.utc).timestamp()
    for text in ("2026-05-01T10:00:00.5Z", "2026-05-01T10:00:00.1234567Z", "2026-05-01T13:00:00.12+03:00"):
        assert 0 < gps._iso(text).timestamp() - want < 1


def applied(tmp_path, path, *repairs, said=None):
    out = str(tmp_path / "out.osm")
    (tmp_path / "out.osm").unlink(missing_ok=True)     # the result of an earlier call
    gps.apply_repairs(path, out, list(repairs), warn=(said if said is not None else []).append, **quiet)
    return {w[0]: w for w in E.read_osm(out, **quiet)[0]}


def street(*corners, drives=2, back=0):
    return gps.Repair(gps.STREET, gps.OWN, [at(*c) for c in corners], drives=drives, back=back)


def test_a_new_street_shares_nodes_with_the_streets_it_crosses(tmp_path):
    ways = {9: ([50, 51], {"highway": "residential"}), 8: ([52, 53], {"highway": "primary", "bridge": "yes", "layer": "1"})}
    nodes = {50: (300, 100), 51: (800, 100), 52: (300, 200), 53: (800, 200)}
    got = applied(tmp_path, town(tmp_path / "a.osm", ways.items(), nodes.items()), street((550, 0), (550, 300)))
    new = got[-1][2]
    assert len(new) == 3 and new[1] in got[9][2] and len(got[9][2]) == 3 and got[8][2] == [52, 53]


def test_a_new_street_joins_only_streets_for_cars_on_the_ground(tmp_path):
    ways = {9: ([50, 51], {"highway": "residential", "motor_vehicle": "no"}), 8: ([52, 53], {"highway": "motorway"})}
    nodes = {50: (300, 100), 51: (800, 100), 52: (300, 200), 53: (800, 200)}
    said = []
    got = applied(tmp_path, town(tmp_path / "a.osm", ways.items(), nodes.items()), street((550, 100), (550, 200)), said=said)
    assert got[9][2] == [50, 51] and got[8][2] == [52, 53] and "2 ends of new streets" in said[0]


def test_a_file_without_streets_for_cars_is_refused(tmp_path):
    path = tmp_path / "a.osm"
    path.write_text("<osm><node id='1' lon='46' lat='24'/><node id='2' lon='46.01' lat='24'/><way id='1'><nd ref='1'/>"
                    "<nd ref='2'/><tag k='highway' v='footway'/></way></osm>")
    with pytest.raises(ValueError, match="no street"):
        applied(tmp_path, str(path), street((0, 0), (100, 0)))


def test_a_street_without_a_length_is_left_out(tmp_path):
    said = []
    assert not [w for w in applied(tmp_path, town(tmp_path / "a.osm"), street((550, 50), (550, 50.05)), said=said) if w < 0]
    assert "too short" in said[0]


def test_a_turned_street_turns_its_bicycle_direction_and_all_its_parts(tmp_path):
    tags = {"highway": "tertiary", "oneway": "yes", "oneway:bicycle": "yes"}
    path = town(tmp_path / "a.osm", {2: (NORTH, tags)}.items())
    r = gps.Repair(gps.REVERSE, gps.OWN, [at(500, 300), at(400, 300)], osm_id=2)
    assert applied(tmp_path, path, r)[2][1] == {**tags, "oneway": "-1", "oneway:bicycle": "-1"}
    ways, ids, lons, lats = E.read_osm(path, **quiet)
    plane = gps._Plane(lons, lats)
    cut = [(2, tags, NORTH[:6]), (2, tags, NORTH[5:])]

    def place(refs):
        return plane.xy([at(*NODES[n]) for n in refs])
    assert gps._turned([r], cut, place, plane) == ({0, 1}, set())


@pytest.mark.parametrize("first, second, turned", [((60, 0), (0, 0), True), ((0, 0), (60, 0), False)])
def test_a_ring_is_turned_by_the_side_that_was_driven(first, second, turned):
    # the line runs over the node where the way begins and ends
    corners = {1: (30, 0), 2: (60, 0), 3: (60, 60), 4: (0, 60), 5: (0, 0)}
    plane = gps._Plane([at(0, 0)[0]], [at(0, 0)[1]])
    r = gps.Repair(gps.REVERSE, gps.OWN, [at(*first), at(*second)], osm_id=2)
    ways = [(2, {"highway": "residential", "oneway": "yes"}, [1, 2, 3, 4, 5, 1])]
    got = gps._turned([r], ways, lambda refs: plane.xy([at(*corners[n]) for n in refs]), plane)
    assert got == ({0} if turned else set(), set())


def test_layer_zero_is_the_ground(tmp_path):
    ways = {1: (MAIN, {"highway": "secondary", "layer": "0", "bridge": "no"})}
    _, repairs, _ = gps.check(town(tmp_path / "a.osm", ways.items()), BY_THE_NEW_STREET, **quiet)
    assert [(r.kind, r.joins, r.sure) for r in repairs] == [(gps.STREET, 2, True)]


def test_a_link_that_saves_next_to_nothing_is_not_sure(tmp_path):
    ways = {9: ([5, 60, 61, 62], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), {60: (500, 30), 61: (540, 30), 62: (540, 18)}.items())
    tracks = [drive([(500, 0), (500, 30), (540, 30), (540, 0), (1090, 0)], d, ms=11.5) for d in (0, 1)]
    _, repairs, _ = gps.check(path, tracks, **quiet)
    assert all(r.note for r in repairs)


FACING = {9: ([5, 60], {"highway": "residential"}), 8: ([61, 25], {"highway": "residential"})}
FACING_NODES = {60: (500, 135), 61: (500, 165)}
ACROSS = [(110, 0), (500, 0), (500, 300), (1090, 300)]


def test_one_gap_between_two_street_ends_is_one_link(tmp_path):
    path = town(tmp_path / "a.osm", FACING.items(), FACING_NODES.items())
    _, repairs, _ = gps.check(path, [drive(ACROSS, d) for d in (0, 1)], **quiet)
    assert [(r.kind, r.sure, r.drives) for r in repairs] == [(gps.LINK, True, 2)]
    assert applied(tmp_path, path, *repairs)[-1][2] == [60, 61]


@pytest.mark.parametrize("tags, note", [({"route": "ferry"}, gps.FERRY), ({"railway": "rail"}, gps.RAIL)])
def test_a_ferry_or_a_railway_in_the_gap_is_no_sure_link(tmp_path, tags, note):
    refs, nodes = ([60, 61], {}) if "route" in tags else ([62, 63], {62: (400, 150), 63: (600, 150)})
    path = town(tmp_path / "a.osm", {**FACING, 7: (refs, tags)}.items(), {**FACING_NODES, **nodes}.items())
    assert notes(gps.check(path, [drive(ACROSS, d) for d in (0, 1)], **quiet)[1]) == [(gps.LINK, note)]


def test_a_gap_that_was_walked_is_no_sure_link(tmp_path):
    path = town(tmp_path / "a.osm", FACING.items(), FACING_NODES.items())
    tracks = []
    for d in (0, 1):
        ride, walk = drive(ACROSS[:2] + [(500, 125)], d).points, drive([(500, 125), (500, 250)], d, ms=1.5).points
        tracks.append(gps.Track(gps.OWN, None, ride + [(t - walk[0][0] + ride[-1][0] + 1, x, y) for t, x, y in walk]))
    assert not [r for r in gps.check(path, tracks, **quiet)[1] if r.sure]


def test_a_link_does_not_end_in_the_middle_of_a_bridge(tmp_path):
    up = {"bridge": "yes", "layer": "1"}
    ways = {9: ([50, 51], {"highway": "tertiary", **up}), 8: ([52, 53], {"highway": "tertiary", **up})}
    nodes = {50: (300, 150), 51: (800, 150), 52: (550, 400), 53: (550, 175)}
    route = [(550, 390), (550, 150), (790, 150)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm", ways.items(), nodes.items()), [drive(route, d) for d in (0, 1)], **quiet)
    assert not [r for r in repairs if r.kind == gps.LINK]


@pytest.mark.parametrize("tag, value", [("oneway:bus", "no"), ("oneway:conditional", "-1 @ (Mo-Fr 06:00-10:00)"),
                                        ("busway", "opposite_lane"), ("lanes:psv:backward", "1"), ("psv", "opposite_lane"),
                                        ("bus:lanes:backward", "designated"), ("vehicle:forward", "no")])
def test_a_street_that_some_may_use_against_its_direction_is_not_sure(tmp_path, tag, value):
    path = town(tmp_path / "a.osm", {2: (NORTH, {"highway": "tertiary", "oneway": "yes", tag: value})}.items())
    back = [(1090, 300), (110, 300)]
    assert notes(gps.check(path, [drive(back, d) for d in (0, 1)], **quiet)[1]) == [(gps.REVERSE, gps.OTHERS)]


def test_a_fast_bicycle_proves_nothing(tmp_path):
    rides = [drive(route, d, ms=8.0) for route in ([(1090, 300), (110, 300)], ALONG) for d in (0, 1)]
    path = town(tmp_path / "a.osm")
    for tracks in (rides[:2], rides[2:]):
        assert notes(gps.check(path, tracks, **quiet)[1])[0][1] == gps.SLOW


@pytest.mark.parametrize("tags", [{"railway": "tram"}, {"highway": "bus_guideway"}])
def test_rails_are_no_street(tmp_path, tags):
    path = town(tmp_path / "a.osm", {9: ([50, 51], tags)}.items(), {50: (550, 0), 51: (550, 300)}.items())
    assert notes(gps.check(path, BY_THE_NEW_STREET, **quiet)[1]) == [(gps.STREET, gps.RAIL)]


@pytest.mark.parametrize("highway, note", [("primary", gps.CROSSES), ("residential", None)])
def test_a_street_across_a_main_road_may_be_a_flyover(tmp_path, highway, note):
    path = town(tmp_path / "a.osm", {9: ([50, 51], {"highway": highway})}.items(), {50: (300, 150), 51: (800, 150)}.items())
    assert notes(gps.check(path, BY_THE_NEW_STREET, **quiet)[1]) == [(gps.STREET, note)]


def test_the_old_line_of_a_street_that_was_moved_is_not_sure(tmp_path):
    ways = {9: ([5, 50, 51, 25], {"highway": "tertiary", "oneway": "-1"})}
    path = town(tmp_path / "a.osm", ways.items(), {50: (505, 30), 51: (505, 270)}.items())
    text = open(path).read()
    tracks = [drive([(110, 0), (550, 0), (550, 300), (1090, 300)], d) for d in (0, 1)]
    assert notes(gps.check(path, tracks, **quiet)[1]) == [(gps.STREET, None)]
    open(path, "w").write(text.replace("<way id='9'>", "<way id='9' timestamp='2030-01-01T00:00:00Z'>"))
    assert notes(gps.check(path, tracks, **quiet)[1]) == [(gps.STREET, gps.EDITED_BESIDE)]


def test_new_streets_join_each_other(tmp_path):
    path = town(tmp_path / "a.osm")
    one, other = street((400, 0), (400, 300)), street((300, 150), (600, 150))
    said = []
    got = applied(tmp_path, path, one, other, street((600, 153), (600, 300)), street((400, 300), (400, 0)), said=said)
    assert len(got[-1][2]) == 3 and got[-1][2][1] == got[-2][2][1]           # a junction where they cross
    assert got[-3][2][0] == got[-2][2][-1]                                  # and where one begins at the end of the other
    assert said == ["1 missing streets and links are already in the file",
                    "1 ends of new streets meet no street within 10 m on the ground. Cars reach a new street only through "
                    "an end that meets one"]
    ways, ids, lons, lats = E.read_osm(str(tmp_path / "out.osm"), **quiet)
    assert {r for w in ways for r in w[2]} <= set(ids.tolist())


def test_two_repairs_at_one_place_share_the_junction(tmp_path):
    got = applied(tmp_path, town(tmp_path / "a.osm"), street((550, 0), (550, 100)), street((551, 0), (551, -100)))
    assert got[-1][2][0] == got[-2][2][0] and len(got[1][2]) == len(MAIN) + 1


def test_the_whole_world_is_refused_at_once():
    with pytest.raises(ValueError, match="smaller extent"):
        gps.read_mapillary((-179, -85, 179, 85), "x", fetch=None, log=quiet["log"])


def test_a_repaired_file_is_not_merged_again(tmp_path):
    applied(tmp_path, town(tmp_path / "a.osm"), street((550, 0), (550, 300)))
    with pytest.raises(ValueError, match="Merge into the original"):
        merge.merge_file(str(tmp_path / "out.osm"), str(tmp_path / "m.osm"),
                         [([at(700, 0), at(700, 300)], {"highway": "residential"})], **quiet)


@pytest.mark.parametrize("north, off, note", [
    (0, "tertiary", None), (7, "tertiary", gps.CARRIAGEWAY), (0, "primary", gps.CARRIAGEWAY)])
def test_drives_on_a_carriageway_that_osm_lacks_do_not_turn_the_other(tmp_path, north, off, note):
    path = town(tmp_path / "a.osm", {2: (NORTH, {"highway": off, "oneway": "yes"})}.items())
    tracks = [drive([(1090, 300 + north), (110, 300 + north)], d) for d in (0, 1)]
    assert notes(gps.check(path, tracks, **quiet)[1]) == [(gps.REVERSE, note)]


def test_a_carriageway_for_buses_beside_the_street_is_named(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([50, 51], {"highway": "busway"})}.items(), {50: (1100, 302), 51: (100, 302)}.items())
    tracks = [drive([(1090, 302), (110, 302)], d) for d in (0, 1)]
    assert notes(gps.check(path, tracks, **quiet)[1]) == [(gps.REVERSE, gps.SHUT)]


@pytest.mark.parametrize("tags", [{"highway": "trunk"}, {"highway": "motorway"}, {"railway": "rail"}])
def test_a_street_across_a_railway_or_motorway_may_be_a_bridge(tmp_path, tags):
    path = town(tmp_path / "a.osm", {9: ([50, 51], tags)}.items(), {50: (300, 150), 51: (800, 150)}.items())
    assert notes(gps.check(path, BY_THE_NEW_STREET, **quiet)[1]) == [(gps.STREET, gps.CROSSES)]


def test_a_new_street_joins_both_carriageways_near_its_end(tmp_path):
    ways = {9: ([50, 51], {"highway": "tertiary", "oneway": "yes"}), 8: ([52, 53], {"highway": "tertiary", "oneway": "-1"})}
    nodes = {50: (300, 150), 51: (800, 150), 52: (300, 158), 53: (800, 158)}
    got = applied(tmp_path, town(tmp_path / "a.osm", ways.items(), nodes.items()), street((550, 0), (550, 159)))
    assert got[-1][2][-1] in got[8][2] and got[-1][2][-2] in got[9][2]


def test_a_repair_that_is_left_out_leaves_no_trace(tmp_path):
    path, said = town(tmp_path / "a.osm"), []
    got = applied(tmp_path, path, street((550, 0), (550, 7)), said=said)
    assert got[1][2] == MAIN and "too short" in said[0]


def test_streets_that_only_touch_are_joined(tmp_path):
    ways = {9: ([50, 51], {"highway": "residential"}), 8: ([52, 53], {"highway": "residential"})}
    nodes = {50: (549.5, 100), 51: (300, 100), 52: (550, 200), 53: (800, 230)}
    got = applied(tmp_path, town(tmp_path / "a.osm", ways.items(), nodes.items()),
                  street((550, 0), (550, 200), (560, 300)))       # a side street that ends on it, a bend on a street's end
    assert 50 in got[-1][2] and 52 in got[-1][2] and len(set(got[-1][2])) == len(got[-1][2]) == 4


def test_two_new_streets_at_one_junction_have_no_piece_without_length(tmp_path):
    ways = {9: ([50, 51], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), {50: (550, 150), 51: (800, 150)}.items())
    got = applied(tmp_path, path, street((550, 0), (550, 150), (560, 300), back=1),
                  street((300, 150), (550, 150), back=1))
    assert got[-2][2][-1] == 50 and 50 in got[-1][2]
    ways, ids, lons, lats = E.read_osm(str(tmp_path / "out.osm"), **quiet)
    edges = list(E.build_edges(ways, ids, lons, lats))
    ends = [e.ends for e in edges]
    assert all(e.values[E.FIELD_NAMES.index("car_ok")] for e in E.keep_largest_components(edges, **quiet))
    assert sum(50 in e for e in ends) == 4


def test_a_moved_end_does_not_add_the_street_twice(tmp_path):
    path, twice, said = town(tmp_path / "a.osm"), str(tmp_path / "c.osm"), []
    moved = street((550, 8), (550, 292))
    applied(tmp_path, path, moved)
    assert gps.apply_repairs(str(tmp_path / "out.osm"), twice, [moved], warn=said.append, **quiet) == {}
    assert said == ["1 missing streets and links are already in the file"]


def test_a_page_in_place_of_a_tile_is_named():
    with pytest.raises(ValueError, match="tile that cannot be read"):
        gps.read_mapillary((46, 24, 46.001, 24.001), "x", log=quiet["log"], fetch=lambda x, y: b"<!DOCTYPE html><html>")


@pytest.mark.parametrize("turning", [1, 3])
def test_a_drive_into_a_dead_end_and_back_is_one_street(tmp_path, turning):
    into = [(110, 0), (550, 0), (550, 200)]
    round_trip = into + [(558, 200), (558, 3), (558, 0), (1090, 0)]
    tracks = [drive(round_trip, d) for d in range(turning)] + [
        drive(route, d) for d in (3, 4) for route in (into, into[::-1])]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), tracks, **quiet)
    plane = gps._Plane([at(0, 0)[0]], [at(0, 0)[1]])
    assert [r.kind for r in repairs] == [gps.STREET]
    assert 180 < gps._length(plane.xy(repairs[0].coords)) < 225


def test_a_street_beside_the_missing_piece_gets_no_sure_link(tmp_path):
    ways = {9: ([50, 51], {"highway": "tertiary"}), 8: ([52, 53], {"highway": "tertiary"}), 7: ([54, 55], {"highway": "service"})}
    nodes = {50: (100, 150), 51: (400, 150), 52: (600, 150), 53: (1100, 150), 54: (390, 166), 55: (610, 166)}
    tracks = [drive([(110, 150), (1090, 150)], d, aside=0) for d in range(5)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm", ways.items(), nodes.items()), tracks, **quiet)
    assert not [r for r in repairs if r.kind == gps.LINK and r.sure]


def test_a_link_across_a_main_road_may_be_an_underpass(tmp_path):
    ways = {**FACING, 7: ([62, 63], {"highway": "primary"})}
    path = town(tmp_path / "a.osm", ways.items(), {**FACING_NODES, 62: (300, 150), 63: (700, 150)}.items())
    assert notes(gps.check(path, [drive(ACROSS, d) for d in (0, 1)], **quiet)[1]) == [(gps.LINK, gps.CROSSES_STREET)]


def test_a_gap_of_half_a_metre_is_closed(tmp_path):
    ways, nodes = {9: ([60, 61], {"highway": "residential"})}, {60: (500, 0.5), 61: (500, 200)}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    _, repairs, _ = gps.check(path, [drive([(500, 190), (500, 0), (1090, 0)], d, ms=11.5) for d in (0, 1)], **quiet)
    assert notes(repairs) == [(gps.LINK, None)] and applied(tmp_path, path, *repairs)[-1][2] == [60, 5]


def test_an_empty_track_says_nothing(tmp_path):
    assert gps.check(town(tmp_path / "a.osm"), [gps.Track(gps.OWN, None, [])], **quiet)[:2] == ([], [])


def test_a_direction_that_was_driven_on_a_part_does_not_open_the_whole_street(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([50, 51], {"highway": "residential"})}.items(), {50: (550, 180), 51: (900, 180)}.items())
    north = [drive(ALONG, d) for d in (0, 1)]
    south = [drive([(890, 180), (550, 180), (550, 0), (110, 0)], d) for d in (2, 3)]
    _, repairs, _ = gps.check(path, north + south, **quiet)
    assert [(r.kind, r.drives, r.back, r.sure) for r in repairs] == [(gps.STREET, 2, 0, True)]


def test_mapillary_beside_the_street_does_not_hide_own_drives(tmp_path):
    back = [(1090, 300), (110, 300)]
    beside = [drive([(1090, 312), (110, 312)], d, driver=d, source=gps.MAPILLARY, ms=4 * 3.0) for d in range(5)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), [drive(back, d) for d in (0, 1)] + beside, **quiet)
    assert [(r.source, r.sure) for r in repairs if r.kind == gps.REVERSE] == [(gps.OWN, True)]


def test_a_line_with_points_close_together_still_turns_its_street(tmp_path):
    r = gps.Repair(gps.REVERSE, gps.OWN, [at(500, 300), at(500, 300), at(499.95, 300), at(300, 300)], osm_id=2)
    assert rules.oneway(applied(tmp_path, town(tmp_path / "a.osm"), r)[2][1]) == "TF"


def test_a_direction_needs_as_many_drives_as_the_repair(tmp_path):
    path = town(tmp_path / "a.osm")
    north, south = [drive(ALONG, d) for d in range(3)], [drive(ALONG[::-1], d) for d in (3, 4, 5)]

    def new(tracks):
        found = [r for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.STREET]
        return [(max(r.drives, r.back), min(r.drives, r.back), r.sure) for r in found]
    assert new(north + south[:1]) == [(3, 0, True)]
    assert new(north + south[:2]) == [(3, 2, True)]
    assert new(north[:1] + south[:1]) == [(1, 1, False)]


def test_the_one_way_end_of_a_long_street_is_not_opened(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([50, 51], {"highway": "residential"})}.items(), {50: (550, 260), 51: (900, 260)}.items())
    north = [drive(ALONG, d) for d in (0, 1)]
    south = [drive([(890, 260), (550, 260), (550, 0), (110, 0)], d) for d in (2, 3)]
    _, repairs, _ = gps.check(path, north + south, **quiet)
    assert all(not r.back for r in repairs if r.kind == gps.STREET)


def test_a_drive_past_the_edge_of_the_extract_is_not_sure(tmp_path):
    out = [(110, 300), (1000, 300), (2500, 300)]
    tracks = [drive(way, d) for d in range(3) for way in (out, out[::-1])]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), tracks, **quiet)
    assert not [r for r in repairs if r.kind == gps.STREET and r.sure]


def test_a_bicycle_ride_in_a_recording_with_car_trips_is_not_a_drive(tmp_path):
    back = [(1090, 300), (110, 300)]
    mixed = [gps.Track(gps.OWN, None, drive(ALONG[:1] + [(1090, 0)], d).points + [
        (t + 7200, x, y) for t, x, y in drive(back, d, ms=5.0).points]) for d in (0, 1)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), mixed, **quiet)
    assert not [r for r in repairs if r.kind == gps.REVERSE]


def test_the_time_parked_is_not_time_on_foot():
    t = [2.0 * k + (1500 if k > 4 else 0) for k in range(10)]
    pieces = [(k, k + 1, 1 if k < 5 else 2) for k in range(9) if k != 4]
    assert gps._without_walks(pieces, [5.0] * 8, t)[0] == pieces


def test_two_missing_streets_that_cross_are_both_sure(tmp_path):
    nodes = {60: (300, 400), 61: (300, 100), 62: (800, 400), 63: (800, 100), 64: (550, 500), 65: (100, 500), 66: (100, 400)}
    ways = {9: ([3, 61, 60, 66], {"highway": "residential"}), 8: ([8, 63, 62], {"highway": "residential"}),
            7: ([64, 65, 66], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    east = [drive([(300, 110), (300, 200), (800, 200), (800, 390)], d) for d in (0, 1)]
    north = [drive([(110, 0), (550, 0), (550, 500), (110, 500)], d) for d in (2, 3)]
    _, repairs, _ = gps.check(path, east + north, **quiet)
    assert sorted((r.kind, r.drives, r.note) for r in repairs) == [(gps.STREET, 2, None)] * len(repairs) and len(repairs) >= 2


def test_every_part_of_a_direction_needs_enough_drives(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([50, 51], {"highway": "residential"})}.items(), {50: (550, 200), 51: (900, 200)}.items())
    north = [drive(ALONG, 0), drive([(110, 0), (550, 0), (550, 200), (890, 200)], 1)]
    south = [drive(ALONG[::-1], d) for d in (2, 3)]
    _, repairs, _ = gps.check(path, north + south, **quiet)
    new, = [r for r in repairs if r.kind == gps.STREET]
    assert (new.drives, new.back, new.sure) == (2, 0, True) and new.coords[0][1] > new.coords[-1][1]


def test_a_dead_end_driven_both_ways_is_open_both_ways(tmp_path):
    into = [drive([(110, 0), (550, 0), (550, 170)], d) for d in (0, 1, 2)]
    out = [drive([(550, 100), (550, 0), (110, 0)], d) for d in (3, 4)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), into + out, **quiet)
    assert [(r.kind, r.joins, r.drives, r.back) for r in repairs] == [(gps.STREET, 1, 3, 2)]


def test_a_street_between_two_long_straight_roads_is_not_past_the_edge(tmp_path):
    nodes = {70: (-3000, 900), 71: (3000, 900), 72: (-3000, 1600), 73: (3000, 1600)}
    ways = {9: ([70, 71], {"highway": "tertiary"}), 8: ([72, 73], {"highway": "tertiary"})}
    path = tmp_path / "a.osm"
    route = [(-1900, 900), (-1500, 900), (-1500, 1600), (-1100, 1600)]
    _, repairs, _ = gps.check(town(path, ways.items(), nodes.items()), [drive(route, d) for d in (0, 1)], **quiet)
    assert [(r.kind, r.note) for r in repairs] == [(gps.STREET, None)]


def test_speeds_are_right_far_north_of_the_middle_of_the_file(tmp_path):
    path = town(tmp_path / "a.osm", {9: ([90, 91], {"highway": "residential"})}.items(),
                {90 + i: (x, 5.2e6) for i, x in enumerate((0, 300))}.items())
    net = gps._Streets(path, [gps.Track(gps.OWN, None, [(0, 46.0, 70.5), (1, 46.001, 70.5)])], **quiet)
    x = net.plane.xy([(46.0, 70.5), (46.001, 70.5)])
    assert x[1][0] - x[0][0] == pytest.approx(111.32 * math.cos(math.radians(70.5)), rel=0.01)


@pytest.mark.parametrize("gap", [12, 2])
def test_a_dead_end_behind_a_barrier_is_not_joined_to_the_street_that_was_passed_before(tmp_path, gap):
    route = [(110, 300), (900, 300), (900, 0), (550, 0), (550, 300 - gap), (549, 300 - gap), (549, 0), (110, 0)]
    ways = {9: ([9, 29], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items())
    _, repairs, _ = gps.check(path, [drive(route, d) for d in (0, 1, 2)], **quiet)
    assert [(r.kind, r.joins, r.sure) for r in repairs] == [(gps.STREET, 1, True)]
    ways = applied(tmp_path, path, *repairs).values()
    made, = [set(w[2]) for w in ways if w[0] < 0]
    assert len(made.intersection(*[{n for w in ways if w[0] > 0 for n in w[2]}])) == 1


def test_the_one_way_part_of_a_street_with_one_end_is_not_sure(tmp_path):
    down = [drive([(110, 0), (550, 0), (550, 190)], d) for d in (0, 1)]
    back = [drive([(550, 110), (550, 0), (110, 0)], 2)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), down + back, **quiet)
    assert [(r.kind, r.joins, r.sure) for r in repairs] == [(gps.STREET, 1, False)]


@pytest.mark.parametrize("turn", [1, -1])
def test_a_street_that_helps_in_one_direction_only_is_sure(tmp_path, turn):
    path = town(tmp_path / "a.osm", {9: ([5, 25], {"highway": "residential", "oneway": "yes"})}.items())
    route = [(500, 0), (500, 60), (525, 90), (525, 210), (500, 240), (500, 300), (1090, 300)]
    back = [(110, 300), (500, 300), (500, 240), (525, 210), (525, 90), (500, 60), (500, 0), (1090, 0)]
    tracks = [drive(route, d, ms=11.5) for d in (0, 1)] + [drive(back, d, ms=11.5) for d in (2, 3)]
    _, repairs, _ = gps.check(path, tracks[::turn], **quiet)
    assert [(r.drives + r.back, r.note) for r in repairs if r.kind == gps.STREET] == [(4, None)]


def test_repairs_far_north_of_the_middle_of_the_file_join_up_to_ten_metres(tmp_path):
    k = 111320.0 * math.cos(math.radians(70.5))
    nodes = {90: (46.0, 70.5), 91: (46.0, 70.51), 92: (46.02, 70.5), 93: (46.02, 70.51)}
    path = tmp_path / "a.osm"
    town(path, {9: ([90, 91], {"highway": "residential"}), 8: ([92, 93], {"highway": "residential"})}.items(),
         {n: ((x - 46.0) * K * math.cos(math.radians(24.0)), (y - 24.0) * 110574.0) for n, (x, y) in nodes.items()}.items())
    told = []
    r = gps.Repair(gps.STREET, gps.OWN, [(46.0 + 9 / k, 70.505), (46.02 - 9 / k, 70.505)], drives=2, back=2)
    gps.apply_repairs(str(path), str(tmp_path / "b.osm"), [r], log=lambda *_: None, warn=told.append)
    assert not told


@pytest.mark.parametrize("aside, note", [(0.0, None), (5.0, gps.CARRIAGEWAY)])
def test_the_side_of_a_drive_is_right_on_a_long_straight_street(tmp_path, aside, note):
    path = town(tmp_path / "a.osm", {9: ([50, 51], {"highway": "tertiary", "oneway": "yes"})}.items(),
                {50: (100, 900), 51: (1100, 900)}.items())
    wave = [(1090 - 12.5 * k, 900 + aside + (0.7 * (k % 3) - 0.7)) for k in range(78)]
    tracks = [gps.Track(gps.OWN, None, [(1.79e9 + d * 86400 + k, *at(*p)) for k, p in enumerate(wave)]) for d in (0, 1)]
    _, repairs, _ = gps.check(path, tracks, **quiet)
    assert [(r.osm_id, r.note) for r in repairs if r.kind == gps.REVERSE] == [(9, note)]


@pytest.mark.parametrize("way", [8, 9])
def test_a_link_to_a_street_edited_since_the_drives_is_not_sure(tmp_path, way):
    nodes = {60: (500, 25), 61: (500, 140), 62: (500, 165), 63: (500, 280)}
    ways = {9: ([5, 60, 61], {"highway": "residential"}), 8: ([62, 63, 25], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    tracks = [drive([(110, 0), (500, 0), (500, 300), (1090, 300)], d) for d in (0, 1)]
    links = [r for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.LINK]
    assert [r.sure for r in links] == [True]
    text = open(path).read().replace("<way id='%d'" % way, "<way id='%d' timestamp='2030-01-01T00:00:00Z'" % way)
    open(path, "w").write(text)
    links = [r for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.LINK]
    assert [r.sure for r in links] == [False]


def test_a_link_ends_at_the_junction_of_an_elevated_street(tmp_path):
    high = {"highway": "residential", "layer": "1"}
    nodes = {60: (300, 100), 61: (500, 100), 62: (700, 100), 63: (500, 125), 64: (500, 250), 65: (480, 60)}
    ways = {9: ([60, 61, 62], high), 8: ([63, 64], high), 7: ([61, 65], {"highway": "footway"}),
            6: ([3, 60], {"highway": "residential"}), 5: ([7, 62], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    said = []
    r = gps.Repair(gps.LINK, gps.OWN, [at(500, 125), at(500, 100)], drives=2, back=2)
    made, = [w[2] for w in applied(tmp_path, path, r, said=said).values() if w[0] < 0]
    assert set(made) == {63, 61} and not said


@pytest.mark.parametrize("tags", [{"bridge": "yes", "layer": "1"}, {"layer": "-1"}, {}])
def test_a_link_over_or_under_another_street_is_not_sure(tmp_path, tags):
    high = {"highway": "tertiary", **tags}
    nodes = {60: (400, 150), 61: (585, 150), 62: (615, 150), 63: (800, 150), 64: (600, 30), 65: (600, 270)}
    ways = {9: ([60, 61], high), 8: ([62, 63], high), 7: ([6, 64, 65, 26], {"highway": "residential"}),
            6: ([4, 60], {"highway": "residential"}), 5: ([8, 63], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    tracks = [drive([(110, 0), (400, 0), (400, 150), (800, 150), (800, 0), (1090, 0)], d) for d in (0, 1, 2)]
    links = [r for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.LINK]
    assert [(r.sure, r.note) for r in links] == [(False, gps.CROSSES_STREET)]


GAP = {60: (500, 25), 61: (500, 140), 62: (500, 165)}


def links_of(path, tracks):
    return [(r.drives, r.back, r.note) for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.LINK]


def test_a_link_beside_the_end_of_a_bridge_is_not_sure(tmp_path):
    high = {"highway": "residential", "bridge": "yes", "layer": "1"}
    nodes = {**GAP, 63: (500, 280), 64: (300, 138), 65: (700, 138), 66: (500, 0.5)}
    ways = {9: ([4, 70, 61], high), 8: ([62, 63], high), 7: ([64, 65], {"highway": "residential"}),
            6: ([63, 25], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), {**nodes, 70: (500, 40)}.items())
    tracks = [drive([(400, 0), (500, 40), (500, 300), (1090, 300)], d) for d in (0, 1)]
    assert links_of(path, tracks) == [(2, 0, gps.CROSSES_STREET)]


def test_a_street_past_a_tunnel_portal_is_not_sure(tmp_path):
    nodes = {60: (300, 150), 61: (548, 150), 62: (800, 150)}
    ways = {9: ([3, 60, 61], {"highway": "residential"}),
            8: ([61, 62], {"highway": "residential", "tunnel": "yes", "layer": "-1"}),
            7: ([62, 8], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    assert [r.note for r in gps.check(path, BY_THE_NEW_STREET, **quiet)[1] if r.kind == gps.STREET] == [gps.PORTAL]


def test_a_building_site_is_no_roadworks(tmp_path):
    nodes = {60: (560, 100), 61: (560, 200)}
    for tags, note in (({"building": "construction", "construction": "apartments"}, None),
                       ({"highway": "construction", "construction": "residential"}, gps.ROADWORKS)):
        path = town(tmp_path / "a.osm", {9: ([60, 61], tags)}.items(), nodes.items())
        assert [r.note for r in gps.check(path, BY_THE_NEW_STREET, **quiet)[1] if r.kind == gps.STREET] == [note]


def test_drives_that_turn_different_ways_after_a_gap_support_one_link(tmp_path):
    path = town(tmp_path / "a.osm", {2: (NORTH, {"highway": "tertiary"}), 9: ([5, 60, 61], {"highway": "residential"}),
                                     8: ([25, 25 + 100], {"highway": "footway"})}.items(),
                {60: (500, 25), 61: (500, 275), 125: (500, 400)}.items())
    tracks = [drive([(110, 0), (500, 0), (500, 300), (x, 300)], d) for d, x in enumerate((110, 1090))]
    assert links_of(path, tracks) == [(2, 0, None)]


def test_cars_on_a_part_do_not_vouch_for_bicycles_on_the_rest(tmp_path):
    rides = [drive(ALONG, d, ms=8.0) for d in (0, 1)]
    cars = [drive([(110, 0), (550, 0), (550, 100)], d) for d in (2, 3)]
    _, repairs, _ = gps.check(town(tmp_path / "a.osm"), rides + cars, **quiet)
    assert [(r.drives, r.note) for r in repairs if r.kind == gps.STREET] == [(2, gps.SLOW)]


def test_a_street_driven_only_against_its_line_is_one_way_that_way(tmp_path):
    made = applied(tmp_path, town(tmp_path / "a.osm"), street((550, 0), (550, 300), drives=0, back=2))
    assert [rules.oneway(w[1]) for i, w in made.items() if i < 0] == ["TF"]


@pytest.mark.parametrize("aside", [5, 12])
def test_a_missing_street_beside_a_dead_end_makes_no_sure_link_of_it(tmp_path, aside):
    # the dead end stops 25 m short of the street in the east; the missing street runs beside its last 100 m
    nodes = {60: (475, 150), 61: (100, 150), 62: (500, 150 - aside)}
    ways = {3: ([1, 61, 21], {"highway": "tertiary"}), 9: ([61, 60], {"highway": "residential"}),
            8: ([5, 62, 25], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    into = [(500, 5), (500, 150 - aside), (380, 150 - aside)]
    tracks = [drive(into[::way], d, ms=11.5) for d, way in enumerate((1, 1, -1, -1))]
    assert not [r for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.LINK and r.sure]


def test_a_new_street_that_ends_along_a_street_nobody_went_on_to_is_not_sure(tmp_path):
    ways = {9: ([50, 51], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), {50: (558, 120), 51: (558, 295)}.items())
    route = [(110, 0), (550, 0), (550, 100), (535, 130), (550, 160), (535, 190)]
    _, repairs, _ = gps.check(path, [drive(route[::w], d) for d, w in enumerate((1, -1, 1, -1))], **quiet)
    line = gps.Repair(gps.STREET, gps.OWN, [at(550, 100), at(550, 180)], drives=2, back=2)
    net = gps._Streets(path, [], **quiet)
    assert gps._join(net, net.plane.xy(line.coords), lambda *_: False)[3]
    assert not [r for r in repairs if r.sure and r.joins == 2]


def test_a_very_short_piece_of_a_split_street_is_left_out(tmp_path):
    said, path = [], town(tmp_path / "a.osm")
    pieces = street((550, 112), (550.6, 117)), street((550.6, 117), (552, 180), (700, 192))
    assert gps.apply_repairs(path, str(tmp_path / "out.osm"), pieces, warn=said.append, **quiet) == {gps.STREET: 1}
    text = (tmp_path / "out.osm").read_text()
    assert text.count("<way id=\"-") + text.count("<way id='-") == 1
    assert "1 missing streets and links are too short to add" in said


def test_a_missing_street_that_meets_the_street_beside_it_later_makes_no_sure_link(tmp_path):
    # the dead end meets the missing street, which runs 15 m beside the main street and then joins it
    nodes = {60: (400, 200), 61: (400, 28)}
    ways = {1: (MAIN, {"highway": "tertiary"}), 9: ([24, 60, 61], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    tracks = [drive([(110, 300), (400, 300), (400, 15), (455, 15), (465, 0), (1090, 0)], d, ms=11.5) for d in range(3)]
    assert not [r for r in gps.check(path, tracks, **quiet)[1] if r.kind == gps.LINK and r.sure]


def test_a_street_left_out_as_too_short_cuts_no_street(tmp_path):
    # two streets that cross at a small angle without a common point, and a piece that starts on one and ends on the other
    nodes = {60: (300, 150), 61: (700, 150), 62: (400, 147), 63: (600, 153)}
    ways = {9: ([60, 61], {"highway": "residential"}), 8: ([62, 63], {"highway": "residential"})}
    path = town(tmp_path / "a.osm", ways.items(), nodes.items())
    for line in (((499.7802, 150.1862), (499.6932, 149.9259)), ((498.0548, 150.0510), (497.9577, 150.4928))):
        made = applied(tmp_path, path, street(*line))
        have = set(E.read_osm(str(tmp_path / "out.osm"), **quiet)[1].tolist())
        assert all(n in have for w in made.values() for n in w[2])
