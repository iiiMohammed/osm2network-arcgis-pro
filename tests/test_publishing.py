"""Publishing contracts, with a deterministic server and no live data."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib
import io
import json
from pathlib import Path
import runpy
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock
import urllib.error
import urllib.request

import pytest

import osm2network
from osm2network import publishing as P
from osm2network import routing_services as R

SERVER = "https://gis.example.com/server"
PORTAL = "https://gis.example.com/portal"
NAME = "City_Routing"
Client = R.Client
POINTS = [(4.93, 52.36), (4.94, 52.37)]


class Site:
    portal_url = PORTAL
    server_url = SERVER

    def __init__(self, exists=False, reference=True):
        self.exists = exists
        self.reference = reference
        self.version = "11.5"
        self.items = ["id"]
        self.submitted = []
        self.uploaded = []
        self.settings = {"maxInstancesPerNode": 2}

    def service(self):
        return {"serviceName": NAME, "type": "MapServer", "extensions": [{"typeName": "NAServer", "enabled": "true"}],
                "portalProperties": {"portalItems": [{"itemID": i} for i in self.items]}, **self.settings}

    def upload(self, url, path):
        assert url == SERVER + "/admin/uploads/upload"
        self.uploaded.append(path)
        return {"item": {"itemID": "upload"}}

    def _post(self, url, fields):
        assert url.startswith(SERVER + "/")
        if url.endswith("/services/demo"):
            return {"services": [self.service()] if self.exists else []}
        if url.endswith("/rest/info"):
            return {"fullVersion": self.version}
        if url.endswith("/serviceconfiguration.json"):
            return {"service": self.service()}
        if url.endswith("/submitJob"):
            self.submitted.append(fields)
            self.settings = json.loads(fields["in_config_overwrite"])["service"]
            self.exists = True
            return {"jobId": "j01"}
        if url.endswith("/jobs/j01"):
            return {"jobStatus": "esriJobSucceeded"}
        if url.endswith("/uploads"):
            return {"items": []}  # A publishing job can consume its upload.
        if url.endswith(".MapServer"):
            return self.service()
        if url.endswith("/manifest.json"):
            return {"databases": [{"byReference": False, "datasets": [{"onServerName": "Stops"}]},
                                  {"byReference": self.reference, "datasets": [{"onServerName": "dbo.OSM_ND"}]}]}
        raise AssertionError(url)


def deploy(client, **kwargs):
    return P.publish_map(client, "test.sd", "demo", NAME, True, **kwargs)


def test_publish_exact_target_and_settings():
    c = Site()
    out = deploy(c, settings={"maxInstancesPerNode": 3, "maxUsageTime": 120})
    assert out == {"url": SERVER + "/rest/services/demo/" + NAME + "/NAServer",
                   "itemIDs": ["id"], "byReference": True, "jobId": "j01",
                   "dataset": "dbo.OSM_ND", "server": "not listed", "same_location": False}
    fields, = c.submitted
    assert "in_publish_options" not in fields
    config = json.loads(fields["in_config_overwrite"])
    assert config["folderName"] == "demo" and config["service"]["maxUsageTime"] == 120


def test_copy_overwrite_explicit():
    c = Site(True, False)
    result = P.publish_map(c, "test.sd", "demo", NAME, False, overwrite=True)
    assert not result["byReference"] and result["itemIDs"] == ["id"]
    assert json.loads(c.submitted[0]["in_publish_options"]) == {"overwrite": True}


@pytest.mark.parametrize("existing,overwrite,version", [(False, True, "12.2"), (True, False, "12.2"), (True, True, "11.4")])
def test_unsafe_targets_never_upload(existing, overwrite, version):
    c = Site(existing)
    c.version = version
    with pytest.raises(R.RestError):
        deploy(c, overwrite=overwrite)
    assert not c.uploaded


def test_changed_identity_blocks_overwrite():
    c = Site(True)
    expected = P.target(c, "demo", NAME, True)
    c.items = ["changed"]
    with pytest.raises(R.RestError, match="target changed"):
        deploy(c, overwrite=True, expected=expected)
    assert not c.uploaded


def test_post_publication_source_mismatch_never_retries():
    c = Site(reference=False)
    with pytest.raises(R.RestError, match="manifest"):
        deploy(c)
    assert len(c.submitted) == 1


class SlowSite(Site):
    """Replay job polls. An exception is raised, the last answer repeats. The upload stays until deleted."""

    def __init__(self, *polls, submit=None):
        super().__init__()
        self.polls = list(polls)
        self.submit = submit
        self.count = 0
        self.deleted = False

    def _post(self, url, fields):
        if url.endswith("/submitJob") and self.submit:
            raise self.submit
        if url.endswith("/jobs/j01"):
            self.count += 1
            answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
            if isinstance(answer, BaseException):
                raise answer
            return {"jobStatus": answer}
        if url.endswith("/uploads"):
            return {"items": [] if self.deleted else [{"itemID": "upload"}]}
        if url.endswith("/uploads/upload/delete"):
            self.deleted = True
            return {"status": "success"}
        return super()._post(url, fields)


BAD_GATEWAY = R.RestError("HTTP 502 from the job")
RUNNING = "esriJobExecuting"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


@pytest.mark.parametrize("polls", [(RUNNING, BAD_GATEWAY, "esriJobSucceeded"),
                                   (BAD_GATEWAY,) * 11 + (RUNNING,) + (BAD_GATEWAY,) * 11 + ("esriJobSucceeded",),
                                   ("esriJobCancelling", None, "esriJobSucceeded")])
def test_transient_poll_failures_do_not_end_publication(polls):
    c = SlowSite(*polls)
    assert deploy(c)["jobId"] == "j01"
    assert c.count == len(polls) and c.deleted


@pytest.mark.parametrize("polls,count", [((RUNNING, BAD_GATEWAY), 13), ((RUNNING,), 360), ((RUNNING, KeyboardInterrupt()), 2)])
def test_upload_kept_while_job_may_run(polls, count):
    c = SlowSite(*polls)
    logged = []
    with pytest.raises((R.RestError, KeyboardInterrupt)) as caught:
        deploy(c, log=logged.append)
    assert c.count == count and not c.deleted
    kept, = [line for line in logged if "Kept" in line]
    assert "upload" in kept and "j01" in kept and "/jobs/j01" in kept
    if caught.type is not KeyboardInterrupt:
        assert "j01" in str(caught.value) and "may still be running" in str(caught.value)


@pytest.mark.parametrize("status", ["esriJobFailed", "esriJobCancelled", "esriJobTimedOut", "esriJobDeleted"])
def test_upload_removed_after_job_ends(status):
    c = SlowSite(RUNNING, status)
    with pytest.raises(R.RestError, match="j01 ended with " + status):
        deploy(c)
    assert c.deleted and c.count == 2


@pytest.mark.parametrize("error,deleted", [(R.RestError("No valid JSON response"), False),
                                           (R.RequestRejected("ArcGIS error 400"), True)])
def test_upload_after_failed_submission(error, deleted):
    c = SlowSite(RUNNING, submit=error)
    logged = []
    with pytest.raises(R.RestError):
        deploy(c, log=logged.append)
    assert c.deleted is deleted and any("Kept" in line for line in logged) is not deleted


def http_error(url, code, final_url=None):
    return urllib.error.HTTPError(final_url or url, code, "Refused", {}, None)


class Redirected(io.BytesIO):
    url = SERVER + "/rest/services/jobs/j01"


@pytest.mark.parametrize("submit,poll,deleted", [
    (403, None, True), (401, None, True), (413, None, True),
    (404, None, False), (408, None, False), (409, None, False), (429, None, False), (502, None, False), (504, None, False),
    ("redirect", None, False), ("json redirect", None, False),
    (None, 401, False), (None, 403, False), (None, 404, False), (None, "json", False)])
@pytest.mark.parametrize("suite", [False, True])
def test_upload_after_server_error(ops, tmp_path, suite, submit, poll, deleted):
    """Only a refused submission proves that no job reads the upload. A refused status check does not."""
    site = SlowSite(RUNNING)
    denied = {"error": {"code": 403}}
    posted = []

    def opener(req, timeout):
        url = req.full_url
        posted.append(url)
        if url.endswith("/uploads/upload"):
            return io.BytesIO(json.dumps({"item": {"itemID": "upload"}}).encode())
        if url.endswith("/submitJob"):
            if submit == "redirect":
                raise http_error(url, 403, Redirected.url)
            if submit == "json redirect":
                return Redirected(json.dumps(denied).encode())
            if submit:
                raise http_error(url, submit)
            return io.BytesIO(json.dumps({"jobId": "j01"}).encode())
        if url.endswith("/jobs/j01"):
            if poll != "json":
                raise http_error(url, poll)
            return io.BytesIO(json.dumps(denied).encode())
        return io.BytesIO(json.dumps(site._post(url, {})).encode())

    client = Client(PORTAL, SERVER, opener)
    client.token = "T"
    package = tmp_path / ("suite.json" if suite else "test.sd")
    package.write_text("{}")
    logged = []
    with pytest.raises(R.RestError) as caught:
        if suite:
            ops._publish_suite(client, {}, str(package), logged.append)
        else:
            P.publish_map(client, str(package), "demo", NAME, True, log=logged.append)
    assert site.deleted is deleted
    assert any("may still be running" in line for line in logged) is not deleted
    assert sum(url.endswith("/submitJob") for url in posted) == 1
    assert sum(url.endswith("/jobs/j01") for url in posted) == (12 if poll else 0)
    if deleted:
        assert caught.type is R.RequestRejected and "HTTP %s" % submit in str(caught.value)


@pytest.mark.parametrize("answer", [b"", b'{"error": {"code": 403}}'])
@pytest.mark.parametrize("same_url", [False, True])
def test_redirected_refusal_is_not_proof(answer, same_url):
    """urllib repeats a redirected POST as a GET, even at the same URL. Its error says nothing about the POST."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", **headers):
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            seen.append("POST")
            self.rfile.read(int(self.headers["Content-Length"]))
            self.reply(303, Location=self.path if same_url else "/jobs/j01")

        def do_GET(self):
            seen.append("GET")
            self.reply(200 if answer else 405, answer)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            direct = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
            client = Client(None, SERVER, direct)
            client.server_url = "http://127.0.0.1:%d" % server.server_port
            with pytest.raises(R.RestError) as caught:
                client.submit({})
        finally:
            server.shutdown()
    assert seen == ["POST", "GET"] and caught.type is R.RestError


