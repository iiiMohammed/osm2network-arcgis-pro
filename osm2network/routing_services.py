"""Publish a network dataset as ArcGIS Enterprise routing services.

ArcGIS Enterprise 11.0 and later publish the standard routing services (the
GPServer and NAServer services listed under Organization > Settings >
Utility services > Directions and Routing) from a network dataset with the
``Publish Routing Services`` task of the ``System/PublishingTools`` service.
That is the same task the portal runs for "Configure routing services >
A network dataset", and it registers the services as the portal's routing
utility services.

This module holds the parts that do not need arcpy, so they can be tested
anywhere: the readiness checks that mirror the task's own checks, the
relative path of the network in its data store, and a small REST client for
the task. Standard library only.
"""
import http.client
import json
import os
import uuid
import posixpath
import time
import urllib.error
import urllib.parse
import urllib.request

SOLVERS = ("Route", "ClosestFacility", "ServiceArea", "OriginDestinationCostMatrix",
           "Location-Allocation", "VehicleRoutingProblem", "LastMileDelivery")
DEFAULT_SOLVERS = SOLVERS
PUBLISH_TASK = "System/PublishingTools/GPServer/Publish Routing Services"
TOKEN_MINUTES = 180  # the task asks for a token valid for at least 120 minutes

TIME_UNITS = {"Seconds", "Minutes", "Hours", "Days"}
DISTANCE_UNITS = {"Inches", "Feet", "Yards", "Miles", "Millimeters", "Centimeters", "Meters",
                  "Kilometers", "NauticalMiles", "Decimeters"}


def _unit(u):
    """'esriNAUMinutes' or 'Minutes' -> 'Minutes'."""
    u = str(u or "")
    return u[len("esriNAU"):] if u.startswith("esriNAU") else u


def readiness(info):
    """Check a network description against what Publish Routing Services needs.

    ``info`` is a dict with:

    * ``attributes``: list of ``{"name", "usage", "units"}`` (usage is ``Cost``,
      ``Restriction``, ``Descriptor`` or ``Hierarchy``),
    * ``travel_modes``: list of ``{"name", "impedance", "time", "distance"}``,
    * ``directions``: whether the network supports directions,
    * ``time_zone``: the time zone attribute name or empty,
    * ``geodatabase``: whether the network is stored in a geodatabase.

    Returns a list of ``(level, code, message)`` where level is ``ERROR`` or
    ``WARNING`` and code is the ArcGIS Enterprise message code.
    """
    out = []
    costs = [a for a in info.get("attributes", []) if a.get("usage") == "Cost"]
    time_costs = {a["name"] for a in costs if _unit(a.get("units")) in TIME_UNITS}
    dist_costs = {a["name"] for a in costs if _unit(a.get("units")) in DISTANCE_UNITS}
    names = {a["name"] for a in info.get("attributes", [])}
    modes = info.get("travel_modes", [])

    if not info.get("geodatabase", True):
        out.append(("ERROR", 30270, "The network dataset is not stored in a geodatabase."))
    if not info.get("directions"):
        out.append(("ERROR", 30055, "The network dataset does not support directions."))
    if not modes:
        out.append(("ERROR", 30253, "The network dataset has no travel modes."))
    if not time_costs:
        out.append(("ERROR", 30266, "The network dataset has no time-based cost attribute."))
    if not dist_costs:
        out.append(("ERROR", 30267, "The network dataset has no distance-based cost attribute."))
    if not info.get("time_zone"):
        out.append(("ERROR", 30353, "The network dataset has no time zone attribute."))
    if modes and not any(m.get("time") in time_costs and m.get("distance") in dist_costs for m in modes):
        out.append(("ERROR", 30358, "No travel mode has both a time-based and a distance-based attribute."))
    if not any(a.get("usage") == "Hierarchy" for a in info.get("attributes", [])):
        out.append(("WARNING", 0, "The network dataset has no hierarchy; long routes solve more slowly."))
    if "WalkTime" not in names and not any(m.get("type") == "WALK" for m in modes):
        out.append(("WARNING", 30272, "No WalkTime cost attribute or walking travel mode."))
    if "TruckTravelTime" not in names and not any(m.get("type") == "TRUCK" for m in modes):
        out.append(("WARNING", 30271, "No TruckTravelTime cost attribute or truck travel mode: "
                                      "do not use the Truck Time impedance with these services."))
    return out


def relative_path(network_path, datastore_root):
    """Path of a network dataset relative to a folder data store, as the task wants it.

    ``C:\\data\\osm\\Khobar.gdb\\OSM\\OSM_ND`` in a data store that points at
    ``C:\\data`` gives ``/osm/Khobar.gdb/OSM/OSM_ND``.
    """
    def parts(p):
        return [x for x in p.replace("\\", "/").split("/") if x]

    net, root = parts(network_path), parts(datastore_root)
    if [p.lower() for p in net[:len(root)]] != [p.lower() for p in root] or len(net) <= len(root):
        raise ValueError("%s is not inside the data store folder %s" % (network_path, datastore_root))
    return "/" + posixpath.join(*net[len(root):])


