"""Stations, entrances and stops read from OSM tags."""
import pytest

from osm2network import stations as S

LON, LAT = 46.70, 24.70
M = 1 / 111320.0  # about one meter in degrees of latitude


def write(tmp_path, nodes=(), ways=(), relations=()):
    """nodes: (id, metres north, tags); ways: (id, refs, tags); relations: (id, members, tags)."""
    def tags(t):
        return "".join('<tag k="%s" v="%s"/>' % kv for kv in t.items())
    out = ["<osm version='0.6'>"]
    for nid, pos, t in nodes:
        dy, dx = pos if isinstance(pos, tuple) else (pos, 0)
        out.append('<node id="%d" lat="%.7f" lon="%.7f">%s</node>' % (nid, LAT + dy * M, LON + dx * M, tags(t)))
    for wid, refs, t in ways:
        out.append('<way id="%d">%s%s</way>' % (wid, "".join('<nd ref="%d"/>' % r for r in refs), tags(t)))
    for rid, members, t in relations:
        out.append('<relation id="%d">%s%s</relation>' % (rid, "".join(
            '<member type="%s" ref="%d" role="%s"/>' % m for m in members), tags(t)))
    path = tmp_path / "s.osm"
    path.write_text("\n".join(out + ["</osm>"]), encoding="utf-8")
    return str(path)


def read(*args, **kw):
    return {(p.osm_type, p.osm_id): p for p in S.read_stations(*args, log=lambda *_: None, **kw)}


METRO = {"railway": "station", "station": "subway", "name": "A"}
ENTRANCE = {"railway": "subway_entrance", "ref": "1"}
AREA = {"type": "public_transport", "public_transport": "stop_area"}


@pytest.mark.parametrize("tags, kind, types", [
    ({"railway": "station"}, "station", ("Train",)),
    ({"railway": "halt"}, "station", ("Train",)),
    ({"railway": "station", "station": "subway"}, "station", ("Metro",)),
    ({"railway": "station", "subway": "yes", "train": "yes"}, "station", ("Metro", "Train")),
    ({"railway": "station", "station": "subway;light_rail"}, "station", ("Metro", "Light rail and tram")),
    ({"railway": "station", "station": "subway", "subway": "yes", "train": "yes"}, "station", ("Metro",)),
    ({"railway": "station", "station": "monorail"}, "station", ("Light rail and tram",)),
    ({"railway": "station", "bus": "yes"}, "station", ("Train", "Bus")),
    ({"railway": "tram_stop"}, "stop", ("Light rail and tram",)),
    ({"highway": "bus_stop"}, "stop", ("Bus",)),
    ({"amenity": "bus_station"}, "station", ("Bus",)),
])
def test_types_follow_the_tags(tags, kind, types):
    assert S._classify(tags) == (kind, types)


@pytest.mark.parametrize("tags", [
    {"disused:railway": "station"}, {"railway": "station", "disused": "yes"}, {"highway": "platform"},
    {"railway": "station", "abandoned": "yes"}, {"railway": "subway_entrance", "entrance": "exit"},
    {"public_transport": "stop_position", "bus": "yes"}, {},
])
def test_closed_stations_exits_and_other_elements_are_left_out(tags):
    assert S._classify(tags) is None


def test_routes_end_at_the_entrances(tmp_path):
    got = read(write(tmp_path, [(1, 0, dict(METRO, **{"name:ar": "أ"})), (2, 80, ENTRANCE), (3, 900, dict(METRO, name="B"))]))
    station, entrance, bare = got["node", 1], got["node", 2], got["node", 3]
    assert (station.access_pt, entrance.access_pt, bare.access_pt) == (False, True, True)
    row = dict(zip(S.FIELD_NAMES, entrance.values))
    assert (row["name"], row["name_ar"], row["ref"], row["station"], row["link"]) == ("A", "أ", "1", "node/1", "distance")
    assert row["station_m"] == pytest.approx(80, abs=0.5)


