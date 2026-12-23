"""OSM tag rules: which modes may use a way, travel direction and speed.

Speeds follow the OSRM car, foot and bicycle profiles in a simplified form, or
measured speeds (OpenStreetMapSpeeds) for a country profile. Edit the tables below to tune the network for your region;
every value is documented in docs/data-model.md.
"""
import re

# Car speed profiles. Every value comes from a published router profile or data set:
# - "Generic": the OSRM car profile (profiles/car.lua). Class defaults from its `speeds`
#   table; a tagged maxspeed gives speed_reduction (0.8) x maxspeed, maxspeed=none 140 km/h
#   (maxspeed_table "none"). Untagged roads in urban areas are slower (URBAN_FACTORS).
# - "Saudi Arabia": OpenStreetMapSpeeds (github.com/OpenStreetMapSpeeds/schema,
#   default_speeds.json, MIT), speeds measured from public GPS traces, using area classes
#   from Valhalla (src/mjolnir/speed_assigner.h, SpeedAssigner::FromConfig): the rural,
#   suburban or urban table by the road density of the edge's first node, then by road
#   class, link type (signposted exit or turning link) and roundabout; the speed replaces
#   any tagged maxspeed.
OSRM_SPEEDS = {
    "motorway": 90, "motorway_link": 45, "trunk": 85, "trunk_link": 40, "primary": 65, "primary_link": 30,
    "secondary": 55, "secondary_link": 25, "tertiary": 40, "tertiary_link": 20, "unclassified": 25,
    "residential": 25, "living_street": 10, "service": 15,
}
OSRM_SPEED_REDUCTION = 0.8   # car.lua speed_reduction
OSRM_MAXSPEED_NONE = 140     # car.lua maxspeed_table["none"]
# Valhalla road classes (lua/graph.lua road_class; living_street is a residential road and
# service and other roads are class 7): the index into the OpenStreetMapSpeeds arrays
VALHALLA_CLASS = {
    "motorway": 0, "motorway_link": 0, "trunk": 1, "trunk_link": 1, "primary": 2, "primary_link": 2,
    "secondary": 3, "secondary_link": 3, "tertiary": 4, "tertiary_link": 4, "unclassified": 5,
    "residential": 6, "living_street": 6, "service": 7,
}
# speed_assigner.h: suburban above kMinSuburbanDensity (5), urban above kMaxSuburbanDensity (10)
URBAN_DENSITY = 8           # kMaxRuralDensity: Generic urban factors above this
SUBURBAN_DENSITY = 5
URBAN_SPEEDS_DENSITY = 10
# a link with signposting is an exit (Valhalla sets the sign flag from destination tags)
SIGN_TAGS = ("destination", "destination:ref", "destination:street", "destination:ref:to", "junction:ref")
# OpenStreetMapSpeeds default_speeds.json: the world entry (no country) and Saudi Arabia (SA).
# Arrays: way = motorway..service (8), link_* = motorway..tertiary (5), roundabout (8).
# The toolbox uses the world value for each missing entry in the SA table.
MEASURED_SPEEDS = {
    "": {
        "rural": {"way": [99, 62, 51, 44, 33, 23, 16, 8], "link_exiting": [48, 42, 41, 39, 36],
                  "link_turning": [47, 31, 33, 28, 24], "roundabout": [46, 31, 24, 23, 22, 22, 17, 11],
                  "driveway": 11, "alley": 8, "parking_aisle": 11, "drive-through": 8},
        "suburban": {"way": [93, 46, 36, 32, 28, 20, 16, 9], "link_exiting": [61, 44, 38, 35, 29],
                     "link_turning": [56, 33, 26, 22, 20], "roundabout": [28, 26, 22, 21, 21, 20, 18, 13],
                     "driveway": 11, "alley": 9, "parking_aisle": 11, "drive-through": 8},
        "urban": {"way": [85, 35, 27, 25, 23, 17, 15, 10], "link_exiting": [62, 34, 33, 30, 23],
                  "link_turning": [60, 24, 19, 17, 17], "roundabout": [24, 21, 19, 19, 19, 19, 16, 13],
                  "driveway": 11, "alley": 10, "parking_aisle": 11, "drive-through": 9},
    },
    "SA": {
        "rural": {"way": [113, 85, 66, 47, 34, 27, 17, 14], "link_exiting": [55, 68, 66, 52, 58],
                  "link_turning": [53, 39, 48, 45, 37], "roundabout": [36, 34, 32, 32, 31, 25, 18, 15],
                  "driveway": 8, "alley": 14, "parking_aisle": 12, "drive-through": None},
        "suburban": {"way": [85, 57, 44, 34, 31, 22, 17, 14], "link_exiting": [70, 55, 49, 62, 57],
                     "link_turning": [60, 32, 36, 30, 28], "roundabout": [23, 29, 28, 25, 24, 22, 19, 12],
                     "driveway": 12, "alley": 12, "parking_aisle": 12, "drive-through": None},
        "urban": {"way": [72, 40, 30, 28, 25, 19, 16, 13], "link_exiting": [62, 57, 31, 37, 42],
                  "link_turning": [56, 47, 22, 21, 21], "roundabout": [27, 26, 25, 22, 21, 20, 19, 14],
                  "driveway": None, "alley": 12, "parking_aisle": 16, "drive-through": None},
    },
}
# profile name -> OpenStreetMapSpeeds country code, or None for the OSRM profile
SPEED_PROFILES = {"Generic": None, "Saudi Arabia": "SA"}
DEFAULT_PROFILE = "Generic"

