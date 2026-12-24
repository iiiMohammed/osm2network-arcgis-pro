"""Transit lines and their stop order read from OSM route relations."""
from osm2network import lines as L
from test_stations import AREA, METRO, write

ROUTE = {"type": "route", "route": "subway", "ref": "1", "name": "Line 1"}
TRACK = {"railway": "subway"}


def read(*args, **kw):
    return {n.osm_id: n for n in L.read_lines(*args, log=lambda *_: None, **kw)}


def member(kind, ref, role=""):
    return (kind, ref, role)


def test_stops_keep_the_order_of_the_relation(tmp_path):
    path = write(tmp_path, [(1, 0, {"name": "A"}), (2, 500, {"name": "B"}), (3, 1000, {"name": "C"})],
                 [(10, [1, 2], TRACK), (11, [2, 3], TRACK)],
                 [(20, [member("node", 3, "stop"), member("node", 2, "stop"), member("node", 1, "stop"),
                        member("way", 11), member("way", 10)], ROUTE),
                  (30, [member("relation", 20)], {"type": "route_master", "route_master": "subway", "colour": "blue"})])
    line = read(path)[20]
    assert [s.name() for s in line.stops] == ["C", "B", "A"]
    assert len(line.parts) == 1 and len(line.parts[0]) == 3
    assert line.parts[0][0][1] > line.parts[0][-1][1]  # drawn in the travel direction
    values = dict(zip([f[0] for f in L.LINE_FIELDS], line.values))
    assert (values["from_stop"], values["to_stop"], values["stops"], values["master_id"], values["colour"]) == (
        "C", "A", 3, 30.0, "blue")


def test_stop_gets_the_station_of_its_stop_area_or_the_nearest(tmp_path):
    path = write(tmp_path, [(1, 0, {"railway": "stop"}), (2, 900, {"railway": "stop"}), (3, 2000, {"railway": "stop"}),
                            (5, 30, dict(METRO, name="Near")), (6, 150, dict(METRO, name="Mine")),
                            (7, 950, dict(METRO, name="B"))],
                 relations=[(20, [member("node", k, "stop") for k in (1, 2, 3)], ROUTE),
                            (21, [member("node", 1), member("node", 6)], AREA),
                            (22, [member("node", 5)], AREA)])
    stops = read(path)[20].stops
    assert [(s.key, s.name()) for s in stops] == [("node/6", "Mine"), ("node/7", "B"), ("node/3", None)]


def test_first_and_last_stop_roles(tmp_path):
    path = write(tmp_path, [(1, 0, {}), (2, 500, {})], relations=[
        (20, [member("node", 1, "stop_entry_only"), member("node", 2, "stop_exit_only")], ROUTE)])
    rows = [dict(zip([f[0] for f in L.STOP_FIELDS], v)) for _, v in read(path)[20].stop_values]
    assert [(r["stop_order"], r["can_board"], r["can_alight"]) for r in rows] == [(1, 1, 0), (2, 0, 1)]


def test_stop_and_platform_of_one_stop_count_once(tmp_path):
    nodes = [(1, 0, {"public_transport": "stop_position"}), (2, 500, {"public_transport": "stop_position"}),
             (3, (0, 5), {"highway": "bus_stop", "name": "A"}), (4, (500, 5), {"highway": "bus_stop", "name": "B"})]
    both = [member("node", 1, "stop"), member("node", 3, "platform"), member("node", 2, "stop"),
            member("node", 4, "platform")]
    bus = dict(ROUTE, route="bus")
    got = read(write(tmp_path, nodes, relations=[(20, both, bus), (21, both, ROUTE), (22, both[:3], bus)]))
    assert [s.osm_id for s in got[20].stops] == [3, 4]
    assert [s.osm_id for s in got[21].stops] == [1, 2]
    assert [s.osm_id for s in got[22].stops] == [1, 2]  # only one platform is mapped


