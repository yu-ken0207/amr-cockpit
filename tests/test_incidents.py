"""Incidents (incidents.py, docs/incidents.md): which alerts open one, taking and closing, the reminders and the other
channel while nobody has taken one, the sentry guarding it, and who may do what."""
import time

from fastapi.testclient import TestClient

from amr_cockpit import incidents as I
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.alerts import Alerts
from amr_cockpit.config import Config
from amr_cockpit.patrol_settings import PatrolSettingsStore
from amr_cockpit.server import Cockpit, create_app

PW = "correct horse"
LINK = "https://cockpit.example"


class Channels:
    def __init__(self):
        self.sent, self.to = [], []

    def post(self, mention, message, image=None):
        self.sent.append((mention, message))

    def post_to(self, kind, mention, message, image=None):
        self.to.append((kind, mention, message))
        return True

    def ready(self):
        return True


def settings(tmp_path, **incidents) -> PatrolSettingsStore:
    st = PatrolSettingsStore(tmp_path)
    st.update(P.PatrolSettingsUpdate(events=st.events(), messages=P.MessageSettings(language="zh-TW", link=LINK),
                                     incidents=P.IncidentSettings(**incidents)))
    return st


def test_only_the_kinds_set_open_an_incident_and_the_same_thing_is_one_incident(tmp_path):
    ch = Channels()
    desk = I.Desk(I.IncidentStore(tmp_path), settings(tmp_path), ch)
    assert desk.open("after_hours", "sentry", "s1", "e1", "哨兵：有人") is None  # not one by default
    a = desk.open("person_down", "sentry", "s1", "e1", "哨兵：有人倒地", "會議室旁")
    assert a is not None and desk.open("person_down", "sentry", "s1", "e1", "again").id == a.id
    assert desk.live() == P.IncidentsLive(open=1, waiting=1, rev=desk.rev)
    assert desk.message(a, {"title": "x"}) == {"title": "x", "url": f"{LINK}/?incident={a.id}"}
    assert I.IncidentStore(tmp_path).get(a.id) == a  # kept on disk


def test_taking_and_closing_tell_the_others_and_closing_says_what_it_was(tmp_path):
    ch = Channels()
    desk = I.Desk(I.IncidentStore(tmp_path), settings(tmp_path), ch)
    a = desk.open("smoke_fire", "patrol", "r1", "stop1", "冒煙或火光")
    taken = desk.take(a.id, "王小明")
    assert taken.state == "taken" and taken.taken_by == "王小明"
    assert ch.sent[-1] == (False, ch.sent[-1][1]) and ch.sent[-1][1]["title"] == "冒煙或火光：王小明已接手處理"
    assert desk.take(a.id, "someone else").taken_by == "王小明"  # once
    done = desk.resolve(a.id, "", "real", " 關掉了咖啡機 ")
    assert done.state == "closed" and done.outcome == "real" and done.note == "關掉了咖啡機"
    assert ch.sent[-1][1]["title"] == "冒煙或火光：有人已結案，屬實" and "關掉了咖啡機" in ch.sent[-1][1]["description"]
    assert desk.resolve(a.id, "x", "false_alarm") is None and desk.take(a.id, "x") is None
    b = desk.open("smoke_fire", "patrol", "r1", "stop1", "冒煙或火光")  # the same thing after it was closed: a new one
    assert b.id != a.id
    closed = desk.resolve(b.id, "ann", "false_alarm")
    assert closed.taken_by == "ann" and closed.taken_at == closed.closed_at  # closed without taking: taken then