# Car delays in seconds at traffic control nodes, per profile.
# Generic: OSRM car profile defaults (profiles/lib/obstacles.lua: traffic signals 2 s,
# stop 2 s, give way 1 s; profiles/car.lua barrier_penalties: gate 60 s). OSRM adds
# nothing at an unsignalised crossing. A signalised pedestrian crossing counts as a
# traffic signal, as in BRouter's car profile (OSM wiki Tag:crossing=traffic_signals).
# Saudi Arabia: signals 20 s, the HCM level-of-service B/C boundary for control delay at
# signalised intersections (FHWA Traffic Signal Timing Manual, Table 3-3); other values
# as Generic. Signal inference is off: no router documents it; turn it on only when the
# OD benchmark shows it helps.
NODE_DELAYS = {
    "Generic": {"traffic_signals": 2, "stop": 2, "give_way": 1, "crossing": 0, "crossing_signals": 2,
                "gate": 60, "infer_signals": False, "inferred_signals": 2},
    "Saudi Arabia": {"traffic_signals": 20, "stop": 2, "give_way": 1, "crossing": 0, "crossing_signals": 20,
                     "gate": 60, "infer_signals": False, "inferred_signals": 20},
}
GATES = {"gate", "lift_gate", "swing_gate", "sliding_gate", "bump_gate", "hampshire_gate", "toll_booth",
         "border_control"}
# Maximum spacing in metres for treating nearby signals as one junction.
# Based on Valhalla's kMaxInternalLength (baldr/graphconstants.h). The new
# cost fields also check way membership and direction before sharing a delay.
SIGNAL_CLUSTER_M = 32
# highway classes whose crossings get an inferred signal (Saudi Arabia profile)
SIGNAL_CLASSES = {"trunk", "primary", "secondary"}

