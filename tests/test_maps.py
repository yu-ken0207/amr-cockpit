"""A map made again on the robot: keeping maps, lining a new one up with an old one, and bringing things over."""
import math

import numpy as np
from fastapi.testclient import TestClient

from amr_cockpit import compare, maps
from amr_cockpit import protocol as P
from amr_cockpit.adapters.base import Place
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app


def test_moves_turn_then_shift_and_chain():
    m = maps.Move(1.0, 2.0, math.pi / 2)
    assert np.allclose(m.point(1.0, 0.0), (1.0, 3.0))
    assert math.isclose(m.yaw(math.pi), -math.pi / 2)
    both = m.then(maps.Move(-1.0, 0.0, -math.pi / 2))
    x, y = both.point(1.0, 0.0)
    assert math.isclose(x, 2.0) and math.isclose(y, -1.0) and math.isclose(both.theta, 0.0, abs_tol=1e-9)


def test_a_map_made_again_is_lined_up_with_the_old_one():
    old = maps.surfaces(MockAdapter().map())
    truth = maps.Move(3.2, -1.4, math.radians(-71.5))
    rng = np.random.default_rng(7)
    new = truth.points(old) + rng.normal(0, 0.02, old.shape)
    new = new[rng.random(len(new)) > 0.2]  # a fifth of the walls not seen again
    move, share = maps.align(old, new)
    assert abs(move.x - truth.x) < 0.03 and abs(move.y - truth.y) < 0.03
    assert abs(math.degrees(move.theta - truth.theta)) < 0.3 and share > 0.7


def test_maps_are_kept_and_moves_between_them_follow_one_another(tmp_path):
    archive = maps.MapArchive(tmp_path)
    m = MockAdapter().map()
    archive.keep(m)
    back = archive.load(m.map_id)
    assert back is not None and np.array_equal(back.occupancy, m.occupancy) and back.resolution == m.resolution
    archive.add_move("a", "b", maps.Move(1.0, 0.0, 0.0), 0.9)
    archive.add_move("b", "c", maps.Move(0.0, 2.0, math.pi), 0.9)
    ac = archive.move_between("a", "c")
    assert np.allclose(ac.point(0.0, 0.0), (-1.0, 2.0))
    assert archive.move_between("c", "a") is None and archive.move_between("a", "a").theta == 0.0


def test_lidar_records_from_an_old_map_land_on_the_new_one():
    rows = {"hits": np.array([[10, 10, 5], [11, 10, 3]], dtype=np.int32), "free": np.empty((0, 3), dtype=np.int32)}
    moved = compare.moved_rows(rows, maps.Move(1.0, 0.0, 0.0))  # 1 m along x: 20 cells
    assert sorted(map(tuple, moved["hits"].tolist())) == [(30, 10, 5), (31, 10, 3)] and len(moved["free"]) == 0


