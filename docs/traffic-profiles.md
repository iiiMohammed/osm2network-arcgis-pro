# Traffic profiles (time of day)

By default, driving times use the [car speed profile](data-model.md#speeds) and fixed
junction and turn delays. They do not vary with the time of day.

To add [historical traffic][esri-hist] in a **file geodatabase**, set **Traffic Profiles (CSV)**
in **Create OSM Network Dataset** or **4. Build OSM Network Dataset**. Set **Time Zone** to
the local time zone of the roads, for example `Arab Standard Time`. A blank time zone is an
error with a CSV. The default `UTC` triggers a warning.

The toolbox ships no traffic data. Fill in the template with observations you are licensed to use.
Each hour's speed factor applies to all drivable roads. Choose values that represent the
whole area. [Ferry crossings](data-model.md#ferries) have no profile rows. Their crossing
time stays fixed, even when congestion slows the approach roads.

## The CSV

Supply exactly one row for each hour of the week (168 rows including weekends).

| Column | Values |
|---|---|
| `day` | `Sunday` .. `Saturday` (or `Sun` .. `Sat`, or `1` .. `7` with Sunday = 1) |
| `hour` | `0` .. `23`, local time of the roads |
| `speed_factor` | Observed speed divided by free-flow speed, greater than 0 and at most 1 |

You can replace `speed_factor` with `congestion_pct`, the nonnegative percentage of extra
travel time over free flow ([TomTom Traffic Index][tt-about]). The conversion is
`speed_factor = 1 / (1 + congestion_pct / 100)`. For example, 25% extra time gives a speed
factor of 0.8. If both columns are present, a nonempty `speed_factor` takes precedence.

```
day,hour,speed_factor
Sunday,0,1.0
Sunday,1,1.0
...
Saturday,23,1.0
```

[`examples/traffic_profile_template.csv`](../examples/traffic_profile_template.csv) has all 168
rows at 1.0 (free flow). Copy it and fill in your values. The tool reports the line number
for invalid or duplicate entries. For missing hours it reports the count and up to three
examples.

ArcGIS stores a speed factor between 0 and 1 for each equal time slice of the day
([Esri][esri-hist], "Profiles table"). The CSV gives one value per hour, so the profiles have
24 slices of 60 minutes (`SpeedFactor_0000` to `SpeedFactor_2300`).

## What the network gets

The toolbox creates two tables at the root of the file geodatabase.

- `OSM_DailyProfiles` stores seven rows, from Sunday (ObjectID 1) to Saturday (ObjectID 7).
  Each row holds 24 hourly factors and a `ProfileName` based on the CSV file stem and day.
- `OSM_Roads_DailyProfiles` links each permitted non-ferry driving direction to the seven daily
  profiles (`PROFILE_1` through `PROFILE_7`). `EdgeFCID` is the geodatabase ID (`DSID`) of
  the roads feature class. `EdgeFID` identifies the road. `EdgeFrmPos` and `EdgeToPos` run
  from 0 to 1 along the digitised direction and from 1 to 0 against it. The toolbox calculates
  `FreeflowKPH` from the edge's shape length in metres and its `car_min` in minutes.

The Edge Traffic evaluator uses these tables for the time-aware cost `TravelTime`. With a
solve time, it adjusts each profiled road's travel time using the profile for the local day and time.
At a constant factor of 0.5, a profiled road takes twice as long to traverse. Junction and turn
delays stay fixed. Without a solve time, edges use `DriveTime`. Where a profile is missing,
`WeekdayFallbackTravelTime` and `WeekendFallbackTravelTime` use the same edge minutes as `DriveTime`.

On current roads the free-flow base includes the directional control delay for each
travel direction. Its hourly speed factor therefore scales that delay as part of the
edge cost. The separate junction delay is added once. Ferries keep their fixed crossing time.

The [time-based driving modes](data-model.md#network-dataset) minimise `TravelTime`.
**Driving Distance** still minimises length. Its time attribute is `TravelTime`.

## Updating roads and profiles

**Update OSM Network Dataset** reuses the stored daily factors and rebuilds the links and
base speeds for the replacement roads. The same rule applies to both
[upgrade actions](user-guide.md#choose-an-update-action). For a network with historical traffic,
choose an empty file geodatabase for an upgraded copy. An enterprise geodatabase cannot host
the profiles. Preview writes no rows. To add or change the factors, supply a new CSV to Create
or Build. Update does not reread the original CSV.

Use a separate file geodatabase for each network with traffic. The table names are fixed,
and Update rewrites the entire road-to-profile table when it finds `OSM_DailyProfiles`.

## Solving with a time

In the Route, OD Cost Matrix, Closest Facility or Service Area settings, set the
**Arrive/Depart Date-Time**. For a [Route analysis][esri-route] in Python, set `nd` to the
network dataset path and configure the solver before loading stops.

```python
import datetime

import arcpy

route = arcpy.nax.Route(nd)
route.travelMode = arcpy.nax.GetTravelModes(nd)["Driving"]
route.timeOfDay = datetime.datetime(2026, 12, 20, 17, 30)   # a Sunday
route.timeZone = arcpy.nax.TimeZoneUsage.LocalTimeAtLocations
```

## Limits

- The toolbox cannot import profiles into an enterprise geodatabase or use live traffic.
- An area-wide average cannot capture congestion on individual streets or live incidents.
- The baseline for each edge comes from the selected [car speed profile](data-model.md#speeds).
  Factors measured against a different baseline can give different travel times.
- Do not derive profiles from Google Maps times: its terms forbid using its results to build or
  check other map data. Check the licence of any traffic source before you use it.

## Sources

- Esri, [Historical traffic][esri-hist] and [Support traffic](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/support-traffic.html)
- Esri, [Route solver properties][esri-route]
- TomTom Traffic Index, [congestion level][tt-about]

[esri-hist]: https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/historical-traffic.html
[esri-route]: https://doc.esri.com/en/arcgis-pro/latest/arcpy/network-analyst/route.html
[tt-about]: https://www.tomtom.com/traffic-index/about/
