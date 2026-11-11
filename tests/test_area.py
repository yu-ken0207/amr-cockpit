"""A capture plan's default path over an area (area.py): lanes, dead ends, cut corridors, the tour."""
import math

import numpy as np
import pytest

from amr_cockpit import area
from amr_cockpit.adapters.base import MapData
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.planner import Planner
from amr_cockpit.protocol import Zone

HALF = 0.12  # a Kachaka's half width
RES = 0.05


def floor(*free, size=(16.0, 12.0)) -> MapData:
    """Solid everywhere but the free rectangles (x0, y0, x1, y1)."""
    cols, rows = int(size[0] / RES), int(size[1] / RES)
    occ = np.ones((rows, cols), dtype=np.uint8)
    for x0, y0, x1, y1 in free:
        occ[rows - round(y1 / RES):rows - round(y0 / RES), round(x0 / RES):round(x1 / RES)] = 0
    return MapData(map_id="t", png=b"", occupancy=occ, resolution=RES, origin_x=0.0, origin_y=0.0)


def length(pts) -> float:
    return float(area.arc(np.asarray(pts)).max()) if len(pts) > 1 else 0.0


def test_a_wide_corridor_is_two_lanes_out_along_one_side_and_back_along_the_other():
    m = floor((1, 4, 13, 7))  # 12 m long, 3 m wide
    lay = area.layout(m, [], (0, 0, 16, 12), HALF, start=(1.5, 5.5))
    # the centre line stops half a width short of each end: 12 - 3 m of line, toured as two lanes
    assert len(lay.pieces) == 1 and lay.two_lane_m == pytest.approx(9.0, abs=0.5) and lay.one_lane_m == 0
    ys = [t.y for t in lay.turns if 2.7 < t.x < 11.3]  # on the lanes, not at the ends
    low, high = [y for y in ys if y < 5.5], [y for y in ys if y > 5.5]
    assert low and high  # turns on both lanes...
    assert all(abs(y - 4.75) < 0.15 for y in low) and all(abs(y - 6.25) < 0.15 for y in high)  # ...a quarter in
    xs_low = sorted(t.x for t in lay.turns if 2.7 < t.x < 11.3 and t.y < 5.5)
    xs_high = sorted(t.x for t in lay.turns if 2.7 < t.x < 11.3 and t.y > 5.5)
    assert np.allclose(np.diff(xs_low), 1.0, atol=0.1) and np.allclose(np.diff(xs_high), 1.0, atol=0.1)
    gaps = [min(abs(x - h) for h in xs_high) for x in xs_low]
    assert all(abs(g - 0.5) < 0.15 for g in gaps)  # the lanes staggered by half the spacing
    assert length(lay.pieces[0]) == pytest.approx(2 * 9 + 2 * 1.5, rel=0.1)  # each lane once, crossing at the ends
    hops = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(lay.turns, lay.turns[1:]))
    assert hops == pytest.approx(length(lay.pieces[0]), rel=0.15)  # the turns come in the order they are driven


def test_a_narrow_corridor_is_one_lane_out_and_back_turning_on_the_way_out_only():
    m = floor((1, 4, 11, 4.8))  # 0.8 m wide
    lay = area.layout(m, [], (0, 0, 16, 12), HALF, start=(1.2, 4.4))
    assert lay.two_lane_m == 0 and lay.one_lane_m > 8
    xs = sorted(t.x for t in lay.turns)
    assert all(abs(t.y - 4.4) < 0.1 for t in lay.turns)
    assert np.allclose(np.diff(xs)[1:-1], 0.5, atol=0.1)  # every half metre...
    assert len(xs) == len({round(x, 1) for x in xs})  # ...and not again on the way back
    assert length(lay.pieces[0]) == pytest.approx(2 * 10, rel=0.15)


AISLES = [(3, 7, 3.9, 10), (6, 7, 6.9, 10), (9, 7, 9.9, 10)]  # 0.9 m wide, 3 m deep, off a 3 m corridor


def test_narrow_dead_ends_are_left_out_unless_asked_for():
    m = floor((1, 4, 13, 7), *AISLES)
    lay = area.layout(m, [], (0, 0, 16, 12), HALF, start=(1.5, 5.5))
    assert len(lay.left_out) == 3 and not any(t.y > 7.3 for t in lay.turns)
    lay = area.layout(m, [], (0, 0, 16, 12), HALF, start=(1.5, 5.5), dead_ends=True)
    assert lay.left_out == []
    for x0, _, x1, _ in AISLES:  # into every aisle, a turn at its end
        inside = [t for t in lay.turns if x0 < t.x < x1 and t.y > 7.3]
        assert inside and max(t.y for t in inside) > 9.2