def test_routes_zones_and_accepted_changes_come_over_after_someone_checked_the_alignment(tmp_path):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    ck = Cockpit(cfg, MockAdapter())
    ck.refresh_map()
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    assert c.get("/api/maps/moving").json()["from_map"] is None  # nothing on other maps
    old = ck.map.__class__(**{**ck.map.__dict__, "map_id": "old-office"})  # the same office, kept as an old map
    ck.map_archive.keep(old)
    ck.zone_store.save("old-office", [P.Zone(id="z1", x1=2.0, y1=2.0, x2=3.0, y2=2.5)])
    stops = [P.PatrolStop(id="a", name="Printer", place="old-printer-id", x=13.5, y=2.0),  # saved again: same name
             P.PatrolStop(id="b", name="Old room", place="gone", x=5.0, y=5.0),  # not on the new map
             P.PatrolStop(id="c", name="Corner", x=6.0, y=1.0, yaw=0.5)]
    trial = P.PatrolTrial(run="r0", at=1, geometry="old")
    ck.patrol_store.save_route(P.PatrolRoute(id="r1", name="Night", map_id="old-office", stops=stops, trial=trial))
    ck.patrol_store.save_accepted("r1", [{"kind": "new", "cells": [[40, 40]], "run": "r0", "at": 1}])
    moving = c.get("/api/maps/moving").json()
    assert moving == {"from_map": "old-office", "routes": ["Night"], "zones": 1}
    a = c.post("/api/maps/align", json={"from_map": "old-office"}).json()
    assert abs(a["x"]) < 0.05 and abs(a["y"]) < 0.05 and abs(a["theta"]) < 0.01 and a["share"] > 0.95 and a["walls"]
    shift = {"from_map": "old-office", "x": 1.0, "y": 0.0, "theta": 0.0}  # as if the new map were 1 m over
    assert c.post("/api/maps/move", json=shift).json() == {"routes": 1, "zones": 1}
    route = ck.patrol_store.route("r1")
    assert route.map_id == ck.map_id and route.trial is None and route.look is None
    a_, b_, c_ = route.stops
    assert a_.place == "printer" and (a_.x, a_.y) == (13.5, 2.0)  # the robot's own place of that name
    assert b_.place is None and (b_.x, b_.y) == (6.0, 5.0)  # a point where the old place was
    assert (c_.x, c_.y, c_.yaw) == (7.0, 1.0, 0.5)
    assert [(z.x1, z.x2) for z in ck.current_zones()] == [(3.0, 4.0)] and ck.zone_store.get("old-office") == []
    assert ck.patrol_store.accepted("r1")["new"] == {(60, 40)}
    assert ck.map_archive.move_between("old-office", ck.map_id).x == 1.0
    assert c.get("/api/maps/moving").json()["from_map"] is None  # nothing left behind


def shifted(m, cells: int, version: str):
    """The same map drawn again under its id: everything `cells` cells over (a new frame), a new version."""
    occ = np.roll(m.occupancy, cells, axis=1)
    return m.__class__(**{**m.__dict__, "occupancy": occ, "version": version})


def test_a_map_drawn_again_in_a_new_frame_under_its_id_sets_things_aside_and_brings_them_over(tmp_path):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    ck = Cockpit(cfg, MockAdapter())
    ck.refresh_map()
    first = ck.map.__class__(**{**ck.map.__dict__, "version": "v1"})
    ck.map_archive.keep(first, again=True)
    mid = first.map_id
    stop = P.PatrolStop(id="a", name="A", x=1.0, y=2.0)
    ck.patrol_store.save_route(P.PatrolRoute(id="r", name="Night", map_id=mid, stops=[stop]))
    ck.zone_store.save(mid, [P.Zone(id="z", x1=0.0, y1=0.0, x2=1.0, y2=1.0)])
    ck.record_only.save(mid, [P.Zone(id="q", x1=3.0, y1=0.0, x2=4.0, y2=1.0)])
    plan = P.CapturePlan(id="plan-a", name="Desks", map_id=mid, area=P.CaptureArea(x1=0.0, y1=0.0, x2=2.0, y2=2.0),
                         turns=[P.CaptureTurn(x=1.0, y=1.0)])
    ck.capture_plans.save(plan)

    ck._map_redrawn(first, first.__class__(**{**first.__dict__, "version": "v2"}))  # the same frame: kept, no more
    assert ck.patrol_store.route("r").map_id == mid
    told = []
    ck.alerts.map_redrawn = told.append
    ck._map_redrawn(first, shifted(first, 20, "v3"))  # 20 cells (1 m) over: a frame of its own
    assert told == [["Night"]]  # scheduled patrols wait: said so
    key = f"{mid}.vv1"
    assert ck.patrol_store.route("r").map_id == key and ck.zone_store.get(mid) == [] and ck.record_only.get(key)
    assert [p.id for p in ck.capture_plans.plans(key)] == ["plan-a"] and ck._schedulable() == []  # nothing on stale ground
    ck.map = shifted(first, 20, "v3")  # as the robot has it now
    moving = ck.map_moving()
    assert moving.from_map == key and moving.routes == ["Night"] and moving.zones == 1
    got = ck.align_maps(key)
    assert abs(got.x - 1.0) < 0.06 and abs(got.y) < 0.06 and got.share > 0.8  # the roll wraps a strip round
    ck.move_maps(P.MapMoveRequest(from_map=key, x=got.x, y=got.y, theta=got.theta))
    assert ck.patrol_store.route("r").map_id == mid and abs(ck.patrol_store.route("r").stops[0].x - 2.0) < 0.06
    assert abs(ck.record_only.get(mid)[0].x1 - 4.0) < 0.06 and ck.zone_store.get(mid)[0].x1 > 0.9
    moved_plan = ck.capture_plans.plans(mid)[0]
    assert abs(moved_plan.turns[0].x - 2.0) < 0.06 and abs(moved_plan.area.x2 - 3.0) < 0.06


