"""Published routing checks using synthetic REST responses, no ArcGIS credentials."""
import json
import math

import pytest

from osm2network import service_checks as checks
from osm2network.routing_services import SOLVERS

BASE = "https://gis.example.com/server/rest/services/Routing/NetworkAnalysis/NAServer"
POINTS = [(50.2083, 26.2794), (50.1971, 26.3021)]
OD = "OriginDestinationCostMatrix"
TASKS = ["FindRoutes", "FindClosestFacilities", "GenerateServiceAreas", "GenerateOriginDestinationCostMatrix",
         "SolveLocationAllocation", "SolveVehicleRoutingProblem", "SolveLastMileDelivery"]


def reply(key, attrs, geometry=None):
    return {key: {"features": [{"attributes": attrs, "geometry": geometry}]}, "messages": []}


def fake_post(requests):
    def post(url, fields):
        requests.append((url, fields))
        if url.endswith("/GPServer"):
            return {"tasks": TASKS}
        if url.endswith("/solveODCostMatrix"):
            return reply("odLines", {"OriginID": 1, "DestinationID": 1, "Total_DriveTime": 6})
        if url.endswith("/solveServiceArea"):
            return reply("saPolygons", {"FromBreak": 0, "ToBreak": 2}, {
                "rings": [[[50, 26], [50, 27], [51, 27], [50, 26]]]})
        return reply("routes", {"Total_DriveTime": 6, "Total_Length": 3500, "Name": "omitted"},
                     {"paths": [[[50, 26], [51, 27]]]})
    return post


def test_standalone_solves_selected_layers_with_wgs84_inputs():
    requests = []
    result = checks.validate(fake_post(requests), BASE + "/", POINTS)
    assert set(result) == set(checks.MAP_SOLVERS)
    assert result["Route"]["totals"] == {"Total_DriveTime": 6, "Total_Length": 3500}
    assert result["ClosestFacility"]["vertices"] == 2
    assert result[OD]["totals"] == {"Total_DriveTime": 6}
    assert result["ServiceArea"] == {"check": "solve", "vertices": 4, "features": 1, "break": 2}
    assert "omitted" not in json.dumps(result)
    calls = {url[len(BASE):]: fields for url, fields in requests}
    assert len(calls) == len(requests) == 4
    for url, fields in requests:
        assert url.startswith(BASE + "/")
        assert fields["f"] == "json" and fields["outSR"] == "4326"
        assert fields["returnEmptyResults"] == fields["ignoreInvalidLocations"] == "false"
    route = calls["/Route/solve"]
    cf = calls["/ClosestFacility/solveClosestFacility"]
    area = calls["/ServiceArea/solveServiceArea"]
    matrix = calls["/ODCostMatrix/solveODCostMatrix"]
    assert route["returnRoutes"] == cf["returnCFRoutes"] == "true"
    assert cf["travelDirection"] == "esriNATravelDirectionToFacility"
    assert cf["incidents"] == area["facilities"] == matrix["origins"]
    assert cf["facilities"] == matrix["destinations"]
    assert area["defaultBreaks"] == "2" and matrix["outputType"] == "esriNAODOutputNoLines"
    stops = json.loads(route["stops"])["features"]
    assert stops == json.loads(cf["incidents"])["features"] + json.loads(cf["facilities"])["features"]
    assert [s["geometry"] for s in stops] == [{"x": x, "y": y, "spatialReference": {"wkid": 4326}} for x, y in POINTS]


def test_enterprise_checks_tasks_and_uses_standard_layer_names():
    requests = []
    result = checks.validate(fake_post(requests), BASE, POINTS, SOLVERS, enterprise=True)
    assert requests[0] == (BASE.replace("/NAServer", "/GPServer"), {"f": "json"})
    assert len(requests) == 5
    assert BASE + "/OriginDestinationCostMatrix/solveODCostMatrix" in dict(requests)
    assert {r["task"] for r in result.values()} == set(TASKS)
    for solver in SOLVERS:
        assert result[solver]["check"] == ("solve" if solver in checks.MAP_SOLVERS else "task")


def test_only_selected_solvers_are_required_and_probed():
    requests = []
    checks.validate(fake_post(requests), BASE, POINTS, ["ServiceArea"])
    assert [url for url, _ in requests] == [BASE + "/ServiceArea/solveServiceArea"]
    with pytest.raises(ValueError, match="SolveLastMileDelivery"):
        checks.validate(lambda *_: {"tasks": []}, BASE, POINTS, ["LastMileDelivery"], enterprise=True)


