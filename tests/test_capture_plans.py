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
    path = [[(0.5, 1.0), (9.5, 1.0)]]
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


def test_a_plan_with_the_simulated_robot(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while ck.map is None and time.time() < deadline:
        time.sleep(0.1)
    area = P.CaptureArea(x1=3.0, y1=0.5, x2=7.5, y2=6.0, lane_every_m=3.0, single_every_m=3.0)  # not the dock
    lay = ck.capture_layout(area)
    assert isinstance(lay, P.CaptureLayout) and lay.path and len(lay.turns) >= 3
    turns = [t.model_copy(update={"rounds": 1}) for t in lay.turns[:3]]
    saved = ck.save_capture_plan(P.CapturePlan(id="office", name="Office", map_id="mock-office", area=area,
                                               path=lay.path, turns=turns,
                                               settings=P.CaptureSettings(spin_speed=0.8)))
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
    inside = cp.in_area(area)
    assert all(inside(f["x"], f["y"]) for f in track["frames"])  # nothing kept outside the area...
    assert run.quality and all(inside(x, y) for x, y in run.quality.respins)  # ...nor judged or re-shot there
    assert not ck.start_capture(None, plan_id="nope").ok


def started_cockpit(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while ck.map is None and time.time() < deadline:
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
    monkeypatch.setattr(ck.alerts.discord, "post", lambda content, embed=None, image=None: posted.append(embed))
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
