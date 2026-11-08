"""Scheduled patrols: when they start, what makes them wait, and the record each time leaves."""
from datetime import datetime, timedelta

from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.patrol import PatrolStore
from amr_cockpit.protocol import PatrolRoute, PatrolSchedule, PatrolStop
from amr_cockpit.scheduler import Scheduler, slots_between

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
    s = Scheduler(store, routes=lambda: [store.route(r.id).model_copy(update={"validated": r.validated})],
                  start=lambda rid: started.append(rid) or CommandResult(ok=True), blocker=lambda: why["now"],
                  state_path=tmp_path / "patrol" / "schedule.json", now=clock)
    return s, store, started, why, clock


def records(store):
    return [(r.outcome, r.reason.code if r.reason else None) for r in store.runs()]


def test_slots_follow_days_and_skipped_dates():
    r = route(times=["09:30", "22:00"], skip=["2026-11-16"])
    got = slots_between(r, datetime(2026, 11, 13, 10, 0), datetime(2026, 11, 17, 23, 0))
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
    later = Scheduler(store, routes=lambda: [store.route("night").model_copy(update={"validated": True})],
                      start=lambda rid: started.append(rid) or CommandResult(ok=True), blocker=lambda: None,
                      state_path=tmp_path / "patrol" / "schedule.json", now=lambda: FRI + timedelta(hours=1))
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
