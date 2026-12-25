"""Write the tool help files (.pyt.xml) next to OSM2Network.pyt.

    python tools/build_help.py          # write the files
    python tools/build_help.py --check  # exit 1 if they are out of date

ArcGIS Pro reads OSM2Network.pyt.xml (toolbox) and OSM2Network.<Tool>.pyt.xml
(one per tool) for the help shown in the tool dialog and on the tool's help
page. The text comes from tools/tool_help.py; tool and parameter names, labels,
data types and directions are read from OSM2Network.pyt without importing it
(so arcpy is not needed). Standard library only.
"""
import ast
import html
import os
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tool_help  # noqa: E402

PYT = os.path.join(ROOT, "OSM2Network.pyt")
TOOLBOX_NAME = "OSM2Network"
HELP_PATH = r"c:\program files\arcgis\pro\Resources\Help\gp"
DATE = "20261219"

DATATYPES = {
    "DEFile": "File", "DEWorkspace": "Workspace", "DEFolder": "Folder",
    "DEFeatureClass": "Feature Class", "DENetworkDataset": "Network Dataset",
    "GPString": "String", "GPStringHidden": "String Hidden", "GPBoolean": "Boolean",
    "GPLong": "Long", "GPDouble": "Double", "GPFeatureLayer": "Feature Layer", "GPValueTable": "Value Table", "Field": "Field",
    "GPExtent": "Extent", "GPDate": "Date",
    "GPSpatialReference": "Spatial Reference",
}


def _const(node, env):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    return None


def _param_spec(call, env):
    """(name, label, datatype, direction, type) of a _param(...) call."""
    names = ("name", "label", "datatype", "direction", "required", "category", "derived")
    vals = {"direction": "Input", "required": True, "derived": False}
    for k, a in zip(names, call.args):
        vals[k] = _const(a, env)
    for kw in call.keywords:
        vals[kw.arg] = _const(kw.value, env)
    ptype = "Derived" if vals["derived"] else ("Required" if vals["required"] else "Optional")
    return vals["name"], vals["label"], vals["datatype"], vals["direction"], ptype


def _is_call(node, name):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name


