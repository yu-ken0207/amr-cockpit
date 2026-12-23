"""Dry runs (dry_run.py) and the twin's frame and following (twin_sync.py): a movement tried on the twin first."""
import json
import math
import socket
import threading
import time

import numpy as np
import uvicorn

import pytest

from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.dry_run import DryRun, bends, via
from amr_cockpit.route_runner import Finish
from amr_cockpit.maps import MapArchive, Move
from amr_cockpit.server import Cockpit, create_app
from amr_cockpit.twin_sync import TwinSync


def twin_info(m):
    import base64
    return {"map_id": "ros2-twin", "width": m.occupancy.shape[1], "height": m.occupancy.shape[0],
            "resolution": m.resolution, "origin_x": m.origin_x, "origin_y": m.origin_y,
            "occupancy": base64.b64encode(m.occupancy.astype("uint8").tobytes()).decode()}


def test_the_twins_frame_follows_the_moves_from_the_map_it_was_built_from(tmp_path):
    archive = MapArchive(tmp_path)
    old = MockAdapter().map()
    archive.keep(old, as_id="office.v1")
    new = old.__class__(**{**old.__dict__, "map_id": "office", "origin_x": old.origin_x - 5.0})  # drawn again
    archive.keep(new)
    archive.add_move("office.v1", "office", Move(0.56, 1.33, math.radians(-1.8)), 0.98)
    tw = TwinSync("http://127.0.0.1:9", ["true"], ["true"], tmp_path, archive=archive, real_map=lambda: new)
    tw._info = twin_info(old)  # the twin is built from the old drawing
    f = tw.frame()
    x, y = f.point(0.88, 1.33)  # the dock on the new drawing...
    back = Move(0.56, 1.33, math.radians(-1.8)).point(x, y)
    assert math.isclose(back[0], 0.88, abs_tol=1e-9) and math.isclose(back[1], 1.33, abs_tol=1e-9)  # ...is the old one's
    assert tw.clear_near(3.3, 5.6) is not None and tw.clear_near(old.origin_x - 1.0, old.origin_y) is None  # off the map
    wall = next((x, y) for x, y in zip(*np.nonzero(old.occupancy == 1)))  # a wall cell: moved out to where there is room
    wx, wy = old.origin_x + (wall[1] + 0.5) * old.resolution, old.origin_y + (old.occupancy.shape[0] - wall[0] - 0.5) * old.resolution
    near = tw.clear_near(wx, wy, room=0.25, within=2.0)
    assert near is not None and math.hypot(near[0] - wx, near[1] - wy) >= 0.2
    tw._info = twin_info(old.__class__(**{**old.__dict__, "origin_x": 99.0}))
    tw._frame = None
    assert tw.frame() is None  # a twin built from a map this cockpit never had


def test_the_real_robots_pose_goes_to_the_twin_in_its_frame_unless_a_dry_run_has_it(tmp_path):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2.0)
    archive = MapArchive(tmp_path)
    m = MockAdapter().map()
    archive.keep(m)
    tw = TwinSync("http://127.0.0.1:9", ["true"], ["true"], tmp_path, follow=rx.getsockname(),
                  pose=lambda: (2.0, 3.0, 0.5), archive=archive, real_map=lambda: m)
    tw._info = {**twin_info(m), "map_id": m.map_id}
    tw.running = lambda: True
    tw.start()
    try:
        rx.settimeout(0.6)
        try:
            rx.recv(256)
            raise AssertionError("poses went to the twin with nobody watching it")
        except TimeoutError:
            pass
        tw.watched()  # Patrol > Twin sync shows it
        rx.settimeout(2.0)
        got = json.loads(rx.recv(256))
        assert (got["x"], got["y"], got["yaw"]) == (2.0, 3.0, 0.5)  # the same map: the same coordinates
        tw.take()
        time.sleep(0.3)
        rx.settimeout(0.3)
        try:
            while True:
                rx.recv(256)  # what was on its way already
        except TimeoutError:
            pass
        try:
            rx.recv(256)
            raise AssertionError("poses went on while a dry run had the twin")
        except TimeoutError:
            pass
        tw.give_back()
        tw.watched()
        rx.settimeout(2.0)
        assert json.loads(rx.recv(256))["x"] == 2.0
    finally:
        tw.close()
        rx.close()


def serve(ck):
    server = uvicorn.Server(uvicorn.Config(create_app(ck), host="127.0.0.1", port=0, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    return server, server.servers[0].sockets[0].getsockname()[1]


def take_poses(robot):
    """What a twin does with poses sent over UDP, for a simulated robot: a pose sent puts it there."""
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))

    def loop():
        while True:
            try:
                p = json.loads(rx.recv(256))
            except OSError:
                return
            robot.pose = [p["x"], p["y"], p["yaw"]]
    threading.Thread(target=loop, daemon=True).start()
    return rx