def test_tracks_other_types_and_empty_relations_are_left_out(tmp_path):
    path = write(tmp_path, [(1, 0, {}), (2, 500, {})], [(10, [1, 2], TRACK)], [
        (20, [member("way", 10)], ROUTE), (21, [member("way", 10)], dict(ROUTE, route="railway")),
        (22, [member("way", 10)], dict(ROUTE, route="bus")), (23, [], ROUTE)])
    assert set(read(path, types=["Metro"])) == {20}


def test_parts_outside_the_file_are_counted(tmp_path):
    path = write(tmp_path, [(1, 0, {}), (2, 500, {})], [(10, [1, 2], TRACK)], [
        (20, [member("node", 1, "stop"), member("node", 99, "stop"), member("way", 10), member("way", 98)],
         dict(ROUTE, **{"from": "Start"}))])
    line = read(path)[20]
    assert (len(line.stops), line.stops_missing, line.ways_missing) == (1, 1, 1)
    values = dict(zip([f[0] for f in L.LINE_FIELDS], line.values))
    assert (values["from_stop"], values["to_stop"]) == ("Start", None)


def test_a_way_cut_by_the_street_merge_keeps_its_whole_course(tmp_path):
    street = {"highway": "residential"}
    path = write(tmp_path, [(k, 200 * k, {}) for k in range(1, 5)],
                 [(10, [1, 2], dict(street, name="A")), (10, [2, 3], dict(street, name="B")), (11, [4, 3], street)],
                 [(20, [member("way", 10), member("way", 11)], dict(ROUTE, route="bus")),
                  (21, [member("way", 11), member("way", 10)], dict(ROUTE, route="bus"))])
    got = read(path)
    assert [[len(p) for p in got[k].parts] for k in (20, 21)] == [[4], [4]]


def test_ways_with_a_gap_stay_apart():
    assert L._join([[1, 2], [3, 2], [5, 6]]) == [[1, 2, 3], [5, 6]]
    assert L._join([[2, 1], [2, 3]]) == [[1, 2, 3]]


def _at(east, north):
    return 46.7 + east / 101150.0, 24.7 + north / 111195.0


def test_stops_are_ordered_along_the_line_and_shared_by_direction():
    lines = {"1a": [_at(0, 0), _at(1000, 0), _at(1000, 1000)], "1b": [_at(1000, 1010), _at(990, 10), _at(0, 10)],
             "2a": [_at(-500, 5), _at(1500, 5)]}
    stops = {"end": _at(1010, 900) + ("1a",), "start": _at(50, -8) + ("1a",), "mid": _at(600, -8) + ("1a",),
             "back": _at(600, 18) + ("1b",), "far": _at(500, 200) + ("1a",), "unknown": _at(0, 0) + ("9",)}
    order, lost = L.order_stops(lines, stops)
    assert [r[0] for r in order["1a"]] == ["start", "mid", "end"]
    assert [r[0] for r in order["1b"]] == ["back"]
    assert [r[0] for r in order["2a"]] == ["start", "mid"]  # the same direction only
    assert abs(order["1a"][2][1] - 1900) < 3 and abs(order["1a"][2][2] - 10) < 1
    assert lost == ["far", "unknown"]


def test_out_and_back_on_one_street_uses_the_driving_side():
    lines = {"loop": [_at(0, 0), _at(1000, 0), _at(1000, 4), _at(0, 4)]}
    stops = {"out": _at(300, -9) + ("loop",), "back": _at(300, 12) + ("loop",), "middle": _at(600, 1) + ("loop",)}
    right = {s: along for s, along, _ in L.order_stops(lines, stops)[0]["loop"]}
    assert abs(right["out"] - 300) < 5 and abs(right["back"] - 1704) < 5
    left = {s: along for s, along, _ in L.order_stops(lines, stops, "Left")[0]["loop"]}
    assert abs(left["out"] - 1704) < 5 and abs(left["back"] - 300) < 5


def test_shared_stop_uses_the_pass_in_its_direction():
    lines = {"a": [_at(0, 0), _at(1000, 0)], "loop": [_at(1000, -5), _at(0, -5), _at(0, 5), _at(1000, 5)]}
    order, _ = L.order_stops(lines, {"s": _at(400, -8) + ("a",)}, None)
    assert abs(order["loop"][0][1] - 1410) < 2
