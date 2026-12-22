"""Regression tests for benchmark provenance, source coverage and reference closure."""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from tools import benchmark_data as data


FIXTURES = Path(__file__).parent / "data"
OSMIUM = pytest.mark.skipif(not shutil.which("osmium"), reason="osmium-tool is installed by the Benchmark job")
TURN = FIXTURES / "amsterdam-two-via-ways.osm"
# Only one via node falls inside this box. The approach and exit must still survive.
VIA = (4.940240, 52.308320, 4.940250, 52.308330)
FERRY = FIXTURES / "amsterdam-car-ferry.osm"
WATER = (4.82, 52.41, 4.84, 52.43)


def test_paired_cities_are_frozen():
    v1, cities = data.load_series("v1")
    v2, same = data.load_series("v2")
    assert v1["release"] == "bench-data-2026-12-19"
    for path, digest in v1["fixture"].items():
        data.verify(data.BENCH.parent / path, digest)
    assert cities == same and v1["baseline"] == v2["baseline"] and v1["replay"] == v2["replay"]
    assert len(cities) == 8 and sum(int(r["pairs"]) for r in cities.values()) == 1500
    for name, row in cities.items():
        old, new = v1["cities"][name], v2["cities"][name]
        assert old["od_sha256"] == new["od_sha256"] and old["pbf_sha256"] != new["pbf_sha256"]
        with (data.BENCH / "od" / f"{name}.csv").open(newline="", encoding="utf-8") as f:
            pairs = list(csv.DictReader(f))
        assert len(pairs) == len({r["id"] for r in pairs}) == int(row["pairs"])
        assert new["halo_km"] > 0 and new["core"]["restriction"] > 0
        for source in v2["sources"][new["region"]]:
            assert source["url"].startswith("https://download.geofabrik.de/") and "-latest" not in source["url"]
            assert len(bytes.fromhex(source["sha256"])) == 32


def test_refuse_unknown_city_bad_asset_and_v1_preparation(tmp_path):
    with pytest.raises(ValueError, match="cities"):
        data.load_series("v1", "unknown")
    (tmp_path / "khobar.osm.pbf").write_bytes(b"wrong input")
    args = ["--series", "v1", "--city", "khobar", "--data", str(tmp_path)]
    with pytest.raises(ValueError, match="SHA-256"):
        data.main(["verify", *args])
    with pytest.raises(SystemExit):
        data.main(["prepare", *args, "--sources", str(tmp_path)])


def test_manifest_rejects_missing_region_or_modified_od(tmp_path, monkeypatch):
    root = tmp_path / "benchmarks"
    shutil.copytree(data.BENCH, root)
    monkeypatch.setattr(data, "BENCH", root)
    path = root / "v2.json"
    manifest = json.loads(path.read_text())
    del manifest["sources"]["gcc-states"]
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="regions"):
        data.load_series("v2")
    (root / "od" / "riyadh.csv").write_bytes(b"modified")
    with pytest.raises(ValueError, match="riyadh.csv"):
        data.load_series("v1")


def test_buffer_and_segment_crossing():
    core = (1, 1, 2, 2)
    assert data.intersects((0, 1.5), (3, 1.5), core)
    assert data.intersects((2, 2), (2, 2), core)
    assert not data.intersects((0, 1.1), (1.1, 0), core)  # overlapping boxes alone are insufficient
    a, b, c, d = map(float, data.bounds(core, 5).split(","))
    assert a < 1 and b < 1 and c > 2 and d > 2
    for invalid in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive"):
            data.bounds(core, invalid)


@OSMIUM
@pytest.mark.parametrize("fixture,core,kind", [(TURN, VIA, "restriction"), (FERRY, WATER, "ferry_way")])
def test_smart_extract_preserves_whole_objects_that_highway_filter_loses(tmp_path, fixture, core, kind):
    pytest.importorskip("osmium")
    expected = data.inventory(fixture, core)
    assert len(expected[kind]) == 1
    source, roads, result = [tmp_path / f"{name}.osm.pbf" for name in ("source", "roads", "result")]
    data.osmium("sort", fixture, "-o", source)
    data.osmium("tags-filter", source, *data.FILTERS, "-o", roads)
    data.extract(roads, result, ",".join(map(str, core)))
    assert data.compare(expected, data.inventory(result, core))[kind] == 1
    lost = tmp_path / "lost.osm.pbf"
    data.osmium("tags-filter", source, "w/highway", "-o", lost)
    data.osmium("check-refs", "-r", lost)  # The missing object leaves no dangling reference.
    with pytest.raises(ValueError, match=kind):
        data.compare(expected, data.inventory(lost, core))


