"""Check and clip public transit timetables (GTFS Schedule), without ArcGIS.

ArcGIS Pro turns a GTFS folder into its public transit data model (Esri, "GTFS To
Public Transit Data Model"). That tool needs stops.txt, routes.txt, trips.txt,
stop_times.txt and calendar.txt or calendar_dates.txt, and skips a dataset with blank
stop times unless it may interpolate them. ``check`` reports these problems first.

``clip`` writes a smaller feed for one area. A trip that leaves the area keeps its
stops inside it, with their original times. pathways, transfers, levels and shapes are
left out: Esri's tool does not use the first three, and uses shapes only for drawing.

GTFS reference: https://gtfs.org/documentation/schedule/reference/
"""
import bisect
import collections
import csv
import datetime
import io
import os
import re
import zipfile

import numpy as np

__all__ = ["FeedError", "Feed", "seconds", "clip", "check", "direct_rides", "fastest", "charge_connectors"]

REQUIRED = ("agency", "stops", "routes", "trips", "stop_times")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class FeedError(ValueError):
    """The GTFS feed cannot be used."""


class Feed(object):
    """Tables of a GTFS .zip file or folder, read row by row as dictionaries."""

    def __init__(self, path):
        self.path = path
        if os.path.isdir(path):
            names = os.listdir(path)
        elif zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
        else:
            raise FeedError("Not a GTFS .zip file or folder: " + path)
        self.tables = {n[:-4] for n in names if n.endswith(".txt") and "/" not in n}
        missing = [t for t in REQUIRED if t not in self.tables]
        if not self.tables & {"calendar", "calendar_dates"}:
            missing.append("calendar or calendar_dates")
        if missing:
            raise FeedError("GTFS files missing: " + ", ".join(missing))

    def rows(self, table):
        """Yield the rows of a table; an absent optional table has none."""
        if table not in self.tables:
            return
        name = table + ".txt"
        if os.path.isdir(self.path):
            with open(os.path.join(self.path, name), encoding="utf-8-sig", newline="") as f:
                yield from csv.DictReader(f)
        else:
            with zipfile.ZipFile(self.path) as z, z.open(name) as raw:
                yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))