# service=parking_aisle/driveway/... : car speed x this factor (OSRM service penalties)
SLOW_SERVICE = {"parking_aisle", "driveway", "alley", "drive-through", "drive_through"}
SLOW_SERVICE_FACTOR = 0.5
# Urban density (density.py), Generic profile: a road without maxspeed in an urban area (Valhalla relative road
# density above 8) gets its class default x this factor. Each factor is Valhalla's urban speed
# for the road class (src/mjolnir/speed_assigner.h urban_rc_speed) over its default speed
# (lua/graph.lua default_speed), e.g. primary 57/75. Untagged motorway, trunk and primary links
# get 0.8/0.85, Valhalla's urban over rural ramp factor (kRampDensityFactor / kRampFactor).
URBAN_DENSITY_DEFAULT = True  # the "Slow Untagged Roads in Urban Areas" parameter
URBAN_FACTORS = {
    "motorway": 89 / 105, "trunk": 73 / 90, "primary": 57 / 75, "secondary": 49 / 60, "tertiary": 40 / 50,
    "unclassified": 35 / 40, "residential": 30 / 35, "service": 20 / 25,
    "motorway_link": 0.8 / 0.85, "trunk_link": 0.8 / 0.85, "primary_link": 0.8 / 0.85,
}
# car speed caps in km/h by surface and tracktype: OSRM car profile (profiles/car.lua
# surface_speeds, tracktype_speeds)
SURFACE_SPEEDS = {"cement": 80, "compacted": 80, "fine_gravel": 80, "paving_stones": 60, "metal": 60,
                  "bricks": 60, "grass": 40, "wood": 40, "sett": 40, "grass_paver": 40, "gravel": 40,
                  "unpaved": 40, "ground": 40, "dirt": 40, "pebblestone": 40, "tartan": 40, "cobblestone": 30,
                  "clay": 30, "earth": 20, "stone": 20, "rocky": 20, "sand": 20, "laterite": 15, "mud": 10,
                  "ice": 20, "snow": 30}
TRACKTYPE_SPEEDS = {"grade1": 60, "grade2": 40, "grade3": 30, "grade4": 25, "grade5": 20}
# unpaved surfaces (OSM wiki Key:surface, "unpaved" group) and tracktypes (Key:tracktype:
# grade1 is solid, usually paved)
UNPAVED_SURFACES = {"unpaved", "compacted", "fine_gravel", "gravel", "shells", "rock", "pebblestone",
                    "ground", "dirt", "earth", "grass", "grass_paver", "metal_grid", "mud", "sand",
                    "woodchips", "snow", "ice", "salt", "clay", "laterite", "rocky"}
UNPAVED_TRACKTYPES = {"grade2", "grade3", "grade4", "grade5"}
# maxspeed zone codes ("SA:urban", "DE:rural") -> km/h when the country is not listed
# (urban, rural, trunk, motorway: OSRM car.lua maxspeed_table_default)
ZONE_SPEEDS = {"urban": 50, "rural": 90, "trunk": 110, "motorway": 130, "living_street": 20, "walk": 6}
# Car zone limits in km/h, from https://wiki.openstreetmap.org/wiki/Default_speed_limits
# https://wiki.openstreetmap.org/wiki/Key:maxspeed#Implicit_maxspeed_values
# https://wiki.openstreetmap.org/wiki/Key:maxspeed:type#Germany
# DE:living_street uses the same walking-speed estimate as maxspeed=walk.
# GB uses miles per hour: restricted road 30 mph, single carriageway (national speed limit)
# 60 mph, dual carriageway and motorway 70 mph. DE motorway: the 130 km/h advisory speed.
MPH = 1.609344
COUNTRY_ZONE_SPEEDS = {
    "SA": {"urban": 50, "rural": 120, "motorway": 120},
    "GB": {"nsl_restricted": 30 * MPH, "urban": 30 * MPH, "nsl_single": 60 * MPH, "rural": 60 * MPH,
           "nsl_dual": 70 * MPH, "motorway": 70 * MPH},
    "DE": {"urban": 50, "rural": 100, "motorway": 130, "living_street": ZONE_SPEEDS["walk"],
           "zone20": 20, "zone30": 30, "bicycle_road": 30},
    "FR": {"urban": 50, "rural": 80, "motorway": 130, "zone30": 30},
    "RU": {"urban": 60, "rural": 90, "motorway": 110, "living_street": 20},
}

FERRY_SPEED = 5.0    # km/h when duration is missing (OSRM profiles/car.lua route_speeds)
WALK_SPEED = 5.0     # km/h
BIKE_SPEED = 15.0    # km/h
BIKE_PUSH = 6.0      # km/h, pushing the bike on footways

FOOT_HIGHWAYS = (set(OSRM_SPEEDS) - {"motorway", "motorway_link"}) | {
    "footway", "pedestrian", "path", "steps", "track", "cycleway", "bridleway",
    "corridor", "platform"}
BIKE_HIGHWAYS = (set(OSRM_SPEEDS) - {"motorway", "motorway_link"}) | {
    "cycleway", "path", "track"}
BIKE_PUSH_HIGHWAYS = {"footway", "pedestrian", "platform", "corridor"}

