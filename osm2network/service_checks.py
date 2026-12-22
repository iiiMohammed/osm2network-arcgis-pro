"""Validate published routing services with one known, reachable pair of stops.

Use the caller's authenticated REST client. Send only fixed requests, never
follow a service-supplied URL, and keep server messages and locations out of
the report. GPServer discovery checks task availability without submitting jobs.
"""
import json
import math
from urllib.parse import urlsplit

from .routing_services import SOLVERS

_OD = "OriginDestinationCostMatrix"
MAP_SOLVERS = ("Route", "ClosestFacility", "ServiceArea", _OD)
_TASKS = {
    "Route": "FindRoutes",
    "ClosestFacility": "FindClosestFacilities",
    "ServiceArea": "GenerateServiceAreas",
    _OD: "GenerateOriginDestinationCostMatrix",
    "Location-Allocation": "SolveLocationAllocation",
    "VehicleRoutingProblem": "SolveVehicleRoutingProblem",
    "LastMileDelivery": "SolveLastMileDelivery",
}


def _number(value):
    return type(value) in (float, int) and -math.inf < value < math.inf


def _xy(point):
    return (isinstance(point, (list, tuple)) and len(point) >= 2
            and _number(point[0]) and -180 <= point[0] <= 180
            and _number(point[1]) and -90 <= point[1] <= 90)


def validate_points(points):
    """Check validation inputs before making any changes on a server."""
    if not (isinstance(points, (list, tuple)) and len(points) == 2
            and all(_xy(point) and len(point) == 2 for point in points)):
        raise ValueError("Provide two WGS84 locations as longitude, latitude pairs.")
    a, b = (tuple(map(float, point)) for point in points)
    if a == b:
        raise ValueError("Use two different locations connected by the network.")
    return a, b


def _locations(*points):
    return json.dumps({"type": "features", "features": [
        {"geometry": {"x": x, "y": y, "spatialReference": {"wkid": 4326}}}
        for x, y in points]})


def _request(solver, a, b, enterprise):
    line = "esriNAOutputLineTrueShape"
    if solver == "Route":
        return "Route/solve", dict(stops=_locations(a, b), returnRoutes="true",
                                   returnDirections="false", outputLines=line)
    if solver == "ClosestFacility":
        return "ClosestFacility/solveClosestFacility", dict(
            incidents=_locations(a), facilities=_locations(b), defaultTargetFacilityCount="1",
            travelDirection="esriNATravelDirectionToFacility", returnCFRoutes="true",
            returnDirections="false", outputLines=line)
    if solver == "ServiceArea":
        return "ServiceArea/solveServiceArea", dict(
            facilities=_locations(a), defaultBreaks="2", outputPolygons="esriNAOutputPolygonSimplified")
    # Enterprise uses the long name. The toolbox map has an ODCostMatrix layer.
    layer = _OD if enterprise else "ODCostMatrix"
    return layer + "/solveODCostMatrix", dict(
        origins=_locations(a), destinations=_locations(b), outputType="esriNAODOutputNoLines")


def _informative(message):
    """NAServer uses numbers: 0 to 3 are informative, 50 is a warning, 100 and above are errors.

    Esri's JavaScript SDK documents the same values in rest/support/NAMessage.
    """
    kind = message.get("type") if isinstance(message, dict) else None
    if type(kind) is int:
        return 0 <= kind <= 3
    return str(kind).lower().endswith(("informative", "info"))


def _response(post, url, name, **fields):
    try:
        data = post(url, dict(fields, f="json"))
    except Exception:
        # A transport exception may include request parameters or server details.
        raise ValueError(f"{name} request failed. Check the service URL, credentials and server logs.") from None
    if not isinstance(data, dict) or "error" in data or data.get("exceededTransferLimit"):
        raise ValueError(f"{name} returned an error or incomplete response.")
    messages = data.get("messages", [])
    if not isinstance(messages, list) or not all(map(_informative, messages)):
        raise ValueError(f"{name} returned a warning or error. Check the locations and server logs.")
    return data