@pytest.mark.parametrize("inventory", [{"error": {"code": 498}}, {"error": "denied"}, {"items": ["upload"]}])
def test_failed_cleanup_names_upload_and_keeps_first_error(tmp_path, inventory):
    """An expired token refuses the submission and then the cleanup."""
    def opener(req, timeout):
        answer = {"item": {"itemID": "sd123"}} if req.full_url.endswith("/uploads/upload") else inventory
        return io.BytesIO(json.dumps(answer).encode())

    client = Client(PORTAL, SERVER, opener)
    client.token = "T"
    package = tmp_path / "test.sd"
    package.write_text("{}")
    logged = []
    with pytest.raises(R.RequestRejected, match="HTTP 401"):
        with P.uploaded(client, str(package), logged.append) as upload:
            P.run_job(upload, Mock(side_effect=R.RequestRejected("HTTP 401")), None, None, logged.append)
    line, = logged
    assert "sd123" in line and SERVER + "/admin/uploads" in line and "running" not in line


@pytest.mark.parametrize("answer", [{"error": "denied"}, {"error": ["denied"]}])
def test_error_that_is_not_an_object(answer):
    client = Client(PORTAL, SERVER, lambda req, timeout: io.BytesIO(json.dumps(answer).encode()))
    with pytest.raises(R.RestError) as caught:
        client.submit({})
    assert caught.type is R.RestError


