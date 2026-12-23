"""Plan and publish a single network-enabled map without changing Portal defaults."""
import json
import os
import re
from contextlib import contextmanager

from .routing_services import JobEnded, RequestRejected, RestError, wait_for_job

SUITE = "ArcGIS Enterprise routing services"
SD = "Service definition with network analysis (.sd)"
MAP = "Standalone routing service"
CHECK = "Validate existing standalone service"
REFERENCE = "Reference Registered Data"
COPY = "Copy All Data"
SETTINGS = {"minInstancesPerNode", "maxInstancesPerNode", "maxWaitTime", "maxUsageTime", "maxIdleTime"}


def service_identifier(name):
    if not isinstance(name, str) or not re.fullmatch("[A-Za-z0-9_]{1,120}", name):
        raise ValueError("Use 1 to 120 letters, digits or underscores for the service name.")
    return name


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", value):
        raise ValueError("Use a single service or folder name with letters, digits, underscores or hyphens.")
    return value


def map_settings(values, defaults=None):
    if not isinstance(values, dict) or set(values) - SETTINGS:
        raise ValueError("Use only these map settings: " + ", ".join(sorted(SETTINGS)))
    for key, value in values.items():
        if type(value) is not int or value < (0 if key == "minInstancesPerNode" else 1):
            raise ValueError("Invalid instance count or timeout in seconds for " + key)
    merged = {**(defaults or {}), **values}
    if "maxInstancesPerNode" in merged and int(merged.get("minInstancesPerNode", 0)) > int(merged["maxInstancesPerNode"]):
        raise ValueError("Minimum instances cannot exceed maximum instances.")
    return values


def configuration(path, suite):
    if not path:
        return {}
    if not path.lower().endswith(".json"):
        raise ValueError("Select an advanced configuration JSON file.")
    with open(path, encoding="utf-8-sig") as src:
        data = json.load(src)
    if not isinstance(data, dict) or not data:
        raise ValueError("A non-empty JSON object is required.")
    if suite:
        services = data.get("routingServices")
        if not isinstance(services, dict) or not any(isinstance(services.get(k), dict) and services[k]
                                                    for k in ("mapServices", "gpServices")):
            raise ValueError("Use an Esri routingServices properties file with mapServices or gpServices.")
        return data
    return map_settings(data)


def network_path(nd, workspace, folder, supplied, copy):
    """Resolve the planned path before creating a copy. Preserve database and owner qualification."""
    from .routing_services import relative_path

    database = workspace.lower().endswith(".sde")
    if database and (copy or folder):
        raise ValueError("Use a database data store item for .sde networks. Clear file copy and folder settings.")
    if copy and not folder:
        raise ValueError("Select a data store folder to copy the file geodatabase.")
    if supplied:
        if not supplied.startswith("/") or "\\" in supplied or any(p in ("", ".", "..") for p in supplied[1:].split("/")):
            raise ValueError("Use a relative network path starting with / and forward slashes only.")
        if copy:
            # The folder can be below the registered root. The extra path must then name its last folders.
            planned = relative_path(nd, os.path.dirname(workspace)).lower()
            parent = supplied.lower()[:-len(planned)]
            if (parent + planned != supplied.lower()
                    or not folder.replace("\\", "/").rstrip("/").lower().endswith(parent)):
                raise ValueError("The network path does not match the planned geodatabase copy.")
        return supplied
    if database:
        return relative_path(nd, workspace)
    if not folder and not copy:
        raise ValueError("Set the network path in the data store, or the data store folder.")
    return relative_path(nd, os.path.dirname(workspace) if copy else folder)


def _location(connection):
    """Server and database of a manifest connection string. Never return users, passwords or unknown keys."""
    pairs = [part.split("=", 1) for part in str(connection or "").split(";") if "=" in part]
    return {key.strip().upper(): value.strip() for key, value in pairs
            if key.strip().upper() in ("SERVER", "INSTANCE", "DATABASE") and value.strip()}