# access values: closed to the mode, or open but avoided (private roads, gated
# compounds, destination-only streets: reachable at the start or end of a route,
# avoided for through traffic, as in OSRM, GraphHopper and Valhalla)
NO = {"no", "agricultural", "forestry", "psv", "bus", "taxi", "emergency", "military", "use_sidepath",
      "discouraged_no"}
# values that name another vehicle type close the way to cars and bikes, not to walkers
FOOT_NO = NO - {"psv", "bus", "taxi"}
PRIVATE = {"private", "delivery", "destination", "customers", "permit", "residents"}
YES = {"yes", "designated", "permissive", "official"}
# barrier nodes: these access values close the barrier (a private gate is closed)
BARRIER_NO = NO | {"private", "delivery"}
BARRIER_FOOT_NO = FOOT_NO | {"private", "delivery"}

# tags copied from OSM; everything else is dropped. Every key read by modes(),
# oneway() or car_speed() must be listed here or it has no effect on the edges.
TAGS = ("highway", "route", "ferry", "duration", "name", "ref", "oneway", "oneway:bicycle", "cycleway", "junction",
        "maxspeed", "maxspeed:forward", "maxspeed:backward", "maxspeed:type", "source:maxspeed", "access",
        "motor_vehicle", "motorcar",
        "vehicle", "foot", "bicycle", "service", "area", "motorroad", "surface", "tracktype", "toll",
        "name:ar", "name:en", "layer", "bridge", "tunnel", "interval") + SIGN_TAGS

# highway areas that can be walked around (along their outline)
WALK_AREAS = {"pedestrian", "footway", "platform"}


def is_ferry(tags):
    return tags.get("route") == "ferry"


def duration_minutes(value):
    """OSM ferry duration as minutes: M, MM, H:MM or HH:MM with optional seconds.

    Hours may exceed 23 (https://wiki.openstreetmap.org/wiki/Tag:route%3Dferry).
    """
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"([0-9]{1,2})(?::([0-5][0-9])(?::([0-5][0-9]))?)?", value.strip())
    if not match:
        return None
    first, minutes, seconds = match.groups()
    if minutes is None:
        return float(first) or None
    return int(first) * 60 + int(minutes) + int(seconds or 0) / 60.0 or None


def is_routable(tags):
    """True for ways that at least one travel mode can use."""
    if is_ferry(tags):
        return any(modes(tags))
    if "highway" not in tags:
        return False
    if tags.get("area") == "yes" and tags["highway"] not in WALK_AREAS:
        return False
    car, foot, bike = modes(tags)
    return bool(car or foot or bike)


_NUM = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(km/h|kmh|kph|mph|knots)?\s*$")


def parse_maxspeed(value):
    """'50', '50km/h', '30 mph', '60;80', 'SA:urban' -> km/h, or None.

    A list of values gives the lowest; 'none', 'signals' and unknown values give None.
    """
    if not value:
        return None
    speeds = []
    for part in value.strip().lower().split(";"):
        part = part.strip()
        m = _NUM.match(part)
        if m:
            v = float(m.group(1))
            unit = m.group(2)
            if unit == "mph":
                v *= MPH
            elif unit == "knots":
                v *= 1.852
            if v > 0:
                speeds.append(v)
        elif part == "walk":
            speeds.append(ZONE_SPEEDS["walk"])
        elif ":" in part:
            country, zone = part.split(":", 1)
            zone = zone.split()[0] if zone else zone
            v = COUNTRY_ZONE_SPEEDS.get(country.upper(), {}).get(zone, ZONE_SPEEDS.get(zone))
            if v:
                speeds.append(float(v))
    return min(speeds) if speeds else None


