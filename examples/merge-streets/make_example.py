"""Make the two example files of Merge Streets With OSM from open data.

    pip install osmium pyshp
    python examples/merge-streets/make_example.py

old-map.osm.pbf        central Amsterdam from OpenStreetMap, without the small streets of one district (ODbL)
amsterdam-streets.zip  the car streets of the same area from the Dutch national road file, a shapefile (CC0)

The road file changes every month, so a new run gives a newer layer than the one in the repository.
"""
import io
import json
import math
import os
import urllib.parse
import urllib.request
import zipfile

import osmium
import shapefile

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "..", "..", "tests", "data", "amsterdam-centre-roads.osm.pbf")
WFS = "https://service.pdok.nl/rws/nationaal-wegenbestand-wegen/wfs/v1_0?"
BOX = 4.8680, 52.3560, 4.9260, 52.3840      # west, south, east, north
CENTRE, RADIUS = (4.8795, 52.3750), 450.0   # the district that the old map does not have
SMALL = {"secondary", "tertiary", "unclassified", "residential", "living_street"}
# not for cars: cycle path, footpath, pedestrian zone, bus and public transport lane, ferries, parking places
NOT_FOR_CARS = {"FP", "VP", "VZ", "BUS", "OVB", "VDF", "VDV", "PP", "PR", "PC", "CADO"}
FIELDS = ("wvkId", "sttNaam", "rijrichtng", "bstCode", "frc", "gmeNaam")
PROJECTION = ('GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
              'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]')


def old_map(path):
    nodes = {n.id: (n.lon, n.lat) for n in osmium.FileProcessor(SOURCE, osmium.osm.NODE)}

    def missing(way):
        if way.tags.get("highway") not in SMALL:
            return False
        lon, lat = nodes[way.nodes[len(way.nodes) // 2].ref]
        x = (lon - CENTRE[0]) * 111320 * math.cos(math.radians(lat))
        return math.hypot(x, (lat - CENTRE[1]) * 110574) < RADIUS

    if os.path.exists(path):
        os.remove(path)
    gone = 0
    with osmium.SimpleWriter(path) as out:
        for o in osmium.FileProcessor(SOURCE):
            if o.is_way() and missing(o):
                gone += 1
            else:
                out.add(o)
    print("left out %d ways" % gone)


def streets(path):
    found, start = {}, 0
    while True:
        query = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": "wegvakken",
                 "outputFormat": "application/json", "srsName": "EPSG:4326", "count": 1000, "startIndex": start,
                 "bbox": "%f,%f,%f,%f,urn:ogc:def:crs:EPSG::4326" % (BOX[1], BOX[0], BOX[3], BOX[2])}
        with urllib.request.urlopen(WFS + urllib.parse.urlencode(query), timeout=60) as r:
            page = json.load(r)["features"]
        if not page:
            break
        found.update((f["id"], f) for f in page)
        start += 1000
    files = {k: io.BytesIO() for k in ("shp", "shx", "dbf")}
    out = shapefile.Writer(shapeType=shapefile.POLYLINE, encoding="utf-8", **files)
    out.field("wvkId", "N", 12)
    for name, size in zip(FIELDS[1:], (80, 1, 5, 1, 40)):
        out.field(name, "C", size)
    n = 0
    for f in sorted(found.values(), key=lambda f: f["properties"]["wvkId"]):
        p, g = f["properties"], f["geometry"]
        parts = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
        inside = all(BOX[0] < q[0] < BOX[2] and BOX[1] < q[1] < BOX[3] for part in parts for q in part)
        if inside and p["bstCode"] not in NOT_FOR_CARS:
            out.line([[(round(q[0], 7), round(q[1], 7)) for q in part] for part in parts])
            out.record(*[int(p[k]) if k == "wvkId" else p[k] or "" for k in FIELDS])
            n += 1
    out.close()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for k, data in files.items():
            z.writestr("amsterdam-streets." + k, data.getvalue())
        z.writestr("amsterdam-streets.prj", PROJECTION)
        z.writestr("amsterdam-streets.cpg", "UTF-8")
    print("wrote %d streets" % n)


if __name__ == "__main__":
    old_map(os.path.join(HERE, "old-map.osm.pbf"))
    streets(os.path.join(HERE, "amsterdam-streets.zip"))