def test_saved_places_that_stayed_put_when_the_map_moved_are_told_with_where_they_belong():
    move = maps.Move(0.56, 1.33, math.radians(-1.8))
    old = [Place("L01", "Printer", -1.91, -5.22, -1.52), Place("L02", "Test point", -2.01, -0.77, 3.1),
           Place("home", "Dock", 0.38, 0.25, 0.0), Place("L03", "Gone", 4.0, 4.0, 0.0)]
    to = move.point(0.38, 0.25)
    now = [Place("L01", "Printer", -1.91, -5.22, -1.52),  # stayed: listed
           Place("L02", "Test point", -1.2, 0.5, 3.1),  # dragged in the app since: not listed
           Place("home", "Dock", to[0], to[1], 0.0)]  # docked again on the new map; L03 deleted
    (p, (x, y, theta)), = maps.left_behind(old, now, move)
    assert p.id == "L01" and np.allclose((x, y), move.point(-1.91, -5.22)) and math.isclose(theta, move.yaw(-1.52))
    assert maps.left_behind(old, now, maps.Move(0.05, 0.0, 0.0)) == []  # a move this small leaves them in place


def test_after_a_map_is_moved_the_page_is_told_which_saved_places_to_drag_and_routes_do_not_go_to_them(tmp_path):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    ck = Cockpit(cfg, MockAdapter())
    ck.refresh_map()  # the places are kept with the map they stand on
    first = ck.map.__class__(**{**ck.map.__dict__, "version": "v1"})
    ck.map_archive.keep(first, again=True)
    mid = first.map_id
    assert {p.id for p in ck.map_archive.places(mid)} == {p.id for p in ck.places}
    stops = [P.PatrolStop(id="a", name="Printer", place="printer", x=13.5, y=2.0)]
    ck.patrol_store.save_route(P.PatrolRoute(id="r", name="Night", map_id=mid, stops=stops))
    ck.own_places.add(mid, "Door", 12.0, 2.0, 0.0)
    ck._map_redrawn(first, shifted(first, 20, "v2"))  # 1 m over; the robot keeps its places where they were
    key = f"{mid}.vv1"
    assert {p.id for p in ck.map_archive.places(key)} == {p.id for p in ck.places}
    ck.map = shifted(first, 20, "v2")
    ck.move_maps(P.MapMoveRequest(from_map=key, x=1.0, y=0.0, theta=0.0))
    stop = ck.patrol_store.route("r").stops[0]
    assert stop.place == "printer" and (stop.x, stop.y) == (14.5, 2.0)  # where the printer belongs, not where it was left
    door = next(p for p in ck.places if p.name == "Door")
    assert (door.x, door.y) == (13.0, 2.0) and ck.own_places.get(key) == []  # the cockpit's own came along
    left = {p.id: p for p in ck.state().places_left}
    # put right in the cockpit by itself, but for where the robot itself goes: the dock and the shelves' homes
    assert left and all(ck.fixed_place(i) for i in left) and "home" in left
    assert ck.own_places.by_point(mid, "printer") and next(p for p in ck.robot_places if p.id == "printer").x == 13.5