@pytest.mark.parametrize("points", [
    None, [], [(4, 52)], [(0, 0), [0, 0]], [(4, 52), (4, 53, 54)], [(181, 52), (5, 55)],
    [(4, 52), (-5, -91)], [(4, math.nan), (5, 55)], [(math.inf, 52), (5, 55)], [(False, 52), (5, 55)],
    [("4", 52), (5, 55)], [(4, 52), (5, 55), (6, 54)],
])
def test_bad_points_rejected_before_network_io(points):
    with pytest.raises(ValueError, match="WGS84|different"):
        checks.validate(None, BASE, points)


@pytest.mark.parametrize("solvers", [[], ["Route", "Route"], ["LastMileDelivery"], ["Unknown"]])
def test_invalid_standalone_selection(solvers):
    with pytest.raises(ValueError, match="solvers"):
        checks.validate(None, BASE, POINTS, solvers)


@pytest.mark.parametrize("base", [
    BASE.replace("https:", "http:"), BASE + "?token=value", BASE.replace("gis.", "user@gis."),
    BASE + "#fragment", BASE + "/Route", "/NAServer", None,
])
def test_invalid_url(base):
    with pytest.raises(ValueError, match="URL"):
        checks.validate(None, base, POINTS)


@pytest.mark.parametrize("solver,output", [
    ("Route", None),
    ("Route", {"routes": {"features": []}}),
    (OD, {"odLines": {"features": [{"attributes": {"Total_DriveTime": 1}}], "exceededTransferLimit": True}}),
    ("ClosestFacility", reply("routes", {"Total_Length": 4}, {"paths": [[[1, 1], [1, 1]]]})),
    ("Route", reply("routes", {"Total_DriveTime": 3}, {"paths": [[[1, 1], [2, math.nan]]]})),
    ("Route", reply("routes", {"Total_Length": 0}, {"paths": [[[1, 1], [2, 2]]]})),
    ("ServiceArea", reply("saPolygons", {"ToBreak": 2}, {"rings": []})),
    ("ServiceArea", reply("saPolygons", {"ToBreak": 2}, {"rings": [[[1, 1], [2, 2], [3, 3], [1, 1]]]})),
    ("ServiceArea", reply("saPolygons", {"ToBreak": 2}, {"rings": [[[1, 1], [2, 1], [2, 2], [1, 2]]]})),
    ("ServiceArea", reply("saPolygons", {"ToBreak": 9}, {"rings": [[[1, 1], [2, 1], [2, 2], [1, 1]]]})),
    (OD, reply("odLines", {"OriginID": 1, "DestinationID": 1})),
    (OD, reply("odLines", {"Total_DriveTime": math.inf})),
    (OD, reply("odLines", {"Total_DriveTime": -1})),
])
def test_failed_solve_despite_successful_response(solver, output):
    with pytest.raises(ValueError, match=solver):
        checks.validate(lambda *_: output, BASE, POINTS, [solver])


@pytest.mark.parametrize("body", [
    {"error": {"message": "private"}}, {"exceededTransferLimit": True},
    {"messages": [{"type": "esriNAServerMessageTypeWarning", "description": "private"}]},
    {"messages": [{"type": "esriNAServerMessageTypeError", "description": "private"}]},
    *({"messages": [{"type": kind, "description": "private"}]} for kind in (-1, 50, 100, 101, 200, True, None)),
])
def test_service_warnings_and_errors_cannot_be_hidden_by_a_valid_feature(body):
    response = dict(reply("odLines", {"Total_DriveTime": 1}), **body)
    with pytest.raises(ValueError, match=OD) as error:
        checks.validate(lambda *_: response, BASE, POINTS, [OD])
    assert "private" not in str(error.value)


@pytest.mark.parametrize("kind", [0, 1, 2, 3, "esriJobMessageTypeInformative"])
def test_informative_messages_are_accepted(kind):
    response = dict(reply("odLines", {"Total_DriveTime": 1}), messages=[{"type": kind, "description": "note"}])
    assert checks.validate(lambda *_: response, BASE, POINTS, [OD])[OD]["totals"] == {"Total_DriveTime": 1}


def test_transport_error_keeps_credentials_private():
    def post(*_):
        raise OSError("private")
    with pytest.raises(ValueError, match="Route") as error:
        checks.validate(post, BASE, POINTS, ["Route"])
    assert "private" not in str(error.value)