def publish_request(datastore_id, path, service_folder="Routing", solvers=DEFAULT_SOLVERS):
    """Form fields for the Publish Routing Services submitJob request (without the token)."""
    if not datastore_id:
        raise ValueError("A data store item ID is required.")
    if not path.startswith("/"):
        raise ValueError("The network path in the data store must start with '/': " + path)
    if not service_folder or service_folder.strip("/") == "":
        raise ValueError("Routing services cannot be published to the root folder.")
    bad = [s for s in solvers if s not in SOLVERS + ("SnapToRoads",)]
    if bad:
        raise ValueError("Unknown solver types: " + ", ".join(bad))
    return {
        "networkDataset": json.dumps({"datastoreId": datastore_id, "path": path}),
        "serviceFolder": service_folder,
        "solverTypes": json.dumps(list(solvers)),
        "f": "json",
    }


class RestError(Exception):
    pass


class RequestRejected(RestError):
    """The server refused the request, so it did not act on it."""


class JobEnded(RestError):
    """The server reported that a job ended without success."""


# HTTP or ArcGIS error codes that prove refusal. Others can also come from a gateway after the server
# accepted the request: 408, 409, 429, every 5xx, and 404 from a site machine that is still starting.
_REFUSED = {"400", "401", "403", "405", "413", "498", "499"}


def _error_kind(code, req, answered):
    """After a redirect the first request may have been accepted, so an error proves nothing about it.

    urllib sets redirect_dict on a redirected request. The URL alone misses a redirect to the same URL.
    """
    redirected = hasattr(req, "redirect_dict") or req.full_url != answered
    return RequestRejected if str(code) in _REFUSED and not redirected else RestError


MAX_FAILED_POLLS = 12  # consecutive
_RUNNING = {"esriJobNew", "esriJobSubmitted", "esriJobWaiting", "esriJobExecuting", "esriJobCancelling", "esriJobDeleting"}
_ENDED = {"esriJobFailed", "esriJobCancelled", "esriJobTimedOut", "esriJobDeleted"}


def wait_for_job(post, url, log=None, poll=10, max_minutes=180, sleep=None):
    """Follow a geoprocessing job until the server reports how it ended.

    A gateway or network failure says nothing about the job, so up to
    MAX_FAILED_POLLS - 1 consecutive polls may fail. JobEnded means the job is
    over. Any other RestError leaves its state unknown: it may still be running.
    """
    job = url.rsplit("/", 1)[-1]
    seen = failed = 0
    reason = "no final status after %s minutes" % max_minutes
    deadline = time.time() + max_minutes * 60
    for _ in range(max(1, int(max_minutes * 60 / poll))):
        try:
            out = post(url, {"f": "json", "returnMessages": "true"})
            status = out.get("jobStatus")
            if status != "esriJobSucceeded" and status not in _RUNNING | _ENDED:
                raise RestError("Unexpected job status: %s" % status)
            failed = 0
        except RestError as exc:
            failed += 1
            if failed >= MAX_FAILED_POLLS:
                reason = "%d status checks failed in a row, the last with: %s" % (failed, exc)
                break
        else:
            if log:
                messages = out.get("messages", [])
                for m in messages[seen:]:
                    log("%s: %s" % (m.get("type", "").replace("esriJobMessageType", ""), m.get("description", "")))
                seen = len(messages)
            if status == "esriJobSucceeded":
                return out
            if status in _ENDED:
                raise JobEnded("Publication job %s ended with %s. Check server logs." % (job, status))
        if time.time() > deadline:
            break
        (sleep or time.sleep)(poll)
    raise RestError("Publication job %s may still be running (%s). Check its status at %s and the target "
                    "service folder before retrying." % (job, reason, url))


def endpoint(value):
    """Never put credentials, tokens or untrusted query strings into a service URL."""
    parts = urllib.parse.urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.query
            or parts.fragment or "\\" in value or any(x.isspace() for x in value)):
        raise ValueError("Use a trusted HTTPS base URL without credentials, a query or a fragment.")
    return value.rstrip("/")


