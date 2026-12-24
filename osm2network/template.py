"""Turn a plain network dataset template into the OSM routing template.

ArcGIS Pro exports a template for a plain network (Length only) with
CreateTemplateFromNetworkDataset. This module adds to that XML:

* cost attributes DriveTime, WalkTime, BikeTime (minutes, from the edge fields),
* restrictions for one-way streets and per-mode access,
* three travel modes (Driving, Walking, Cycling),
* what ArcGIS Enterprise needs to publish routing services from the network:
  driving directions (street names from the ``name`` and ``ref`` fields, a
  RoadClass descriptor), a Hierarchy attribute from the highway class and,
  optionally, a TimeZoneID attribute that points at a one-row TimeZones table.

Working on Pro's own export keeps the XML in the exact schema of the running
Pro version. Standard library only.
"""
import json
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

FS = "{68055FC4-37D5-4BD0-81A5-CD177A29759C}"   # Field Script evaluator
CONST = "{318C4B91-F5D2-467A-996C-0AB51B0D8FF2}"  # Constant evaluator
PRELOGIC = "def v(x):\n    return x if x is not None else 0.0"

COSTS = [("DriveTime", "!car_min!"), ("WalkTime", "!walk_min!"), ("BikeTime", "!bike_min!")]
# cost -> expression on the barrier / traffic control points (junction source), seconds -> minutes
JUNCTION_COSTS = {"DriveTime": "v(!delay_s!) / 60.0"}
# name -> (expression along digitized, expression against digitized[, restriction usage])
# Usage -1 prohibits; a positive value avoids, multiplying the cost (Esri scale:
# 5 avoid high, 2 avoid medium, 1.3 avoid low).
PROHIBITED = -1
AVOID_HIGH = 5
AVOID_MEDIUM = 2
RESTR = [
    ("Driving: Oneway", "!oneway! == 'TF'", "!oneway! == 'FT'"),
    ("Driving: Not Allowed", "!car_ok! != 1", "!car_ok! != 1"),
    ("Walking: Not Allowed", "!foot_ok! != 1", "!foot_ok! != 1"),
    ("Cycling: Not Allowed", "!bike_ok! != 1", "!bike_ok! != 1"),
    ("Cycling: Oneway", "!bike_oneway! == 'TF'", "!bike_oneway! == 'FT'"),
    # private roads, gated compounds, destination-only streets: usable at the
    # start or end of a route, avoided for through traffic
    ("Driving: Avoid Private Roads", "!car_prv! == 1", "!car_prv! == 1", AVOID_HIGH),
    ("Walking: Avoid Private Roads", "!foot_prv! == 1", "!foot_prv! == 1", AVOID_HIGH),
    ("Cycling: Avoid Private Roads", "!bike_prv! == 1", "!bike_prv! == 1", AVOID_HIGH),
    ("Driving: Avoid Unpaved Roads", "!unpaved! == 1", "!unpaved! == 1", AVOID_HIGH),
    # not in the default travel modes; turn it on in a custom travel mode
    ("Driving: Avoid Toll Roads", "!toll! == 1", "!toll! == 1", AVOID_MEDIUM),
    # motorways and motorroads; Esri's default usage is avoid medium
    ("Driving: Avoid Limited Access Roads", "!limited! == 1", "!limited! == 1", AVOID_MEDIUM),
    ("Walking: Avoid Stairways", "!highway! == 'steps'", "!highway! == 'steps'", AVOID_HIGH),
]


def restriction_usage(r):
    return r[3] if len(r) > 3 else PROHIBITED


def prop(key, vtype, value):
    return ("<PropertySetProperty xsi:type='typens:PropertySetProperty'><Key>%s</Key>"
            "<Value xsi:type='%s'>%s</Value></PropertySetProperty>" % (key, vtype, escape(str(value))))


def pset(*props):
    return ("<NetworkEvaluatorData xsi:type='typens:PropertySet'><PropertyArray "
            "xsi:type='typens:ArrayOfPropertySetProperty'>%s</PropertyArray></NetworkEvaluatorData>" % "".join(props))


def attr(i, name, units, dtype, usage, restriction, restriction_usage=PROHIBITED, time_aware=False):
    params = ("<NetworkAttributeParameter xsi:type='typens:NetworkAttributeParameter'><Name>Restriction Usage</Name>"
              "<VarType>5</VarType><Value xsi:type='xs:double'>%s</Value><DefaultValue xsi:type='xs:double'>%s</DefaultValue>"
              "<ParameterUsageType>esriNAPUTRestriction</ParameterUsageType></NetworkAttributeParameter>"
              % (restriction_usage, restriction_usage)) if restriction else ""
    return ("<EvaluatedNetworkAttribute xsi:type='typens:EvaluatedNetworkAttribute'><ID>%d</ID><Name>%s</Name>"
            "<Units>%s</Units><DataType>%s</DataType><UsageType>%s</UsageType><UserData xsi:nil='true'/>"
            "<UseByDefault>false</UseByDefault><AttributeParameters xsi:type='typens:ArrayOfNetworkAttributeParameter'>%s"
            "</AttributeParameters><TimeAware>%s</TimeAware></EvaluatedNetworkAttribute>"
            % (i, escape(name), units, dtype, usage, params, "true" if time_aware else "false"))


def default_assign(name, vtype, value, elem):
    return ("<NetworkAssignment xsi:type='typens:NetworkAssignment'><IsDefault>true</IsDefault><ID>-1</ID>"
            "<NetworkAttributeName>%s</NetworkAttributeName><NetworkElementType>%s</NetworkElementType>"
            "<NetworkEvaluatorCLSID>%s</NetworkEvaluatorCLSID><NetworkEdgeDirection>esriNEDNone</NetworkEdgeDirection>%s"
            "</NetworkAssignment>"
            % (escape(name), elem, CONST, pset(prop("Version", "xs:short", 1), prop("ConstantValue", vtype, value))))