def oneway(tags, for_bike=False):
    """Allowed direction relative to the OSM way: 'FT', 'TF' or 'B' (both)."""
    if for_bike:
        # overrides oneway=* (https://wiki.openstreetmap.org/wiki/Key:oneway:bicycle; OSRM bicycle.lua)
        v = tags.get("oneway:bicycle")
        if v in ("yes", "1", "true"):
            return "FT"
        if v in ("-1", "reverse"):
            return "TF"
        if v in ("no", "0", "false"):
            return "B"
        if not is_ferry(tags) and tags.get("cycleway") in ("opposite", "opposite_lane", "opposite_track"):
            return "B"
    v = tags.get("oneway")
    if v in ("yes", "1", "true"):
        return "FT"
    if v in ("-1", "reverse"):
        return "TF"
    if v in ("no", "0", "false", "alternating"):
        return "B"
    if is_ferry(tags):
        return "B"
    if tags.get("junction") in ("roundabout", "circular"):
        return "FT"
    if tags.get("highway") == "motorway" and not for_bike:
        return "FT"
    return "B"


def _access(tags, keys):
    """The most specific access value that is tagged, e.g. motorcar before vehicle before access."""
    for k in keys:
        v = tags.get(k)
        if v:
            return v.split(";")[0].strip()
    return None


CAR_KEYS = ("motorcar", "motor_vehicle", "vehicle", "access")
FOOT_KEYS = ("foot", "access")
BIKE_KEYS = ("bicycle", "vehicle", "access")


def access_values(tags):
    """Most specific tagged access class for each mode. Null means inferred access."""
    return _access(tags, CAR_KEYS), _access(tags, FOOT_KEYS), _access(tags, BIKE_KEYS)


def _ferry_cars(tags):
    """Infer car access only when there is no vehicle-specific permission."""
    if _access(tags, CAR_KEYS[:-1]) in YES | PRIVATE:
        return True
    ferry = tags.get("ferry")
    if ferry in OSRM_SPEEDS:
        return True
    if ferry in {"footway", "pedestrian", "cycleway", "path", "steps", "bridleway"}:
        return False
    # A bare ferry may carry all modes. Passenger tags alone suggest a
    # non-car crossing, even when access is generally open.
    return tags.get("foot") not in YES and tags.get("bicycle") not in YES


def access(tags, values=None):
    """Per-mode access: ((car, foot, bike) allowed, (car, foot, bike) private).

    Bike "allowed" is the bike speed in km/h or None. Private means the way may be
    used but is avoided (access=private/destination/...).
    """
    hw = tags.get("highway")
    is_area = tags.get("area") == "yes"
    car_v, foot_v, bike_v = values if values is not None else access_values(tags)

    if is_ferry(tags):
        car = not is_area and car_v not in NO and tags.get("oneway") != "reversible" and _ferry_cars(tags)
        foot = not is_area and foot_v not in FOOT_NO
        bike = FERRY_SPEED if not is_area and bike_v not in NO else None
        return (car, foot, bike), (car and car_v in PRIVATE, foot and foot_v in PRIVATE, bool(bike) and bike_v in PRIVATE)

    car = hw in OSRM_SPEEDS and not is_area and car_v not in NO
    if hw == "service" and tags.get("service") == "emergency_access" and car_v not in YES:
        car = False
    if tags.get("oneway") == "reversible":
        car = False

    motorroad = tags.get("motorroad") == "yes"
    foot = (hw in FOOT_HIGHWAYS or foot_v in YES) and foot_v not in FOOT_NO
    if motorroad and tags.get("foot") not in YES:
        foot = False

    bike = None
    if hw in BIKE_HIGHWAYS or tags.get("bicycle") in YES:
        bike = BIKE_SPEED
    elif hw in BIKE_PUSH_HIGHWAYS:
        bike = BIKE_PUSH
    if is_area and bike:
        bike = BIKE_PUSH
    if tags.get("bicycle") == "dismount" and bike:
        bike = BIKE_PUSH
    if bike_v in NO or (motorroad and tags.get("bicycle") not in YES):
        bike = None

    private = (bool(car) and car_v in PRIVATE, bool(foot) and foot_v in PRIVATE,
               bool(bike) and bike_v in PRIVATE)
    return (car, foot, bike), private


def modes(tags):
    """Return (car_allowed, foot_allowed, bike_speed_kmh_or_None)."""
    return access(tags)[0]


