"""Every tool and parameter has help, and the committed .pyt.xml files are up to date."""
import importlib.util
import os
import xml.etree.ElementTree as ET

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
spec = importlib.util.spec_from_file_location("build_help", os.path.join(ROOT, "tools", "build_help.py"))
build_help = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_help)


def test_every_tool_and_parameter_has_help():
    tools = build_help.read_pyt()
    assert len(tools) == 11
    for cls, info in tools.items():
        doc = build_help.tool_help.TOOLS[cls]
        assert doc["summary"] and doc["usage"] and doc["tags"] and doc["examples"], cls
        for name, *_ in info["params"]:
            dialog, _python = doc["params"][name]
            assert len(dialog) > 15, (cls, name)
        assert set(doc["params"]) == {p[0] for p in info["params"]}, cls


def test_help_files_are_up_to_date():
    """Run python tools/build_help.py after changing tools/tool_help.py or the toolbox's parameters."""
    for name, text in build_help.outputs().items():
        path = os.path.join(ROOT, name)
        assert os.path.exists(path), name
        with open(path, encoding="utf-8") as f:
            assert f.read() == text, name + " is out of date: run python tools/build_help.py"


def test_help_files_are_valid_xml():
    for name in build_help.outputs():
        root = ET.parse(os.path.join(ROOT, name)).getroot()
        assert root.tag == "metadata"