def test_a_wide_dead_end_is_a_corridor_s_end_and_stays():
    m = floor((1, 4, 13, 7), (9, 7, 12, 11))  # a 3 m wide branch up to a wall
    lay = area.layout(m, [], (0, 0, 16, 12), HALF, start=(1.5, 5.5))
    assert lay.left_out == [] and max(t.y for t in lay.turns) > 9.3  # its end: half its width short of the wall


def test_the_rectangle_cuts_a_corridor_and_the_tour_stays_inside_it():
    m = floor((1, 4, 15, 7))
    lay = area.layout(m, [], (5, 3, 9, 8), HALF, start=(1.5, 5.5))
    assert lay.left_out == [] and len(lay.pieces) == 1
    pts = np.asarray(lay.pieces[0])
    assert pts[:, 0].min() > 4.9 and pts[:, 0].max() < 9.1
    assert pts[:, 0].min() < 5.6 and pts[:, 0].max() > 8.4  # both lanes run to the cuts
    assert all(5 <= t.x <= 9 for t in lay.turns)


def test_pieces_the_rectangle_leaves_apart_are_toured_nearest_first():
    m = floor((1, 1, 15, 3), (1, 8, 15, 10), (1, 1, 2, 10))  # two corridors joined at the far left only
    lay = area.layout(m, [], (4, 0, 16, 12), HALF, start=(14, 9))
    assert len(lay.pieces) == 2
    assert np.mean(np.asarray(lay.pieces[0])[:, 1]) > 7  # the upper one first: the start is there


def test_tarry_drives_every_line_once_each_way_and_ends_where_it_began():
    nodes = [(0.0, 0.0), (2.0, 0.0), (1.0, 2.0), (4.0, 0.0)]
    g = area.Graph(nodes, ["junction"] * 3 + ["end"], [0.5] * 4, [[]] * 4)
    for a, b in ((0, 1), (1, 2), (2, 0), (1, 3)):  # a triangle and a tail
        pts = np.linspace(nodes[a], nodes[b], 10)
        g.edges.append(area.Edge(a, b, pts, np.full(10, 0.5)))
    walk = area.tarry(g, 0)
    assert sorted(walk) == sorted((i, f) for i in range(4) for f in (True, False))
    e = g.edges[walk[-1][0]]
    assert (e.b if walk[-1][1] else e.a) == 0


def test_the_mock_office_gets_a_tour_whose_turns_stand_in_free_space():
    robot = MockAdapter()
    m = robot.map()
    lay = area.layout(m, [], (0, 0, 16, 11), HALF, start=(1.0, 1.0))
    assert lay.pieces and len(lay.turns) > 20
    rows = m.occupancy.shape[0]
    for t in lay.turns:
        r = rows - 1 - math.floor((t.y - m.origin_y) / m.resolution)
        c = math.floor((t.x - m.origin_x) / m.resolution)
        assert m.occupancy[r, c] == 0


def test_every_turn_is_on_the_path_even_at_wide_junctions():
    m = MockAdapter().map()
    lay = area.layout(m, [], (0, 0, 16.4, 11.4), HALF, start=(1.0, 1.0))
    for t in lay.turns:
        near = min(math.hypot(o.x - t.x, o.y - t.y) for o in (area.onto(p, t.x, t.y) for p in lay.pieces))
        assert near < area.SIMPLIFY_M + 0.01, t


def test_a_lane_on_the_inside_of_a_sharp_bend_does_not_fold_over_itself():
    out = area.unloop(np.array([(0, 0), (2, 0), (2, 1), (1, 1), (1, -1), (1, -2)], dtype=float))  # round and across
    assert [tuple(np.round(p, 6)) for p in out] == [(0, 0), (1, 0), (1, -1), (1, -2)]
    pts = np.array([(0, 0), (2, 0), (2.1, 0.5), (1.0, 0.8), (1.0, 3.0)], dtype=float)
    assert len(area.unloop(pts)) == len(pts)  # one that does not cross itself stays as it is


