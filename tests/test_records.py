"""What the records say, for the assistant to answer from (records.py): counted here, in order, never by a model."""
from datetime import date, datetime
from types import SimpleNamespace

from amr_cockpit import protocol as P
from amr_cockpit import records, reports
from tests.test_reports import at, run, sources, walk

NOW = datetime(2026, 3, 5, 9, 0)  # a Thursday


class Desk:
    """A cockpit with records only."""
    map_id = None

    def __init__(self, sessions=(), runs=(), rows=()):
        self.src = sources(sessions, runs, rows)
        self.find_store = SimpleNamespace(runs=lambda n: [])
        self.delivery_store = SimpleNamespace(runs=lambda n: [P.DeliveryRun(
            id="20260304-100000", request=P.DeliveryRequest(shelf="S", to="desk"), shelf_name="Snacks", to_name="Desk",
            started=at(4, "10:00"), received=at(4, "10:05"), outcome="received")])

    def report_sources(self, since):
        return self.src

    def report_where(self, map_id):
        return reports.Where([("the door", 1.0, 0.0)], reports.text("en"))


def read(ck, about, lang="en", **kw):
    return records.read(ck, P.AssistantStep(do="records", about=about, **kw), lang, NOW)


def test_the_days_asked_about():
    today = NOW.date()
    of = lambda **kw: records.days_of(P.AssistantStep(do="records", about="patrols", **kw), today)  # noqa: E731
    assert of(span="last_night") == of(span="yesterday") == (date(2026, 3, 4), date(2026, 3, 4))
    assert of(span="this_week") == (date(2026, 3, 2), today) and of(span="last_week") == (date(2026, 2, 23), date(2026, 3, 1))
    assert of(span="last_7_days") == of() == (date(2026, 2, 27), today)
    assert of(date="2026-03-01") == (date(2026, 3, 1), date(2026, 3, 1)) and of(date="2026-02-31") == (today, today)


def test_last_nights_sentry_what_it_saw_and_when_it_did_not_run():
    s = P.SentrySession(id="a", trigger="schedule", started=at(4, "22:00"), until=at(5, "06:00"), ended=at(5, "06:00"),
                        outcome="done", points=10, seen=9, walks=[walk("22:10", "22:25", day=4)], unreachable=[(1.0, 0.0)],
                        events=[P.SentryEvent(id="e1", kind="person", at=at(4, "23:10"), x=1.0, y=0.0, from_x=0, from_y=0,
                                              heading=0, note="someone at the door")])
    said = read(Desk([s]), "sentry", span="last_night")
    assert "03-04 23:10 somebody there" in said.lower() or "03-04 23:10" in said
    assert "someone at the door" in said and "the door" in said and "points seen 9 of 10" in said
    quiet = read(Desk([s.model_copy(update={"events": []})]), "sentry", span="last_night")
    assert "Nothing was found" in quiet
    assert "did not run" in read(Desk(), "sentry", span="last_night")  # not the same as nothing found


def test_the_stop_missed_most_comes_first_with_how_often():
    runs = [run("1", 2, "completed"), run("2", 3, "incomplete", reached=1), run("3", 4, "missed", stops=0),
            run("4", 4, "aborted", reached=0), run("5", 5, "completed")]
    lines = read(Desk(runs=runs), "patrols", span="this_week").splitlines()
    k = lines.index("Stops not reached, most often first:")
    assert lines[k + 1].startswith("- 會議室: 2 of 4 times, last 03-04 06:00") and lines[k + 2].startswith("- 印表機區: 1 of 4")
    assert "Stops reached: 5 of 8." in lines
    assert "every time" in read(Desk(runs=runs[:1]), "patrols", span="this_week")
    assert "No patrol" in read(Desk(), "patrols", span="this_week")
    assert "03-05 06:00" not in read(Desk(runs=runs), "patrols", span="yesterday")


def test_health_incidents_and_jobs():
    rows = [{"t": at(4, "10:00"), "up": True, "battery": 55, "errors": []}, {"t": at(4, "10:01"), "up": False, "battery": None}]
    said = read(Desk(rows=rows), "health", span="yesterday")
    assert "50.0%" in said and "Lowest battery: 55%" in said and "No robot errors" in said
    assert "No incidents" in read(Desk(), "incidents", span="today")
    assert "Snacks to Desk: received" in read(Desk(), "deliveries", span="this_week")
    assert "None then" in read(Desk(), "finds", span="this_week")
