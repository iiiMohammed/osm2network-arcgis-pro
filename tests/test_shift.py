"""Moving streets off building plots and sidewalks."""
import numpy as np
import pytest

from osm2network import shift


def box(x1, y1, x2, y2):
    return [[(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]]


def blocks(wide=12.0, size=100.0, n=3):
    """Square blocks of four plots each with streets of the given width between them, centred on 0."""
    out = []
    for i in range(-n, n):
        for j in range(-n, n):
            x, y, h = i * (size + wide) + wide / 2, j * (size + wide) + wide / 2, size / 2
            out += [box(x + a * h, y + b * h, x + a * h + h, y + b * h + h) for a in (0, 1) for b in (0, 1)]
    return out


def move(lines, areas, roads=None):
    """The lines after the shift. Points with the same coordinates are one vertex."""
    keys = sorted({p for line in lines for p in line})
    vid = [[keys.index(p) for p in line] for line in lines]
    at = np.array(keys, float)

    def read(b):
        return [a for a in areas if np.min(a[0], 0)[0] <= b[2] and np.max(a[0], 0)[0] >= b[0]
                and np.min(a[0], 0)[1] <= b[3] and np.max(a[0], 0)[1] >= b[1]]

    d, asked = shift.displace(at, vid, roads or ["street"] * len(lines), read)
    return [(at + d)[v] for v in vid], asked


@pytest.mark.parametrize("off", [7.0, 8.5, -8.0])
def test_a_street_moves_to_the_middle_between_the_plots(off):
    (line,), asked = move([[(-100.0, off), (0.0, off), (100.0, off)]], blocks())
    assert asked == {0} and np.abs(line[:, 1]).max() < 0.6
    assert np.abs(line[:, 0] - (-100, 0, 100)).max() < 0.6          # it only moves across itself


@pytest.mark.parametrize("off", [0.0, 2.0, 5.5, 11.0])
def test_a_street_stays_between_the_plots_or_too_deep_on_them(off):
    (line,), asked = move([[(-100.0, off), (100.0, off)]], blocks())
    assert not asked and np.allclose(line[:, 1], off)


def test_streets_that_meet_stay_together_and_the_right_one_stays():
    lines = [[(-105.0, 8.0), (0.0, 8.0), (105.0, 8.0)], [(0.0, -105.0), (0.0, 8.0), (0.0, 105.0)]]
    (along, cross), asked = move(lines, blocks())
    assert asked == {0} and (along[1] == cross[1]).all()
    assert np.abs(along[:, 1]).max() < 1.0 and np.abs(cross[:, 0]).max() < 0.5


def test_the_next_block_follows_when_its_own_strip_agrees():
    plots = [a for a in blocks() if not (np.min(a[0], 0)[0] > 0 and -60 < np.min(a[0], 0)[1] < 60)]
    plots += [box(6, 8.5, 106, 100), box(6, -100, 106, -6)]         # a wider street there: the line only comes near the plot
    (west, east), asked = move([[(-106.0, 8.0), (0.0, 8.0)], [(0.0, 8.0), (106.0, 8.0)]], plots)
    assert asked == {0, 1} and (west[-1] == east[0]).all()
    assert abs(east[-1, 1] - 1.25) < 1.0


def test_bridges_and_streets_without_plots_on_both_sides_stay():
    line = [(-100.0, 7.5), (100.0, 7.5)]
    assert not move([line], blocks(), [None])[1]
    assert not move([line], [a for a in blocks() if np.min(a[0], 0)[1] > 0])[1]
    assert not move([line], [])[1]
    assert not move([line], [box(-300, -300, 300, 300)])[1]


def test_a_service_road_moves_only_from_the_edge_of_a_plot():
    assert move([[(-100.0, 7.5), (100.0, 7.5)]], blocks(), ["service"])[1]
    assert not move([[(-100.0, 8.6), (100.0, 8.6)]], blocks(), ["service"])[1]


def test_the_two_sides_of_a_divided_road_do_not_move_into_each_other():
    plots = blocks(wide=20.0)
    lines, asked = move([[(-110.0, 11.0), (110.0, 11.0)], [(-110.0, 3.0), (110.0, 3.0)]], plots)
    assert not asked and lines[0][0, 1] == 11.0


def test_the_direction_of_the_rings_and_a_closing_point_do_not_matter():
    turned = [[r[::-1][:-1] for r in a] for a in blocks()]
    a, b = (move([[(-100.0, 8.0), (100.0, 8.0)]], p)[0][0] for p in (blocks(), turned))
    assert np.allclose(a, b)


def test_strips_know_holes_overlaps_and_gaps_between_plots():
    ring = [[(-50, -50), (50, -50), (50, 50), (-50, 50)], [(-20, -4), (20, -4), (20, 6), (-20, 6)]]
    p, n = np.array([(0.0, 0.0), (0.0, 10.0), (0.0, 200.0)]), np.array([(0.0, 1.0)] * 3)
    assert np.allclose(shift.strips(p, n, [ring]), [(-4, 6), (-14, -4), (np.nan, np.nan)], equal_nan=True)
    twice = [ring, box(-50, 3, 50, 40)]
    assert np.allclose(shift.strips(p[:1], n[:1], twice), [(-4, 3)])
    # a slot of 1 m between two plots is no street
    assert np.isnan(shift.strips(np.array([(0.0, 5.0)]), n[:1], [box(-9, -20, 9, 4), box(-9, 5, 9, 28)])).all()


def test_a_lost_or_a_new_meeting_is_found():
    a = [np.array(q, float) for q in ([(0, 0), (100, 0)], [(50, 2), (50, 80)], [(0, 30), (30, 30)])]
    osm = np.array([(100.0, -50, 100, 50), (0, 100, 200, 100)]), np.array([0, 1]), np.zeros((2, 2), bool)

    def found(*moves):
        b = [q + m for q, m in zip(a, moves)]
        mine = {n for n, m in enumerate(moves) if m != (0, 0)}
        return shift.lost_or_new(a, b, mine, *osm, 3.0, 10.0)

    still = (0, 0)
    assert found((0, 5), (0, 5), still) == set()                # both move
    assert found((0, -5), still, still) == {0}                  # the second street comes off the first
    assert found(still, (0, 19), still) == {1}                  # comes off the first, and meets OSM
    assert found(still, still, (25, 0)) == {2}                  # crosses the second now
    assert found((-9, 0), (-9, 0), still) == {0}                # comes off OSM
    assert found((0, 8), (0, 8), still) == set()                # slides along OSM