def _geometry(solver, geometry):
    """Require a real path or nonzero closed rings in the requested WGS84 output."""
    polygon = solver == "ServiceArea"
    parts = geometry.get("rings" if polygon else "paths") if isinstance(geometry, dict) else None
    if not isinstance(parts, list) or not parts:
        raise ValueError(f"{solver} returned empty geometry.")
    for part in parts:
        if not isinstance(part, list) or not part or not all(_xy(p) for p in part):
            raise ValueError(f"{solver} returned invalid coordinates.")
        x, y = part[0][:2]
        if polygon:
            area = sum((a[0] - x) * (b[1] - y) - (b[0] - x) * (a[1] - y) for a, b in zip(part, part[1:]))
            if len(part) < 4 or part[0][:2] != part[-1][:2] or not area:
                raise ValueError("ServiceArea returned an open or empty polygon.")
        elif not any(p[:2] != part[0][:2] for p in part):
            raise ValueError(f"{solver} returned a zero-length path.")
    return sum(map(len, parts))


def _result(solver, data):
    key = {_OD: "odLines", "ServiceArea": "saPolygons"}.get(solver, "routes")
    output = data.get(key)
    rows = output.get("features") if isinstance(output, dict) else None
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or output.get("exceededTransferLimit")):
        raise ValueError(f"{solver} expected one {key} feature. Check the locations and network connectivity.")
    feature = rows[0]
    attrs = feature.get("attributes")
    if not isinstance(attrs, dict):
        raise ValueError(f"{solver} returned no attributes.")
    summary = {"check": "solve", "features": len(rows)}
    if solver != _OD:
        summary["vertices"] = _geometry(solver, feature.get("geometry"))
    if solver == "ServiceArea":
        if attrs.get("ToBreak") != 2:
            raise ValueError("ServiceArea did not return the requested break.")
        summary["break"] = 2
    else:
        totals = {k: v for k, v in attrs.items() if k.startswith("Total_") and _number(v) and v > 0}
        if not totals:
            raise ValueError(f"{solver} returned no positive travel cost. Check the locations and impedance.")
        summary["totals"] = totals
    return summary


def validate(post, base, points, solvers=MAP_SOLVERS, enterprise=False):
    """Solve selected NAServer analyses and check Enterprise GPServer tasks.

    Pass an authenticated post(url, fields) returning a JSON object, an HTTPS
    NAServer URL, two WGS84 (longitude, latitude) pairs and solver names. Use
    enterprise=True for the standard NetworkAnalysis services. Raises ValueError
    on a failed check. A 'task' result indicates discovery only.
    """
    base = base.rstrip("/") if isinstance(base, str) else ""
    url = urlsplit(base)
    if (url.scheme != "https" or not url.hostname or url.username is not None or "?" in base
            or "#" in base or not url.path.endswith("/NAServer")):
        raise ValueError("Use a clean HTTPS service URL ending in /NAServer.")
    allowed = SOLVERS if enterprise else MAP_SOLVERS
    if (not isinstance(solvers, (list, tuple)) or not solvers
            or any(s not in allowed for s in solvers) or len(set(solvers)) != len(solvers)):
        raise ValueError("Select supported solvers for this service without duplicates.")
    a, b = validate_points(points)
    results = {}
    if enterprise:
        gp = _response(post, base.rsplit("/", 1)[0] + "/GPServer", "NetworkAnalysis")
        tasks = gp.get("tasks")
        for solver in solvers:
            task = _TASKS[solver]
            if not isinstance(tasks, list) or task not in tasks:
                raise ValueError(f"NetworkAnalysis GPServer does not advertise {task}.")
            results[solver] = {"check": "task", "task": task}
    for solver in solvers:
        if solver in MAP_SOLVERS:
            path, fields = _request(solver, a, b, enterprise)
            data = _response(post, f"{base}/{path}", solver, **fields, outSR="4326",
                             ignoreInvalidLocations="false", returnEmptyResults="false")
            results.setdefault(solver, {}).update(_result(solver, data))
    return results
