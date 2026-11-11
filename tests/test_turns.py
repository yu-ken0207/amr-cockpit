"""Where a turn on the spot fits (turns.py): full turns where the old rules allowed them, sectors elsewhere."""
import math

import numpy as np

from amr_cockpit import turns
from amr_cockpit.protocol import Zone
from amr_cockpit.safety import Body

BODY = Body(x0=-0.150, x1=0.237, y0=-0.120, y1=0.120)  # a Kachaka
R = turns.circumradius(BODY)


def wall_at_y(y: float) -> np.ndarray:
    return np.column_stack([np.arange(-3.0, 3.0, 0.05), np.full(120, y)])


def test_a_full_turn_fits_exactly_where_the_old_rule_allowed_one():
    for gap in (turns.ROOM_M + 0.01, turns.ROOM_M - 0.01):
        free = turns.free_headings(0.0, gap, BODY, wall_at_y(0.0), [], None)
        assert free.all() == (gap > turns.ROOM_M)


def test_by_a_wall_the_robot_may_not_face_it_but_sweeps_the_rest():
    free = turns.free_headings(0.0, 0.30, BODY, wall_at_y(0.0), [], None)
    facing_wall = int(round(math.radians(270) / turns.STEP))
    assert not free[facing_wall] and free[facing_wall - len(free) // 2]  # its nose toward the wall: no; away: yes
    s = turns.sector(free, heading=0.0)
    assert s not in (None, True)
    assert turns.sweep_of(s) > math.radians(200)
    a, b = s
    assert (math.radians(270) - a) % math.tau > (b - a) % math.tau  # the sector leaves out facing the wall


def test_zones_keep_their_wider_room_and_the_dock_its_corner():
    zone = Zone(id="z", x1=-1.0, y1=0.0, x2=1.0, y2=1.0)
    near = turns.free_headings(0.0, -0.45, BODY, np.empty((0, 2)), [zone], None)
    far = turns.free_headings(0.0, -(turns.ZONE_M + 0.01), BODY, np.empty((0, 2)), [zone], None)
    assert not near.all() and near.any() and far.all()
    assert not turns.free_headings(0.0, 0.5, BODY, np.empty((0, 2)), [zone], None).any()  # inside it: nothing
    by_dock = turns.free_headings(0.55, 0.0, BODY, np.empty((0, 2)), [], (0.0, 0.0))  # facing it: no; away: yes
    assert not by_dock.all() and by_dock.any()
    away = turns.free_headings(turns.ROOM_M + turns.DOCK_R + 0.01, 0.0, BODY, np.empty((0, 2)), [], (0.0, 0.0))
    assert away.all()


def test_the_sector_with_the_heading_in_it_wins_unless_it_is_too_narrow():
    free = np.zeros(len(turns.HEADINGS), dtype=bool)
    free[0:10] = True  # 0..45 deg
    free[30:60] = True  # 150..295 deg, the widest
    free[-3:] = True  # wraps round to join 0..45: 345..45 deg
    a, b = turns.sector(free, heading=math.radians(10))
    assert math.isclose(a % math.tau, math.radians(345), abs_tol=1e-6) and math.isclose(b, math.radians(45), abs_tol=1e-6)
    a, b = turns.sector(free, heading=None)
    assert math.isclose(a % math.tau, math.radians(150), abs_tol=1e-6)
    narrow = np.zeros(len(turns.HEADINGS), dtype=bool)
    narrow[:5] = True  # 20 degrees: not worth it
    assert turns.sector(narrow) is None
    assert turns.sector(np.ones(len(turns.HEADINGS), dtype=bool)) is True