def seconds(text):
    """Seconds after the start of the service day; None when blank. Hours may pass 24."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        h, m, s = map(int, text.split(":"))
    except ValueError:
        raise FeedError("Invalid GTFS time: " + text) from None
    if h < 0 or not (0 <= m < 60 and 0 <= s < 60):
        raise FeedError("Invalid GTFS time: " + text)
    return h * 3600 + m * 60 + s


def _date(text):
    return datetime.datetime.strptime(text.strip(), "%Y%m%d").date()


def _services_on(feed, day):
    active = {r["service_id"] for r in feed.rows("calendar")
              if r[DAYS[day.weekday()]] == "1" and _date(r["start_date"]) <= day <= _date(r["end_date"])}
    for r in feed.rows("calendar_dates"):
        if _date(r["date"]) == day:
            (active.add if r["exception_type"] == "1" else active.discard)(r["service_id"])
    return active


def _write(folder, table, rows):
    rows = iter(rows)
    first = next(rows, None)
    if first is None:
        return 0
    n = 1
    with open(os.path.join(folder, table + ".txt"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, list(first), lineterminator="\n")
        w.writerow(dict(zip(first, first)))
        w.writerow(first)
        for r in rows:
            w.writerow(r)
            n += 1
    return n


def clip(source, folder, bbox, day=None):
    """Write the part of a feed inside bbox (west, south, east, north) to an empty folder.

    With day (datetime.date) only trips that run on that date are kept. Their calendar
    rows are unchanged. Returns the number of rows written per table.
    """
    feed = Feed(source)
    if os.path.isdir(folder) and os.listdir(folder):
        raise FeedError("The output folder is not empty: " + folder)
    west, south, east, north = bbox
    services = _services_on(feed, day) if day else None
    trips = {r["trip_id"]: r for r in feed.rows("trips") if services is None or r["service_id"] in services}
    stops = {r["stop_id"]: r for r in feed.rows("stops")}

    def inside(r):
        try:
            return west <= float(r["stop_lon"]) <= east and south <= float(r["stop_lat"]) <= north
        except (KeyError, TypeError, ValueError):
            return False

    near = {k for k, r in stops.items() if inside(r)}
    times = collections.defaultdict(list)
    for r in feed.rows("stop_times"):
        if r["stop_id"] in near and r["trip_id"] in trips:
            times[r["trip_id"]].append(r)
    times = {k: v for k, v in times.items() if len(v) > 1}
    if not times:
        raise FeedError("No trips with two stops inside the area" + (" on %s" % day if day else ""))
    used = {r["stop_id"] for v in times.values() for r in v}
    # a platform needs its station, and the station's entrances lead to the street
    used |= {stops[s].get("parent_station") for s in used} - {None, ""}
    used |= {k for k, r in stops.items() if r.get("location_type") == "2" and r.get("parent_station") in used}
    kept = [trips[k] for k in times]
    routes = {r["route_id"] for r in kept}
    service_ids = {r["service_id"] for r in kept}
    route_rows = [r for r in feed.rows("routes") if r["route_id"] in routes]
    agencies = {r.get("agency_id") for r in route_rows}
    agency_rows = list(feed.rows("agency"))
    os.makedirs(folder, exist_ok=True)
    counts = {
        "agency": _write(folder, "agency", (r for r in agency_rows
                                            if len(agency_rows) == 1 or r.get("agency_id") in agencies)),
        "stops": _write(folder, "stops", (r for k, r in stops.items() if k in used)),
        "routes": _write(folder, "routes", route_rows),
        "trips": _write(folder, "trips", kept),
        "stop_times": _write(folder, "stop_times", (r for v in times.values()
                                                    for r in sorted(v, key=lambda x: int(x["stop_sequence"])))),
    }
    for table in ("calendar", "calendar_dates"):
        counts[table] = _write(folder, table, (r for r in feed.rows(table) if r["service_id"] in service_ids))
    counts["frequencies"] = _write(folder, "frequencies",
                                   (r for r in feed.rows("frequencies") if r["trip_id"] in times))
    return counts


def check(source):
    """Return (summary, problems) of a feed; problems is a list of messages."""
    feed = Feed(source)
    problems = []
    stops = {r["stop_id"]: r for r in feed.rows("stops")}
    routes = {r["route_id"]: r["route_type"] for r in feed.rows("routes")}
    trips = {r["trip_id"]: r for r in feed.rows("trips")}
    first, last, services = None, None, set()
    ranges = []
    for r in feed.rows("calendar"):
        services.add(r["service_id"])
        ranges.append((_date(r["start_date"]), _date(r["end_date"])))
    dates = [d for pair in ranges for d in pair]
    for r in feed.rows("calendar_dates"):
        services.add(r["service_id"])
        if r["exception_type"] == "1":
            dates.append(_date(r["date"]))
    if dates:
        first, last = min(dates), max(dates)
    blank = unknown = backwards = 0
    per_trip = collections.Counter()
    order = {}
    for r in feed.rows("stop_times"):
        trip = r["trip_id"]
        per_trip[trip] += 1
        if r["stop_id"] not in stops or trip not in trips:
            unknown += 1
        arrive, leave = seconds(r["arrival_time"]), seconds(r["departure_time"])
        if arrive is None or leave is None:
            blank += 1
            continue
        backwards += leave < arrive
        order.setdefault(trip, []).append((int(r["stop_sequence"]), arrive, leave))
    for v in order.values():
        v.sort()
        backwards += sum(b[1] < a[2] for a, b in zip(v, v[1:]))

    def report(n, text):
        if n:
            problems.append("%d %s" % (n, text))

    report(blank, "stop times are blank: ArcGIS Pro skips the feed unless it may interpolate them")
    report(unknown, "stop times name an unknown stop or trip")
    report(backwards, "stop times go back in time")
    report(sum(per_trip[t] < 2 for t in trips), "trips have fewer than two stops")
    report(sum(t["route_id"] not in routes for t in trips.values()), "trips name an unknown route")
    report(sum(t["service_id"] not in services for t in trips.values()), "trips have no service dates")
    report(sum(bool(r.get("parent_station")) and r["parent_station"] not in stops for r in stops.values()),
           "stops name an unknown parent station")
    if ranges and max(a for a, b in ranges) > min(b for a, b in ranges):
        problems.append("service periods do not all overlap: solve for an exact date, not a weekday")
    summary = {"stops": len(stops), "routes": len(routes), "trips": len(trips), "stop_times": sum(per_trip.values()),
               "route_types": dict(collections.Counter(routes.values())), "first_date": first, "last_date": last}
    return summary, problems


def direct_rides(source, day, count, start=0, end=86400):
    """Scheduled rides without a change on a date, spread over the timetable, to test a network with.

    Each is (from_stop row, to_stop row, departure seconds, arrival seconds). An ideal
    route that leaves at the departure time never arrives later than the ride.
    """
    feed = Feed(source)
    services = _services_on(feed, day)
    trips = {r["trip_id"] for r in feed.rows("trips") if r["service_id"] in services}
    trips -= {r["trip_id"] for r in feed.rows("frequencies")}   # their stop times are only relative
    stops = {r["stop_id"]: r for r in feed.rows("stops")}
    times = collections.defaultdict(list)
    for r in feed.rows("stop_times"):
        if r["trip_id"] in trips and r["arrival_time"].strip() and r["departure_time"].strip():
            times[r["trip_id"]].append(r)
    rides = []
    for trip in sorted(times):
        v = sorted(times[trip], key=lambda x: int(x["stop_sequence"]))
        # GTFS: pickup_type / drop_off_type 1 = not available
        a = next((r for r in v if (r.get("pickup_type") or "0") == "0"), None)
        b = next((r for r in reversed(v) if (r.get("drop_off_type") or "0") == "0"), None)
        if a and b and int(a["stop_sequence"]) < int(b["stop_sequence"]) and a["stop_id"] != b["stop_id"]:
            leave = seconds(a["departure_time"])
            if start <= leave < end:
                rides.append((stops[a["stop_id"]], stops[b["stop_id"]], leave, seconds(b["arrival_time"])))
    step = max(1, len(rides) // count) if count else 1
    return rides[::step][:count]


def fastest(source, day, rides, walk_kmh=5.0):
    """Shortest possible minutes for each ride of direct_rides, to find a network that is too fast.

    A connection scan over the timetable of the date: any number of changes, no time to
    change, and walking in a straight line between any two stops. A real network has longer
    walks, so a shorter time than this means that it moves people for free somewhere.
    """
    feed = Feed(source)
    services = _services_on(feed, day)
    trips = {r["trip_id"] for r in feed.rows("trips") if r["service_id"] in services}
    located = [r for r in feed.rows("stops") if (r.get("stop_lat") or "").strip() and (r.get("stop_lon") or "").strip()]
    index = {r["stop_id"]: i for i, r in enumerate(located)}
    lat = np.radians([float(r["stop_lat"]) for r in located])
    lon = np.radians([float(r["stop_lon"]) for r in located])
    speed = walk_kmh / 3.6

    def walk(i):
        h = (np.sin((lat - lat[i]) / 2) ** 2
             + np.cos(lat) * np.cos(lat[i]) * np.sin((lon - lon[i]) / 2) ** 2)
        # the polar radius is the shortest, so the distance is never too long
        return 2 * 6356752.0 * np.arcsin(np.sqrt(h)) / speed

    times = collections.defaultdict(list)
    for r in feed.rows("stop_times"):
        if r["trip_id"] in trips and r["stop_id"] in index:
            times[r["trip_id"]].append((int(r["stop_sequence"]), index[r["stop_id"]],
                                        seconds(r["arrival_time"]), seconds(r["departure_time"])))
    hops = []
    for trip, v in times.items():
        v = sorted(x for x in v if x[2] is not None and x[3] is not None)
        hops += [(a[3], a[0], b[2], a[1], b[1], trip) for a, b in zip(v, v[1:])]
    hops.sort(key=lambda h: h[:3])
    leaves = [h[0] for h in hops]
    result = []
    for start, end, leave, _ in rides:
        goal = index[end["stop_id"]]
        best = leave + walk(index[start["stop_id"]])
        aboard = set()
        for depart, _, arrive, a, b, trip in hops[bisect.bisect_left(leaves, leave):]:
            if depart > best[goal]:
                break
            if trip in aboard or best[a] <= depart:
                aboard.add(trip)
                if arrive < best[b]:
                    best = np.minimum(best, arrive + walk(b))
        result.append(float(best[goal] - leave) / 60.0)
    return result


def charge_connectors(xml):
    """Make StopConnectors cost walking time in Esri's transit network template.

    Esri's TransitNetworkTemplate.xml gives them no time, so a route crosses a station for
    free, even between entrances hundreds of meters apart. Esri's transit data model page
    says walk time may be added to them. This copies what the template does on Streets.
    """
    costs = ("WalkTime", "PublicTransitTime")
    blocks = re.findall(r"<NetworkAssignment\b.*?</NetworkAssignment>", xml, flags=re.S)
    of = {(name, source): [b for b in blocks if "<NetworkAttributeName>%s<" % name in b
                           and "<NetworkSourceName>%s<" % source in b]
          for name in costs for source in ("Streets", "StopConnectors")}
    if any(of[name, "StopConnectors"] for name in costs):
        raise ValueError("The template already sets a time on StopConnectors")
    added = []
    for name in costs:
        if len(of[name, "Streets"]) != 2:
            raise ValueError("The template has no %s for both directions of Streets" % name)
        added += [re.sub(r"<ID>-?\d+</ID>", "<ID>-1</ID>", b.replace("<NetworkSourceName>Streets<",
                                                                    "<NetworkSourceName>StopConnectors<"), count=1)
                  for b in of[name, "Streets"]]
    end = "</NetworkAssignments>"
    if xml.count(end) != 1:
        raise ValueError("Not a network dataset template")
    return xml.replace(end, "".join(added) + end)
