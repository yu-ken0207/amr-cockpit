"""Coverage (patrol-v2.md, step 2): what the cameras saw of what the lidar saw, blind spots and look points."""
import math

import numpy as np

from amr_cockpit import coverage as cv
from amr_cockpit.protocol import PatrolFrame, Zone
from amr_cockpit.recording import look_plan

FOV = math.radians(100)
FRONT_BACK = [cv.Mount(0.2, 0.0, 0.0, FOV), cv.Mount(-0.14, 0.0, math.pi, FOV)]


def room(w=4.0, h=2.0, extra=()):
    """The outline of a w x h m room (cells), plus any extra cells."""
    nx, ny = round(w / cv.CELL), round(h / cv.CELL)
    walls = {(i, 0) for i in range(nx + 1)} | {(i, ny) for i in range(nx + 1)}
    walls |= {(0, j) for j in range(ny + 1)} | {(nx, j) for j in range(ny + 1)}
    return walls | set(extra)


def test_a_wall_in_view_is_seen_and_what_hides_behind_something_is_not():
    box = {(i, j) for i in range(30, 34) for j in range(18, 22)}  # 20 cm, 1.5 m ahead
    grid = cv.Grid((-5, -5, 85, 45), room(extra=box))
    hits = {tuple(c) for c in grid.first_hits(cv.View(0.5, 1.0, 0.0, FOV), reach=3.0)}
    assert hits & box
    assert not any(i in (34, 35) and 18 <= j < 22 for i, j in hits)  # right behind the box
    far_wall = {(80, j) for j in range(41)}  # 3.5 m away: past the lights
    assert not hits & far_wall
    behind = {tuple(c) for c in grid.first_hits(cv.View(0.5, 1.0, 0.0, math.radians(60)))}
    assert not behind & {(0, j) for j in range(41)}  # the wall behind the camera


def test_targets_are_lidar_returns_near_the_path_and_slack_absorbs_small_misalignment():
    solid = {(10, 10), (10, 70), (11, 10)}
    path = np.array([[0.0, 0.5], [2.0, 0.5]])
    assert cv.targets(solid, path, reach=1.0) == {(10, 10), (11, 10)}  # (10, 70) is 3 m away
    assert cv.covered({(10, 10), (11, 10)}, {(12, 11)}) == {(10, 10), (11, 10)}  # within SLACK cells
    assert cv.covered({(10, 10)}, {(14, 10)}) == set()


def test_blind_spots_group_nearby_cells_and_drop_specks():
    missed = {(i, 0) for i in range(10)} | {(i, 1) for i in range(10)} | {(50, 50)}
    spots = cv.blind_spots(missed)
    assert len(spots) == 1 and spots[0]["cells"] == 20 and abs(spots[0]["size"] - 0.5) < 1e-9


def test_look_points_turn_the_cameras_to_what_the_way_missed():
    walls = room(w=4.0, h=3.0)
    grid = cv.Grid((-5, -5, 85, 65), walls)
    path = np.array([[x, 1.5] for x in np.arange(0.6, 3.45, 0.1)])
    times = np.arange(len(path), dtype=float)
    target = cv.targets(walls, path)
    ahead = [cv.View(x, 1.5, 0.0, math.radians(60)) for x in np.arange(0.6, 3.45, 0.4)]  # front only, straight on
    seen = cv.seen_by(grid, ahead)
    before = cv.covered(target, seen)
    points, added = cv.plan_looks(grid, target, seen, path, times, FRONT_BACK)
    assert points and len(before) < len(target) * 0.6
    assert (len(before) + len(added)) / len(target) > 0.9
    sides = {c for c in target if c[1] in (0, 60) and 20 <= c[0] <= 60}  # the long walls beside the way
    assert len(sides & before) < len(sides) * 0.5 and len(sides & (before | added)) > len(sides) * 0.9
    assert any(abs(math.sin(y)) > 0.7 for p in points for y in p.yaws)  # turned to face them
    assert [p.t for p in points] == sorted(p.t for p in points)
    assert all(len(p.yaws) <= cv.LOOK_HEADINGS for p in points) and len(points) <= cv.LOOK_POINTS


