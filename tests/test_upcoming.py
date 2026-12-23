"""What the robot does next by itself (upcoming.py)."""
from datetime import datetime
from types import SimpleNamespace

from amr_cockpit import protocol as P
from amr_cockpit.upcoming import next_hours, upcoming

WED = datetime(2026, 12, 23, 11, 0)
HOURS = P.WorkHours()


def cockpit(sentry=None, once=None, **items):
    jobs = [SimpleNamespace(name=k, items=lambda v=v: v) for k, v in items.items()]
    return SimpleNamespace(scheduler=SimpleNamespace(jobs=jobs), sentry=SimpleNamespace(planned=lambda: once),
                           patrol_settings=SimpleNamespace(sentry=lambda: sentry or P.SentrySettings(), hours=lambda: HOURS))


def thing(name, **schedule):
    return SimpleNamespace(id=name, name=name, schedule=P.CaptureSchedule(enabled=True, **schedule))


def test_each_thing_once_at_its_next_time_the_soonest_first():
    ck = cockpit(sentry=P.SentrySettings(scheduled=True), once=P.SentryOnce(at=WED.timestamp() + 60, until=WED.timestamp() + 600),
                 patrol=[thing("rounds", times=["06:00", "21:00"])],
                 order=[thing("printer", times=["09:00"]), thing("gone", once=["2026-12-01T09:00"])])
    got = [(i.kind, i.name, datetime.fromtimestamp(i.at)) for i in upcoming(ck, WED)]
    assert got == [("sentry", "", datetime(2026, 12, 23, 11, 1)), ("patrol", "rounds", datetime(2026, 12, 23, 21)),
                   ("sentry", "", datetime(2026, 12, 23, 22)), ("order", "printer", datetime(2026, 12, 24, 9))]
    assert upcoming(cockpit(), WED) == []  # the sentry's schedule is off


def test_the_sentrys_next_hours_begin_at_its_start_or_with_a_day_off():
    s = P.SentrySettings(scheduled=True, start="01:00", end="05:00")
    assert next_hours(s, HOURS, WED) == datetime(2026, 12, 24, 1)
    friday = datetime(2026, 12, 25, 11, 0)
    assert next_hours(s, HOURS, friday) == datetime(2026, 12, 26, 0)  # Saturday: all day
    assert next_hours(P.SentrySettings(scheduled=True), HOURS, datetime(2026, 12, 25, 23)) == datetime(2026, 12, 28, 22)  # on through the weekend