def test_nobody_taking_it_is_told_again_then_once_to_the_other_channel(tmp_path):
    ch = Channels()
    desk = I.Desk(I.IncidentStore(tmp_path), settings(tmp_path, remind_min=5, reminders=2, escalate_to="line"), ch)
    a = desk.open("person_down", "sentry", "s1", "e1", "哨兵：有人倒地", "會議室旁", at=1000.0)
    desk.tick(1000 + 4 * 60)
    assert ch.sent == []
    desk.tick(1000 + 5 * 60)
    assert len(ch.sent) == 1 and ch.sent[0][0] is True and ch.sent[0][1]["title"] == "哨兵：有人倒地，會議室旁：已 5 分鐘無人接手（第 1 次提醒，共 2 次）"
    desk.tick(1000 + 6 * 60)  # five minutes from the last one
    assert len(ch.sent) == 1
    desk.tick(1000 + 10 * 60)
    assert len(ch.sent) == 2 and ch.to == []
    desk.tick(1000 + 15 * 60)
    assert ch.to and ch.to[0][0] == "line" and ch.to[0][1] is True and "已通知 3 次" in ch.to[0][2]["title"]
    desk.tick(1000 + 60 * 60)
    assert len(ch.sent) == 2 and len(ch.to) == 1
    inc = desk.store.get(a.id)
    assert inc.reminders == 2 and inc.escalated and [s.what for s in inc.steps] == ["reminded", "reminded", "escalated"]


def test_a_taken_incident_is_not_reminded(tmp_path):
    ch = Channels()
    desk = I.Desk(I.IncidentStore(tmp_path), settings(tmp_path), ch)
    a = desk.open("person_down", "sentry", "s1", "e1", "x", at=1000.0)
    desk.take(a.id, "ann")
    n = len(ch.sent)
    desk.tick(1000 + 3600)
    assert len(ch.sent) == n


def test_a_sentry_alert_of_an_incident_kind_links_the_incident(tmp_path):
    ch = Channels()
    st = settings(tmp_path)
    alerts = Alerts(st, ch, lambda *a: None)
    alerts.desk = I.Desk(I.IncidentStore(tmp_path), st, ch)
    s = P.SentrySession(id="s1", trigger="schedule", started=time.time(), until=time.time() + 3600)
    down = P.SentryEvent(id="e1", kind="person_down", at=time.time(), x=1.0, y=2.0, from_x=0.0, from_y=0.0, heading=0.0,
                         photo="e1.jpg")
    assert alerts.sentry_event(s, down, None)
    inc = alerts.desk.store.all()[0]
    assert ch.sent[-1][1]["url"] == f"{LINK}/?incident={inc.id}"
    assert inc.kind == "person_down" and inc.photo == "/api/sentry/sessions/s1/photos/e1.jpg"
    there = P.SentryEvent(id="e2", kind="person", at=time.time(), from_x=0.0, from_y=0.0, heading=0.0)
    alerts.sentry_event(s, there, None)  # somebody there: not an incident by default
    assert len(alerts.desk.store.all()) == 1 and ch.sent[-1][1]["url"].endswith("?sentry=s1&event=e2")


def test_without_a_channel_an_incident_is_kept_all_the_same(tmp_path):
    ch = Channels()
    ch.ready = lambda: False
    st = settings(tmp_path)
    alerts = Alerts(st, ch, lambda *a: None)
    alerts.desk = I.Desk(I.IncidentStore(tmp_path), st, ch)
    s = P.SentrySession(id="s1", trigger="schedule", started=time.time(), until=time.time() + 3600)
    down = P.SentryEvent(id="e1", kind="person_down", at=time.time(), from_x=0.0, from_y=0.0, heading=0.0)
    assert not alerts.sentry_event(s, down, None)  # nobody was told
    assert [i.kind for i in alerts.desk.store.all()] == ["person_down"]


