"""A geodatabase in memory with the few parts of arcpy that writing and editing the roads needs. All in one coordinate system."""
import json
import os
import struct
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

TYPES = {"TEXT": "String", "LONG": "Integer", "SHORT": "SmallInteger", "DOUBLE": "Double", "DATE": "Date", "BLOB": "Blob",
         "TIMESTAMPOFFSET": "TimestampOffset"}
SR = SimpleNamespace(name="UTM", factoryCode=1, type="Geographic", exportToString=lambda: "UTM")


def wkb(line):
    return struct.pack("<BII", 1, 2, len(line)) + b"".join(struct.pack("<dd", *p) for p in line)


@contextmanager
def iter_with(rows):
    yield rows


class Line(bytes):
    WKB = property(bytes)

    def projectAs(self, _):
        (*_, count), size = struct.unpack("<BII", self[:9]), 16
        ends = (struct.unpack_from("<dd", self, 9 + size * k) for k in (0, count - 1))
        return SimpleNamespace(**{name: SimpleNamespace(X=x, Y=y) for name, (x, y) in zip(("firstPoint", "lastPoint"), ends)})


class Table(object):
    def __init__(self, fields=()):
        self.fields, self.rows, self.next = {"objectid": ("OBJECTID", "OID", None), "shape": ("Shape", "Geometry", None)}, [], 1
        for field in fields:
            self.add(*field)

    def add(self, name, kind, length=None):
        assert name.lower() not in self.fields, name
        self.fields[name.lower()] = (name, TYPES[kind], length)
        for row in self.rows:
            row[name.lower()] = None

    def insert(self, names, values):
        row = dict.fromkeys(self.fields)
        row["objectid"], self.next = self.next, self.next + 1
        self.rows.append(row)
        self.update(row, names, values)
        return row["objectid"]

    def update(self, row, names, values):
        assert len(names) == len(values)
        for name, value in zip(map(str.lower, names), values):
            if name == "shape@json":
                row["shape"] = wkb(json.loads(value)["paths"][0])
            elif name == "shape@":
                row["shape"] = value
            elif name != "oid@":
                _, kind, length = self.fields[name]
                if value is not None:
                    assert isinstance(value, str) == (kind == "String"), (name, value)
                    assert kind != "String" or length is None or len(value) <= length, (name, value)
                row[name] = value

    def read(self, row, names):
        special = {"oid@": "objectid", "shape@wkb": "shape", "shape@": "shape"}
        return [row[special.get(n.lower(), n.lower())] for n in names]


class Cursor(object):
    def __init__(self, table, names, *_, **__):
        self.table, self.names, self.row = table, names, None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def __iter__(self):
        for row in list(self.table.rows):
            self.row = row
            yield self.table.read(self.row, self.names)

    def insertRow(self, values):
        return self.table.insert(self.names, values)

    def updateRow(self, values):
        self.table.update(self.row, self.names, values)

    def deleteRow(self):
        self.table.rows = [row for row in self.table.rows if row is not self.row]


def connect(api):
    """Give a mocked arcpy a geodatabase. Returns {path: Table}; a path of a container has None."""
    tables = {}

    def copy(source, target):
        assert target not in tables, target
        new = Table()
        new.fields = dict(tables[source].fields)
        for row in tables[source].rows:
            new.rows.append({**row, "objectid": new.next})
            new.next += 1
        tables[target] = new

    def delete(path):
        for name in [n for n in tables if n == path or n.startswith(path + os.sep)]:
            del tables[name]

    def add_fields(path, fields):
        for name, kind, _, length, *_ in fields:
            tables[path].add(name, kind, length or None)

    def fields(path):
        return [SimpleNamespace(name=name, type=kind, length=length, aliasName=name, defaultValue=None, domain="")
                for name, kind, length in tables[path].fields.values()]

    def create(folder, name, *_, **__):
        assert os.path.join(folder, name) not in tables, name
        tables[os.path.join(folder, name)] = Table()

    def cursor(path, names, *args, **kwargs):
        found = Cursor(tables[path], names)
        if args and args[0]:
            field = args[0].replace(" IS NOT NULL", "").lower()
            return iter_with([row for row in found if found.row[field] is not None])
        return found
    for name in ("SearchCursor", "UpdateCursor", "InsertCursor"):
        setattr(api.da, name, cursor)
    tools = api.management
    tools.CopyFeatures, tools.Delete, tools.AddFields, tools.CreateFeatureclass = copy, delete, add_fields, create
    tools.CreateTable = create
    api.da.ListDomains = lambda _: []
    tools.CreateFeatureDataset = lambda gdb, name, _: tables.update({os.path.join(gdb, name): None})
    tools.TruncateTable = lambda path: tables[path].rows.clear()
    tools.GetCount = lambda path: [str(len(tables[path].rows))]
    def select(source, target, where):
        copy(source, target)
        oids = {int(n) for n in where[where.index("(") + 1:-1].split(",")}
        tables[target].rows = [new for old, new in zip(tables[source].rows, tables[target].rows) if old["objectid"] in oids]
    api.analysis.Select = select
    api.ListFields, api.Exists = fields, tables.__contains__
    api.ValidateFieldName = lambda name, _: name.replace(" ", "_")
    api.FromWKB = lambda data, _: Line(data)
    api.AsShape = lambda data, _: SimpleNamespace(projectAs=lambda __: Line(wkb(data["paths"][0])))
    api.Describe = lambda path: SimpleNamespace(
        DSID=1 + sorted(n for n in tables if isinstance(n, str)).index(path),
        dataType="FeatureDataset" if tables.get(path) is None else "FeatureClass", spatialReference=SR, OIDFieldName="OBJECTID",
        shapeFieldName="Shape", fields=fields(path) if tables.get(path) else ())
    api.EnvManager = MagicMock()
    api.AddFieldDelimiters = lambda _, name: name
    return tables
