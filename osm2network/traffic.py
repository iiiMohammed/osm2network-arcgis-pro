"""Historical traffic for OSM networks from a profile CSV that the user supplies.

ArcGIS Pro's historical traffic model (Esri, "Historical traffic",
https://desktop.arcgis.com/en/arcmap/latest/extensions/network-analyst/traffic-historical-10-1-and-later.htm)
stores, per edge direction and weekday, the ObjectID of a daily profile: a row
of equal time slices holding a speed factor between 0 and 1 (observed speed
divided by free-flow speed). The edge's free-flow travel time divided by the
factor is the typical travel time at that time of day.

This toolbox ships no traffic figures. The user gives a CSV with one row per
weekday and hour, from data they are licensed to use:

    day,hour,speed_factor
    Sunday,0,0.95
    ...

``day`` is Sunday..Saturday (or 1..7, Sunday = 1, Esri's PROFILE_1..7 order),
``hour`` is 0..23 in local time. Instead of ``speed_factor`` the CSV may give
``congestion_pct``, the extra travel time over free flow in percent (the
TomTom Traffic Index definition, https://www.tomtom.com/traffic-index/about/);
it is converted with speed_factor = 1 / (1 + congestion_pct / 100).

Drivable roads except ferries get the profile of each weekday, so the CSV should describe
the area of the network as a whole (for example a city-wide average).

No ArcGIS needed; testable anywhere.
"""
import csv

__all__ = ["SLICE_MINUTES", "N_SLICES", "DAYS", "read_csv", "factor_from_congestion", "profiles", "week_ids",
           "typical_minutes"]

SLICE_MINUTES = 60                            # one value per hour
N_SLICES = 24 * 60 // SLICE_MINUTES
DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")   # Esri PROFILE_1..7


class ProfileError(ValueError):
    pass


def factor_from_congestion(pct):
    """Speed factor from a congestion level in percent: 1 / (1 + pct / 100)."""
    pct = float(pct)
    if pct < 0:
        raise ProfileError("congestion_pct must be >= 0, got %g" % pct)
    return 1.0 / (1.0 + pct / 100.0)


def _day(value):
    v = str(value).strip()
    if v.isdigit() and 1 <= int(v) <= 7:
        return DAYS[int(v) - 1]
    for d in DAYS:
        if v.lower() in (d.lower(), d[:3].lower()):
            return d
    raise ProfileError("unknown day %r (use Sunday..Saturday or 1..7)" % value)


def read_csv(path):
    """Read a profile CSV: {day: [24 speed factors]}, every day and hour present exactly once."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ProfileError("%s has no rows" % path)
    cols = {c.strip().lower() for c in rows[0]}
    if not {"day", "hour"} <= cols or not ({"speed_factor", "congestion_pct"} & cols):
        raise ProfileError("the CSV needs the columns day, hour and speed_factor (or congestion_pct)")
    out = {d: [None] * N_SLICES for d in DAYS}
    for n, raw in enumerate(rows, start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        try:
            day, hour = _day(r["day"]), int(r["hour"])
            if not 0 <= hour < N_SLICES:
                raise ProfileError("hour must be 0..23")
            if r.get("speed_factor"):
                value = float(r["speed_factor"])
                if not 0 < value <= 1:
                    raise ProfileError("speed_factor must be > 0 and <= 1")
            else:
                value = factor_from_congestion(r["congestion_pct"])
        except (ProfileError, ValueError, KeyError) as e:
            raise ProfileError("line %d: %s" % (n, e)) from e
        if out[day][hour] is not None:
            raise ProfileError("line %d: %s %d:00 is given twice" % (n, day, hour))
        out[day][hour] = value
    missing = ["%s %d:00" % (d, h) for d in DAYS for h in range(N_SLICES) if out[d][h] is None]
    if missing:
        raise ProfileError("%d day-hours are missing, for example %s" % (len(missing), ", ".join(missing[:3])))
    return out


def profiles(days, name="Traffic"):
    """Profile table rows: (profile_id, name, factors[N_SLICES]), one per weekday.

    Profile k is the k-th row of the table (ObjectID k): 1 Sunday .. 7 Saturday.
    """
    return [(i + 1, "%s %s" % (name, d), list(days[d])) for i, d in enumerate(DAYS)]


def week_ids():
    """Profile IDs Sunday..Saturday for a driving edge: each weekday has its own profile."""
    return tuple(range(1, 8))


def typical_minutes(free_flow_minutes, factor):
    """Travel time at a speed factor (what the network's edge traffic evaluator computes)."""
    return free_flow_minutes / factor