def test_a_corridor_that_narrows_only_at_its_very_end_stays_one_piece():
    pts = np.column_stack([np.arange(0, 3.05, 0.1), np.zeros(31)])
    clear = np.where(pts[:, 0] < 2.75, 0.8, 0.05)  # wide, then narrow for the last 0.3 m
    g = area.Graph([(0.0, 0.0), (3.0, 0.0)], ["end", "end"], [0.8, 0.05], [[], []],
                   [area.Edge(0, 1, pts, clear)])
    out = area.split_by_width(g, 0.2, 1.0)
    assert len(out.edges) == 1 and len(out.nodes) == 2
    clear = np.where(pts[:, 0] < 1.5, 0.8, 0.05)  # half and half: cut where it narrows
    out = area.split_by_width(area.Graph(g.nodes, g.kinds, g.clear, g.cells, [area.Edge(0, 1, pts, clear)]), 0.2, 1.0)
    assert len(out.edges) == 2 and out.kinds[2] == "joint"


def test_lanes_that_overshoot_each_other_at_a_junction_are_joined_directly():
    zig = [(0, 0), (-3, 0.2), (-2.5, -0.15), (-3.1, 3)]  # west past the next lane, a short way back, then north
    assert np.allclose(area.tidy(zig), [(0.0, 0.0), (-2.75, 0.025), (-3.1, 3.0)])
    u_turn = [(0, 0), (5, 0), (5, 0.6), (0, 0.6)]  # a lane's end: across to the other lane and back
    assert area.tidy(u_turn) == [tuple(map(float, p)) for p in u_turn]
    long_back = [(0, 0), (5, 0), (2, 0.3), (2, 4)]  # turning back over a long way is the tour's own
    assert area.tidy(long_back) == [tuple(map(float, p)) for p in long_back]


def test_a_zigzag_sweeps_the_longer_way_from_the_corner_nearest_the_start_and_keeps_to_free_floor():
    m = floor((1, 1, 11, 5))  # an open room 10 x 4 m
    zz = area.zigzag(m, [], (1, 1, 11, 5), HALF, 1.0, start=(10.5, 1.2))
    assert [y for _, y in zz[::2]] == [1.5, 2.5, 3.5, 4.5]  # four lines along x, each in the middle of its band
    assert all(abs(zz[k][1] - zz[k + 1][1]) < 1e-6 for k in range(0, 8, 2))
    assert math.dist(zz[0], (10.8, 1.5)) < 0.2 and zz[1][0] < zz[0][0]  # from the start's corner, westwards
    assert all(1.1 < x < 10.9 for x, _ in zz)  # off the walls by the body and the margin
    from amr_cockpit.planner import Planner
    from amr_cockpit.protocol import Zone
    zones = [Zone(id="z", x1=0.5, y1=2.0, x2=6.0, y2=3.0)]
    planner = Planner(HALF)
    planner.set_map(m)
    zz = area.zigzag(m, zones, (1, 1, 11, 5), HALF, 1.0, start=(10.5, 1.2),
                     route=lambda a, b: planner.plan(a, b, zones).points)
    assert any(x > 6.2 and y == 2.5 for x, y in zz) and (1.2, 2.5) not in zz  # the zone cuts its line short...
    dense = np.concatenate([np.linspace(zz[k], zz[k + 1], 50) for k in range(len(zz) - 1)])
    assert not any(0.5 <= x <= 6.0 and 2.0 <= y <= 3.0 for x, y in dense)  # ...and the way to it goes round


def test_what_the_robot_cannot_get_to_from_the_dock_gets_no_path_turns_or_lines():
    m = floor((1, 1, 15, 3), (1, 8, 15, 10), (1, 1, 2, 10))  # two corridors joined at the far left only
    zone = Zone(id="z", x1=0.5, y1=5.0, x2=2.5, y2=6.0)  # across the link
    planner = Planner(HALF)
    planner.set_map(m)
    reach = planner.reachable((14, 2), [zone])
    every = area.layout(m, [zone], (0, 0, 16, 12), HALF, start=(14, 2))
    assert any(y > 7 for p in every.pieces for _, y in p)
    lay = area.layout(m, [zone], (0, 0, 16, 12), HALF, start=(14, 2), reach=reach)
    assert lay.pieces and all(y < 5 for p in lay.pieces for _, y in p)
    assert lay.turns and all(t.y < 5 for t in lay.turns)
    assert all(y < 5 for e in lay.left_out for _, y in e)
    sweep = area.zigzag(m, [zone], (3, 0.5, 15, 10.5), HALF, 1.0, (14, 2), reach=reach)
    assert sweep and all(y < 5 for _, y in sweep)
