"""Check the Update tool with a v0.2.0 file network and a newer OSM extract.

    propy tests/arcgis/upgrade_test.py <legacy_network> <new.osm> <work_folder>

The legacy network must have two turn slots. Use an extract with a multiedge
turn and roads in the top hierarchy level. Only a private copy in a new
subfolder is upgraded. The work folder keeps the networks for inspection.
"""
import os
from pathlib import Path
import sys
import tempfile

import arcpy


def snapshot(network):
    roads = os.path.join(os.path.dirname(network), arcpy.Describe(network).edgeSources[0].name)
    fields = {f.name.lower() for f in arcpy.ListFields(roads + "_Turns")}
    state = {
        "roads": int(arcpy.management.GetCount(roads)[0]),
        "slots": len([name for name in fields if name.startswith("edge") and name.endswith("fid")]),
        "count_field": "edge_count" in fields,
        "modes": sorted(arcpy.nax.GetTravelModes(network)),
    }
    arcpy.management.ClearWorkspaceCache()
    return state


def main(legacy, extract, work):
    root = Path(__file__).resolve().parents[2]
    arcpy.ImportToolbox(str(root / "OSM2Network.pyt"))
    out = Path(tempfile.mkdtemp(dir=work, prefix="upgrade_"))
    print("Test networks:", out)
    relative = Path(legacy.parent.name) / legacy.name
    current = out / "source.gdb" / relative
    target = out / "copy.gdb"
    backup = out / "backup"
    backup.mkdir()
    arcpy.management.CreateFileGDB(str(out), "source.gdb")
    arcpy.management.CreateFileGDB(str(out), "copy.gdb")
    arcpy.management.Copy(str(legacy.parent), str(current.parent))
    before = snapshot(str(current))
    assert before["slots"] == 2 and not before["count_field"]

    def update(**options):
        result = arcpy.osm2network.UpdateOSMNetworkDataset(str(current), str(extract), False, **options)
        print(result.getMessages())
        return result

    upgrade = "Upgrade current network"
    copy = "Create upgraded copy"
    for action in (upgrade, copy):
        plan = update(update_action=action, preview_upgrade=True)
        assert "Preview only" in plan.getMessages()
        assert snapshot(str(current)) == before and not list(backup.iterdir())
        del plan
    update(update_action=copy, target_gdb=str(target))
    expected = snapshot(str(target / relative))
    assert expected["slots"] >= 5 and expected["count_field"]
    assert set(expected["modes"]) == set(before["modes"]) | {"Driving Strict", "Walking Strict", "Cycling Strict"}
    assert snapshot(str(current)) == before

    update(update_action=upgrade, backup_folder=str(backup))
    recovery, = backup.glob("*/recovery.gdb")
    assert (recovery.parent / "network.xml").is_file()
    assert snapshot(str(recovery / relative)) == before
    assert snapshot(str(current)) == expected
    update()
    assert snapshot(str(current)) == expected
    print("PASS", before, expected)


if __name__ == "__main__":
    arcpy.CheckOutExtension("Network")
    try:
        main(*(Path(arg).resolve() for arg in sys.argv[1:]))
    finally:
        arcpy.CheckInExtension("Network")
