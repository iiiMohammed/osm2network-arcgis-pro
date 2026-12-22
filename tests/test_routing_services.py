"""Routing services helpers: readiness checks, data store path, REST client."""
import io
import json
import time
import urllib.parse

import pytest

from osm2network import routing_services as R

READY = {
    "geodatabase": True,
    "directions": True,
    "time_zone": "TimeZoneID",
    "attributes": [
        {"name": "Length", "usage": "Cost", "units": "esriNAUMeters"},
        {"name": "DriveTime", "usage": "Cost", "units": "esriNAUMinutes"},
        {"name": "WalkTime", "usage": "Cost", "units": "Minutes"},
        {"name": "Hierarchy", "usage": "Hierarchy", "units": "Unknown"},
    ],
    "travel_modes": [
        {"name": "Driving", "type": "AUTOMOBILE", "impedance": "DriveTime", "time": "DriveTime", "distance": "Length"},
        {"name": "Walking", "type": "WALK", "impedance": "WalkTime", "time": "WalkTime", "distance": "Length"},
    ],
}


def codes(info, level="ERROR"):
    return {c for lvl, c, _ in R.readiness(info) if lvl == level}


def test_ready_network_has_no_errors():
    assert codes(READY) == set()
    assert codes(READY, "WARNING") == {30271}


@pytest.mark.parametrize("change,code", [
    ({"directions": False}, 30055),
    ({"time_zone": ""}, 30353),
    ({"travel_modes": []}, 30253),
    ({"geodatabase": False}, 30270),
])
def test_each_missing_requirement_is_reported(change, code):
    info = dict(READY, **change)
    assert code in codes(info)


def test_cost_units_are_checked():
    info = dict(READY, attributes=[a for a in READY["attributes"] if a["name"] != "Length"])
    assert {30267, 30358} <= codes(info)
    info = dict(READY, attributes=[a for a in READY["attributes"] if "Time" not in a["name"]])
    assert 30266 in codes(info)


def test_relative_path():
    assert R.relative_path(r"C:\data\osm\Khobar.gdb\OSM\OSM_ND", r"C:\data") == "/osm/Khobar.gdb/OSM/OSM_ND"
    assert R.relative_path(r"\\gis\routing\Khobar.gdb\OSM\OSM_ND", "\\\\GIS\\Routing\\") == "/Khobar.gdb/OSM/OSM_ND"
    with pytest.raises(ValueError):
        R.relative_path(r"D:\other\Khobar.gdb\OSM\OSM_ND", r"C:\data")


def test_publish_request():
    f = R.publish_request("abc123", "/Khobar.gdb/OSM/OSM_ND", "Routing", ["Route", "ServiceArea"])
    assert json.loads(f["networkDataset"]) == {"datastoreId": "abc123", "path": "/Khobar.gdb/OSM/OSM_ND"}
    assert json.loads(f["solverTypes"]) == ["Route", "ServiceArea"]
    assert f["serviceFolder"] == "Routing"
    for args in (("", "/a"), ("id", "a"), ("id", "/a", "/"), ("id", "/a", "Routing", ["Teleport"])):
        with pytest.raises(ValueError):
            R.publish_request(*args)


class FakeServer(object):
    """Answers urlopen calls in order and records the requests."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append((req.full_url, dict(urllib.parse.parse_qsl(req.data.decode())), dict(req.headers)))
        return io.BytesIO(json.dumps(self.answers.pop(0)).encode())


def test_client_publishes_and_waits():
    expires = int((time.time() + 4 * 3600) * 1000)
    fake = FakeServer([
        {"token": "T", "expires": expires},
        {"jobId": "j1"},
        {"jobStatus": "esriJobExecuting", "messages": [{"type": "esriJobMessageTypeInformative", "description": "a"}]},
        {"jobStatus": "esriJobSucceeded", "messages": [{"type": "esriJobMessageTypeInformative", "description": "a"},
                                                         {"type": "esriJobMessageTypeInformative", "description": "b"}]},
    ])
    c = R.Client("https://portal.example.com/portal/", "https://gis.example.com/server", opener=fake)
    c.sign_in("publisher", "secret")
    job = c.submit(R.publish_request("ds1", "/Khobar.gdb/OSM/OSM_ND"))
    logged = []
    c.wait(job, log=logged.append, sleep=lambda s: None)
    assert logged == ["Informative: a", "Informative: b"]
    url, form, headers = fake.requests[1]
    assert url == ("https://gis.example.com/server/rest/services/System/PublishingTools/GPServer/"
                   "Publish%20Routing%20Services/submitJob")
    assert form["token"] == "T"
    assert headers["Referer"] == "https://portal.example.com/portal"
    assert fake.requests[0][1]["client"] == "referer"


def test_client_reports_errors_and_short_tokens():
    fake = FakeServer([{"error": {"code": 498, "message": "Invalid token", "details": []}}])
    with pytest.raises(R.RestError, match="Invalid token"):
        R.Client("https://p", "https://s", opener=fake).sign_in("u", "p")
    short = int((time.time() + 30 * 60) * 1000)
    fake = FakeServer([{"token": "T", "expires": short}])
    with pytest.raises(R.RestError, match="120"):
        R.Client("https://p", "https://s", opener=fake).sign_in("u", "p")
    for answer, kind in (({"error": {"code": 400}}, R.RequestRejected), ({"error": {"code": 500}}, R.RestError),
                         ({"status": "error"}, R.RestError)):
        with pytest.raises(R.RestError) as error:
            R.Client("https://p", "https://s", opener=FakeServer([answer])).submit({})
        assert error.type is kind
    fake = FakeServer([{"jobStatus": "esriJobFailed", "messages": []}])
    c = R.Client("https://p", "https://s", opener=fake)
    with pytest.raises(R.RestError, match="esriJobFailed"):
        c.wait("j", log=lambda m: None, sleep=lambda s: None)