def check_manifest(manifest, network_name, reference):
    """Check the data mode of the network and report where the server reads it.

    Ignore auxiliary NA tables: only the database containing the network counts.
    A registered data store can map the publisher's database to another one, and
    the registration is not in the manifest, so a different location is reported
    with same_location=False instead of being rejected. Within one database a
    different owner or parent database is a different dataset.
    """
    def name_parts(value):
        return value.replace("\\", "/").rsplit("/", 1)[-1].casefold().split(".")
    def conflicts(value):
        return any(a != b for a, b in zip(reversed(name_parts(value)), reversed(wanted)))
    wanted = name_parts(network_name)
    matches = []
    for db in manifest.get("databases", []):
        names = [ds.get("onServerName") or "" for ds in db.get("datasets", [])]
        names = [name for name in names if name_parts(name)[-1] == wanted[-1]]
        if names:
            matches.append((db, min(names, key=conflicts)))  # Prefer the publisher's own dataset.
    if len(matches) != 1 or str(matches[0][0].get("byReference")).lower() != str(reference).lower():
        raise RestError("Cannot confirm the requested network data mode. Check the service manifest and registration.")
    database, name = matches[0]
    server = _location(database.get("onServerConnectionString"))
    publisher = _location(database.get("onPremiseConnectionString"))
    same = bool(server) and ({k: v.casefold() for k, v in server.items()}
                             == {k: v.casefold() for k, v in publisher.items()})
    if same and conflicts(name):
        raise RestError("The service uses a different dataset in the same database: %s. Check the service manifest." % name)
    return {"byReference": reference, "dataset": name, "same_location": same,
            "server": ";".join("%s=%s" % item for item in server.items()) or "not listed"}


def _items(service, name):
    if service.get("serviceName") != name or service.get("type") != "MapServer" or not any(
            ext.get("typeName") == "NAServer" and str(ext.get("enabled")).lower() == "true"
            for ext in service.get("extensions", [])):
        raise RestError("Expected a map service of the exact name with Network Analysis enabled.")
    items = (service.get("portalProperties") or {}).get("portalItems") or []
    return sorted(item["itemID"] for item in items if item.get("itemID"))


def target(client, folder, name, overwrite):
    """Read the existing server folder. A failed listing must never mean 'new'."""
    admin = client.server_url + "/admin/services/" + identifier(folder)
    services = client._post(admin, {}).get("services")
    service_identifier(name)
    if not isinstance(services, list):
        raise RestError("Select an existing server folder that this account can inspect.")
    found = [s for s in services if s["serviceName"].casefold() == name.casefold()]
    if not overwrite:
        if found:
            raise RestError("Service already exists. Choose another name or explicitly select Overwrite Existing Service.")
        return None
    if len(found) != 1 or found[0]["serviceName"] != name or found[0]["type"] != "MapServer":
        raise RestError("Overwrite needs one existing MapServer with the exact service name in this folder.")
    version = client._post(client.server_url + "/rest/info", {})
    parts = str(version.get("fullVersion") or version.get("currentVersion", "")).split(".")
    if len(parts) < 2 or not all(x.isdigit() for x in parts[:2]) or tuple(map(int, parts[:2])) < (11, 5):
        raise RestError("Overwrite Existing Service requires ArcGIS Server 11.5 or later.")
    service = client._post(admin + "/" + name + ".MapServer", {})
    ids = _items(service, name)
    if client.portal_url and not ids:
        raise RestError("Cannot verify the existing Portal item identity.")
    # A nonfederated server has no Portal IDs. Compare its definition again before submission.
    return ids, None if ids else service


class Upload:
    """A temporary server upload. ``job`` describes a job that may still read it."""

    def __init__(self, item):
        self.item = item
        self.job = None


