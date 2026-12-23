"""What the robot does next by itself, for the home screen: patrols, capture plans and timed standing orders from the
scheduler, and the sentry's next stretch."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from . import protocol as P
from .scheduler import slots_between
from .sentry import hours_end, in_hours

if TYPE_CHECKING:
    from .server import Cockpit

AHEAD = timedelta(days=8)  # a weekly time is always within it
KEEP = 20


def next_hours(s: P.SentrySettings, h: P.WorkHours, now: datetime) -> datetime | None:
    """When the sentry's hours next begin: at its start, or at the midnight a day off begins."""
    hour, minute = (int(x) for x in s.start.split(":"))
    for d in range(AHEAD.days + 1):
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=d)
        for at in (day, day.replace(hour=hour, minute=minute)):
            t = at.timestamp()
            if at > now and in_hours(t, s, h) and not in_hours(t - 60, s, h):
                return at
    return None


def upcoming(ck: Cockpit, now: datetime | None = None) -> list[P.UpcomingItem]:
    """Each thing once, at its next time, the soonest first."""
    now = now or datetime.now()
    out = []
    for jobs in ck.scheduler.jobs:
        for item in jobs.items():
            if slots := slots_between(item.schedule, now, now + AHEAD):
                out.append(P.UpcomingItem(kind=jobs.name, id=item.id, name=item.name, at=slots[0].timestamp()))
    if (once := ck.sentry.planned()) is not None and once.at > now.timestamp():
        out.append(P.UpcomingItem(kind="sentry", at=once.at, until=once.until))
    s, h = ck.patrol_settings.sentry(), ck.patrol_settings.hours()
    if s.scheduled and (at := next_hours(s, h, now)) is not None:
        out.append(P.UpcomingItem(kind="sentry", at=at.timestamp(), until=hours_end(at.timestamp(), s, h)))
    return sorted(out, key=lambda i: i.at)[:KEEP]