def source_assign(name, direction, expr, prelogic="", source="roads"):
    return ("<NetworkAssignment xsi:type='typens:NetworkAssignment'><IsDefault>false</IsDefault><ID>-1</ID>"
            "<NetworkAttributeName>%s</NetworkAttributeName><NetworkSourceName>%s</NetworkSourceName>"
            "<NetworkEvaluatorCLSID>%s</NetworkEvaluatorCLSID><NetworkEdgeDirection>%s</NetworkEdgeDirection>%s"
            "</NetworkAssignment>" % (escape(name), escape(source), FS, direction,
                                      pset(prop("Version", "xs:short", 2), prop("Expression", "xs:string", expr),
                                           prop("PreLogic", "xs:string", prelogic), prop("Language", "xs:string", "Python"))))


# OSM highway value -> Esri road class used by directions
# (1 local, 2 highway, 3 ramp, 4 ferry, 5 roundabout, 6 major road)
ROAD_CLASS_PRELOGIC = (
    "def road_class(h, r):\n"
    "    h = h or ''\n"
    "    if r == 1:\n"
    "        return 5\n"
    "    if h == 'ferry':\n"
    "        return 4\n"
    "    if h in ('motorway', 'trunk'):\n"
    "        return 2\n"
    "    if h.endswith('_link'):\n"
    "        return 3\n"
    "    if h in ('primary', 'secondary'):\n"
    "        return 6\n"
    "    return 1")


def upgrade_sources(xml, names):
    """Check actual network membership before replacing any similarly named classes."""
    root = ET.fromstring(xml)
    for kind, expected in zip(("Edge", "Junction", "Turn"), names):
        path = f"{kind}FeatureSources/{kind}FeatureSource"
        actual = [node.findtext("Name", "").lower() for node in root.findall(path)]
        if actual != [expected.lower()]:
            raise ValueError(f"Upgrade requires exactly one {kind} source named {expected}.")
    zone = root.findtext("TimeZoneTableName")
    profiles = root.findtext(".//ProfilesTableName")
    join = root.findtext(".//JoinTableName")
    if zone and zone != TIME_ZONE_TABLE:
        raise ValueError("Unsupported time zone table: " + zone)
    if (profiles or join) and (profiles, join) != (TRAFFIC_PROFILES_TABLE, TRAFFIC_JOIN_TABLE):
        raise ValueError("Upgrade requires the standard historical traffic profile and join tables.")
    return bool(zone), bool(profiles)


