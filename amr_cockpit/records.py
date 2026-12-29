"""What the cockpit's records say, in words, for the assistant to answer from (docs/assistant.md, Asking the records).

Read only: nothing here moves the robot or changes a record. The counting is done here, with the same code as the
reports (reports.py), so a model only puts it into a sentence: asked which stop was missed most, it is given the
list in order and never adds anything up itself.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from . import protocol as P
from . import reports

if TYPE_CHECKING:
    from .server import Cockpit

MAX_LINES = 12  # of one kind of thing: the rest are counted
MAX_CHARS = 3000


def days_of(step: P.AssistantStep, today: date) -> tuple[date, date]:
    """The first and last day asked about. "last_night" is the night that began yesterday."""
    if step.date:
        try:
            d = date.fromisoformat(step.date)
        except ValueError:  # the pattern fits, the calendar does not
            d = today
        return d, d
    monday = today - timedelta(days=today.weekday())
    yesterday = today - timedelta(days=1)
    return {"today": (today, today), "yesterday": (yesterday, yesterday), "last_night": (yesterday, yesterday),
            "this_week": (monday, today), "last_week": (monday - timedelta(days=7), monday - timedelta(days=1)),
            "last_7_days": (today - timedelta(days=6), today), "last_30_days": (today - timedelta(days=29), today),
            }[step.span or "last_7_days"]


def read(ck: Cockpit, step: P.AssistantStep, lang: str, now: datetime | None = None) -> str:
    """What the records say about `step.about` over its days."""
    first, last = days_of(step, (now or datetime.now()).date())
    src = ck.report_sources(datetime.combine(first, datetime.min.time()).timestamp())
    src.lang = lang
    t, where = reports.text(lang), ck.report_where(ck.map_id)
    span = first.isoformat() if first == last else f"{first.isoformat()} to {last.isoformat()}"
    if step.about == "sentry":
        lines = _sentry(src, first, last, step.span == "last_night" or first == last, where, t)
    elif step.about == "tasks":
        lines = _tasks(ck, first, last)
    elif step.about in ("finds", "deliveries"):
        lines = _jobs(ck, step.about, first, last)
    else:
        if step.span == "last_night":  # the patrol at six this morning was last night's too
            last += timedelta(days=1)
            span = f"{first.isoformat()} to {last.isoformat()}"
        p = reports.period(src, first, last, where)
        lines = {"patrols": _patrols, "health": _health, "incidents": _incidents}[step.about or "patrols"](p, t)
    # A page counting the last 7 days and an answer counting since Monday are both right, once it says so.
    head = f"Records, {step.about}, {span}" + (" (say in the answer that it counts these days):" if first != last else ":")
    return "\n".join([head, *lines])[:MAX_CHARS]


def _some(lines: list[str]) -> list[str]:
    return lines if len(lines) <= MAX_LINES else [*lines[:MAX_LINES], f"... and {len(lines) - MAX_LINES} more"]


def _at(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%m-%d %H:%M")


def _sentry(src, first: date, last: date, one: bool, where, t: dict) -> list[str]:
    if one:
        nights = [reports.night(src, first)]
    else:
        nights = [reports.night(src, first + timedelta(days=i)) for i in range((last - first).days + 1)]
    walked = [n for n in nights if n.sessions]
    if not walked:
        return ["The sentry did not run then: there is no record of what happened."]
    out = [f"Nights it ran: {len(walked)} of {len(nights)}; walks {sum(n.walks for n in walked)}, "
           f"{sum(n.walking_s for n in walked) / 3600:.1f} h of walking."]
    if one:
        n = walked[0]
        out.append(f"From {_at(n.sessions[0].started)} to " + (_at(n.sessions[-1].ended) if n.sessions[-1].ended else "now, still on")
                   + f"; points seen {n.seen} of {n.points}.")
    events = [(s, e) for n in walked for s, e in n.events]
    counts = Counter(t["kind"][e.kind] for _, e in events)
    out.append("Events: " + (", ".join(f"{k} {c}" for k, c in counts.most_common()) if events else "none. Nothing was found."))
    incidents = [i for n in walked for i in n.incidents]
    lines = []
    for s, e in events:
        x, y = (e.x, e.y) if e.x is not None else (e.from_x, e.from_y)
        lines.append(f"- {_at(e.at)} {t['kind'][e.kind]}, {where(x, y)}" + (f", seen: {e.note}" if e.note else "")
                     + f"; {reports.event_verdict(s, e, incidents, t)}")
    out += _some(lines)
    missed = Counter(where(x, y) for n in walked for x, y in n.unreached)
    if missed:
        out.append("Could not get to: " + ", ".join(f"{w} ({c})" for w, c in missed.most_common(MAX_LINES)))
    failed = sum(len(n.home_failed) for n in walked)
    if failed:
        out.append(f"Did not get back onto its dock at the first try: {failed} times.")
    return out


def _patrols(p: reports.Period, t: dict) -> list[str]:
    runs = sorted(p.scheduled + p.manual, key=lambda r: r.started)
    if not runs:
        return ["No patrol ran or was due then."]
    out = [f"Scheduled: {len(p.scheduled)}, of which run to the end {p.done}; started by hand: {len(p.manual)}."]
    ran = [r for r in runs if r.outcome in ("completed", "incomplete", "aborted")]
    stops = [(r, s) for r in ran for s in r.stops]
    reached = sum(s.state == "reached" for _, s in stops)
    if stops:
        out.append(f"Stops reached: {reached} of {len(stops)}.")
    missed: dict[str, list] = {}
    for r, s in stops:
        if s.state != "reached":
            missed.setdefault(s.name, []).append((r, s))
    if missed:
        out.append("Stops not reached, most often first:")
        total = Counter(s.name for _, s in stops)
        out += _some([f"- {name}: {len(got)} of {total[name]} times, last {_at(got[-1][0].started)}" + _reasons(got)
                      for name, got in sorted(missed.items(), key=lambda kv: -len(kv[1]))])
    elif stops:
        out.append("Every stop was reached every time.")
    not_run = [r for r in runs if r.outcome in ("skipped", "missed", "aborted")]
    if not_run:
        out.append("Not run or broken off:")
        out += _some([f"- {_at(r.started)} {r.name}: {t['patrol_out'].get(r.outcome, r.outcome)}"
                      + (f" ({r.reason.code.replace('_', ' ')})" if r.reason else "") for r in not_run])
    bad = [(r, a) for r in ran for a in r.annotations if a.verdict == "abnormal"]
    if bad:
        out.append("Judged abnormal by the AI (how many places changed is another number, with the latest runs):")
        out += _some([f"- {_at(a.at)} {r.name}: {next((s.name for s in r.stops if s.id == a.target), a.kind)}, {a.note}"
                      for r, a in bad])
    if ran:  # the numbers of the page: asked for them without, it made some up from the stops (2026-12-29: 80% for 85%, 2 changes for 19)
        out.append("The latest runs, latest first:")
        out += [_run(r) for r in ran[:-6:-1]]
    return out


def _run(r) -> str:
    c = r.coverage
    return (f"- {_at(r.started)} {r.name}: {sum(s.state == 'reached' for s in r.stops)} of {len(r.stops)} stops, "
            + (f"floor seen (coverage) {round(100 * c.covered / c.target)}%, " if c is not None and c.target else "floor seen not recorded, ")
            + (f"{sum(not c.normal for c in r.changes)} places changed since earlier runs, most of them everyday, " if r.compared else "not compared with earlier runs, ")
            + f"{sum(f.stage == "finding" and not f.normal for f in r.findings)} things met on the way" + (f", {round(r.distance)} m" if r.distance else ""))


REASON = {"goal_after_hours": "it is in an area the robot keeps out of after hours, so it was left out on purpose",
          "goal_in_zone": "it is in an area the robot is to keep out of", "no_route": "no way there was found",
          "route_stuck": "the way was blocked", "route_blocked": "the way was blocked", "place_missing": "the place is no longer saved"}


def _reasons(got: list) -> str:
    codes = Counter(REASON.get(s.reason.code, s.reason.code.replace("_", " ")) for _, s in got if s.reason)
    return "; why: " + ", ".join(f"{c} ({n} times)" for c, n in codes.most_common(3)) if codes else ""


def _health(p: reports.Period, t: dict) -> list[str]:
    a = p.avail
    if not a.samples:
        return ["No health record for then."]
    out = [f"Available {reports.pct(a.share)} of the time (reachable and without an error; its daily restart left out).",
           f"Lowest battery: {a.battery_min}%." if a.battery_min is not None else "Battery not recorded."]
    if p.errors:
        out.append("Robot errors, most often first:")
        out += _some([f"- {e.code}: {e.times} times, last {_at(e.last)}"
                      + (f", {e.texts.get('ja') or next(iter(e.texts.values()))}" if e.texts else "") for e in p.errors])
    else:
        out.append("No robot errors.")
    return out


def _incidents(p: reports.Period, t: dict) -> list[str]:
    if not p.incidents:
        return ["No incidents."]
    st = reports.incident_stats(p.incidents)
    out = [f"Incidents: {st.n}, closed {st.closed} (real {st.real}, false alarm {st.false_alarm}, fixed thing {st.fixed}), "
           f"still open {st.n - st.closed}; nobody took it in time: {st.late}."]
    return out + _some([f"- {_at(i.at)} {i.title}" + (f", {i.where}" if i.where else "") + f": "
                        + (t["outcome"][i.outcome or "open"] if i.state == "closed" else
                           f"taken by {i.taken_by}" if i.state == "taken" else t["outcome"]["open"])
                        + (f" ({i.note})" if i.note else "") for i in reversed(p.incidents)])


WHY = {"stuck": "the way was blocked", "unreachable": "it could not get there", "cancelled": "a person stopped it", "interrupted": "a person stopped it",
       "taken_over": "a person drove by hand", "estop": "the emergency stop was pressed", "skipped": "the task was over before", "unsure": "it could not tell",
       "too_dark": "it was too dark", "stopped": "stopped"}


def _why(code: str) -> str:
    return WHY.get(code, code.replace("_", " "))


def _tasks(ck: Cockpit, first: date, last: date) -> list[str]:
    """What the assistant was asked to do and what came of it; not the task that asks."""
    got, now = [], ck.assistant.live.task if ck.assistant.live is not None else ""
    for cid in ck.assistant.chats.ids():
        said = ""
        for t in c.turns if (c := ck.assistant.chats.get(cid)) is not None else ():
            if t.who == "person":
                said = t.text
            card = t.plan
            if card is None or card.state in ("proposed", "running") or card.task == now or card.why == "not_started" \
                    or not first <= datetime.fromtimestamp(t.at).date() <= last or all(s.do in ("records", "status") for s in card.steps):
                continue
            left = [f"{s.do.replace('_', ' ')} {s.name or s.place or s.what or s.question or ''}".strip()[:60] + f" ({_why(s.reason or s.status)})" for i, s in enumerate(card.steps) if s.status in ("failed", "stopped", "skipped", "unsure")
                    and not any(x.status == "ok" and (x.do, x.place, x.question) == (s.do, s.place, s.question) for x in card.steps[i + 1:])]  # a later try did it
            got.append((t.at, f"- {_at(t.at)} asked: {said[:80]}: {'done' if card.state == 'done' else f'{card.state} before its end'}"
                        + (f" ({_why(card.why)})" if card.why else "") + (f"; not done: {', '.join(left[:4])}" if left else "")))
    return [f"{len(got)}, latest first:", *_some([line for _, line in sorted(got, reverse=True)])] if got else ["None then."]


def _jobs(ck: Cockpit, about: str, first: date, last: date) -> list[str]:
    store = ck.find_store if about == "finds" else ck.delivery_store
    runs = [r for r in store.runs(100) if first <= datetime.fromtimestamp(r.started).date() <= last]
    if not runs:
        return ["None then."]
    if about == "finds":
        lines = [f"- {_at(r.started)} looked for {r.request.what}: {r.outcome}"
                 + "".join(f"; {h.note}, near {ck.assistant.do.nearest(h.from_x, h.from_y)}" for h in r.found[:3]) for r in runs]
    else:
        lines = [f"- {_at(r.started)} {r.shelf_name} to {r.to_name}: {r.outcome.replace('_', ' ')}"
                 + (f" ({_at(r.received)})" if r.received else "") for r in runs]
    return [f"{len(runs)}, latest first:", *_some(lines)]