def test_refused_status_check_never_releases_upload():
    """The guarantee holds even if a wait function lets a client error through."""
    upload = P.Upload("upload")
    with pytest.raises(R.RequestRejected):
        P.run_job(upload, lambda: "j01", lambda job: "/jobs/" + job, Mock(side_effect=R.RequestRejected("403")), Mock())
    assert upload.job == "/jobs/j01"


def entry(name="city.owner.OSM_ND", server="DATABASE=city", publisher="DATABASE=city", reference=True):
    return {"databases": [{"byReference": reference, "onServerConnectionString": server,
                           "onPremiseConnectionString": publisher, "datasets": [{"onServerName": name}]}]}


def test_manifest_same_location():
    source = P.check_manifest(entry(server="ENCRYPTED_PASSWORD=00aa;SERVER=db1;USER=viewer;DATABASE=City",
                                    publisher="SERVER=DB1;DATABASE=city;USER=owner"), "city.owner.OSM_ND", True)
    assert source == {"byReference": True, "dataset": "city.owner.OSM_ND",
                      "server": "SERVER=db1;DATABASE=City", "same_location": True}


@pytest.mark.parametrize("manifest", [
    entry("zzz.OSM_ND", "DATABASE=other_db"),  # A registered store can map to a different database and owner.
    entry("zzz.OSM_ND", "DATABASE=other_db", ""),
    entry(server="", publisher=""),
    entry(server="SERVER=db2;DATABASE=city", publisher="SERVER=db1;DATABASE=city")])