def test_look_points_need_room_to_turn_and_stay_away_from_zones():
    walls = room(w=4.0, h=3.0)
    grid = cv.Grid((-5, -5, 85, 65), walls)
    path = np.array([[x, 1.5] for x in np.arange(0.6, 3.45, 0.1)])
    target, seen = cv.targets(walls, path), set()
    points, _ = cv.plan_looks(grid, target, seen, path, np.arange(len(path), dtype=float), FRONT_BACK,
                              clear=lambda x, y: x > 2.0)
    assert points and all(p.x > 2.0 for p in points)
    narrow = cv.Grid((-5, -5, 85, 65), walls | {(i, 26) for i in range(81)} | {(i, 34) for i in range(81)})
    points, _ = cv.plan_looks(narrow, target, seen, path, np.arange(len(path), dtype=float), FRONT_BACK)
    assert points == []  # 20 cm either side: no room to turn on the spot


def test_a_route_plan_from_a_stored_run_puts_each_look_point_on_its_leg():
    walls = room(w=4.0, h=3.0)
    wall_pts = np.array([cv.centre(c) for c in walls])
    path = [(round(x, 2), 1.5, round(10 + x, 2)) for x in np.arange(0.6, 3.45, 0.1)]
    data = {"reach": 3.0, "path": path, "solid": sorted(walls),
            "mounts": {"front": [0.2, 0.0, 0.0, FOV], "back": [-0.14, 0.0, math.pi, FOV]}}
    frames = [PatrolFrame(t=10 + x, camera="front", x=x, y=1.5, yaw=0.0, photo=f"trail-front-{k}.jpg")
              for k, x in enumerate(np.arange(0.6, 3.45, 0.4))]
    points, before, after = look_plan(frames, data, wall_pts, [], [12.0])  # one stop, reached at x = 2.0
    assert points and after > before
    assert all(p.leg == (1 if p.x > 2.0 else 0) for p in points)
    looked = [f.model_copy(update={"look": 0}) for f in frames]  # frames at look points do not count
    assert look_plan(looked, data, wall_pts, [], [12.0])[1] == 0.0
    fenced, _, _ = look_plan(frames, data, wall_pts, [Zone(id="z", x1=0, y1=0, x2=4, y2=3)], [12.0])
    assert fenced == []  # every spot is inside the keep-out zone
    assert look_plan(frames, data | {"solid": []}, wall_pts, [], [12.0]) is None  # no lidar returns: nothing to go on


def test_a_surface_the_lidar_spread_over_a_few_cells_is_seen_as_one_and_what_stands_behind_it_is_not():
    band = {(i, j) for i in range(40, 44) for j in range(10, 30)}  # one wall the scans made 20 cm deep, 2 m ahead
    hidden = {(i, j) for i in range(52, 54) for j in range(15, 25)}  # something else, 40 cm behind it
    grid = cv.Grid((-5, -5, 85, 45), band | hidden)
    hits = {tuple(c) for c in grid.first_hits(cv.View(0.0, 1.0, 0.0, FOV))}
    assert band <= hits and not hits & hidden


def test_scans_count_returns_and_the_free_space_their_rays_crossed():
    scans = cv.Scans((-10, -10, 60, 30))
    wall = np.array([[2.02, y] for y in np.arange(0.5, 1.51, 0.05)])  # 2 m ahead of a lidar at (0, 1)
    for _ in range(cv.MIN_HITS):
        new = scans.add(wall, origin=(0.0, 1.0))
    assert new and set(new) <= scans.solid() and cv.cell_of(2.02, 1.0) in scans.solid()
    i, j = cv.cell_of(1.0, 1.0)
    assert scans.free[i - scans.i0, j - scans.j0] == cv.MIN_HITS  # crossed once a scan on the way to the wall
    i, j = cv.cell_of(2.02, 1.0)
    assert scans.free[i - scans.i0, j - scans.j0] == 0  # the return's own cell is not free
    rows = scans.sparse()
    assert {tuple(r[:2]) for r in rows["hits"] if r[2] >= cv.MIN_HITS} == scans.solid()


def test_a_ray_stops_at_the_first_occupied_cell():
    grid = cv.Grid((-10, -10, 60, 30), {(40, j) for j in range(-10, 30)})
    x, y = grid.ray(0.0, 0.5, 0.0, 3.0)
    assert abs(x - 2.0) < 0.03 and abs(y - 0.5) < 1e-9
    assert grid.ray(0.0, 0.5, math.pi, 3.0) is None