def read_pyt(path=PYT):
    """{class name: {"label": str, "params": [(name, label, datatype, direction, type)]}} in toolbox order."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    helpers = {}  # helper function name -> (arg names, defaults, _param call)
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name.startswith("_") and fn.name != "_param":
            call = next((n for n in ast.walk(fn) if _is_call(n, "_param")), None)
            if call is not None:
                args = [a.arg for a in fn.args.args]
                defaults = dict(zip(args[len(args) - len(fn.args.defaults):],
                                    [_const(d, {}) for d in fn.args.defaults]))
                helpers[fn.name] = (args, defaults, call)

    def spec(call):
        if _is_call(call, "_param"):
            return _param_spec(call, {})
        args, defaults, inner = helpers[call.func.id]
        env = dict(defaults)
        env.update({a: _const(v, {}) for a, v in zip(args, call.args)})
        return _param_spec(inner, env)

    tools = {}
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        methods = {m.name: m for m in cls.body if isinstance(m, ast.FunctionDef)}
        if "getParameterInfo" not in methods:
            continue
        label = None
        for n in ast.walk(methods["__init__"]):
            if (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Attribute)
                    and n.targets[0].attr == "label"):
                label = _const(n.value, {})
        local = {}
        ret = None
        for n in ast.walk(methods["getParameterInfo"]):
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Call) \
                    and isinstance(n.value.func, ast.Name) and (n.value.func.id == "_param" or n.value.func.id in helpers):
                local[n.targets[0].id] = spec(n.value)
            if isinstance(n, ast.Return):
                ret = n.value
        tools[cls.name] = {"label": label, "params": [local[e.id] for e in ret.elts]}
    return tools


def _html(paragraphs):
    body = "".join("<P><SPAN>%s</SPAN></P>" % html.escape(p, quote=False) for p in paragraphs)
    return '<DIV STYLE="text-align:Left;"><DIV>%s</DIV></DIV>' % body


def _html_list(items):
    body = "".join("<LI><P><SPAN>%s</SPAN></P></LI>" % html.escape(p, quote=False) for p in items)
    return '<DIV STYLE="text-align:Left;"><DIV><UL>%s</UL></DIV></DIV>' % body


def _esri(meta):
    esri = ET.SubElement(meta, "Esri")
    for tag, text in (("CreaDate", DATE), ("CreaTime", "00000000"), ("ArcGISFormat", "1.0"),
                      ("SyncOnce", "FALSE"), ("ModDate", DATE), ("ModTime", "00000000"),
                      ("ArcGISProfile", "ItemDescription")):
        ET.SubElement(esri, tag).text = text


def _tail(meta, title, summary, tags, fmt):
    info = ET.SubElement(meta, "dataIdInfo")
    ET.SubElement(ET.SubElement(info, "idCitation"), "resTitle").text = title
    ET.SubElement(info, "idPurp").text = summary
    ET.SubElement(info, "idCredit").text = "OSM2Network contributors. Data (c) OpenStreetMap contributors, ODbL."
    keys = ET.SubElement(info, "searchKeys")
    for t in tags:
        ET.SubElement(keys, "keyword").text = t
    dist = ET.SubElement(ET.SubElement(ET.SubElement(meta, "distInfo"), "distributor"), "distorFormat")
    ET.SubElement(dist, "formatName").text = fmt
    ET.SubElement(ET.SubElement(meta, "mdHrLv"), "ScopeCd", value="005")
    ET.SubElement(meta, "mdDateSt", Sync="TRUE").text = DATE


def _xml(meta):
    ET.indent(meta, "  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(meta, encoding="unicode") + "\n"


def tool_xml(cls, info, doc):
    meta = ET.Element("metadata", {"xml:lang": "en"})
    _esri(meta)
    tool = ET.SubElement(meta, "tool", name=cls, displayname=info["label"], toolboxalias="osm2network", xmlns="")
    ET.SubElement(tool, "arcToolboxHelpPath").text = HELP_PATH
    params = ET.SubElement(tool, "parameters")
    for name, label, dtype, direction, ptype in info["params"]:
        dialog, python = doc["params"][name]
        p = ET.SubElement(params, "param", name=name, displayname=label, type=ptype, direction=direction,
                          datatype=DATATYPES.get(dtype, dtype), expression=name if ptype == "Required" else "{%s}" % name)
        ET.SubElement(p, "dialogReference").text = _html(dialog.split("\n\n"))
        ET.SubElement(p, "pythonReference").text = _html((python or dialog).split("\n\n"))
    ET.SubElement(tool, "summary").text = _html([doc["summary"]])
    ET.SubElement(tool, "usage").text = _html_list(doc["usage"])
    examples = ET.SubElement(tool, "scriptExamples")
    for title, para, code in doc["examples"]:
        ex = ET.SubElement(examples, "scriptExample")
        ET.SubElement(ex, "title").text = title
        ET.SubElement(ex, "para").text = para
        ET.SubElement(ex, "code").text = code
    _tail(meta, info["label"], doc["summary"], doc["tags"], "ArcToolbox Tool")
    return _xml(meta)


def toolbox_xml(tools):
    meta = ET.Element("metadata", {"xml:lang": "en"})
    _esri(meta)
    tb = ET.SubElement(meta, "toolbox", name=TOOLBOX_NAME, alias="osm2network")
    ET.SubElement(tb, "arcToolboxHelpPath").text = HELP_PATH
    ET.SubElement(tb, "toolsets")
    _tail(meta, TOOLBOX_NAME, tool_help.TOOLBOX["summary"], tool_help.TOOLBOX["tags"], "ArcToolbox Toolbox")
    return _xml(meta)


def outputs():
    """{file name: content} for every help file."""
    tools = read_pyt()
    missing = sorted(set(tools) ^ set(tool_help.TOOLS))
    if missing:
        raise SystemExit("tools/tool_help.py and OSM2Network.pyt differ in tools: %s" % ", ".join(missing))
    out = {TOOLBOX_NAME + ".pyt.xml": toolbox_xml(tools)}
    for cls, info in tools.items():
        doc = tool_help.TOOLS[cls]
        names = [p[0] for p in info["params"]]
        diff = sorted(set(names) ^ set(doc["params"]))
        if diff:
            raise SystemExit("Help for %s: parameters missing or unknown: %s" % (cls, ", ".join(diff)))
        out["%s.%s.pyt.xml" % (TOOLBOX_NAME, cls)] = tool_xml(cls, info, doc)
    return out


def main(argv):
    check = "--check" in argv
    stale = []
    for name, text in outputs().items():
        path = os.path.join(ROOT, name)
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        if old != text:
            stale.append(name)
            if not check:
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
    if check and stale:
        print("Out of date, run python tools/build_help.py: " + ", ".join(stale))
        return 1
    print("Help files up to date" if check else "%d help files written" % len(stale))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
