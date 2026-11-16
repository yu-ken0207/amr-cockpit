"""Scheduled patrols: when they start, what makes them wait, and the record each time leaves."""
from datetime import datetime, timedelta

from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.patrol import PatrolStore
from amr_cockpit.protocol import PatrolRoute, PatrolSchedule, PatrolStop
from amr_cockpit.scheduler import Scheduler, patrol_jobs, slots_between

FRI = datetime(2026, 11, 13, 21, 59, 30)  # a Friday


def route(**schedule) -> PatrolRoute:
    sch = {"enabled": True, "times": ["22:00"], "days": [0, 1, 2, 3, 4], "skip": [], **schedule}
    return PatrolRoute(id="night", name="Night", map_id="m", validated=True, schedule=PatrolSchedule(**sch),
                       stops=[PatrolStop(id="a", name="A", x=1.0, y=2.0)])


class Clock:
    def __init__(self, at: datetime):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def go(self, **kw) -> None:
        self.at += timedelta(**kw)


def make(tmp_path, r, at=FRI, blocker=None):
    store = PatrolStore(tmp_path)
    store.save_route(r)
    started, why = [], {"now": blocker}
    clock = Clock(at)
    jobs = patrol_jobs(store, routes=lambda: [store.route(r.id).model_copy(update={"validated": r.validated})],
                       start=lambda rid: started.append(rid) or CommandResult(ok=True), blocker=lambda: why["now"],
                       now=clock)
    s = Scheduler(tmp_path / "patrol" / "schedule.json", [jobs], now=clock)
    return s, store, started, why, clock


def records(store):
    return [(r.outcome, r.reason.code if r.reason else None) for r in store.runs()]


def test_slots_follow_days_and_skipped_dates():
    r = route(times=["09:30", "22:00"], skip=["2026-11-16"])
    got = slots_between(r.schedule, datetime(2026, 11, 13, 10, 0), datetime(2026, 11, 17, 23, 0))
    assert got == [datetime(2026, 11, 13, 22, 0), datetime(2026, 11, 17, 9, 30), datetime(2026, 11, 17, 22, 0)]


def test_starts_at_its_time_once(tmp_path):
    s, store, started, _, clock = make(tmp_path, route())
    s.tick()
    assert started == []  # 21:59:30
    clock.go(seconds=40)
    s.tick()
    s.tick()
    assert started == ["night"]


def test_waits_for_a_driver_then_skips_with_the_reason(tmp_path):
    s, store, started, why, clock = make(tmp_path, route(), blocker=("someone_driving", False))
    clock.go(seconds=40)
    s.tick()
    assert started == [] and s.waiting()[0].reason == "someone_driving"
    clock.go(minutes=4)
    s.tick()
    assert records(store) == []  # still waiting
    clock.go(minutes=2)
    s.tick()
    assert started == [] and records(store) == [("skipped", "someone_driving")] and s.waiting() == []


def test_waits_up_to_half_an_hour_for_charging(tmp_path):
    s, store, started, why, clock = make(tmp_path, route(), blocker=("battery_low", True))
    clock.go(seconds=40)
    s.tick()
    clock.go(minutes=20)
    s.tick()
    assert started == [] and records(store) == []
    why["now"] = None  # charged
    clock.go(seconds=10)
    s.tick()
    assert started == ["night"]


def test_times_that_passed_while_the_server_was_down_are_missed_not_run(tmp_path):
    s, store, started, _, clock = make(tmp_path, route())
    s.tick()  # alive at 21:59:30
    jobs = patrol_jobs(store, routes=lambda: [store.route("night").model_copy(update={"validated": True})],
                       start=lambda rid: started.append(rid) or CommandResult(ok=True), blocker=lambda: None,
                       now=lambda: FRI + timedelta(hours=1))
    later = Scheduler(tmp_path / "patrol" / "schedule.json", [jobs], now=lambda: FRI + timedelta(hours=1))
    later.tick()  # back at 22:59:30
    assert started == [] and records(store) == [("missed", "server_down")]
    later.tick()
    assert len(records(store)) == 1


def test_a_change_since_the_trial_switches_the_schedule_off(tmp_path):
    r = route().model_copy(update={"validated": False})
    s, store, started, _, clock = make(tmp_path, r)
    clock.go(seconds=40)
    s.tick()
    assert started == [] and not store.route("night").schedule.enabled
    assert records(store) == [("skipped", "trial_needed")]


def capture_plan(**schedule):
    from amr_cockpit.protocol import CaptureArea, CapturePlan, CaptureSchedule
    sch = {"enabled": True, **schedule}
    return CapturePlan(id="office", name="Office", map_id="m", area=CaptureArea(x1=0, y1=0, x2=5, y2=5),
                       schedule=CaptureSchedule(**sch))


def test_a_capture_plan_starts_once_at_its_date_and_time(tmp_path):
    from amr_cockpit.scheduler import Jobs
    plan = capture_plan(once=["2026-11-13T22:00"], times=[])
    started, skipped = [], []
    jobs = Jobs("capture", items=lambda: [plan], start=lambda pid: started.append(pid) or CommandResult(ok=True),
                blocker=lambda pid: None, record=lambda *a: skipped.append(a))
    clock = Clock(FRI)
    s = Scheduler(tmp_path / "schedule.json", [jobs], now=clock)
    s.tick()
    clock.go(seconds=40)
    s.tick()
    clock.go(days=1)
    s.tick()
    assert started == ["office"] and skipped == []
    assert "capture:office" in s.done  # its own key beside the patrols'


def test_a_capture_plan_waits_long_for_a_patrol_still_out_then_says_why(tmp_path):
    from amr_cockpit.scheduler import Jobs
    plan = capture_plan(times=["22:00"])
    why = {"now": ("patrol_running", True)}
    started, skipped = [], []
    jobs = Jobs("capture", items=lambda: [plan], start=lambda pid: started.append(pid) or CommandResult(ok=True),
                blocker=lambda pid: why["now"], record=lambda item, slot, outcome, code: skipped.append((outcome, code)))
    clock = Clock(FRI)
    s = Scheduler(tmp_path / "schedule.json", [jobs], now=clock)
    clock.go(seconds=40)
    s.tick()
    clock.go(minutes=20)
    s.tick()
    assert started == [] and skipped == []  # still waiting: a patrol is waited for as long as charging
    why["now"] = ("not_docked", False)
    clock.go(minutes=11)
    s.tick()
    assert skipped == [("skipped", "not_docked")] and started == []


def test_a_patrol_that_could_not_set_off_is_told_but_a_switched_off_schedule_is_not(tmp_path):
    store = PatrolStore(tmp_path)
    r = route()
    store.save_route(r)
    told, clock = [], Clock(FRI)
    jobs = patrol_jobs(store, routes=lambda: [store.route("night").model_copy(update={"validated": True})],
                       start=lambda rid: CommandResult(ok=True), blocker=lambda: ("robot_unreachable", False),
                       now=clock, told=lambda route, slot, code: told.append((route.id, slot, code)))
    s = Scheduler(tmp_path / "patrol" / "schedule.json", [jobs], now=clock)
    clock.go(seconds=40)
    s.tick()
    clock.go(minutes=6)
    s.tick()
    assert records(store) == [("skipped", "robot_unreachable")]
    assert told == [("night", datetime(2026, 11, 13, 22, 0), "robot_unreachable")]