def area(profile, density):
    """Area class of a node for a profile from its relative road density (density.py).

    Generic: "urban" above URBAN_DENSITY (Valhalla kMaxRuralDensity), else "rural".
    Measured profiles: "rural", "suburban" or "urban" (Valhalla FromConfig). None gives "rural".
    """
    if density is None:
        return "rural"
    if SPEED_PROFILES.get(profile) is None:
        return "urban" if density > URBAN_DENSITY else "rural"
    if density > URBAN_SPEEDS_DENSITY:
        return "urban"
    return "suburban" if density > SUBURBAN_DENSITY else "rural"


def _measured(country, division, key, idx=None):
    for code in (country, ""):
        v = MEASURED_SPEEDS.get(code, {}).get(division, {}).get(key)
        if v is not None and idx is not None:
            v = v[idx] if idx < len(v) else None
        if v is not None:
            return v
    return None


def car_speed(tags, profile=DEFAULT_PROFILE, *, area="rural"):
    """Car speed in km/h for a way in an area class ("rural", "suburban", "urban", see area()).

    Generic (OSRM): a tagged maxspeed gives 0.8 x maxspeed; untagged ways get the class
    default, times URBAN_FACTORS in urban areas. Measured profiles: the OpenStreetMapSpeeds
    table for the area. Generic halves speeds for slow service roads. Both profiles apply
    OSRM surface and tracktype caps.
    """
    hw = tags.get("highway")
    if is_ferry(tags):
        return FERRY_SPEED
    if hw not in OSRM_SPEEDS:
        return 0
    country = SPEED_PROFILES.get(profile, SPEED_PROFILES[DEFAULT_PROFILE])
    if country is None:
        raw = (tags.get("maxspeed") or "").strip().lower()
        ms = maxspeed(tags)
        if raw == "none":
            speed = OSRM_MAXSPEED_NONE * OSRM_SPEED_REDUCTION
        elif ms:
            speed = ms * OSRM_SPEED_REDUCTION
        else:
            speed = OSRM_SPEEDS[hw]
            if area == "urban" and not (hw == "service" and tags.get("service") in SLOW_SERVICE):
                speed *= URBAN_FACTORS.get(hw, 1.0)
        if hw == "service" and tags.get("service") in SLOW_SERVICE:
            speed *= SLOW_SERVICE_FACTOR
    else:
        division = area if area in ("rural", "suburban", "urban") else "rural"
        rc = VALHALLA_CLASS[hw]
        service = (tags.get("service") or "").replace("drive_through", "drive-through")
        speed = None
        if hw == "service" and service in ("driveway", "alley", "parking_aisle", "drive-through"):
            speed = _measured(country, division, service)
        elif hw.endswith("_link"):
            kind = "link_exiting" if any(tags.get(k) for k in SIGN_TAGS) else "link_turning"
            speed = _measured(country, division, kind, rc)
        elif tags.get("junction") in ("roundabout", "circular"):
            speed = _measured(country, division, "roundabout", rc)
        if speed is None:
            speed = _measured(country, division, "way", rc)
    caps = [c for c in (SURFACE_SPEEDS.get(tags.get("surface")), TRACKTYPE_SPEEDS.get(tags.get("tracktype")))
            if c]
    if caps:
        speed = min(speed, *caps)
    return round(speed, 2) or speed  # keep even very low positive tagged speeds routable


def uses_density(profile):
    """True when a profile's speeds depend on road density even for tagged roads."""
    return SPEED_PROFILES.get(profile) is not None


def unpaved(tags):
    """True for an unpaved road (OSM wiki Key:surface and Key:tracktype)."""
    return tags.get("surface") in UNPAVED_SURFACES or tags.get("tracktype") in UNPAVED_TRACKTYPES


def is_limited_access(tags):
    """Limited access road: highway=motorway(_link), or motorroad=yes (OSM wiki Key:motorroad,
    "a road with motorway-like access restrictions")."""
    return tags.get("highway") in ("motorway", "motorway_link") or tags.get("motorroad") == "yes"


def is_toll(tags):
    return tags.get("toll") in ("yes", "true", "1") or tags.get("barrier") == "toll_booth"


def is_roundabout(tags):
    return tags.get("junction") in ("roundabout", "circular")


def name_sources(tags):
    """Keys supplying directions text. A plain name is not evidence of a translation."""
    fallback = "name" if (tags.get("name") or "").strip() else None
    return tuple(key if (tags.get(key) or "").strip() else fallback for key in ("name:ar", "name:en"))