def app_of(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    for role in ("viewer", "operator", "admin"):
        ck.accounts.add(role, role, PW)
    return ck, create_app(ck)


def signed_in(app, name):
    c = TestClient(app)
    assert c.post("/api/login", json={"name": name, "password": PW}).status_code == 200
    return c


def test_a_viewer_takes_and_closes_but_sending_the_robot_on_takes_an_operator(tmp_path):
    ck, app = app_of(tmp_path)
    try:
        ck.patrol_settings.update(P.PatrolSettingsUpdate(events=ck.patrol_settings.events(),
                                                         messages=P.MessageSettings(language="zh-TW")))
        a = ck.incidents.open("person_down", "sentry", "s1", "e1", "哨兵：有人倒地")
        viewer, operator = signed_in(app, "viewer"), signed_in(app, "operator")
        assert viewer.get("/api/incidents").json()[0]["id"] == a.id
        r = viewer.post(f"/api/incidents/{a.id}/take")
        assert r.status_code == 200 and r.json()["taken_by"] == "viewer"
        assert viewer.post(f"/api/incidents/{a.id}/close", json={"outcome": "real", "then": "home"}).status_code == 403
        r = operator.post(f"/api/incidents/{a.id}/close", json={"outcome": "real", "note": "叫了救護車", "then": "home"})
        assert r.status_code == 200 and r.json()["outcome"] == "real" and r.json()["closed_by"] == "operator"
        assert viewer.post(f"/api/incidents/{a.id}/close", json={"outcome": "real"}).status_code == 409
        assert viewer.post("/api/incidents/none/take").status_code == 404
        assert ck.incidents.live().open == 0
    finally:
        ck.close()


def test_closing_a_sentry_incident_as_a_fixed_thing_marks_it_and_marking_it_closes_the_incident(tmp_path):
    ck, app = app_of(tmp_path)
    try:
        ck.refresh_map()
        now = time.time()
        ev = P.SentryEvent(id="e1", kind="person", at=now, x=1.0, y=1.0, from_x=0.0, from_y=0.0, heading=0.0)
        ev2 = P.SentryEvent(id="e2", kind="person_down", at=now, x=3.0, y=1.0, from_x=0.0, from_y=0.0, heading=0.0)
        ck.sentry_store.save(P.SentrySession(id="20260302-220000", trigger="schedule", started=now, until=now + 60, map_id=ck.map_id,
                                             events=[ev, ev2]))
        ck.patrol_settings.update(P.PatrolSettingsUpdate(events=ck.patrol_settings.events(),
                                                         incidents=P.IncidentSettings(kinds=["after_hours", "person_down"])))
        viewer = signed_in(app, "viewer")
        a = ck.incidents.open("after_hours", "sentry", "20260302-220000", "e1", "哨兵：有人")
        assert viewer.post(f"/api/incidents/{a.id}/close", json={"outcome": "fixed_thing"}).status_code == 200
        assert ck.sentry_store.session("20260302-220000").events[0].standing
        b = ck.incidents.open("person_down", "sentry", "20260302-220000", "e2", "哨兵：有人倒地")
        assert signed_in(app, "operator").put("/api/sentry/sessions/20260302-220000/events/e2/standing").status_code == 200
        closed = ck.incidents.store.get(b.id)
        assert closed.state == "closed" and closed.outcome == "fixed_thing" and closed.closed_by == "operator"
    finally:
        ck.close()


def test_pressing_continue_while_the_sentry_guards_it_takes_the_incident(tmp_path):
    ck, _ = app_of(tmp_path)
    try:
        a = ck.incidents.open("person_down", "sentry", "s1", "e1", "哨兵：有人倒地")
        ev = P.SentryEvent(id="e1", kind="person_down", at=time.time(), from_x=0.0, from_y=0.0, heading=0.0)
        ck.sentry.live = P.SentryLive(session="s1", trigger="schedule", phase="guarding", until=time.time() + 60,
                                      points=1, seen=0, event=ev)
        ck.sentry.go_on = lambda how: True
        assert ck._sentry_control("sentry_continue") is None
        inc = ck.incidents.store.get(a.id)
        assert inc.state == "taken" and [s.what for s in inc.steps] == ["robot", "taken"] and inc.steps[0].note == "continue"
    finally:
        ck.close()


def test_the_reports_count_incidents_by_outcome_and_how_soon_somebody_took_them():
    from amr_cockpit import reports as R
    t = R.text("zh-TW")

    def inc(i, at, taken=None, closed=None, outcome=None, reminders=0):
        return P.Incident(id=f"i{i}", kind="person_down", source="sentry", ref="s1", target=f"e{i}", title="x", at=at,
                          state="closed" if closed else "taken" if taken else "open", taken_at=taken, closed_at=closed,
                          outcome=outcome, reminders=reminders)
    items = [inc(1, 0, 120, 600, "real"), inc(2, 0, 360, 360, "false_alarm", 1), inc(3, 0, 60, 300, "fixed_thing"),
             inc(4, 0, reminders=3)]
    st = R.incident_stats(items)
    assert (st.n, st.closed, st.real, st.false_alarm, st.fixed, st.late) == (4, 3, 1, 1, 1, 2)
    assert st.take_s == 180 and st.close_s == 420 and st.false_share == 2 / 3
    s = P.SentrySession(id="s1", trigger="schedule", started=0, until=1)
    e1 = P.SentryEvent(id="e1", kind="person_down", at=0, from_x=0, from_y=0, heading=0)
    e9 = P.SentryEvent(id="e9", kind="person", at=0, from_x=0, from_y=0, heading=0, standing=True)
    assert R.event_verdict(s, e1, items, t) == "屬實" and R.event_verdict(s, e9, items, t) == t["standing"]


def test_a_span_report_with_incidents_says_how_they_were_handled(tmp_path):
    import pytest
    pytest.importorskip("fpdf")
    ck, app = app_of(tmp_path)
    try:
        ck.patrol_settings.update(P.PatrolSettingsUpdate(events=ck.patrol_settings.events(),
                                                         messages=P.MessageSettings(language="zh-TW")))
        a = ck.incidents.open("person_down", "sentry", "20260302-220000", "e1", "哨兵：有人倒地")
        ck.incidents.resolve(a.id, "ann", "false_alarm")
        day = time.strftime("%Y-%m-%d")
        r = signed_in(app, "viewer").get("/api/reports/period.pdf", params={"from": day, "to": day})
        assert r.status_code == 200 and r.content.startswith(b"%PDF")
    finally:
        ck.close()


def test_giving_up_waiting_is_the_next_reminder_in_one_message(tmp_path):
    ch = Channels()
    st = settings(tmp_path, remind_min=5, reminders=3)
    desk = I.Desk(I.IncidentStore(tmp_path), st, ch)
    al = Alerts(st, ch, lambda *a: None)
    al.desk = desk
    now = time.time()
    a = desk.open("smoke_fire", "sentry", "s1", "e1", "哨兵：冒煙或火光", at=now - 15 * 60)
    desk.tick(now - 10 * 60)
    desk.tick(now - 5 * 60)
    s = P.SentrySession(id="s1", trigger="schedule", started=now - 3600, until=now + 3600)
    ev = P.SentryEvent(id="e1", kind="smoke", at=now - 15 * 60, from_x=0, from_y=0, heading=0)
    al.sentry_unanswered(s, ev, 15)
    desk.tick(now + 4)
    assert len(ch.sent) == 3  # two reminders and this one, not four
    mention, m = ch.sent[-1]
    assert mention and "15 分鐘無人處理" in m["title"] and desk.store.get(a.id).reminders == 3 and m["url"].endswith(f"incident={a.id}")
    desk.take(a.id, "ann")
    al.sentry_unanswered(s, ev, 15)  # somebody is on it: only that it went home
    assert "無人處理" in ch.sent[-1][1]["title"] and desk.store.get(a.id).reminders == 3


def test_a_reminder_does_not_undo_what_somebody_did_meanwhile(tmp_path):
    ch = Channels()
    desk = I.Desk(I.IncidentStore(tmp_path), settings(tmp_path, reminders=1, escalate_to="slack"), ch)
    for remind in (lambda i: desk._remind(i, time.time(), 1), lambda i: desk._escalate(i, time.time(), "slack", 1)):
        read = desk.open("smoke_fire", "patrol", "r1", f"stop{len(ch.sent)}", "smoke")  # what the reminders have read
        desk.take(read.id, "ann")
        sent = len(ch.sent), len(ch.to)
        remind(read)
        assert desk.store.get(read.id).state == "taken" and (len(ch.sent), len(ch.to)) == sent