@contextmanager
def uploaded(client, path, log):
    url = client.server_url + "/admin/uploads"
    item = client.upload(url + "/upload", path).get("item", {}).get("itemID")
    if not item or not re.fullmatch("[a-zA-Z0-9_-]+", item):
        raise RestError("Server did not return an upload ID.")
    upload = Upload(item)
    try:
        yield upload
    finally:
        if upload.job:
            log("Kept upload %s because its publication job may still be running. Check %s. "
                "Delete the upload in %s after the job ends." % (item, upload.job, url))
        else:
            # A successful job can consume the upload. Do not mask a job result or delete unrelated items.
            try:
                inventory = client._post(url, {})
                if any(i.get("itemID") == item for i in inventory["items"]):
                    client._post(url + "/" + item + "/delete", {})
            except (RestError, KeyError, TypeError, AttributeError, OSError):
                log("Could not confirm that upload %s was deleted. Check %s and delete it if it is still there." % (item, url))


def run_job(upload, submit, job_url, wait, log):
    """Submit a job and wait for it. Hold its upload, if any, until the job is known to have ended."""
    upload = upload or Upload(None)
    upload.job = "the server's publication jobs"  # A lost answer to submitJob can hide a running job.
    try:
        job = submit()
    except RequestRejected:
        upload.job = None
        raise
    upload.job = job_url(job)
    log("Publication job " + job)
    try:
        wait(job)
    except JobEnded:  # A refused status check says nothing about the job.
        upload.job = None
        raise
    upload.job = None
    return job


def _run_job(client, fields, log, upload):
    gp = client.server_url + "/rest/services/System/PublishingTools/GPServer/Publish%20Service%20Definition"

    def submit():
        job = client._post(gp + "/submitJob", fields).get("jobId")
        if not job or not re.fullmatch("[a-zA-Z0-9_-]+", job):
            raise RestError("No publication job ID. Inspect server jobs before retrying.")
        return job

    def job_url(job):
        return gp + "/jobs/" + job

    return run_job(upload, submit, job_url,
                   lambda job: wait_for_job(client._post, job_url(job), poll=5, max_minutes=30), log)


def publish_map(client, sd, folder, name, reference, overwrite=False, settings=None, log=print, network_name="OSM_ND",
                expected=None):
    """Publish one already staged map, then verify the live service and network workspace."""
    values = map_settings({} if settings is None else settings)
    previous = target(client, folder, name, overwrite)
    if expected is not None and previous != expected:
        raise RestError("Overwrite target changed during staging. Review the existing service.")
    with uploaded(client, sd, log) as upload:
        cfg = client._post(client.server_url + "/admin/uploads/" + upload.item + "/serviceconfiguration.json", {})
        service = cfg.get("service", cfg)
        _items(service, name)
        service.update(map_settings(values, service))
        cfg["folderName"] = folder
        fields = {"in_sdp_id": upload.item, "in_config_overwrite": json.dumps(cfg)}
        if overwrite:
            if target(client, folder, name, True) != previous:
                raise RestError("Overwrite target changed during staging. Review the existing service.")
            fields["in_publish_options"] = json.dumps({"overwrite": True})
        job = _run_job(client, fields, log, upload)
    path = folder + "/" + name
    url = client.server_url + "/rest/services/" + path + "/NAServer"
    admin = client.server_url + "/admin/services/" + path + ".MapServer"
    log("Published " + url + ". Checking the service and its network source.")
    deployed = client._post(admin, {})
    ids = _items(deployed, name)
    if any(str(deployed.get(key)) != str(value) for key, value in values.items()):
        raise RestError("Published but server settings differ. Inspect " + url)
    if (client.portal_url and not ids) or (overwrite and ids != previous[0]):
        raise RestError("Published but Portal item identity could not be confirmed. Inspect " + url)
    manifest = admin + "/iteminfo/manifest/manifest.json"
    try:
        actual = client._post(manifest, {})
    except RestError:
        actual = client.get_manifest(manifest)
    source = check_manifest(actual, network_name, reference)
    return {"url": url, "itemIDs": ids, "jobId": job, **source}
