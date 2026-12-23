"""Capture plans (capture_plans.py): stored with versions, turns in tour order and checked for room, a whole run
of a plan with the simulated robot."""
import math
import time

import numpy as np
import pytest

from amr_cockpit import capture as cap
from amr_cockpit import capture_plans as cp
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.safety import Body
from amr_cockpit.server import Cockpit

BODY = Body(x0=-0.150, x1=0.237, y0=-0.120, y1=0.120)


def plan(**kw) -> P.CapturePlan:
    base = dict(id="p", name="Office", map_id="m", area=P.CaptureArea(x1=0, y1=0, x2=10, y2=6))
    return P.CapturePlan(**(base | kw))


def test_every_save_is_a_new_version_and_old_ones_stay(tmp_path):
    store = cp.PlanStore(tmp_path)
    first = store.save(plan())
    second = store.save(plan(name="Office, again"))
    assert (first.version, second.version) == (1, 2) and second.saved >= first.saved
    assert store.plan("p").name == "Office, again" and store.plan("p", 1).name == "Office"
    assert [p.id for p in store.plans("m")] == ["p"] and store.plans("other") == []
    assert store.delete("p") and store.plan("p") is None and not store.delete("p")
    assert store.plan("../etc") is None  # no such plan, never a path outside the store
    with pytest.raises(ValueError):
        store.delete("../etc")


def test_a_point_is_placed_along_the_tour_with_the_way_it_goes_there():
    pieces = [[(0, 0), (4, 0), (4, 3)], [(10, 10), (10, 12)]]
    along, heading = cp.project(pieces, 2.0, 0.2)
    assert along == pytest.approx(2.0) and heading == pytest.approx(0.0)
    along, heading = cp.project(pieces, 4.1, 2.0)
    assert along == pytest.approx(6.0) and heading == pytest.approx(math.pi / 2)
    along, _ = cp.project(pieces, 10.0, 11.0)
    assert along == pytest.approx(7.0 + 1.0)  # the second piece comes after the whole first one


def wall_at_y(y):
    return np.column_stack([np.arange(-1.0, 11.0, 0.05), np.full(240, y)])


def test_turns_go_in_tour_order_and_each_gets_what_its_place_allows():
    path = [P.CaptureLeg(points=[(0.5, 1.0), (9.5, 1.0)])]
    turns = [P.CaptureTurn(x=6.0, y=1.0), P.CaptureTurn(x=2.0, y=1.0),
             P.CaptureTurn(x=4.0, y=0.3, auto=False),  # moved by hand next to the wall: a sector
             P.CaptureTurn(x=8.0, y=3.0, auto=False)]  # inside a keep-out zone: nothing
    zone = P.Zone(id="z", x1=7.0, y1=2.5, x2=9.0, y2=3.5)
    out = cp.prepare(plan(path=path, turns=turns), wall_at_y(0.0), [zone], None, BODY)
    assert [t.x for t in out.turns] == [2.0, 4.0, 6.0, 8.0]
    assert [t.fits for t in out.turns] == ["full", "sector", "full", "none"]
    assert all(t.heading == pytest.approx(0.0) for t in out.turns)
    sweep = out.turns[1].sweep
    assert sweep is not None and math.radians(200) < (sweep[1] - sweep[0]) % math.tau < math.tau


def test_a_sector_asked_for_by_hand_keeps_within_itself():
    t = P.CaptureTurn(x=5.0, y=3.0, auto=False, sweep=(0.0, math.pi / 2))  # open floor: only what was asked
    got = cp.fit(t, wall_at_y(0.0), [], None, BODY)
    assert got.fits == "sector" and got.sweep == pytest.approx((0.0, math.pi / 2), abs=0.09)


def test_a_sector_stays_as_it_is_when_checked_again():
    t = P.CaptureTurn(x=4.0, y=0.3, auto=False, sweep=(round(math.radians(-105), 3), round(math.radians(70), 3)))
    first = cp.fit(t, wall_at_y(0.0), [], None, BODY)
    again = first
    for _ in range(5):  # every edit and every save checks it again
        again = cp.fit(again, wall_at_y(0.0), [], None, BODY)
    assert again.sweep == first.sweep and first.fits == "sector"