@OSMIUM
def test_loss_of_member_fails_even_if_no_reference_dangles(tmp_path):
    pytest.importorskip("osmium")
    root = ET.parse(TURN).getroot()
    changed = tmp_path / "changed.osm"
    relation = root.find("relation")
    relation.remove(relation.find("member[@role='to']"))
    ET.ElementTree(root).write(changed)
    data.osmium("check-refs", "-r", changed)
    with pytest.raises(ValueError, match="11067270"):
        data.compare(data.inventory(TURN, VIA), data.inventory(changed, VIA))
    root = ET.parse(TURN).getroot()
    root.remove(root.find("way[@id='546831253']"))
    ET.ElementTree(root).write(changed)
    with pytest.raises(subprocess.CalledProcessError):
        data.osmium("check-refs", "-r", changed)


def test_inventory_includes_crossing_ways_and_audits_other_types(tmp_path):
    pytest.importorskip("osmium")
    path = tmp_path / "source.osm"
    path.write_text("""<osm version="0.6">
      <node id="1" lon="0" lat="1.5"/><node id="2" lon="3" lat="1.5"/>
      <way id="1"><nd ref="1"/><nd ref="2"/></way>
      <relation id="1"><member type="way" role="via" ref="1"/><tag k="type" v="restriction"/>
        <tag k="restriction:conditional" v="no_left_turn @ (Mo)"/></relation>
      <relation id="2"><member type="way" role="via" ref="1"/><tag k="type" v="restriction:bus"/></relation>
      <relation id="3"><member type="way" role="" ref="1"/><tag k="route" v="ferry"/></relation>
    </osm>""")
    raw = data.inventory(path, (1, 1, 2, 2))
    summary = data.compare(raw, raw)
    assert summary["restriction"] == summary["conditional_only"] == 1
    assert summary["other_restriction"] == summary["ferry_relation"] == 1
    assert summary["ferry_way"] == 0


@OSMIUM
def test_prepare_checks_source_and_both_hashes_before_install(tmp_path, monkeypatch):
    pytest.importorskip("osmium")
    source, crop, core = [tmp_path / f"{name}.osm.pbf" for name in ("source", "crop", "core")]
    epoch = "2020-01-01T00:00:00Z"
    data.osmium("sort", TURN, "-o", source, f"--output-header=osmosis_replication_timestamp={epoch}")
    source_meta = [{"url": source.name, "sha256": data.sha256(source)}]
    with pytest.raises(ValueError, match="epoch"):
        data.prepare(tmp_path, tmp_path, source_meta, "wrong timestamp")
    with pytest.raises(ValueError, match="SHA-256"):
        data.prepare(tmp_path, tmp_path, [{"url": source.name, "sha256": "wrong hash"}], epoch)

    _, roads = data.prepare(tmp_path, tmp_path, source_meta, epoch)
    data.extract(roads, crop, data.bounds(VIA, 2))
    bbox = ",".join(map(str, VIA))
    data.extract(crop, core, bbox)
    stats = data.compare(data.inventory(source, VIA), data.inventory(crop, VIA))
    target = {"halo_km": 2, "pbf_sha256": data.sha256(crop)}
    row = {"region": "sample", "core": stats, "core_pbf_sha256": data.sha256(core), "narrow": target}
    manifest = {"snapshot": epoch, "sources": {"sample": source_meta}, "cities": {"example": row}}
    monkeypatch.setattr(data, "load_series", lambda *args: (manifest, {"example": {"bbox": bbox}}))
    output = tmp_path / "result"
    args = ["--series", "v2", "--data", str(output), "--control", "narrow"]
    command = ["prepare", *args, "--sources", str(tmp_path)]
    for obj, field in [(row, "core_pbf_sha256"), (target, "pbf_sha256")]:
        with monkeypatch.context() as patch:
            patch.setitem(obj, field, "incorrect")
            with pytest.raises(ValueError, match="SHA-256"):
                data.main(command)
            assert not list(output.iterdir())
    data.main(command)
    data.main(["verify", *args])
    with pytest.raises(FileExistsError):
        data.main(command)
    assert (output / "example.osm.pbf").read_bytes() == crop.read_bytes()