def wait_end(dr, timeout=90.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        live = dr.state()
        if live is not None and live.ended is not None:
            return live
        time.sleep(0.2)
    raise AssertionError(f"the dry run did not end: {dr.state()}")


@pytest.mark.slow
def test_a_dry_run_drives_the_twin_and_tells_how_it_went_with_the_real_robot_left_alone(tmp_path):
    twin_robot = MockAdapter()
    twin = Cockpit(Config(data_dir=tmp_path / "twin", web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"]),
                   twin_robot)
    twin.start()  # its robot drives, its map is loaded
    server, port = serve(twin)
    real_robot = MockAdapter()
    real_robot.start()  # its pose
    real = Cockpit(Config(data_dir=tmp_path / "real", web_dir=tmp_path / "web", token="tok"), real_robot)
    real.refresh_map()
    rx = take_poses(twin_robot)
    try:
        tw = TwinSync(f"http://127.0.0.1:{port}", ["true"], ["true"], tmp_path, follow=rx.getsockname(),
                      archive=real.map_archive, real_map=lambda: real.map)
        place = {p.id: p for p in real.robot.locations()}
        dr = DryRun(tw, pose=real._pose, zones=real.current_zones, on_dock=real._on_dock, plan=real._way,
                    route=real._route_here,
                    place=lambda pid: (lambda p: P.Location(id=p.id, name=p.name, x=p.x, y=p.y, theta=p.theta)
                                       if p else None)(place.get(pid)))
        assert dr.start(P.DryRunRequest(kind="place", place="nowhere")) == "unknown_place"
        live = dr.start(P.DryRunRequest(kind="place", place="desk"))
        assert isinstance(live, P.DryRunLive) and live.name == "Desk area"
        assert dr.start(P.DryRunRequest(kind="home")) == "dry_run_running"  # one at a time
        live = wait_end(dr)
        assert live.ok, live.note
        assert live.distance > 1.0 and len(live.trail) > 3 and live.seconds > 0
        assert math.hypot(live.pose[0] - place["desk"].x, live.pose[1] - place["desk"].y) < 0.5
        assert math.hypot(real_robot.get("pose")[1][0] - 1.0, real_robot.get("pose")[1][1] - 1.2) < 0.3  # not moved

        real.zone_store.save(real.map_id, [P.Zone(id="z", x1=place["printer"].x - 0.5, y1=place["printer"].y - 0.5,
                                                  x2=place["printer"].x + 0.5, y2=place["printer"].y + 0.5)])
        dr.cancel()  # put the ended one away
        assert dr.state() is None
        dr.start(P.DryRunRequest(kind="point", x=place["printer"].x, y=place["printer"].y))
        live = wait_end(dr)
        assert not live.ok and live.note.code == "goal_in_zone"
        assert [z.id for z in twin.current_zones()] == ["z"]  # the zones went to the twin (the same frame here)

        stops = [P.PatrolStop(id="s1", name="Desk", place="desk", x=0.0, y=0.0)]  # the place's own spot is used
        real.patrol_store.save_route(P.PatrolRoute(id="night", name="Night", map_id=real.map_id, stops=stops))
        dr.cancel()
        assert isinstance(dr.start(P.DryRunRequest(kind="patrol", route="night")), P.DryRunLive)
        live = wait_end(dr, timeout=180.0)
        assert live.ok, live.note
        assert [(s.name, s.state, s.home) for s in live.stops] == [("Desk", "reached", False), ("Dock", "reached", True)]
        assert real.patrol_store.runs() == [] and twin.patrol_store.runs() == []  # no patrol ran anywhere: legs only
    finally:
        server.should_exit = True
        rx.close()
        twin.close()
        real_robot.close()


def test_a_planned_way_becomes_the_points_where_it_bends_away_from_its_ends():
    way = [(0.0, 0.0), (1.0, 0.02), (2.0, -0.03), (3.0, 0.0), (3.02, 1.0), (2.98, 2.0), (3.0, 3.0), (3.6, 3.0)]
    assert bends(way) == [(0.0, 0.0), (3.0, 0.0), (3.0, 3.0), (3.6, 3.0)]  # the wobble along the way is no bend
    assert via(way) == [(3.0, 0.0)]  # (3.0, 3.0) is within a metre of the end


def test_a_goto_passes_the_points_it_is_given_on_the_way(tmp_path):
    robot = MockAdapter()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), robot)
    ck.refresh_map()
    robot.store.put("pose", [1.0, 1.2, 0.0])
    plain = ck.plan(3.3, 5.6, False)
    assert plain is not None
    mid = plain.points[len(plain.points) // 2]
    off = (round(mid[0] + 0.6, 2), round(mid[1], 2))  # a little off the way it would take
    if ck.planner.plan(off, (3.3, 5.6), [], False) is None:
        off = (round(mid[0] - 0.6, 2), round(mid[1], 2))
    r = ck.go(3.3, 5.6, Finish(kind="point"), "Desk", via=[off])
    assert r.ok
    assert any(math.hypot(x - off[0], y - off[1]) < 0.05 for x, y in ck.route.progress.corners)
    ck.route.cancel()


def test_a_leg_the_twin_gave_up_driving_is_tried_once_more_from_where_it_stands(tmp_path):
    from amr_cockpit.dry_run import Ended, _note
    tw = TwinSync("http://127.0.0.1:9", ["true"], ["true"], tmp_path)
    dr = DryRun(tw, pose=lambda: None, zones=list, route=lambda r: None, place=lambda p: None, plan=lambda *a: None)
    live = P.DryRunLive(id="x", kind="point", name="A", request=P.DryRunRequest(kind="point", x=1.0, y=1.0),
                        phase="driving", started=0.0, pose=(0.5, 0.5, 0.0))
    starts = []

    def leg(ws, live_, frame, back, start, goal, kind, home, fails=["route_stuck"]):
        starts.append(start)
        if fails:
            live_.pose = (0.7, 0.6, 0.0)  # it got this far
            raise Ended(False, _note(fails.pop()))
    dr._leg = leg
    assert dr._leg_twice(None, live, None, None, (0.0, 0.0), (1.0, 1.0, None), "point", None) is True
    assert starts == [(0.0, 0.0), (0.7, 0.6)] and live.retries == 1  # planned again from where it stood

    def no_way(*a, **k):
        raise Ended(False, _note("no_route"))
    dr._leg = no_way
    try:
        dr._leg_twice(None, live, None, None, (0.0, 0.0), (1.0, 1.0, None), "point", None)
        raise AssertionError("no way is no way: not tried again")
    except Ended as e:
        assert e.note.code == "no_route" and not e.retried and live.retries == 1