def test_manifest_different_database_is_reported_not_verified(manifest):
    source = P.check_manifest(manifest, "city.owner.OSM_ND", True)
    assert source["same_location"] is False
    assert source["server"] == (manifest["databases"][0]["onServerConnectionString"] or "not listed")


def test_manifest_wrong_owner_in_same_database():
    with pytest.raises(R.RestError, match="different dataset"):
        P.check_manifest(entry("city.zzz.OSM_ND"), "city.owner.OSM_ND", True)
    assert P.check_manifest(entry("OWNER.OSM_ND"), "city.owner.OSM_ND", True)["same_location"]
    both = entry("city.zzz.OSM_ND")
    both["databases"][0]["datasets"].append({"onServerName": "city.owner.OSM_ND"})
    assert P.check_manifest(both, "city.owner.OSM_ND", True)["dataset"] == "city.owner.OSM_ND"


@pytest.mark.parametrize("name", ["../a", "a/b", "a-b", "X" * 121, "a b", "x?token=y", ""])
def test_invalid_map_names(name):
    with pytest.raises(ValueError):
        P.service_identifier(name)


@pytest.mark.parametrize("cfg", [{"minInstancesPerNode": 4, "maxInstancesPerNode": 2},
                                 {"maxUsageTime": 0}, {"maxIdleTime": True}, {"serviceName": "replace"}, {"maxWaitTime": -1}])
def test_invalid_config_before_upload(cfg):
    c = Site()
    with pytest.raises(ValueError):
        deploy(c, settings=cfg)
    assert not c.uploaded


def test_network_path_retains_enterprise_qualification():
    db = r"C:\data\city.sde"
    nd = db + r"\city.owner.OSM\city.owner.OSM_ND"
    assert P.network_path(nd, db, None, None, False) == "/city.owner.OSM/city.owner.OSM_ND"
    with pytest.raises(ValueError):
        P.network_path(nd, db, "folder", None, True)
    for path in ("/../wrong", "/wrong//nd", "local", r"/wrong\name"):
        with pytest.raises(ValueError):
            P.network_path(nd, db, None, path, False)


def test_copy_into_subfolder_of_registered_folder():
    gdb = "/data/city.gdb"
    nd = gdb + "/OSM/OSM_ND"
    folder = r"\\files\gis\Routing\v2"
    inside = "/city.gdb/OSM/OSM_ND"
    assert P.network_path(nd, gdb, folder, None, True) == inside
    for path in (inside, "/v2" + inside, "/routing/V2" + inside):
        assert P.network_path(nd, gdb, folder, path, True) == path
    for path in ("/other" + inside, "/Routing" + inside, "/v2/other.gdb/OSM/OSM_ND", "/xv2" + inside):
        with pytest.raises(ValueError, match="planned geodatabase copy"):
            P.network_path(nd, gdb, folder, path, True)


