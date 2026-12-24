import datetime
import os
import zipfile

import pytest

from osm2network import gtfs

FEED = {
    "agency": "agency_id,agency_name,agency_url,agency_timezone\nA,City,https://example.com,Europe/Berlin\n"
              "B,Other,https://example.com,Europe/Berlin\n",
    "stops": "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
             "S,Station,1,1,1,\nS1,Platform,1,1,0,S\nE,Entrance,1.001,1,2,S\nX,Second,1,1.1,0,\nFAR,Far,1,9,0,\n",
    "routes": "route_id,agency_id,route_short_name,route_type\nR,A,U1,1\nQ,B,Bus,3\n",
    "trips": "route_id,service_id,trip_id\nR,WK,T1\nQ,WK,T2\nR,SU,T3\n",
    "stop_times": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                  "T1,08:10:00,08:11:00,X,2\nT1,08:00:00,08:00:00,S1,1\nT1,09:00:00,09:00:00,FAR,3\n"
                  "T2,08:00:00,08:00:00,X,1\nT2,09:00:00,09:00:00,FAR,2\n"
                  "T3,25:00:00,25:00:00,S1,1\nT3,25:10:00,25:10:00,X,2\n",
    "calendar": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                "WK,1,1,1,1,1,0,0,20270101,20271231\nSU,0,0,0,0,0,0,1,20270101,20271231\n",
    "calendar_dates": "service_id,date,exception_type\nWK,20270105,2\nSU,20270105,1\n",
}
BBOX = (0.5, 0.5, 1.5, 1.5)
MONDAY = datetime.date(2027, 1, 4)


def feed(tmp_path, name="feed", **changes):
    folder = tmp_path / name
    folder.mkdir()
    for table, text in {**FEED, **changes}.items():
        if text is not None:
            (folder / (table + ".txt")).write_text(text, encoding="utf-8-sig")
    return str(folder)


def test_clip_keeps_the_inside_part_of_trips_with_station_and_entrances(tmp_path):
    out = str(tmp_path / "out")
    counts = gtfs.clip(feed(tmp_path), out, BBOX)
    clipped = gtfs.Feed(out)
    assert {r["trip_id"] for r in clipped.rows("trips")} == {"T1", "T3"}      # T2 has one stop inside
    assert [r["stop_id"] for r in clipped.rows("stop_times") if r["trip_id"] == "T1"] == ["S1", "X"]
    assert {r["stop_id"] for r in clipped.rows("stops")} == {"S", "S1", "E", "X"}
    assert [r["agency_id"] for r in clipped.rows("agency")] == ["A"]
    assert counts["routes"] == 1 and counts["frequencies"] == 0
    assert gtfs.check(out)[1] == []


def test_clip_by_date_follows_calendar_exceptions(tmp_path):
    source = feed(tmp_path)
    for day, trip in ((MONDAY, "T1"), (datetime.date(2027, 1, 5), "T3"), (datetime.date(2027, 1, 10), "T3")):
        out = str(tmp_path / str(day))
        gtfs.clip(source, out, BBOX, day)
        assert [r["trip_id"] for r in gtfs.Feed(out).rows("trips")] == [trip]


def test_clip_refuses_an_empty_area_and_a_used_folder(tmp_path):
    source = feed(tmp_path)
    with pytest.raises(gtfs.FeedError, match="No trips"):
        gtfs.clip(source, str(tmp_path / "out"), (50, 50, 51, 51))
    with pytest.raises(gtfs.FeedError, match="not empty"):
        gtfs.clip(source, source, BBOX)


def test_zip_reads_like_a_folder(tmp_path):
    folder = feed(tmp_path)
    path = str(tmp_path / "feed.zip")
    with zipfile.ZipFile(path, "w") as z:
        for n in os.listdir(folder):
            z.write(os.path.join(folder, n), n)
    assert gtfs.check(path) == gtfs.check(folder)