def test_stop_area_wins_over_the_nearest_station(tmp_path):
    path = write(tmp_path, [(1, 0, METRO), (2, 400, ENTRANCE), (3, 420, dict(METRO, name="B"))],
                 relations=[(9, [("node", 1, ""), ("node", 2, "entrance")], AREA)])
    got = read(path)
    assert got["node", 2].key == "node/1" and got["node", 2].link == "stop_area"
    assert got["node", 3].access_pt


def test_exit_only_entrance_is_not_a_destination(tmp_path):
    path = write(tmp_path, [(1, 0, METRO), (2, 20, ENTRANCE)],
                 relations=[(9, [("node", 1, ""), ("node", 2, "exit_only")], AREA)])
    got = read(path)
    assert ("node", 2) not in got and got["node", 1].access_pt


def test_far_entrance_stays_without_a_station(tmp_path):
    got = read(write(tmp_path, [(1, 0, METRO), (2, 310, ENTRANCE)]))
    assert got["node", 2].owner is None and got["node", 2].key == "node/2"
    assert got["node", 1].access_pt and got["node", 2].access_pt


def test_metro_entrance_does_not_belong_to_a_train_station(tmp_path):
    got = read(write(tmp_path, [(1, 0, {"railway": "station"}), (2, 10, ENTRANCE)]))
    assert got["node", 2].owner is None


SQUARE = [(11, (-20, -20), {}), (12, (-20, 20), {}), (13, (20, 20), {}), (14, (20, -20), {})]


def test_station_mapped_twice_counts_once(tmp_path):
    area = (5, [11, 12, 13, 14, 11], {"railway": "station", "name:en": "A en"})
    got = read(write(tmp_path, SQUARE + [(1, 0, METRO)], [area]))
    assert set(got) == {("node", 1)}
    assert dict(zip(S.FIELD_NAMES, got["node", 1].values))["name_en"] == "A en"


def test_area_becomes_its_center(tmp_path):
    got = read(write(tmp_path, SQUARE, [(5, [11, 12, 13, 14, 11], {"amenity": "bus_station"})]))
    p = got["way", 5]
    assert (p.lon, p.lat) == (pytest.approx(LON, abs=1e-6), pytest.approx(LAT, abs=1e-6))


def test_bus_station_node_inside_a_train_station_is_kept(tmp_path):
    area = (5, [11, 12, 13, 14, 11], {"railway": "station"})
    assert len(read(write(tmp_path, SQUARE + [(1, 0, {"amenity": "bus_station"})], [area]))) == 2


def test_type_filter_keeps_the_links(tmp_path):
    path = write(tmp_path, [(1, 0, METRO), (2, 80, ENTRANCE), (3, 0, {"highway": "bus_stop"})])
    assert set(read(path, types=("Metro",))) == {("node", 1), ("node", 2)}
    assert set(read(path, types=("Bus",))) == {("node", 3)}
    with pytest.raises(ValueError, match="Ferry"):
        read(path, types=("Ferry",))


@pytest.mark.parametrize("keys, count, expected", [
    ("aaabbc", 1, 1), ("aaabbc", 2, 4), ("aaabbc", 3, 6), ("aaabbc", 9, 6), ("", 1, 0), ("abc", 2, 2)])
def test_facilities_needed(keys, count, expected):
    assert S.facilities_needed(list(keys), count) == expected


def test_entrance_building_tagged_as_station_is_a_part_of_the_station(tmp_path):
    path = write(tmp_path, [(1, 0, METRO), (2, 60, dict(METRO, name="A north")), (3, 65, ENTRANCE),
                            (4, 260, dict(METRO, name="B"))],
                 relations=[(9, [("node", 1, "")], AREA)])
    got = read(path)
    assert set(got) == {("node", 1), ("node", 3), ("node", 4)}
    assert got["node", 3].key == "node/1"


def test_near_metro_stations_are_kept_without_a_stop_area(tmp_path):
    path = write(tmp_path, [(1, 0, METRO), (2, 60, dict(METRO, name="B"))])
    assert len(read(path)) == 2


def test_two_stations_with_a_stop_area_each_are_kept(tmp_path):
    path = write(tmp_path, [(1, 0, METRO), (2, 60, dict(METRO, name="B"))],
                 relations=[(8, [("node", 1, "")], AREA), (9, [("node", 2, "")], AREA)])
    assert len(read(path)) == 2