@pytest.mark.parametrize("bad", ["http://gis.example.com", "https://example.com?token=1", "https://u:p@example.com"])
def test_endpoints(bad):
    with pytest.raises(ValueError):
        R.Client(PORTAL, bad)


def test_upload_stream_and_headers(tmp_path):
    data = b"x" * 1050000
    sd = tmp_path / "test.sd"
    sd.write_bytes(data)

    def opener(req, timeout):
        assert req.get_method() == "POST" and "?" not in req.full_url
        pieces = list(req.data)
        assert len(pieces) == 4 and b"".join(pieces[1:-1]) == data
        assert b'name="itemFile"' in pieces[0]
        assert int(req.get_header("Content-length")) == sum(map(len, pieces))
        return io.BytesIO(b'{"item":{"itemID":"uploaded"}}')

    client = R.Client(PORTAL, SERVER, opener)
    client.token = "session"
    assert client.upload(SERVER + "/admin/uploads/upload", sd)["item"]["itemID"] == "uploaded"


@pytest.fixture
def ops(monkeypatch):
    arcpy = Mock()
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)
    path = Path(osm2network.__file__).parent / "arcgis_ops.py"
    spec = importlib.util.spec_from_file_location("osm2network.ops_for_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.check_routing_readiness = Mock(return_value=[])
    arcpy.Exists.return_value = False
    monkeypatch.setattr(module.R, "Client", Mock())
    return module


@pytest.mark.parametrize("mode", [P.SUITE, P.SD, P.MAP])
def test_preview_never_writes_or_signs_in(ops, tmp_path, mode):
    dest = tmp_path / "absent"
    nd = tmp_path / "city.gdb" / "OSM" / "OSM_ND"
    assert ops.publish_routing_services(str(nd), str(dest), SERVER, PORTAL, "publisher", "test", "item",
                                        str(dest), mode=mode, copy_data=mode == P.SUITE, preview=True) is None
    ops.R.Client.assert_not_called()
    ops.arcpy.management.Copy.assert_not_called()
    ops.arcpy.server.StageService.assert_not_called()
    assert not dest.exists()


def test_suite_config_upload_and_registered_database(ops, tmp_path):
    nd = tmp_path / "city.sde" / "owner.OSM" / "owner.OSM_ND"
    cfg = tmp_path / "suite.json"
    cfg.write_text(json.dumps({"routingServices": {"mapServices": {"networkAnalysis": {}}}}))
    client = ops.R.Client.return_value
    client.server_url = SERVER
    client.submit.return_value = "job42"
    client.upload.return_value = {"item": {"itemID": "config"}}
    client._post.return_value = {"items": [{"itemID": "config"}]}
    report = ops.publish_routing_services(str(nd), str(tmp_path), SERVER, PORTAL, "publisher", "passphrase",
                                          "item", config_file=str(cfg))
    fields, = client.submit.call_args.args
    assert json.loads(fields["networkDataset"]) == {"datastoreId": "item", "path": "/owner.OSM/owner.OSM_ND"}
    assert json.loads(fields["configFile"]) == {"itemID": "config"}
    client.wait.assert_called_once()
    client._post.assert_called_with(SERVER + "/admin/uploads/config/delete", {})
    assert "passphrase" not in Path(report).read_text()


@pytest.mark.parametrize("failure,deleted", [("unknown", False), ("ended", True)])
def test_suite_keeps_config_until_job_ends(ops, tmp_path, failure, deleted):
    nd = tmp_path / "city.sde" / "owner.OSM" / "owner.OSM_ND"
    cfg = tmp_path / "suite.json"
    cfg.write_text(json.dumps({"routingServices": {"mapServices": {"networkAnalysis": {}}}}))
    calls = []

    def opener(req, timeout):
        url = req.full_url
        calls.append(url)
        if url.endswith("/generateToken"):
            answer = {"token": "T"}
        elif url.endswith("/uploads/upload"):
            answer = {"item": {"itemID": "config"}}
        elif url.endswith("/submitJob"):
            answer = {"jobId": "job42"}
        elif url.endswith("/jobs/job42"):
            if failure == "unknown":
                raise urllib.error.HTTPError(url, 502, "Bad Gateway", {}, None)
            answer = {"jobStatus": "esriJobFailed"}
        elif url.endswith("/uploads"):
            answer = {"items": [{"itemID": "config"}]}
        else:
            answer = {"status": "success"}
        return io.BytesIO(json.dumps(answer).encode())

    ops.R.Client.side_effect = lambda portal, server: Client(portal, server, opener)
    with pytest.raises(R.RestError, match="job42"):
        ops.publish_routing_services(str(nd), str(tmp_path), SERVER, PORTAL, "publisher", "passphrase",
                                     "item", config_file=str(cfg))
    assert (SERVER + "/admin/uploads/config/delete" in calls) is deleted
    assert sum(url.endswith("/jobs/job42") for url in calls) == (1 if deleted else 12)
    report = (tmp_path / "routing_services_request.txt").read_text()
    assert "job42" in report and ("Kept" in report) is not deleted


@pytest.mark.parametrize("same", [True, False])
def test_report_does_not_claim_unverified_source(ops, monkeypatch, tmp_path, same):
    monkeypatch.setattr(ops, "routing_service_definition", Mock(return_value="test.sd"))
    monkeypatch.setattr(ops.P, "target", Mock(return_value=None))
    monkeypatch.setattr(ops.P, "publish_map", Mock(return_value={
        "byReference": True, "dataset": "zzz.OSM_ND", "server": "DATABASE=other_db", "same_location": same}))
    path = ops.publish_routing_services(str(tmp_path / "city.sde" / "OSM" / "OSM_ND"), str(tmp_path), SERVER, PORTAL,
                                        "publisher", "test", mode=P.MAP)
    report = Path(path).read_text()
    assert "zzz.OSM_ND" in report and "DATABASE=other_db" in report and "byReference=True" in report
    assert "Verified network source" not in report
    assert ("Not verified" in report) is not same
    assert ops.arcpy.AddWarning.called is not same


def test_validate_without_publishing(ops, monkeypatch, tmp_path):
    validate = Mock(return_value={"Route": {"check": "solve"}})
    monkeypatch.setattr(ops.service_checks, "validate", validate)
    path = ops.publish_routing_services(None, str(tmp_path), SERVER, PORTAL, "publisher", "test",
                                        mode=P.CHECK, validation_points=POINTS)
    assert "Validation:" in Path(path).read_text()
    ops.arcpy.server.StageService.assert_not_called()
    ops.R.Client.return_value.submit.assert_not_called()
    validate.assert_called_once()


def test_tool_dialog_switches_and_protects_preview(monkeypatch):
    class Param(SimpleNamespace):
        def __init__(self, **kw):
            super().__init__(**kw, value=None, enabled=True, altered=False, filter=SimpleNamespace())

        @property
        def valueAsText(self):
            return str(self.value) if self.value is not None else None

    monkeypatch.setitem(sys.modules, "arcpy", SimpleNamespace(Parameter=Param))
    monkeypatch.setattr(importlib, "reload", lambda m: m)
    ops = Mock()
    monkeypatch.setattr(osm2network, "arcgis_ops", ops, raising=False)
    tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "OSM2Network.pyt"))["PublishOSMRoutingServices"]()
    p = tool.getParameterInfo()
    assert p[14].name == "out_file" and p[14].direction == "Output"
    p[0].value = r"C:\Data\roads.sde\OSM\OSM_ND"
    tool.updateParameters(p)
    assert p[7].enabled and not p[8].enabled and not p[9].enabled
    p[1].value = P.MAP
    tool.updateParameters(p)
    assert p[15].value == P.REFERENCE and p[16].enabled
    p[16].value = p[17].value = True
    p[1].value = P.SD
    tool.updateParameters(p)
    assert not p[16].enabled and p[15].value == P.COPY
    tool.execute(p, None)
    assert ops.publish_routing_services.call_args.kwargs["preview"]
    assert not ops.publish_routing_services.call_args.kwargs["overwrite"]