def test_check_reports_problems(tmp_path):
    times = FEED["stop_times"].replace("08:10:00,08:11:00,X,2", ",,X,2").replace("09:00:00,09:00:00,FAR,3",
                                                                                 "07:00:00,07:00:00,NONE,3")
    problems = "\n".join(gtfs.check(feed(tmp_path, stop_times=times, trips=FEED["trips"] + "R,NO,T4\n"))[1])
    for text in ("1 stop times are blank", "1 stop times name an unknown", "1 stop times go back",
                 "1 trips have fewer than two", "1 trips have no service dates"):
        assert text in problems


def test_check_separate_service_periods(tmp_path):
    calendar = FEED["calendar"].replace("SU,0,0,0,0,0,0,1,20270101", "SU,0,0,0,0,0,0,1,20280101").replace(
        "1,20280101,20271231", "1,20280101,20281231")
    assert "exact date" in gtfs.check(feed(tmp_path, calendar=calendar))[1][0]


def test_missing_files(tmp_path):
    with pytest.raises(gtfs.FeedError, match="calendar or calendar_dates"):
        gtfs.Feed(feed(tmp_path, calendar=None, calendar_dates=None))
    gtfs.Feed(feed(tmp_path, "only_dates", calendar=None))


@pytest.mark.parametrize("text, value", [("", None), (" 7:05:09", 25509), ("25:00:00", 90000)])
def test_seconds(text, value):
    assert gtfs.seconds(text) == value


@pytest.mark.parametrize("text", ["08:60:00", "8", "a:b:c", "-1:00:00"])
def test_bad_seconds(text):
    with pytest.raises(gtfs.FeedError):
        gtfs.seconds(text)


def test_direct_rides(tmp_path):
    source = feed(tmp_path)
    rides = gtfs.direct_rides(source, MONDAY, 10)
    assert [(a["stop_id"], b["stop_id"], t0, t1) for a, b, t0, t1 in rides] == [
        ("S1", "FAR", 28800, 32400), ("X", "FAR", 28800, 32400)]
    assert gtfs.direct_rides(source, datetime.date(2027, 1, 10), 10) == []       # leaves after midnight


def test_fastest_uses_the_timetable_and_never_beats_it(tmp_path):
    path = feed(tmp_path)
    rides = gtfs.direct_rides(path, MONDAY, 10)
    got = gtfs.fastest(path, MONDAY, rides)
    assert all(type(m) is float for m in got)   # numpy numbers do not go into a JSON report
    for ride, minutes in zip(rides, got):
        assert 0 < minutes <= (ride[3] - ride[2]) / 60.0
    assert any(m == (r[3] - r[2]) / 60.0 for r, m in zip(rides, got))


def test_fastest_walks_a_short_way(tmp_path):
    path = feed(tmp_path)
    stops = {r["stop_id"]: r for r in gtfs.Feed(path).rows("stops")}
    # 0.001 degrees of latitude is about 111 m; at 5 km/h that is 1.33 minutes
    assert gtfs.fastest(path, MONDAY, [(stops["S1"], stops["E"], 0, 0)]) == [pytest.approx(1.33, abs=0.01)]


def assignment(name, source, number):
    return ("<NetworkAssignment xsi:type='typens:NetworkAssignment'><IsDefault>false</IsDefault><ID>%d</ID>"
            "<NetworkAttributeName>%s</NetworkAttributeName><NetworkSourceName>%s</NetworkSourceName>"
            "<Data>walk</Data></NetworkAssignment>" % (number, name, source))


def template(*extra):
    body = [assignment(n, "Streets", i) for i, n in enumerate(["WalkTime"] * 2 + ["PublicTransitTime"] * 2)]
    return "<X><NetworkAssignments>" + "".join(body + list(extra)) + "</NetworkAssignments></X>"


def test_charge_connectors_copies_the_walking_time_of_streets():
    out = gtfs.charge_connectors(template(assignment("Length", "StopConnectors", 9)))
    for name in ("WalkTime", "PublicTransitTime"):
        assert out.count(assignment(name, "StopConnectors", -1)) == 2
    assert out.count("<NetworkSourceName>Streets<") == 4


@pytest.mark.parametrize("xml", ["<X></X>", "<X><NetworkAssignments></NetworkAssignments></X>",
                                 template(assignment("WalkTime", "StopConnectors", 9))])
def test_charge_connectors_refuses_another_template(xml):
    with pytest.raises(ValueError):
        gtfs.charge_connectors(xml)