def names(tags):
    """(Arabic name, English name) for directions; each falls back to the plain name."""
    return tuple(tags.get(key) for key in name_sources(tags))


def maxspeed(tags):
    """maxspeed in km/h, falling back to the lower of maxspeed:forward/backward."""
    ms = parse_maxspeed(tags.get("maxspeed"))
    if ms:
        return ms
    fw = parse_maxspeed(tags.get("maxspeed:forward"))
    bw = parse_maxspeed(tags.get("maxspeed:backward"))
    vals = [v for v in (fw, bw) if v]
    if vals:
        return min(vals)
    # an implicit limit given as a zone code (maxspeed=national + maxspeed:type=GB:nsl_single;
    # OSM wiki Key:maxspeed:type, Key:source:maxspeed)
    for key in ("maxspeed:type", "source:maxspeed"):
        code = tags.get(key) or ""
        if ":" in code:
            return parse_maxspeed(code)
    return None


# Barriers (OSM nodes tagged barrier=*). Values that stop each mode unless the
# node's access tags allow it; anything not listed lets every mode through.
BARRIER_BLOCKS_CAR = {
    "block", "bollard", "bus_trap", "chain", "cycle_barrier", "debris", "fence", "full-height_turnstile",
    "jersey_barrier", "kerb", "kissing_gate", "log", "motorcycle_barrier", "planter", "rope", "spikes", "stile",
    "sump_buster", "turnstile", "wall", "yes",
}
# a kerb that is lowered or flush and a rising bollard let vehicles through
OPEN_KERBS = {"lowered", "flush", "no"}
BARRIER_BLOCKS_FOOT = {"fence", "wall", "debris", "yes"}
BARRIER_BLOCKS_BIKE = {"fence", "wall", "stile", "full-height_turnstile", "turnstile", "kissing_gate", "debris", "yes"}
# gates are open unless the node says otherwise (access=private, locked=yes, ...)
BARRIER_TAGS = ("barrier", "highway", "crossing", "kerb", "bollard", "access", "motor_vehicle", "motorcar",
                "vehicle", "foot", "bicycle", "locked", "traffic_signals:direction", "direction")


CONTROL_HIGHWAYS = {"traffic_signals", "stop", "give_way", "crossing"}


def is_barrier(tags):
    """True for nodes the network needs: barriers and traffic control (signals, stop, give way, crossings)."""
    return "barrier" in tags or tags.get("highway") in CONTROL_HIGHWAYS


def control(tags):
    """Traffic control kind of a node, a key of NODE_DELAYS, or None."""
    hw = tags.get("highway")
    if hw == "traffic_signals":
        return "traffic_signals"
    if hw in ("stop", "give_way"):
        return hw
    if hw == "crossing" or (tags.get("crossing") and tags.get("crossing") != "no"):
        if tags.get("crossing") == "no":
            return None
        return "crossing_signals" if tags.get("crossing") == "traffic_signals" else "crossing"
    return None


def control_direction(tags):
    """Relative to the OSM way. Keep unsupported directions visible for review."""
    if control(tags) in ("traffic_signals", "crossing_signals"):
        return tags.get("traffic_signals:direction") or tags.get("direction")
    if control(tags) in ("stop", "give_way"):
        return tags.get("direction")
    return None


def node_delays(tags, profile=DEFAULT_PROFILE):
    """Car delay in seconds at a node (traffic control and gates)."""
    table = NODE_DELAYS.get(profile) or NODE_DELAYS[DEFAULT_PROFILE]
    delay = 0.0
    kind = control(tags)
    if kind:
        delay += table[kind]
    if tags.get("barrier") in GATES:
        delay += table["gate"]
    return delay


