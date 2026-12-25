"""No module defines a function or class twice: the later one would silently replace the earlier one."""
import ast
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_function_or_class_is_defined_twice():
    twice = []
    for path in [ROOT / "OSM2Network.pyt", *(ROOT / "osm2network").glob("*.py")]:
        names = Counter(node.name for node in ast.parse(path.read_text(encoding="utf-8")).body
                        if isinstance(node, (ast.FunctionDef, ast.ClassDef)))
        twice += ["%s: %s" % (path.name, name) for name, count in names.items() if count > 1]
    assert not twice
