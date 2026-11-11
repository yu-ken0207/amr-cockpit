"""Route planning on the server: around walls, unknown space and keep-out zones."""
import math

import numpy as np

from amr_cockpit.adapters.base import MapData
from amr_cockpit.planner import Grid, Planner
from amr_cockpit.protocol import Zone

RES = 0.05
HALF_WIDTH = 0.12


def room(extra=()) -> MapData:
    """10 m x 6 m room with a wall at x = 5 m that has a door between y = 4 and 5 m."""
    w, h = 200, 120
    occ = np.zeros((h, w), np.uint8)
    for r in range(h):
        for c in range(w):
            x, y = c * RES, (h - r) * RES
            border = r == 0 or r == h - 1 or c == 0 or c == w - 1
            wall = 5 <= x < 5.1 and not (4 < y < 5)
            if border or wall:
                occ[r, c] = 1
    for x, y in extra:
        occ[h - round(y / RES), round(x / RES)] = 1
    return MapData(map_id="room", png=b"", occupancy=occ, resolution=RES, origin_x=0.0, origin_y=0.0)


def planner(m=None) -> Planner:
    p = Planner(HALF_WIDTH)
    p.set_map(m or room())
    return p


def test_goes_through_the_door():
    route = planner().plan((2, 1), (8, 1), [])
    assert route is not None
    at_wall = [p for p in route.points if 4.5 < p[0] < 5.6]
    assert any(4 < y < 5 for _, y in at_wall)
    assert route.length > 8.5  # straight across would be 6 m


def test_is_a_straight_line_in_the_open():
    route = planner().plan((1, 1), (4, 3), [])
    assert len(route.points) == 2
    assert math.isclose(route.length, math.hypot(3, 2))


def test_goes_around_a_keep_out_zone():
    zone = Zone(id="z", x1=2, y1=0, x2=2.5, y2=4.5)
    route = planner().plan((1, 1), (4, 1), [zone])
    assert max(y for _, y in route.points) > 4.5


def test_refuses_a_goal_in_a_wall_or_a_zone():
    zone = Zone(id="z", x1=7, y1=2, x2=9, y2=3)
    p = planner()
    assert p.plan((2, 1), (5.05, 2), [zone]) is None
    assert p.plan((2, 1), (8, 2.5), [zone]) is None
    assert p.plan((2, 1), (8, 2.5), [zone], reach=True) is None  # not even for the robot's own last bit


def test_can_leave_a_start_that_is_too_close_to_a_wall():
    assert planner().plan((0.12, 1), (3, 1), []) is not None


def test_never_leaves_through_a_wall():
    # The page's planner once let a robot next to a wall "escape" through it, into the room behind.
    route = planner().plan((4.9, 1), (6, 1), [])
    assert route is not None
    assert route.length > 6  # around through the door, not 1.1 m through the wall


def test_reaches_a_goal_next_to_a_wall_when_the_robot_does_the_last_bit():
    p = planner()
    assert p.plan((2, 1), (9.9, 1), []) is None  # 10 cm from the wall: not a goal to send
    route = p.plan((2, 1), (9.9, 1), [], reach=True)  # docking, a saved place
    assert route is not None and route.points[-1] == (9.9, 1)


# Clutter fills the 1 m door except for a 30 cm gap the robot (24 cm wide) does fit through.
DOOR_CLUTTER = [(x, 4.0 + i * RES) for x in (5.0, 5.05) for i in range(21) if not 4.6 < 4.0 + i * RES < 4.9]


def test_squeezes_past_map_clutter_by_the_start_or_the_goal():
    # 2026-11-08: chair legs on the map left 30 cm gaps by the dock; with the usual room there was no way out.
    p = planner(room(DOOR_CLUTTER))
    for start, goal in (((4.4, 4.75), (8, 1)), ((2, 1), (5.6, 4.75))):  # the gap just after the start, before the goal
        assert p.plan(start, goal, []) is not None, (start, goal)  # the gap is the only way through the wall


def test_squeezes_past_clutter_half_way_but_not_beside_a_zone():
    # 2026-11-09: a route squeezed between a wall and a zone led a robot carrying a shelf to a gap it would not
    # take; it drove its own way instead, into the zone. Away from zones a squeeze is fine (a chair on the map in
    # the middle of an office aisle once shut a whole seating area off).
    p = planner(room(DOOR_CLUTTER))
    assert p.plan((2, 1), (8, 1), []) is not None
    beside = Zone(id="z", x1=5.6, y1=4.0, x2=6.0, y2=5.5)  # just past the door, by the gap
    assert p.plan((2, 1), (8, 1), [beside]) is None
    far = Zone(id="z", x1=8.5, y1=0.0, x2=9.0, y2=0.5)  # away from the gap
    assert p.plan((2, 1), (8, 3), [far]) is not None


def test_zones_keep_their_room_even_when_walls_are_tight():
    # A zone filling the door except for 25 cm: walls may be relaxed, zones may not.
    zone = Zone(id="z", x1=4.8, y1=4.0, x2=5.3, y2=4.75)
    assert planner().plan((2, 1), (8, 1), [zone]) is None


def test_prefers_the_wide_way_round_over_a_gap_beside_a_zone():
    # 2026-11-08: map clutter by the dock relaxed the wall room, the route went through a 0.7 m gap between a zone
    # and a wall, and the robot, not knowing the zone, drifted toward it; the watchdog stopped it 1 cm short.
    def route_past(gap_south):
        zone = Zone(id="z", x1=2.0, y1=0.05 + gap_south, x2=3.0, y2=4.0)  # the north gap is 2 m wide
        grid = Grid(room(), [zone], wall_inflate=HALF_WIDTH + 0.05, zone_inflate=HALF_WIDTH + 0.17)
        return grid.route((1.0, 2.0), (4.0, 2.0), reach=False)

    assert max(y for _, y in route_past(0.75).points) > 4.0  # north, although the south gap is 2 m shorter
    assert max(y for _, y in route_past(1.05).points) < 4.0  # a gap of a metre is fine


def test_what_can_be_reached_from_one_place_is_what_routes_from_there_reach():
    p = planner()
    door = Zone(id="d", x1=4.6, y1=3.8, x2=5.5, y2=5.2)  # over the only door
    ok = p.reachable((2, 1), [door])
    assert ok((3, 3)) and not ok((8, 1))
    assert p.reachable((2, 1), [])((8, 1))
    for goal in [(3, 3), (8, 1), (7, 5), (1, 5), (9.5, 0.5), (0.05, 3)]:  # the last two: by a wall, or in it
        assert ok(goal) == (p.plan((2, 1), goal, [door], reach=True) is not None)