class Client:
    """ArcGIS REST client for one trusted server and optionally its Portal."""

    def __init__(self, portal_url, server_url, opener=None, timeout=120):
        self.portal_url = endpoint(portal_url) if portal_url else None
        self.server_url = endpoint(server_url)
        self.referer = self.portal_url or self.server_url
        self.token = None
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

    def _post(self, url, fields):
        if not any(base and url.startswith(base + "/") for base in (self.server_url, self.portal_url)):
            raise ValueError("Unexpected REST destination.")
        data = {"f": "json", **fields}
        if self.token:
            data["token"] = self.token
        req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode("utf-8"),
                                     headers={"Referer": self.referer,
                                              "Content-Type": "application/x-www-form-urlencoded"})
        return self._read(req, self.timeout)

    def _read(self, req, timeout):
        try:
            with self._open(req, timeout=timeout) as resp:
                out = json.load(resp)
                answered = getattr(resp, "url", req.full_url)
        except urllib.error.HTTPError as e:
            raise _error_kind(e.code, req, e.filename)("HTTP %s from %s" % (e.code, req.full_url)) from None
        except (OSError, ValueError, http.client.HTTPException):
            raise RestError("No valid JSON response from " + req.full_url) from None
        if not isinstance(out, dict):
            raise RestError("Unexpected answer from " + req.full_url)
        if "error" in out or out.get("status") in ("failed", "failure", "error"):
            err = out["error"] if isinstance(out.get("error"), dict) else out
            code = str(err.get("code", ""))
            message = "Invalid token" if code == "498" else "Check permissions and server logs."
            kind = _error_kind(code, req, answered)
            raise kind("ArcGIS error %s at %s. %s" % (code, req.full_url, message))
        return out

    def get_manifest(self, url):
        """Some sites serve the static manifest only over GET. Keep tokens out of URLs."""
        if not url.startswith(self.server_url + "/admin/services/") or not url.endswith("/iteminfo/manifest/manifest.json"):
            raise ValueError("Unexpected manifest URL.")
        # Do not send authorization headers across redirects.
        req = urllib.request.Request(url + "?f=json", headers={"Referer": self.referer})
        req.add_unredirected_header("X-Esri-Authorization", "Bearer " + self.token)
        return self._read(req, self.timeout)

    def upload(self, url, path):
        """Stream a multipart administrator upload, keeping large copies out of RAM."""
        if url != self.server_url + "/admin/uploads/upload" or not self.token:
            raise RestError("Sign in to the target server before uploading.")
        boundary = uuid.uuid4().hex
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".sd", ".json"):
            raise ValueError("Only service definitions and configuration JSON can be uploaded.")
        header = (f'--{boundary}\r\nContent-Disposition: form-data; name="f"\r\n\r\njson\r\n'
                  f'--{boundary}\r\nContent-Disposition: form-data; name="token"\r\n\r\n{self.token}\r\n'
                  f'--{boundary}\r\nContent-Disposition: form-data; name="itemFile"; filename="routing{ext}"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n').encode()
        tail = f"\r\n--{boundary}--\r\n".encode()

        def stream(src):
            yield header
            yield from iter(lambda: src.read(1024 * 1024), b"")
            yield tail

        with open(path, "rb") as src:
            size = os.fstat(src.fileno()).st_size + len(header) + len(tail)
            req = urllib.request.Request(url, data=stream(src), headers={
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "Content-Length": str(size), "Referer": self.referer})
            return self._read(req, max(self.timeout, 900))

    def sign_in(self, username, password, minutes=TOKEN_MINUTES, require_long_token=True):
        url = (self.portal_url + "/sharing/rest/generateToken" if self.portal_url
               else self.server_url + "/admin/generateToken")
        out = self._post(url, {"username": username, "password": password, "client": "referer",
                               "referer": self.referer, "expiration": minutes})
        if not out.get("token"):
            raise RestError("No token returned. Check the server URL and sign-in method.")
        if require_long_token and out.get("expires"):
            left = (int(out["expires"]) / 1000.0 - time.time()) / 60.0
            if left < 120:
                raise RestError("The portal gives tokens valid for %d minutes. Publish Routing Services needs "
                                "at least 120. Check the maximum token duration." % left)
        self.token = out["token"]
        return self.token

    def task_url(self):
        return "%s/rest/services/%s" % (self.server_url, urllib.parse.quote(PUBLISH_TASK))

    def submit(self, fields):
        out = self._post(self.task_url() + "/submitJob", fields)
        if "jobId" not in out:
            raise RestError("The publishing task did not return a job ID.")
        return out["jobId"]

    def job_url(self, job_id):
        return "%s/jobs/%s" % (self.task_url(), job_id)

    def wait(self, job_id, log=print, poll=10, max_minutes=180, sleep=None):
        return wait_for_job(self._post, self.job_url(job_id), log, poll, max_minutes, sleep)


def portal_steps(network_path, datastore_hint, service_folder):
    """Plain-text steps for publishing from the portal website instead."""
    return "\n".join([
        "Publish from the portal website (ArcGIS Enterprise 11.0 or later):",
        "1. Copy the file geodatabase that holds %s to the same folder on every machine of" % network_path,
        "   the ArcGIS Server site that will host the services (the server needs a Network Analyst license).",
        "2. In the portal, Content > New item > Data store > Folder: register that folder (%s)." % datastore_hint,
        "3. Organization > Settings > Utility services > Directions and Routing > Configure routing services.",
        "4. Choose 'A network dataset that I'd like to publish', pick the data store item and the server,",
        "   and enter the network dataset relative path shown above.",
        "5. Service folder: %s. Keep every service type on. Click Publish Routing Services." % service_folder,
        "The portal fills in every routing utility service URL when it finishes.",
        "Leave the Traffic map image layer empty: OpenStreetMap has no live traffic.",
    ])