def barrier_access(tags):
    """((car, foot, bike) may pass, (car, foot, bike) private) at a barrier node.

    A private gate (access=private, destination, ...) lets every mode through but
    is avoided, like a private road; a locked one closes it.
    """
    ok = barrier_modes(tags)
    prv = [False, False, False]
    b = tags.get("barrier")
    if b is None or tags.get("locked") == "yes":
        return ok, tuple(prv)
    ok = list(ok)
    open_ = (b not in BARRIER_BLOCKS_CAR or tags.get("motor_vehicle") in YES or tags.get("motorcar") in YES,
             b not in BARRIER_BLOCKS_FOOT or tags.get("foot") in YES,
             b not in BARRIER_BLOCKS_BIKE or tags.get("bicycle") in YES)
    for i, keys in enumerate((CAR_KEYS, FOOT_KEYS, BIKE_KEYS)):
        v = _access(tags, keys)
        if v in PRIVATE and open_[i]:
            ok[i], prv[i] = True, True
    return tuple(ok), tuple(prv)


def barrier_modes(tags):
    """(car_ok, foot_ok, bike_ok) at a barrier node, private gates closed (see barrier_access)."""
    b = tags.get("barrier")
    access = tags.get("access")
    locked = tags.get("locked") == "yes"
    car = b not in BARRIER_BLOCKS_CAR
    foot = b not in BARRIER_BLOCKS_FOOT
    bike = b not in BARRIER_BLOCKS_BIKE
    if (b == "kerb" and tags.get("kerb") in OPEN_KERBS) or (b == "bollard" and tags.get("bollard") == "rising"):
        car = bike = True
    if locked:
        # needs a key, unless a mode's own tag below says it can pass (walkers beside a locked vehicle gate)
        car = foot = bike = False
    elif access in BARRIER_NO:
        # a gate for buses stops cars and bikes, not walkers
        car = bike = False
        foot = foot and access not in BARRIER_FOOT_NO
    elif access in YES:
        car = foot = bike = True
    mv = tags.get("motorcar") or tags.get("motor_vehicle") or tags.get("vehicle")
    if mv in YES:
        car = True
    elif mv in BARRIER_NO:
        car = False
    if tags.get("foot") in YES:
        foot = True
    elif tags.get("foot") in BARRIER_FOOT_NO:
        foot = False
    bike_access = tags.get("bicycle") or tags.get("vehicle")
    if bike_access in YES:
        bike = True
    elif bike_access in BARRIER_NO:
        bike = False
    return car, foot, bike


# Turn restrictions (relations type=restriction)
# most specific key first: restriction:motorcar wins over a generic restriction
CAR_RESTRICTION_KEYS = ("restriction:motorcar", "restriction:motor_vehicle", "restriction:vehicle", "restriction")
BIKE_RESTRICTION_KEYS = ("restriction:bicycle", "restriction:vehicle", "restriction")


# Explicit values, not a prefix match. For example no_right_turn_on_red
# must not become an unconditional prohibition.
# https://wiki.openstreetmap.org/wiki/Relation:restriction
RESTRICTION_VALUES = ("no_right_turn", "no_left_turn", "no_u_turn", "no_straight_on", "only_right_turn",
                      "only_left_turn", "only_u_turn", "only_straight_on", "no_entry", "no_exit")


def is_restriction(tags):
    # Keep even malformed or conditional-only relations for the data-quality report.
    return tags.get("type") == "restriction"


def restriction_modes(tags):
    """Static restriction per mode, including the reason a mode does not apply."""
    exceptions = {v.strip() for v in tags.get("except", "").split(";")}
    for mode, keys in (("car", CAR_RESTRICTION_KEYS), ("bike", BIKE_RESTRICTION_KEYS)):
        value = next((tags[k] for k in keys if k in tags), None)
        if any(k.split(":")[-1] in exceptions for k in keys[:-1]):
            yield mode, None, "except"
        elif value is None:
            yield mode, None, "no static rule for this mode"
        elif value not in RESTRICTION_VALUES:
            yield mode, None, "unknown restriction value '%s'" % value
        else:
            yield mode, value, ""


def restriction(tags):
    """(kind, car, bike) if one kind covers the modes, else None.

    The turn builder uses restriction_modes directly so a mode-specific
    prohibition and a mandatory movement for the other mode stay distinct.
    """
    modes = {mode: value.split("_", 1)[0] for mode, value, _ in restriction_modes(tags) if value}
    if len(set(modes.values())) != 1:
        return None
    return next(iter(modes.values())), "car" in modes, "bike" in modes