def upgrade_road_class(xml, roads):
    """Patch only the two stock RoadClass evaluators in an exported template.

    Do not reserialize the document: Pro uses namespace prefixes in attribute
    values, and exports may contain custom modes and other user settings.
    """
    legacy = ROAD_CLASS_PRELOGIC.replace("    if h == 'ferry':\n        return 4\n", "")
    directions = []

    def patch(match):
        block = match.group()
        if "<NetworkAttributeName>RoadClass</NetworkAttributeName>" not in block:
            return block
        # xsi:type uses the namespace declared on the document root.
        assignment = ET.fromstring('<root xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                                   + block + '</root>')[0]
        if assignment.findtext("IsDefault") == "true":
            return block
        props = {p.findtext("Key"): p.findtext("Value") for p in assignment.iter("PropertySetProperty")}
        code = props.get("PreLogic", "").replace("\r", "").strip()
        if (props.get("Expression") != "road_class(!highway!, !roundabout!)"
                or code not in (legacy, ROAD_CLASS_PRELOGIC)
                or assignment.findtext("NetworkSourceName", "").lower() != roads.lower()
                or assignment.findtext("NetworkEvaluatorCLSID") != FS):
            raise ValueError("Custom RoadClass evaluator. Use Refresh or create a separate network.")
        directions.append(assignment.findtext("NetworkEdgeDirection"))
        if code == ROAD_CLASS_PRELOGIC:
            return block
        patched, count = re.subn(r"(<Key>PreLogic</Key>\s*<Value[^>]*>).*?(</Value>)",
                                 lambda m: m[1] + escape(ROAD_CLASS_PRELOGIC) + m[2], block, flags=re.S)
        if count != 1:
            raise ValueError("Unexpected RoadClass PreLogic format.")
        return patched

    result = re.sub(r"<NetworkAssignment\b[^>]*>.*?</NetworkAssignment>", patch, xml, flags=re.S)
    if len(directions) != 2 or set(directions) != {"esriNEDAlongDigitized", "esriNEDAgainstDigitized"}:
        raise ValueError("Both OSM2Network RoadClass directions are required to upgrade.")
    return result


# OSM highway value -> hierarchy level (1 most important)
HIERARCHY_PRELOGIC = (
    "def level(h):\n"
    "    h = (h or '').replace('_link', '')\n"
    "    if h in ('motorway', 'trunk'):\n"
    "        return 1\n"
    "    if h in ('primary', 'secondary'):\n"
    "        return 2\n"
    "    return 3")
HIERARCHY_MAX_VALUES = (1, 2, 3)
TIME_ZONE_ATTRIBUTE = "TimeZoneID"
TIME_ZONE_TABLE = "TimeZones"
DIRECTIONS_LENGTH = "Length"
DIRECTIONS_TIME = "DriveTime"


# Turn delays on DriveTime: ArcGIS Pro's Turn Category evaluator (the XML is what
# Pro 3.8 writes). Road categories come from the Hierarchy attribute ("Secondary"
# = levels 1-2, "Major" cross road = a more important road than the from road).
# Applies to every turn between two edges ("global turns"). Values are seconds for
# right-hand traffic, approximating the OSRM car profile (profiles/car.lua): its turn sigmoid
# (turn_penalty 7.5, turn_bias 1.075) at 90 degrees gives right 2.1 s and left 5.4 s plus
# 1.9 s of the 2 s oncoming penalty. Use 0 s straight and the fixed 20 s U-turn penalty. OSRM has
# no road-class term, so every road category gets the same values. U-turns are not
# prohibitive: in Saudi Arabia a median U-turn is often the only legal way to turn left.
TURN_CATEGORY = "{CE072DE5-8C43-4D4F-945B-5FCEB34A7281}"
TURN_DELAY_ATTRIBUTE = "DriveTime"
# (angle, from road, to road, cross road, seconds)
TURN_DELAYS = [
    ("Straight", "Local", "Local", "None", 0), ("Straight", "Local", "Local", "Local", 0),
    ("Straight", "Local", "Local", "Major", 0), ("Straight", "Local", "Secondary", "Any", 0),
    ("Straight", "Secondary", "Local", "Any", 0), ("Straight", "Secondary", "Secondary", "None", 0),
    ("Straight", "Secondary", "Secondary", "Local", 0), ("Straight", "Secondary", "Secondary", "Major", 0),
    ("Reverse", "Local", "Local", "Any", 20), ("Reverse", "Local", "Secondary", "Any", 20),
    ("Reverse", "Secondary", "Local", "Any", 20), ("Reverse", "Secondary", "Secondary", "Any", 20),
    ("Right", "Local", "Local", "Any", 2), ("Right", "Local", "Secondary", "Any", 2),
    ("Right", "Secondary", "Local", "Any", 2), ("Right", "Secondary", "Secondary", "Any", 2),
    ("Left", "Local", "Local", "Any", 7), ("Left", "Local", "Secondary", "Any", 7),
    ("Left", "Secondary", "Local", "Any", 7), ("Left", "Secondary", "Secondary", "Any", 7),
]


TURN_DELAY_ATTRIBUTES = {"DriveTime": TURN_DELAYS}
# Driving side. Where traffic keeps left, the turn across oncoming traffic is the right
# turn, so the right and left delays swap (OSRM car profile: the turn bias and the
# oncoming-turn penalty are mirrored for left-hand driving).
DRIVING_SIDES = ("Right", "Left")
_MIRROR = {"Right": "Left", "Left": "Right"}


def turn_delays_for(side="Right", delays=TURN_DELAYS):
    """Turn delay categories for a driving side: as given for right-hand traffic, mirrored for left."""
    if side not in DRIVING_SIDES:
        raise ValueError("driving side must be Right or Left, not %r" % (side,))
    if side == "Right":
        return list(delays)
    return [(_MIRROR.get(d[0], d[0]),) + tuple(d[1:]) for d in delays]


def _turn_delay_category(angle, frm, to, cross, seconds):
    return ("<NetworkGlobalTurnDelayCategory xsi:type='typens:NetworkGlobalTurnDelayCategory'>"
            "<AngleCategory>esriNTAC%s</AngleCategory><FromRoadCategory>esriNRC%s</FromRoadCategory>"
            "<ToRoadCategory>esriNRC%s</ToRoadCategory><CrossRoadCategory>esriNRC%s</CrossRoadCategory>"
            "<Seconds>%s</Seconds></NetworkGlobalTurnDelayCategory>" % (angle, frm, to, cross, seconds))


def turn_delay_assign(name=TURN_DELAY_ATTRIBUTE, delays=TURN_DELAYS):
    """Default turn assignment for a cost in minutes: the Turn Category evaluator."""
    cats = "".join(_turn_delay_category(*d) for d in delays)
    data = pset(prop("Version", "xs:short", 1), prop("MaxStraightTurnDeflectionAngle", "xs:int", 30),
                prop("MaxReverseTurnDeflectionAngle", "xs:int", 30),
                prop("UseCustomRoadCategoryRanges", "xs:boolean", "false"),
                prop("CustomPrimaryRoadCategoryMaxValue", "xs:int", 1),
                prop("CustomSecondaryRoadCategoryMaxValue", "xs:int", 2),
                prop("DefaultSeconds", "xs:double", 0))
    data = data.replace("</PropertyArray>",
                        "<PropertySetProperty xsi:type='typens:PropertySetProperty'><Key>NetworkGlobalTurnDelayCategories"
                        "</Key><Value xsi:type='typens:ArrayOfNetworkGlobalTurnDelayCategory'>%s</Value>"
                        "</PropertySetProperty></PropertyArray>" % cats)
    return ("<NetworkAssignment xsi:type='typens:NetworkAssignment'><IsDefault>true</IsDefault><ID>-1</ID>"
            "<NetworkAttributeName>%s</NetworkAttributeName><NetworkElementType>esriNETTurn</NetworkElementType>"
            "<NetworkEvaluatorCLSID>%s</NetworkEvaluatorCLSID><NetworkEdgeDirection>esriNEDNone</NetworkEdgeDirection>%s"
            "</NetworkAssignment>" % (escape(name), TURN_CATEGORY, data))


def descriptor(i, name, usage="esriNAUTDescriptor", use_by_default=False):
    return ("<EvaluatedNetworkAttribute xsi:type='typens:EvaluatedNetworkAttribute'><ID>%d</ID><Name>%s</Name>"
            "<Units>Unknown</Units><DataType>esriNADTInteger</DataType><UsageType>%s</UsageType>"
            "<UserData xsi:nil='true'/><UseByDefault>%s</UseByDefault>"
            "<AttributeParameters xsi:type='typens:ArrayOfNetworkAttributeParameter'/>"
            "<TimeAware>false</TimeAware></EvaluatedNetworkAttribute>"
            % (i, escape(name), usage, "true" if use_by_default else "false"))


def constant_source_assign(name, direction, value, source):
    return ("<NetworkAssignment xsi:type='typens:NetworkAssignment'><IsDefault>false</IsDefault><ID>-1</ID>"
            "<NetworkAttributeName>%s</NetworkAttributeName><NetworkSourceName>%s</NetworkSourceName>"
            "<NetworkEvaluatorCLSID>%s</NetworkEvaluatorCLSID><NetworkEdgeDirection>%s</NetworkEdgeDirection>%s"
            "</NetworkAssignment>" % (escape(name), escape(source), CONST, direction,
                                      pset(prop("Version", "xs:short", 1), prop("ConstantValue", "xs:int", value))))


def network_directions(signposts=None):
    """Directions settings. signposts is (signpost feature class, signpost streets table) or None.

    Element names: Esri's NetworkDirections class (ArcGIS SOAP SDK).
    """
    return ("<NetworkDirections xsi:type='typens:NetworkDirections'>"
            "<DefaultOutputLengthUnits>esriNAUKilometers</DefaultOutputLengthUnits>"
            "<LengthAttributeName>%s</LengthAttributeName><TimeAttributeName>%s</TimeAttributeName>"
            "<RoadClassAttributeName>RoadClass</RoadClassAttributeName>"
            "%s<AttributeMappings xsi:type='typens:ArrayOfDirectionsAttributeMapping'/>"
            "</NetworkDirections>" % (DIRECTIONS_LENGTH, DIRECTIONS_TIME, _signpost_names(signposts)))


def _signpost_names(signposts):
    if not signposts:
        return ""
    return ("<SignpostFeatureClassName>%s</SignpostFeatureClassName>"
            "<SignpostStreetsTableName>%s</SignpostStreetsTableName>" % tuple(map(escape, signposts)))


SIGNPOST_NAMES = re.compile(r"<(SignpostFeatureClassName|SignpostStreetsTableName)(?:/>|>([^<]*)</\1>)")


def signpost_sources(xml):
    """(signpost feature class, signpost streets table) of an exported template, or None."""
    names = {m[1]: m[2] for m in SIGNPOST_NAMES.finditer(xml) if m[2]}
    if not names:
        return None
    return names.get("SignpostFeatureClassName", ""), names.get("SignpostStreetsTableName", "")


def set_signposts(xml, signposts):
    """Name the signpost sources in an exported template, or remove them with None."""
    out, n = re.subn(r"(<RoadClassAttributeName>[^<]*</RoadClassAttributeName>)",
                     lambda m: m[1] + _signpost_names(signposts), SIGNPOST_NAMES.sub("", xml))
    if n != 1 and signposts:
        raise ValueError("Unexpected directions settings. Use Refresh or create a separate network.")
    return out


def street_name_fields(field, priority, language_field=None):
    lang = "<LanguageFieldName>%s</LanguageFieldName>" % language_field if language_field else "<LanguageFieldName/>"
    return ("<StreetNameFields xsi:type='typens:StreetNameFields'>"
            "<PrefixDirectionFieldName/><PrefixTypeFieldName/><StreetNameFieldName>%s</StreetNameFieldName>"
            "<SuffixDirectionsFieldName/><SuffixTypeFieldName/><Priority>%d</Priority>"
            "<HighwayDirectionFieldName/>%s<FullNameFieldName>%s</FullNameFieldName>"
            "</StreetNameFields>" % (field, priority, lang, field))


# street names for directions: Arabic first, then English (each with a language
# field so directions in that language pick it), then the road number
STREET_NAMES = [("name_ar", "lang_ar"), ("name_en", "lang_en"), ("ref", None)]


def source_directions():
    return ("<NetworkSourceDirections xsi:type='typens:NetworkSourceDirections'><AdminAreaFieldName/>"
            "<Shields xsi:nil='true'/><StreetNameFields xsi:type='typens:ArrayOfStreetNameFields'>%s%s"
            "</StreetNameFields></NetworkSourceDirections>"
            % ("".join(street_name_fields(f, k + 1, lang) for k, (f, lang) in enumerate(STREET_NAMES)), ""))


# Historical traffic (see traffic.py): a time-aware TravelTime cost read from typical daily profiles
TRAFFIC = "{848AA108-2899-4830-9405-4B02AD3CD312}"  # Edge Traffic evaluator
TRAFFIC_ATTRIBUTE = "TravelTime"
TRAFFIC_FALLBACKS = ("WeekdayFallbackTravelTime", "WeekendFallbackTravelTime")
TRAFFIC_PROFILES_TABLE = "OSM_DailyProfiles"
TRAFFIC_JOIN_TABLE = "OSM_Roads_DailyProfiles"
TRAFFIC_BASE_FIELD = "FreeflowKPH"   # base speed, as in Esri's tutorial data (Pro 3.8 ignores a base travel time)
TRAFFIC_PROFILE_FIELDS = tuple("PROFILE_%d" % d for d in range(1, 8))   # Sunday .. Saturday
TRAFFIC_SLICE_MINUTES = 60   # one slice per hour, as published (traffic.SLICE_MINUTES)


def traffic_slice_fields(minutes=TRAFFIC_SLICE_MINUTES):
    """SpeedFactor_0000 .. SpeedFactor_2300 (hourly): one field per time slice of the profiles table."""
    return ["SpeedFactor_%02d%02d" % divmod(m, 60) for m in range(0, 24 * 60, minutes)]


def traffic_data(minutes=TRAFFIC_SLICE_MINUTES):
    """The network's TrafficData element: profiles and join table, base speed in km/h and the Length attribute."""
    fields = traffic_slice_fields(minutes)
    ids = "".join("<String>%s</String>" % f for f in TRAFFIC_PROFILE_FIELDS)
    return ("<TrafficData xsi:type='typens:TrafficData'><ProfilesTableName>%s</ProfilesTableName>"
            "<TimeSliceDurationInMinutes>%d</TimeSliceDurationInMinutes>"
            "<FirstTimeSliceStartTime>1899-12-30T00:00:00</FirstTimeSliceStartTime>"
            "<FirstTimeSliceFieldName>%s</FirstTimeSliceFieldName><LastTimeSliceFieldName>%s</LastTimeSliceFieldName>"
            "<JoinTableName>%s</JoinTableName><JoinTableBaseTravelTimeFieldName></JoinTableBaseTravelTimeFieldName>"
            "<JoinTableBaseTravelTimeUnits>Minutes</JoinTableBaseTravelTimeUnits>"
            "<JoinTableProfileIDFieldNames xsi:type='typens:ArrayOfString'>%s</JoinTableProfileIDFieldNames>"
            "<TrafficLengthAttributeName>%s</TrafficLengthAttributeName>"
            "<JoinTableBaseSpeedFieldName>%s</JoinTableBaseSpeedFieldName>"
            "<JoinTableBaseSpeedUnits>KilometersPerHour</JoinTableBaseSpeedUnits>"
            "<DynamicTrafficTableName></DynamicTrafficTableName><DynamicTrafficTMCFieldName></DynamicTrafficTMCFieldName>"
            "<TrafficFeedLocation xsi:nil='true'/></TrafficData>"
            % (TRAFFIC_PROFILES_TABLE, minutes, fields[0], fields[-1], TRAFFIC_JOIN_TABLE, ids,
               DIRECTIONS_LENGTH, TRAFFIC_BASE_FIELD))


def traffic_assign(direction, source, time_neutral="DriveTime"):
    """Edge Traffic evaluator on the roads: typical time from the profiles, fallbacks without a profile."""
    return ("<NetworkAssignment xsi:type='typens:NetworkAssignment'><IsDefault>false</IsDefault><ID>-1</ID>"
            "<NetworkAttributeName>%s</NetworkAttributeName><NetworkSourceName>%s</NetworkSourceName>"
            "<NetworkEvaluatorCLSID>%s</NetworkEvaluatorCLSID><NetworkEdgeDirection>%s</NetworkEdgeDirection>%s"
            "</NetworkAssignment>"
            % (TRAFFIC_ATTRIBUTE, escape(source), TRAFFIC, direction,
               pset(prop("Version", "xs:short", 1),
                    prop("WeekdayFallbackAttributeName", "xs:string", TRAFFIC_FALLBACKS[0]),
                    prop("WeekendFallbackAttributeName", "xs:string", TRAFFIC_FALLBACKS[1]),
                    prop("TimeNeutralAttributeName", "xs:string", time_neutral))))


def travel_mode(name, ttype, imp, restrictions, uturn, time_attr=None, hierarchy=False):
    params = [{"attributeName": r[0], "parameterName": "Restriction Usage", "value": restriction_usage(r)} for r in RESTR]
    return json.dumps({"name": name, "type": ttype, "description": "OpenStreetMap %s" % name.lower(),
                       "impedanceAttributeName": imp, "timeAttributeName": time_attr or imp,
                       "distanceAttributeName": "Length",
                       "restrictionAttributeNames": restrictions, "attributeParameterValues": params,
                       "useHierarchy": hierarchy, "uturnAtJunctions": uturn,
                       "simplificationTolerance": None, "simplificationToleranceUnits": "esriMeters"},
                      separators=(",", ":"))


DRIVING_RESTR = ["Driving: Oneway", "Driving: Not Allowed", "Driving: Avoid Private Roads",
                 "Driving: Avoid Unpaved Roads"]


# Travel modes that give a different route between the same points (alternatives), as
# ArcGIS Online's travel modes do: Esri's Avoid Limited Access Roads restriction (usage
# avoid medium, Esri's default) and driving with the hierarchy, which prefers higher-order
# streets (ArcGIS Online, Configure travel modes).
AVOID_HIGHWAYS_MODE = "Driving Avoiding Highways"
HIERARCHY_MODE = "Driving With Hierarchy"


def travel_modes(traffic=False):
    """Travel modes; with traffic, the driving time modes use the time-aware TravelTime cost."""
    drive = TRAFFIC_ATTRIBUTE if traffic else "DriveTime"
    car = "esriNFSBAtDeadEndsAndIntersections"
    return [
        # Exact by default: without the hierarchy the solver "considers all the streets" and finds
        # the optimal route (ArcGIS Online, Configure travel modes; ArcGIS Pro, Hierarchy). The
        # faster hierarchy mode is offered separately (HIERARCHY_MODE).
        travel_mode("Driving", "AUTOMOBILE", drive, DRIVING_RESTR, car),
        travel_mode("Walking", "WALK", "WalkTime",
                    ["Walking: Not Allowed", "Walking: Avoid Private Roads", "Walking: Avoid Stairways"],
                    "esriNFSBAllowBacktrack"),
        travel_mode("Cycling", "OTHER", "BikeTime",
                    ["Cycling: Oneway", "Cycling: Not Allowed", "Cycling: Avoid Private Roads"], car),
        # shortest path by car (Esri's standard "Driving Distance" mode)
        travel_mode("Driving Distance", "AUTOMOBILE", "Length", DRIVING_RESTR, car, time_attr=drive),
        travel_mode(AVOID_HIGHWAYS_MODE, "AUTOMOBILE", drive, DRIVING_RESTR + ["Driving: Avoid Limited Access Roads"],
                    car),
        travel_mode(HIERARCHY_MODE, "AUTOMOBILE", drive, DRIVING_RESTR, car, hierarchy=True),
    ]


MODES = travel_modes()


# restriction -> expression on the barrier points (junction source) and on the turn features
JUNCTION_RESTR = {"Driving: Not Allowed": "!car_ok! != 1", "Walking: Not Allowed": "!foot_ok! != 1",
                  "Cycling: Not Allowed": "!bike_ok! != 1",
                  "Driving: Avoid Private Roads": "v(!car_prv!) == 1", "Walking: Avoid Private Roads": "v(!foot_prv!) == 1",
                  "Cycling: Avoid Private Roads": "v(!bike_prv!) == 1"}
TURN_RESTR = {"Driving: Not Allowed": "!car_r! == 1", "Cycling: Not Allowed": "!bike_r! == 1"}


def build(base, source="roads", time_zone=False, junction_source=None, turn_source=None, turn_delays=True,
          traffic=False, driving_side="Right", signposts=None):
    """Return the routing template XML for a base template string.

    ``junction_source`` (barrier points) and ``turn_source`` (restricted
    turns) name the extra sources of the base template; the travel modes'
    "Not Allowed" restrictions are evaluated on them too.

    With ``turn_delays`` DriveTime gets ArcGIS Pro's Turn Category evaluator
    (seconds per left, right, straight and reverse turn by road category).

    With ``time_zone`` the network gets a TimeZoneID attribute (value 1 on every
    edge) that refers to the first row of a ``TimeZones`` table, which must
    exist in the geodatabase before the network dataset is created.

    With ``traffic`` the network gets historical traffic: a time-aware
    TravelTime cost (Edge Traffic evaluator) read from the profiles and join
    tables named by TRAFFIC_PROFILES_TABLE and TRAFFIC_JOIN_TABLE, which must
    exist before the network dataset is created. Without a departure time it
    equals DriveTime. Driving then uses TravelTime.

    signposts names the signpost feature class and streets table (signposts.py),
    which must exist before the network dataset is created.
    """
    attrs, assigns = [], []
    i = 2
    for name, field in COSTS:
        attrs.append(attr(i, name, "Minutes", "esriNADTDouble", "esriNAUTCost", False))
        i += 1
        for elem in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
            if elem == "esriNETTurn" and turn_delays and name in TURN_DELAY_ATTRIBUTES:
                assigns.append(turn_delay_assign(name, turn_delays_for(driving_side, TURN_DELAY_ATTRIBUTES[name])))
            else:
                assigns.append(default_assign(name, "xs:double", 0, elem))
        for d in ("esriNEDAlongDigitized", "esriNEDAgainstDigitized"):
            assigns.append(source_assign(name, d, "v(%s)" % field, PRELOGIC, source))
        if junction_source and name in JUNCTION_COSTS:
            assigns.append(source_assign(name, "esriNEDNone", JUNCTION_COSTS[name], PRELOGIC, junction_source))
    for r in RESTR:
        name, along, against = r[:3]
        attrs.append(attr(i, name, "Unknown", "esriNADTBoolean", "esriNAUTRestriction", True, restriction_usage(r)))
        i += 1
        for elem in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
            assigns.append(default_assign(name, "xs:boolean", "false", elem))
        assigns.append(source_assign(name, "esriNEDAlongDigitized", along, source=source))
        assigns.append(source_assign(name, "esriNEDAgainstDigitized", against, source=source))
        if junction_source and name in JUNCTION_RESTR:
            assigns.append(source_assign(name, "esriNEDNone", JUNCTION_RESTR[name], PRELOGIC, junction_source))
        if turn_source and name in TURN_RESTR:
            assigns.append(source_assign(name, "esriNEDNone", TURN_RESTR[name], source=turn_source))
    both = ("esriNEDAlongDigitized", "esriNEDAgainstDigitized")
    extra = [("RoadClass", "road_class(!highway!, !roundabout!)", ROAD_CLASS_PRELOGIC, "esriNAUTDescriptor", False),
             ("Hierarchy", "level(!highway!)", HIERARCHY_PRELOGIC, "esriNAUTHierarchy", True)]
    for name, expr, prelogic, usage, by_default in extra:
        attrs.append(descriptor(i, name, usage, by_default))
        i += 1
        for elem in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
            assigns.append(default_assign(name, "xs:int", 0, elem))
        for d in both:
            assigns.append(source_assign(name, d, expr, prelogic, source))
    if time_zone:
        attrs.append(descriptor(i, TIME_ZONE_ATTRIBUTE))
        i += 1
        for elem in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
            assigns.append(default_assign(TIME_ZONE_ATTRIBUTE, "xs:int", 0, elem))
        for d in both:
            assigns.append(constant_source_assign(TIME_ZONE_ATTRIBUTE, d, 1, source))
    if traffic:
        both_dirs = ("esriNEDAlongDigitized", "esriNEDAgainstDigitized")
        for name in TRAFFIC_FALLBACKS:
            attrs.append(attr(i, name, "Minutes", "esriNADTDouble", "esriNAUTCost", False))
            i += 1
            for elem in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
                assigns.append(default_assign(name, "xs:double", 0, elem))
            for d in both_dirs:
                assigns.append(source_assign(name, d, "v(!car_min!)", PRELOGIC, source))
            if junction_source:
                assigns.append(source_assign(name, "esriNEDNone", JUNCTION_COSTS["DriveTime"], PRELOGIC,
                                             junction_source))
        attrs.append(attr(i, TRAFFIC_ATTRIBUTE, "Minutes", "esriNADTDouble", "esriNAUTCost", False, time_aware=True))
        i += 1
        for elem in ("esriNETJunction", "esriNETEdge", "esriNETTurn"):
            if elem == "esriNETTurn" and turn_delays:
                assigns.append(turn_delay_assign(TRAFFIC_ATTRIBUTE, turn_delays_for(driving_side)))
            else:
                assigns.append(default_assign(TRAFFIC_ATTRIBUTE, "xs:double", 0, elem))
        for d in both_dirs:
            assigns.append(traffic_assign(d, source))
        # signal, stop and gate delays apply to the traffic time as to DriveTime
        if junction_source:
            assigns.append(source_assign(TRAFFIC_ATTRIBUTE, "esriNEDNone", JUNCTION_COSTS["DriveTime"], PRELOGIC,
                                         junction_source))
    modes = travel_modes(traffic)
    tm = [prop("TravelModeCount", "xs:int", len(modes))]
    tm += [prop("TravelMode%d" % k, "xs:string", m) for k, m in enumerate(modes)]
    tm.append(prop("DefaultTravelModeName", "xs:string", "Driving"))
    props = ("<Properties xsi:type='typens:PropertySet'><PropertyArray xsi:type='typens:ArrayOfPropertySetProperty'>"
             "<PropertySetProperty xsi:type='typens:PropertySetProperty'><Key>NetworkTravelModes</Key>"
             "<Value xsi:type='typens:PropertySet'><PropertyArray xsi:type='typens:ArrayOfPropertySetProperty'>%s"
             "</PropertyArray></Value></PropertySetProperty></PropertyArray></Properties>" % "".join(tm))

    def swap(s, old, new):
        if s.count(old) != 1:
            raise ValueError("unexpected template layout (anchor not found exactly once): " + old)
        return s.replace(old, new)

    out = swap(base, "</SupportsTurns><Properties xsi:nil='true'/>", "</SupportsTurns>" + network_directions(signposts) + props)
    out = swap(out, "<ElementType>esriNETEdge</ElementType><Properties xsi:nil='true'/>",
               "<ElementType>esriNETEdge</ElementType><Properties xsi:nil='true'/>" + source_directions())
    out = swap(out, "</EvaluatedNetworkAttributes>", "".join(attrs) + "</EvaluatedNetworkAttributes>")
    out = swap(out, "</NetworkAssignments>", "".join(assigns) + "</NetworkAssignments>")
    levels = "".join("<Int>%d</Int>" % v for v in HIERARCHY_MAX_VALUES)
    out = swap(out, "<HierarchyMaxValues xsi:type='typens:ArrayOfInt'></HierarchyMaxValues>",
               "<HierarchyAttributeName>Hierarchy</HierarchyAttributeName>"
               "<HierarchyMaxValues xsi:type='typens:ArrayOfInt'>%s</HierarchyMaxValues>" % levels)
    tail = traffic_data() if traffic else ""
    if time_zone:
        tail += ("<TimeZoneAttributeName>%s</TimeZoneAttributeName><TimeZoneTableName>%s</TimeZoneTableName>"
                 % (TIME_ZONE_ATTRIBUTE, TIME_ZONE_TABLE))
    if tail:
        out = swap(out, "</DENetworkDataset>", tail + "</DENetworkDataset>")
    return out



def _connectivity(xml, junction):
    """Bind fields explicitly. Choosing the elevation model alone leaves them blank."""
    def replace_once(s, pattern, value):
        result, n = re.subn(pattern, value, s)
        if n != 1:
            raise ValueError("Custom or missing elevation configuration. Use Refresh or create a separate network.")
        return result

    def bind(block, key, field):
        return replace_once(block, f"<{key}>(?:{field})?</{key}>", f"<{key}>{field}</{key}>")

    xml = replace_once(xml, r"<NetworkElevationModel>[01]</NetworkElevationModel>",
                       "<NetworkElevationModel>1</NetworkElevationModel>")
    xml = bind(xml, "FromElevationFieldName", "f_elev")
    xml = bind(xml, "ToElevationFieldName", "t_elev")
    if junction:
        # The system junction also has an ElevationFieldName. Leave it untouched.
        xml = replace_once(xml, r"<JunctionFeatureSource\b[^>]*>.*?</JunctionFeatureSource>",
                           lambda m: bind(m.group(), "ElevationFieldName", "elevation"))
    return xml


def _directed_costs(xml, source, junction, traffic):
    expressions = {}
    for name in ["DriveTime"] + (list(TRAFFIC_FALLBACKS) if traffic else []):
        for direction, field in (("Along", "ft_delay"), ("Against", "tf_delay")):
            expressions[name, source.lower(), "esriNED" + direction + "Digitized"] = (
                "v(!car_min!)", "v(!car_min!) + v(!%s!) / 60.0" % field)
    if junction:
        for name in ["DriveTime"] + ([*TRAFFIC_FALLBACKS, TRAFFIC_ATTRIBUTE] if traffic else []):
            expressions[name, junction.lower(), "esriNEDNone"] = (JUNCTION_COSTS["DriveTime"], "v(!junction_s!) / 60.0")
    seen = set()

    def patch(match):
        block = match.group()
        elem = ET.fromstring('<root xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">' + block + '</root>')[0]
        key = (elem.findtext("NetworkAttributeName"), elem.findtext("NetworkSourceName", "").lower(),
               elem.findtext("NetworkEdgeDirection"))
        if key not in expressions or elem.findtext("IsDefault") == "true":
            return block
        props = {p.findtext("Key"): p.findtext("Value") for p in elem.iter("PropertySetProperty")}
        if (key in seen or props.get("Expression") not in expressions[key] or elem.findtext("NetworkEvaluatorCLSID") != FS
                or props.get("PreLogic", "").replace("\r", "").strip() != PRELOGIC):
            raise ValueError("Custom driving evaluator. Use Refresh or create a separate network.")
        seen.add(key)
        current = ">" + props["Expression"] + "</Value>"
        if block.count(current) != 1:
            raise ValueError("Unexpected driving cost expression format.")
        return block.replace(current, ">" + expressions[key][1] + "</Value>")

    result = re.sub(r"<NetworkAssignment\b[^>]*>.*?</NetworkAssignment>", patch, xml, flags=re.S)
    if seen != expressions.keys():
        raise ValueError("Missing driving cost assignments.")
    return result


def strict_modes(traffic=False):
    """Prohibit restricted access without prohibiting unpaved roads or changing baseline modes."""
    for encoded in travel_modes(traffic)[:3]:
        mode = json.loads(encoded)
        restricted = mode["name"] + ": Avoid Private Roads"
        mode["name"] += " Strict"
        mode["description"] = "Prohibits restricted roads and gates. Locate stops at verified public entrances."
        for param in mode["attributeParameterValues"]:
            if param["attributeName"] == restricted:
                param["value"] = PROHIBITED
        yield mode



def _check_restrictions(root, source, junction):
    """Never add strict travel modes on top of a customized access evaluator."""
    required = {r for mode in strict_modes() for r in mode["restrictionAttributeNames"]}
    expected = {}
    for name, along, against, *_ in RESTR:
        if name not in required:
            continue
        expected[name, source.lower(), "esriNEDAlongDigitized"] = (along, "")
        expected[name, source.lower(), "esriNEDAgainstDigitized"] = (against, "")
    if junction:
        for name, expression in JUNCTION_RESTR.items():
            expected[name, junction.lower(), "esriNEDNone"] = (expression, PRELOGIC)
    for turn in root.findall("TurnFeatureSources/TurnFeatureSource"):
        for name, expression in TURN_RESTR.items():
            expected[name, turn.findtext("Name").lower(), "esriNEDNone"] = (expression, "")
    attrs = set()
    for attr in root.iter("EvaluatedNetworkAttribute"):
        name = attr.findtext("Name")
        if name not in required:
            continue
        params = attr.findall("./AttributeParameters/NetworkAttributeParameter")
        if (name in attrs or attr.findtext("UsageType") != "esriNAUTRestriction"
                or attr.findtext("DataType") != "esriNADTBoolean" or len(params) != 1
                or params[0].findtext("ParameterUsageType") != "esriNAPUTRestriction"
                or params[0].findtext("Name") != "Restriction Usage"):
            raise ValueError("Custom restriction attribute: " + name)
        attrs.add(name)
    for a in root.iter("NetworkAssignment"):
        name = a.findtext("NetworkAttributeName")
        if name not in required or a.findtext("IsDefault") == "true":
            continue
        key = name, a.findtext("NetworkSourceName", "").lower(), a.findtext("NetworkEdgeDirection")
        props = {p.findtext("Key"): p.findtext("Value") for p in a.iter("PropertySetProperty")}
        code = props.get("Expression"), props.get("PreLogic", "").replace("\r", "").strip()
        if (a.findtext("NetworkEvaluatorCLSID") != FS or props.get("Language") != "Python"
                or expected.pop(key, None) != code):
            raise ValueError("Custom restriction evaluator: " + name + ". Use Refresh or create a separate network.")
    if attrs != required or expected:
        raise ValueError("Missing restriction attributes or assignments for strict travel modes.")



def _add_modes(xml, traffic, source, junction):
    root = ET.fromstring(xml)
    _check_restrictions(root, source, junction)
    props = {p.findtext("Key"): p.findtext("Value") for p in root.find("Properties").iter("PropertySetProperty")}
    count = int(props["TravelModeCount"])
    modes = [json.loads(props["TravelMode%d" % i]) for i in range(count)]
    existing = {m["name"].casefold(): m for m in modes}
    if len(existing) != count:
        raise ValueError("Duplicate travel mode names.")
    additions = []
    for mode in strict_modes(traffic):
        prior = existing.get(mode["name"].casefold())
        if prior is not None:
            if any(prior.get(k) != value for k, value in mode.items() if k != "description"):
                raise ValueError("Custom strict travel mode. Use Refresh or create a separate network.")
            continue
        additions.append(prop("TravelMode%d" % (count + len(additions)), "xs:string", json.dumps(mode, separators=(",", ":"))))
    if not additions:
        return xml
    pattern = r"(<Key>TravelModeCount</Key>\s*<Value[^>]*>)%d(</Value></PropertySetProperty>)" % count
    result, n = re.subn(pattern, lambda m: m[1] + str(count + len(additions)) + m[2] + "".join(additions), xml)
    if n != 1:
        raise ValueError("Unexpected travel mode count.")
    return result


def upgrade_routing(xml, source, junction, traffic, use_levels=True):
    """Update only known assignments and leave the remaining exported XML intact."""
    if use_levels:
        xml = _connectivity(xml, junction)
    return _add_modes(_directed_costs(xml, source, junction, traffic), traffic, source, junction)



def build_file(base_xml, out_xml, source="roads", time_zone=False, junction_source=None, turn_source=None,
               turn_delays=True, traffic=False, driving_side="Right", directed=False, use_levels=True,
               signposts=None):
    with open(base_xml, encoding="utf-8-sig") as f:
        base = f.read()
    xml = build(base, source, time_zone, junction_source, turn_source, turn_delays, traffic, driving_side, signposts)
    if directed:
        xml = upgrade_routing(xml, source, junction_source, traffic, use_levels)
    with open(out_xml, "w", encoding="utf-8", newline="") as f:
        f.write(xml)
    return out_xml