def test_a_plan_drives_its_turns_in_order_and_sectors_from_where_they_start():
    p = plan(turns=[P.CaptureTurn(x=1.0, y=1.0, heading=0.3),
                    P.CaptureTurn(x=2.0, y=1.0, sweep=(0.5, 2.0), fits="sector", rounds=2, photograph=False),
                    P.CaptureTurn(x=3.0, y=1.0, fits="none")])
    actions = cap.plan_actions(p)
    assert [a.kind for a in actions] == ["spin", "spin", "home"]
    assert actions[0].yaw == 0.3 and actions[1].yaw == 0.5  # a sector is driven to facing where it starts
    assert actions[1].angle() == pytest.approx(2 * 1.5) and not actions[1].photograph
    est = cap.estimate(actions, 4.0, P.CaptureSettings(spin_speed=0.5), MockAdapter(), None, 100_000)
    assert est.spins == 2 and est.seconds > (math.tau + 3.0) / 0.5
    assert est.mask_load is None and est.dropped_share is None  # no detector: nothing to say
    busy = cap.estimate(actions, 4.0, P.CaptureSettings(spin_speed=0.5), MockAdapter(), None, 100_000, mask_rate=12.0)
    assert busy.mask_load == pytest.approx(2 * busy.fps / 12.0, abs=0.01)  # two cameras' frames, 12 masked a second
    assert busy.dropped_share == pytest.approx(max(0.0, 1 - 1 / busy.mask_load), abs=0.01)


