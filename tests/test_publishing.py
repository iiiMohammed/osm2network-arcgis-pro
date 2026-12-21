"""Publishing contracts, with a deterministic server and no live data."""
import importlib
import io
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import osm2network
from osm2network import publishing as P
from osm2network import routing_services as R

SERVER = "https://gis.example.com/server"
PORTAL = "https://gis.example.com/portal"
NAME = "City_Routing"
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
                   "itemIDs": ["id"], "byReference": True, "jobId": "j01"}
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
