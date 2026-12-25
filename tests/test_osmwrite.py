"""Copies of OSM files with merged streets (osm2network/osmwrite.py)."""
import os

import pytest

from osm2network import edges as E, merge as M, osmwrite, osmxml, pbf

AMS = os.path.join(os.path.dirname(__file__), "data", "amsterdam-centre-roads.osm.pbf")
TAGS = ("bridge", "tunnel", "layer")


def quiet(*_):
    pass


def merged(source, target):
    """Merge three streets into an extract and read the written file again."""
    ways, ids, lons, lats = E.read_osm(source, log=quiet, extra_tags=TAGS)
    at = {int(i): (x, y) for i, x, y in zip(ids, lons, lats)}
    named = [w for w in ways if w[1].get("highway") == "residential" and w[1].get("name")][:2]
    user = [([at[r] for r in w[2]], dict(w[1], name="Nieuw & \"ميدان\"")) for w in named]
    x, y = at[named[0][2][0]]
    user.append(([(x, y), (x + 0.0004, y + 0.0011), (x + 0.0009, y + 0.0013)], {"highway": "service", "name": "New"}))
    out, i, lo, la, rep = M.merge(ways, ids, lons, lats, user, log=quiet)
    assert rep["renamed"] and rep["new"]
    osmwrite.write(source, target, ways, out, [(int(n), a, b) for n, a, b in zip(i, lo, la) if n < 0])
    return ways, out, dict(zip(i.tolist(), zip(lo, la)))


def same_network(target, out, at):
    ways, ids, lons, lats = E.read_osm(target, log=quiet, extra_tags=TAGS)
    key = lambda w: (w[0], list(map(int, w[2])), sorted(w[1].items()))      # noqa: E731
    assert sorted(map(key, ways)) == sorted(map(key, out))
    used = {int(r) for w in out for r in w[2]} & set(at)
    assert set(ids.tolist()) == used and min(ids) < 0
    assert all(abs(x - at[n][0]) < 1e-7 and abs(y - at[n][1]) < 1e-7 for n, x, y in zip(ids.tolist(), lons, lats))


def test_pbf_copy_holds_the_merged_ways_and_all_other_data(tmp_path):
    target = str(tmp_path / "out.osm.pbf")
    before, out, at = merged(AMS, target)
    same_network(target, out, at)

    def everything(path):
        return (sorted(i for b in pbf.read_nodes(path) for i in b[0] if i > 0),
                sorted(n[0] for n in pbf.read_tagged_nodes(path, bool)), list(pbf.read_relations(path, bool)))

    assert everything(target) == everything(AMS)
    full = {w: t for w, t, _ in pbf.read_ways(AMS, bool)}
    touched = {w[0] for w in out} - {w[0] for w in before}
    for w, t, _ in pbf.read_ways(target, bool):
        if w > 0:
            assert w not in touched and {k: v for k, v in t.items() if not k.startswith("name")} == {
                k: v for k, v in full[w].items() if not k.startswith("name")}
    assert not list(tmp_path.glob("*.part"))


def test_xml_copy(tmp_path):
    source, target = str(tmp_path / "in.osm"), str(tmp_path / "out.osm")
    ways, ids, lons, lats = E.read_osm(AMS, log=quiet)
    from xml.sax.saxutils import quoteattr
    ways = ways[:400]
    used = {r for w in ways for r in w[2]}
    with open(source, "w", encoding="utf-8") as f:
        f.write("<osm version='0.6'>")
        f.writelines("<node id='%d' lon='%.7f' lat='%.7f'/>" % n for n in zip(ids, lons, lats) if n[0] in used)
        for w, t, refs in ways:
            f.write("<way id='%d'>%s%s</way>" % (w, "".join("<nd ref='%d'/>" % r for r in refs), "".join(
                "<tag k=%s v=%s/>" % (quoteattr(k), quoteattr(v)) for k, v in t.items())))
        f.write("<relation id='5'><member type='way' ref='%d' role='from'/><tag k='type' v='restriction'/></relation></osm>"
                % ways[0][0])
    _, out, at = merged(source, target)
    same_network(target, out, at)
    assert list(osmxml.read_relations(target, bool)) == list(osmxml.read_relations(source, bool))


def test_input_is_never_overwritten(tmp_path):
    with pytest.raises(ValueError):
        osmwrite.write(AMS, AMS, [], [], [])
    with pytest.raises(ValueError):
        osmwrite.write(AMS, str(tmp_path / "x.osm"), [], [], [])


def test_input_is_not_overwritten_through_a_link(tmp_path):
    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("no links on this system")
    (real / "a.osm").write_text("<osm/>")
    with pytest.raises(ValueError, match="must not be the input"):
        osmwrite.write(str(real / "a.osm"), str(link / "a.osm"), [], [], [])
    assert not osmwrite.same_file(str(real / "a.osm"), str(real / "b.osm"))