@pytest.mark.slow
def test_a_plan_with_the_simulated_robot(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    area = P.CaptureArea(x1=3.0, y1=0.5, x2=7.5, y2=6.0, lane_every_m=3.0, single_every_m=3.0)  # not the dock
    lay = ck.capture_layout(area)
    assert isinstance(lay, P.CaptureLayout) and lay.path and len(lay.turns) >= 3
    turns = [t.model_copy(update={"rounds": 1}) for t in lay.turns[:3]]
    first = lay.path[0].points  # the tour as far as its third turn
    end = max(cp.on_line(first, t.x, t.y)[0] for t in turns) + 0.5
    path = [lay.path[0].model_copy(update={"points": cp.stretch(first, 0.0, end)})]
    saved = ck.save_capture_plan(P.CapturePlan(id="office", name="Office", map_id="mock-office", area=area,
                                               path=path, turns=turns,
                                               settings=P.CaptureSettings(spin_speed=0.8, drive_speed=0.3)))
    assert isinstance(saved, P.CapturePlan) and saved.version == 1
    est = ck.capture_estimate(None, plan=saved)
    assert isinstance(est, P.CaptureEstimate) and est.spins == sum(t.fits != "none" for t in saved.turns)
    assert ck.start_capture(None, plan_id="office").ok
    assert not ck.start_capture(None, plan_id="office").ok  # one at a time
    deadline = time.time() + 180
    while ck.capture.live is not None and time.time() < deadline:
        time.sleep(0.5)
    run = ck.capture_store.runs()[0]
    assert run.outcome == "completed", run
    assert (run.plan, run.plan_version, run.name, run.route) == ("office", 1, "Office", "")
    assert run.spins_done == run.spins_planned >= 1 and run.photos > 10
    track = ck.capture_store.load_json(run.id, "track.json")

    def on_plan(x, y):  # along its leg or at a turn (the camera stands ahead of the robot's middle)
        return cp.on_line(path[0].points, x, y)[1] < 0.6 or any(math.hypot(t.x - x, t.y - y) < 0.6 for t in turns)

    assert track["frames"] and all(on_plan(f["x"], f["y"]) for f in track["frames"])  # none on the way to and fro
    inside = cp.in_area(cp.extent(saved))
    assert run.quality and all(inside(x, y) for x, y in run.quality.respins)  # nor judged or re-shot there
    assert not ck.start_capture(None, plan_id="nope").ok


def started_cockpit(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    ck.teleop.drove_at = 0.0  # nobody has driven lately
    area = P.CaptureArea(x1=0.5, y1=0.5, x2=7.5, y2=6.0)
    lay = ck.capture_layout(area)
    saved = ck.save_capture_plan(P.CapturePlan(id="office", name="Office", map_id="mock-office", area=area,
                                               path=lay.path, turns=lay.turns))
    return ck, saved


def test_a_start_time_sets_off_from_the_dock_with_battery_for_the_plan(tmp_path, monkeypatch):
    ck, saved = started_cockpit(tmp_path)
    assert ck.capture_blocker("office") is None  # on its dock, 80 %, nobody driving
    monkeypatch.setattr(ck.health, "drain_per_min", lambda now=None: 50.0)
    assert ck.capture_blocker("office") == ("battery_low", True)  # waits for charging
    monkeypatch.undo()
    real = ck.robot.get
    monkeypatch.setattr(ck.robot, "get", lambda what: (real(what)[0], {**real(what)[1], "power": "discharging"})
                        if what == "status" else real(what))
    assert ck.capture_blocker("office") == ("not_docked", False)
    monkeypatch.undo()
    ck.capture_plans.save(saved.model_copy(update={"map_id": "elsewhere"}))
    assert ck.capture_blocker("office") == ("wrong_map", False)
    assert ck.capture_blocker("gone") == ("unknown_plan", False)


def test_a_start_time_that_did_not_set_off_leaves_a_record_and_a_message(tmp_path, monkeypatch):
    from datetime import datetime
    ck, saved = started_cockpit(tmp_path)
    posted = []
    monkeypatch.setattr(ck.alerts.channels, "post", lambda mention, message, image=None: posted.append(message))
    ck._capture_not_started(saved, datetime(2026, 11, 13, 7, 0), "skipped", "not_docked")
    run = ck.capture_store.runs()[0]
    assert (run.outcome, run.note.code, run.plan, run.trigger) == ("skipped", "not_docked", "office", "schedule")
    assert posted and "Office" in posted[0]["title"]


def test_start_times_that_run_into_a_patrol_are_pointed_out(tmp_path):
    ck, saved = started_cockpit(tmp_path)
    ck.patrol_store.save_route(P.PatrolRoute(id="night", name="Night", map_id="mock-office",  # as if trial-run
                                       schedule=P.PatrolSchedule(enabled=True, times=["22:00"], days=list(range(7))),
                                       stops=[P.PatrolStop(id="a", name="A", x=3.0, y=2.5)]))
    early = saved.model_copy(update={"schedule": P.CaptureSchedule(enabled=True, times=["21:58"])})
    late = saved.model_copy(update={"schedule": P.CaptureSchedule(enabled=True, times=["06:00"])})
    clashes = ck.capture_clashes(early)
    assert clashes and all(c.route == "Night" and c.at.endswith("21:58") for c in clashes)
    assert ck.capture_clashes(late) == []


def test_battery_use_while_driving_is_measured_from_the_health_log(tmp_path):
    import json
    from datetime import date
    from amr_cockpit.health import DRAIN_DEFAULT, HealthLog
    log = HealthLog(tmp_path, MockAdapter(), lambda: False)
    assert log.drain_per_min() == DRAIN_DEFAULT  # nothing to go by yet
    (tmp_path / "health").mkdir()
    t0 = time.time() - 3600
    rows = [{"t": t0 + 60 * k, "up": True, "battery": 90 - k // 2, "power": "discharging", "patrol": True,
             "command": False, "errors": []} for k in range(40)]
    (tmp_path / "health" / f"{date.today().isoformat()}.jsonl").write_text("\n".join(map(json.dumps, rows)))
    assert log.drain_per_min() == pytest.approx(0.5, abs=0.05)


def test_a_plan_drives_its_legs_and_stops_at_the_turns_on_them():
    legs = [P.CaptureLeg(points=[(0, 0), (4, 0)], speed=0.15, photograph=True, frame_hz=4.0),
            P.CaptureLeg(points=[(4.1, 0), (4.1, 3)], photograph=False),  # starts where the last one ends
            P.CaptureLeg(points=[(8, 3), (8, 0)])]  # elsewhere: the robot's own way there
    turns = [P.CaptureTurn(x=1.0, y=0.05), P.CaptureTurn(x=3.0, y=0.8, auto=False),  # off its leg, by hand
             P.CaptureTurn(x=4.1, y=2.0), P.CaptureTurn(x=8.0, y=1.0, fits="none")]
    acts = cap.plan_actions(plan(path=legs, turns=turns))
    assert [a.kind for a in acts] == ["go", "follow", "spin", "follow", "spin", "go", "follow",
                                      "follow", "spin", "follow", "go", "follow", "home"]
    first = acts[1]
    assert first.points[0] == (0.0, 0.0) and first.points[-1] == pytest.approx((1.0, 0.0))
    assert (first.drive, first.photograph, first.hz) == (0.15, True, 4.0)
    assert (acts[4].x, acts[4].y) == (3.0, 0.8) and (acts[5].x, acts[5].y) == pytest.approx((3.0, 0.0))  # and back
    assert not acts[7].photograph and acts[7].points[0] == (4.1, 0.0)  # straight on: no "go" in between
    assert sum(cp.length(a.points) for a in acts if a.kind == "follow") == pytest.approx(4 + 3 + 3)


def test_legs_through_a_zone_or_a_wall_are_marked():
    m = MockAdapter().map()
    zone = P.Zone(id="z", x1=2.0, y1=2.0, x2=3.0, y2=3.0)
    legs = [P.CaptureLeg(points=[(1.0, 1.0), (4.0, 1.0)]),
            P.CaptureLeg(points=[(1.0, 2.5), (4.0, 2.5)]),
            P.CaptureLeg(points=[(1.0, 1.0), (1.0, -3.0)])]  # out through the office's south wall
    out = cp.check_legs(legs, m, [zone], BODY)
    assert [leg.issue for leg in out] == [None, "zone", "wall"]


def test_the_estimate_takes_each_leg_at_its_own_speed_and_keeps_frames_only_on_the_plan():
    legs = [P.CaptureLeg(points=[(0, 0), (3, 0)], speed=0.1, frame_hz=2.0),
            P.CaptureLeg(points=[(6, 0), (6, 3)], photograph=False)]
    acts = cap.plan_actions(plan(path=legs))
    settings = P.CaptureSettings(drive_speed=0.3, frame_hz=9.0)
    robot = MockAdapter()
    est = cap.estimate(acts, 3 + 3 + 3, settings, robot, None, 100_000, transit=False)
    nav_s = 3 / robot.nav_speed  # the way between the legs
    assert est.seconds == pytest.approx(3 / 0.1 + 3 / 0.3 + nav_s + 2 * cap.LEG_EXTRA_S, abs=1)
    assert est.photos == pytest.approx(2 * 2.0 * 3 / 0.1, rel=0.05)  # two cameras on the first leg only
    assert cap.estimate(acts, 9, settings, robot, None, 100_000, transit=True).photos > est.photos


def test_what_a_plan_covers_is_its_area_and_whatever_is_drawn_outside_it():
    p = plan(path=[P.CaptureLeg(points=[(-2, 1), (3, 1)])], turns=[P.CaptureTurn(x=5, y=9)])
    e = cp.extent(p)
    assert (e.x1, e.y1, e.x2, e.y2) == (-2, 0, 10, 9)


def test_a_zigzag_drawn_on_the_map_comes_back_as_a_leg(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    leg = ck.capture_zigzag(P.CaptureZigzag(x1=1.0, y1=0.5, x2=7.5, y2=6.0, spacing_m=1.5))
    assert isinstance(leg, P.CaptureLeg) and len(leg.points) >= 6 and leg.issue is None


def test_turns_and_legs_the_robot_cannot_get_to_are_marked_and_not_driven():
    def reach(p):
        return p[1] < 5  # beyond y = 5 is cut off from the dock
    legs = [P.CaptureLeg(points=[(0, 0), (4, 0)]), P.CaptureLeg(points=[(0, 8), (4, 8)]),
            P.CaptureLeg(points=[(6, 0), (6, 3)])]
    turns = [P.CaptureTurn(x=1, y=0), P.CaptureTurn(x=2, y=8), P.CaptureTurn(x=2, y=4.8, auto=False)]
    p = cp.prepare(plan(path=legs, turns=turns), np.empty((0, 2)), [], None, BODY, reach=reach)
    assert [leg.issue for leg in p.path] == [None, "cut_off", None]
    assert [(t.x, t.y, t.fits) for t in p.turns] == [(1, 0, "full"), (2, 8, "cut_off"), (2, 4.8, "full")]
    acts = cap.plan_actions(p)
    # the cut-off leg is not driven, nor its cut-off turn; its other turn is driven to on its own
    assert [a.kind for a in acts] == ["go", "follow", "spin", "follow", "spin", "go", "follow", "home"]
    assert (acts[4].x, acts[4].y) == (2, 4.8)


def test_a_zone_added_after_a_plan_was_saved_shows_on_it_when_the_page_loads_it(tmp_path):
    ck, saved = started_cockpit(tmp_path)
    far = P.CaptureTurn(x=12.0, y=9.4, auto=False)  # the meeting room, beyond x = 10
    ck.save_capture_plan(saved.model_copy(update={"turns": [*saved.turns, far]}))
    assert all(t.fits != "cut_off" for t in ck.capture_plans_now()[0].turns)
    ck.zone_store.save(ck.map_id, [P.Zone(id="wall", x1=9.8, y1=-0.5, x2=10.2, y2=11.5)])  # cuts the east off
    now = ck.capture_plans_now()[0]
    assert [t.fits for t in now.turns if t.x > 10] == ["cut_off"]
    assert all(t.fits != "cut_off" for t in now.turns if t.x < 9)
    assert all(t.fits != "cut_off" for t in ck.capture_plans.plan("office").turns)  # as saved
