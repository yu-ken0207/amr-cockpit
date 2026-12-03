"""Patrol events and reactions: the settings, which alert goes out when, and the Discord messages themselves."""
import io
import time
import urllib.error

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import alerts as alerts_mod
from amr_cockpit import discord as discord_mod
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.alerts import Alerts
from amr_cockpit.config import Config
from amr_cockpit.discord import Discord
from amr_cockpit.patrol_settings import PatrolSettingsStore, SettingsError, at_work
from amr_cockpit.protocol import (PatrolAnnotation, PatrolChange, PatrolCoverage, PatrolEventType, PatrolFinding,
                                  PatrolLook, PatrolRun, PatrolRunStop, PatrolSettingsUpdate, WorkHours)
from amr_cockpit.server import Cockpit, create_app

HOOK = "https://discord.com/api/webhooks/0/example-token"


class FakeDiscord:
    def __init__(self):
        self.posts = []

    def post(self, content, embed=None, image=None):
        self.posts.append((content, embed, image))

    def send_now(self, content, embed=None, image=None):
        self.posts.append((content, embed, image))
        return True, ""


def update(store, **over):
    return store.update(PatrolSettingsUpdate(**{"events": store.events(), **over}))


def test_settings_start_with_the_built_in_events_and_keep_the_webhook_apart(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    s = st.get()
    assert [e.id for e in s.events] == ["person_down", "smoke_fire", "new_object", "gone", "door_open", "after_hours", "check_failed"]
    assert s.events[0].live and s.events[0].reaction == "look_closer" and not s.discord.webhook_set
    s = update(st, webhook=HOOK, mention="@here", language="zh-TW")
    assert s.discord.webhook_set and s.discord.webhook_hint == "oken" and s.discord.mention == "@here"
    assert (tmp_path / "patrol" / "discord_webhook").stat().st_mode & 0o777 == 0o600
    assert "webhooks" not in (tmp_path / "patrol" / "settings.json").read_text() and st.webhook() == HOOK
    assert update(st).discord.webhook_set  # no webhook in the update: the stored one stays
    assert not update(st, webhook="").discord.webhook_set


def test_settings_refuse_what_they_cannot_use(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    with pytest.raises(SettingsError):
        update(st, webhook="https://example.com/api/webhooks/1/x")  # only Discord: the server posts to it
    with pytest.raises(SettingsError):
        st.update(PatrolSettingsUpdate(events=st.events() + [PatrolEventType(id="c1", name="Leak")]))  # what to look for?
    leak = PatrolEventType(id="c1", name="Leak", look_for="water on the floor", live=True, reaction="look_closer")
    renamed = st.events()[0].model_copy(update={"name": "mine", "look_for": "x", "live": False})
    s = st.update(PatrolSettingsUpdate(events=[renamed] + st.events()[1:] + [leak]))
    assert s.events[0].name == "" and s.events[0].look_for == "someone lying on the floor" and not s.events[0].live
    assert s.events[-1].id == "c1" and s.events[-1].live and not s.events[-1].builtin


def test_something_gone_is_always_reported_when_the_run_ends(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    events = [e.model_copy(update={"live": True}) if e.id in ("gone", "new_object") else e for e in st.events()]
    s = st.update(PatrolSettingsUpdate(events=events))
    assert {e.id: e.live for e in s.events}["gone"] is False and {e.id: e.live for e in s.events}["new_object"]
    raw = (tmp_path / "patrol" / "settings.json").read_text().replace('"live": false', '"live": true')
    (tmp_path / "patrol" / "settings.json").write_text(raw)  # set by hand, or saved before
    assert not st.event("gone").live


def run_with_a_stop(**over):
    stop = PatrolRunStop(id="s1", name="Printer", x=0, y=0, note="", state="reached", photos=["01-stop-front.jpg"])
    return PatrolRun(**{"id": "r1", "route": "r", "name": "Night round", "trial": False, "trigger": "schedule",
                        "started": 0, "outcome": "running", "stops": [stop], **over})


def test_live_events_go_out_at_once_the_others_in_the_summary(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    update(st, mention="@here")
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: b"masked jpg" if name == "01-stop-front.jpg" else None)
    run = run_with_a_stop()
    al.verdict(run, "s1", "person_down", "someone on the floor", live_run=True)
    assert len(d.posts) == 1
    content, embed, image = d.posts[0]
    assert content == "@here" and embed["title"] == "[High] Someone lying on the floor" and image == b"masked jpg"
    assert "closer look" in embed["description"]
    al.verdict(run, "s1", "person_down", "again", True)
    assert len(d.posts) == 1  # once per spot
    al.verdict(run, "s1", "new_object", "a box", True)
    assert len(d.posts) == 1  # not live: in the summary
    al.verdict(run, "s1", "door_open", "open", True)  # no Discord for this one by default
    al.finding(run, PatrolFinding(id="f1", kind="obstacle", at=1, x=2, y=3, after="Printer", before="", size=0.4,
                                  stage="finding"), live_run=False)
    al.finding(run, PatrolFinding(id="f2", kind="obstacle", at=1, x=2, y=3, after="", before="", stage="candidate"),
               live_run=False)  # a candidate is not a finding yet
    al.ended(run.model_copy(update={"outcome": "completed", "ended": 60}))
    assert len(d.posts) == 2
    summary = d.posts[1][1]["description"]
    assert "a box" in summary and "between Printer and the dock" in summary and "open" not in summary


def test_a_quiet_run_gets_a_short_summary_unless_switched_off(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: None)
    cov = PatrolCoverage(reach=3.0, light=3.0, target=200, covered=172, frames=300)
    al.ended(run_with_a_stop(outcome="completed", ended=60, coverage=cov))
    assert "Nothing found" in d.posts[0][1]["description"] and d.posts[0][1]["color"] == 0x30D158
    assert "Photos show 86% of what the lidar saw within 3 m of the way" in d.posts[0][1]["description"]
    update(st, summary=False, language="zh-TW")
    al.ended(run_with_a_stop(outcome="completed", ended=60))
    assert len(d.posts) == 1


def test_the_summary_lists_the_live_alerts_too_without_their_photo_again(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: name.encode())
    run = run_with_a_stop()
    al.verdict(run, "s1", "person_down", "someone on the floor", live_run=True)
    al.ended(run.model_copy(update={"outcome": "completed", "ended": 60}))
    _, embed, image = d.posts[-1]
    assert "Someone lying on the floor: Printer (someone on the floor) (alerted at the time)" in embed["description"]
    assert embed["color"] == 0xFF453A and image is None  # the live alert already showed the photo


def waited_for(posts, n):
    deadline = time.monotonic() + 2
    while len(posts) < n and time.monotonic() < deadline:
        time.sleep(0.01)
    return len(posts) >= n


def test_the_summary_waits_for_the_last_verdicts_and_a_later_one_goes_on_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts_mod, "SETTLE_POLL_S", 0.01)
    st = PatrolSettingsStore(tmp_path)
    d, settled = FakeDiscord(), {"in": False}
    al = Alerts(st, d, lambda run, name: None, settled=lambda run_id: settled["in"], wait_s=5)
    run = run_with_a_stop(outcome="completed", ended=60)
    al.ended(run)
    time.sleep(0.05)
    assert d.posts == []  # an agent is still judging the last stop
    al.verdict(run, "s1", "new_object", "a box", live_run=False)
    settled["in"] = True
    assert waited_for(d.posts, 1) and "a box" in d.posts[0][1]["description"]
    al.verdict(run, "s1", "smoke_fire", "smoke by the printer", live_run=False)  # after the summary
    assert waited_for(d.posts, 2)
    _, embed, _ = d.posts[1]
    assert embed["title"] == "[High] Smoke or flames" and "Judged after the run ended." in embed["description"]
    al.verdict(run, "s1", "smoke_fire", "again", live_run=False)
    assert len(d.posts) == 2


def test_the_summary_does_not_wait_forever(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts_mod, "SETTLE_POLL_S", 0.01)
    d = FakeDiscord()
    al = Alerts(PatrolSettingsStore(tmp_path), d, lambda run, name: None, settled=lambda run_id: False, wait_s=0.1)
    al.ended(run_with_a_stop(outcome="completed", ended=60))
    assert waited_for(d.posts, 1) and "Nothing found" in d.posts[0][1]["description"]


def test_a_run_waits_for_verdicts_only_while_an_agent_judges_it(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())
    stops = [PatrolRunStop(id=i, name=i, x=0, y=0, note="", state="reached", photos=[f"{i}.jpg"]) for i in ("s1", "s2")]
    ck.patrol_store.save_run(run_with_a_stop(stops=stops + [PatrolRunStop(id="s3", name="s3", x=0, y=0, note="",
                                                                          state="skipped")]))
    assert ck._verdicts_in("r1")  # nobody judged anything: no agent, nothing to wait for
    ck.patrol_store.annotate("r1", PatrolAnnotation(target="s1", verdict="normal", kind="stop", at=1))
    assert not ck._verdicts_in("r1")  # an agent judges this run and s2 is still out
    ck.patrol_store.annotate("r1", PatrolAnnotation(target="s2", verdict="normal", kind="stop", at=2))
    assert ck._verdicts_in("r1")  # s3 took no photo: nothing to judge


def test_a_closer_look_is_posted_with_its_photo(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    update(st, language="zh-TW")
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: name.encode())
    al.look_done(run_with_a_stop(), PatrolLook(at=1, event="person_down", target="s1", outcome="approached",
                                               photos=["look-1-front-1.jpg"]))
    assert d.posts[0][1]["title"] == "補拍完成：有人倒地，Printer" and d.posts[0][2] == b"look-1-front-1.jpg"


def test_discord_gets_the_photo_attached_and_waits_when_asked_to(monkeypatch):
    sent, replies = [], [urllib.error.HTTPError(HOOK, 429, "slow down", {}, io.BytesIO(b'{"retry_after": 0.01}')), None]

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout):
        sent.append(req)
        r = replies.pop(0)
        if r is not None:
            raise r
        return Reply()

    monkeypatch.setattr(discord_mod.urllib.request, "urlopen", urlopen)
    ok, _ = Discord(lambda: HOOK).send_now("@here", {"title": "Smoke"}, b"\xff\xd8jpg")
    assert ok and len(sent) == 2  # rate limited once, then sent
    body = sent[1].data
    assert b'name="payload_json"' in body and b'"attachment://photo.jpg"' in body and b"\xff\xd8jpg" in body
    assert sent[1].get_header("User-agent").startswith("amr-cockpit/")
    assert Discord(lambda: None).send_now("x") == (False, "no webhook set")


def test_the_settings_page_never_gets_the_webhook_back(tmp_path, monkeypatch):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    ck = Cockpit(cfg, MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"token": "tok"})
    s = c.get("/api/patrol/settings").json()
    body = {"events": s["events"], "webhook": HOOK, "language": "ja"}
    got = c.put("/api/patrol/settings", json=body)
    assert got.status_code == 200 and HOOK not in got.text and got.json()["discord"]["webhook_set"]
    assert c.put("/api/patrol/settings", json=body | {"webhook": "http://example.com/x"}).status_code == 422
    monkeypatch.setattr(ck.alerts.discord, "send_now", lambda content, *a: (True, content))
    r = c.post("/api/patrol/settings/discord/test").json()
    assert r["ok"] and "テスト" in r["detail"]


def test_something_new_in_the_way_since_earlier_runs_alerts_and_the_summary_counts_the_changes(tmp_path):
    d = FakeDiscord()
    al = Alerts(PatrolSettingsStore(tmp_path), d, lambda run, name: None)
    near = PatrolChange(id="c1", kind="new", x=0.5, y=0.2, size=0.3, in_way=True, photo="trail-front-0003.jpg")
    away = PatrolChange(id="c2", kind="gone", x=4.0, y=4.0, size=0.4)  # waits for an agent's verdict
    run = run_with_a_stop(compared=3, changes=[near, away])
    al.change(run, near)
    al.change(run, away)
    al.ended(run.model_copy(update={"outcome": "completed", "ended": 60}))
    desc = d.posts[-1][1]["description"]
    assert "Something new in the way: near Printer" in desc and "map (4.0, 4.0)" not in desc
    assert "Against the last 3 runs at this time: 1 new, 1 gone" in desc



def local(day: int, hhmm: str) -> float:
    """Epoch seconds of a local time in the week of Monday 2026-11-09 (day 0 is that Monday)."""
    return time.mktime((2026, 11, 9 + day, int(hhmm[:2]), int(hhmm[3:]), 0, 0, 0, -1))


def test_work_hours_are_weekdays_from_seven_to_eight_unless_set_otherwise():
    h = WorkHours()
    assert at_work(h, local(0, "07:00")) and at_work(h, local(4, "19:59"))
    assert not at_work(h, local(0, "06:00")) and not at_work(h, local(0, "20:00")) and not at_work(h, local(2, "22:00"))
    assert not at_work(h, local(5, "12:00")) and not at_work(h, local(6, "12:00"))  # the weekend
    night = WorkHours(days=[4], start="22:00", end="06:00")  # a Friday night shift runs into Saturday
    assert at_work(night, local(4, "23:00")) and at_work(night, local(5, "05:59"))
    assert not at_work(night, local(5, "06:00")) and not at_work(night, local(3, "23:00"))
    with pytest.raises(ValueError):
        WorkHours(start="25:00")


def test_somebody_there_is_watched_for_only_by_runs_that_start_after_hours(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    assert "after_hours" not in [e.id for e in st.events_for(local(0, "10:00"))]
    late = st.event("after_hours", local(0, "22:00"))
    assert late.live and late.discord and late.reaction == "look_closer" and late.severity == "medium"
    assert st.event("after_hours", local(5, "10:00")) is not None  # Saturday
    assert st.event("after_hours", local(0, "10:00")) is None and st.event("after_hours") is not None
    s = update(st, hours=WorkHours(days=[0, 1, 2, 3, 4, 5], start="08:00", end="18:00"))
    assert s.hours.days[-1] == 5 and s.hours.start == "08:00"
    assert st.event("after_hours", local(5, "10:00")) is None and st.event("after_hours", local(0, "19:00"))
    assert update(st).hours.end == "18:00"  # no hours in the update: the stored ones stay


def test_somebody_met_on_the_way_is_news_only_after_hours(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    update(st, webhook=HOOK)
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: None)
    met = PatrolFinding(id="f1", kind="person", at=1, x=2, y=3, after="Printer", before="")
    al.finding(run_with_a_stop(started=local(1, "10:00")), met, live_run=True)
    al.verdict(run_with_a_stop(started=local(1, "10:00")), "f1", "after_hours", "somebody", live_run=True)
    assert d.posts == []
    al.finding(run_with_a_stop(id="r2", started=local(1, "22:00")), met, live_run=True)
    assert len(d.posts) == 1 and d.posts[0][1]["title"] == "[Medium] Somebody there after hours"
    assert "closer look" in d.posts[0][1]["description"]


def test_what_the_lidar_found_and_an_agent_judged_normal_leaves_the_findings_for_a_line_of_its_own(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    d = FakeDiscord()
    said = {}
    al = Alerts(st, d, lambda run, name: b"jpg", verdicts=lambda run_id: said)
    bin_ = PatrolChange(id="c7", kind="new", x=0.5, y=0.2, size=0.3, in_way=True, photo="trail-back-0288.jpg")
    box = PatrolChange(id="c8", kind="new", x=1.5, y=0.2, size=0.4, in_way=True, photo="trail-front-0100.jpg")
    run = run_with_a_stop(compared=4, changes=[bin_, box])
    al.change(run, bin_)
    al.change(run, box)
    said.update(c7="normal", c8="unclear")
    al.ended(run.model_copy(update={"outcome": "completed", "ended": 60}))
    desc = d.posts[-1][1]["description"]
    assert desc.count("[Medium] Something new in the way") == 1  # c8 stays, c7 does not
    assert "the photos do not show it well enough" in desc
    assert "The lidar also marked 1, judged normal by the agent from the photos: near Printer" in desc
    al.cleared(run, "c7", "the same bin as before")
    assert len(d.posts) == 1  # c7 was never told as a finding: nothing to take back
    al.cleared(run, "c8", "a chair")  # c8 was, in the summary: a short follow-up
    assert len(d.posts) == 2 and d.posts[1][1]["title"] == "Judged normal by the agent from the photos: Something new in the way"
    assert d.posts[1][1]["description"] == "a chair"


def test_a_live_alert_an_agent_then_judges_normal_gets_a_follow_up(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    update(st, webhook=HOOK)
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: None, verdicts=lambda run_id: {"f1": "normal"})
    run = run_with_a_stop(started=local(1, "22:00"))
    al.finding(run, PatrolFinding(id="f1", kind="person", at=1, x=2, y=3, after="Printer", before=""), live_run=True)
    al.cleared(run, "f1", "a coat on a chair")
    assert [p[1]["title"] for p in d.posts] == ["[Medium] Somebody there after hours",
                                               "Judged normal by the agent from the photos: Somebody there after hours"]
    al.ended(run.model_copy(update={"outcome": "completed", "ended": 60}))
    assert "judged normal by the agent from the photos" in d.posts[-1][1]["description"]
    assert "Found:" not in d.posts[-1][1]["description"]


def test_a_robot_at_a_new_address_is_told_with_both_addresses(tmp_path):
    d = FakeDiscord()
    al = Alerts(PatrolSettingsStore(tmp_path), d, lambda run, name: None)
    al.robot_moved("192.0.2.168", "192.0.2.84")
    embed = d.posts[0][1]
    assert embed["title"] == "The robot has a new network address"
    assert "192.0.2.84" in embed["description"] and "192.0.2.168" in embed["description"]


def test_messages_wait_for_the_network_and_go_out_in_order_with_their_time(monkeypatch):
    import threading
    sent, fails = [], {"left": 2}
    done = threading.Event()

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout):
        if fails["left"]:
            fails["left"] -= 1
            raise urllib.error.URLError(OSError("Network is unreachable"))
        sent.append(req.data)
        if len(sent) == 2:
            done.set()
        return Reply()

    monkeypatch.setattr(discord_mod.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(discord_mod, "RETRY_S", (0.01, 0.02))
    d = Discord(lambda: HOOK)
    d.post("", {"title": "first"})
    d.post("", {"title": "second"})
    assert done.wait(5)
    assert b'"first"' in sent[0] and b'"second"' in sent[1]  # in order, once the network was back
    assert b'"timestamp"' in sent[0]  # stamped when it was made, so a late one shows its own time


def test_a_message_discord_turns_down_is_not_tried_again(monkeypatch):
    import threading
    calls, gone = [], threading.Event()

    def urlopen(req, timeout):
        calls.append(1)
        gone.set()
        raise urllib.error.HTTPError(HOOK, 400, "bad", {}, io.BytesIO(b""))

    monkeypatch.setattr(discord_mod.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(discord_mod, "RETRY_S", (0.01, 0.02))
    Discord(lambda: HOOK).post("", {"title": "x"})
    assert gone.wait(5)
    time.sleep(0.2)
    assert len(calls) == 1


def test_offline_and_back_messages_follow_the_switch(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    d = FakeDiscord()
    al = Alerts(st, d, lambda run, name: None)
    since = time.time() - 900
    al.offline(False, since)
    al.offline(True, since)
    assert [p[1]["title"].split(" since")[0] for p in d.posts] == ["The robot has not answered", "The robot answers again"]
    assert "15 minutes" in d.posts[1][1]["description"]
    update(st, offline=False)
    al.offline(False, since)
    assert len(d.posts) == 2
    al.patrol_skipped("Night round", since, "robot_unreachable")
    assert d.posts[-1][1]["description"] == "the robot did not answer"


def test_a_first_seen_change_waits_a_run_and_one_in_a_record_only_area_is_only_recorded(tmp_path):
    from amr_cockpit import protocol as P
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    d = FakeDiscord()
    ck.alerts.discord = d
    stop = P.PatrolStop(id="a", name="A", x=1.0, y=2.0)
    ck.patrol_store.save_route(P.PatrolRoute(id="r", name="Night", map_id="m", stops=[stop]))
    box = P.PatrolChange(id="c1", kind="new", x=3.0, y=1.0, size=0.4, in_way=True, judged=True)
    desk = P.PatrolChange(id="c2", kind="new", x=8.0, y=1.0, size=0.4, in_way=True, judged=True)
    ck.record_only.save("m", [P.Zone(id="desks", x1=7.0, y1=0.0, x2=9.0, y2=2.0)])

    def run(rid, started, changes):
        r = P.PatrolRun(id=rid, route="r", name="Night", map_id="m", trial=False, trigger="schedule", started=started,
                        outcome="completed", ended=started + 60, compared=3, changes=changes,
                        stops=[P.PatrolRunStop(id="a", name="A", x=1.0, y=2.0, note="", state="reached")])
        ck.patrol_store.save_run(r)
        return r

    first = run("r1", 1000.0, [box, desk])
    assert ck._held(first, box) is None  # nothing compared before it
    second = run("r2", 2000.0, [box.model_copy(update={"x": 3.2}), desk])
    third = run("r3", 3000.0, [P.PatrolChange(id="c1", kind="new", x=5.0, y=1.0, size=0.4, in_way=True), desk])
    assert ck._held(second, second.changes[0]) is None  # the last run had it, 20 cm off: still there
    assert ck._held(third, third.changes[0]) == "first"  # a new one
    assert ck._held(third, desk) == "quiet"  # among the desks
    ck.alerts.change(third, third.changes[0])
    ck.alerts.verdict(third, "c2", "new_object", "a bag by a desk", True)
    ck.alerts.verdict(third, "c2", "person_down", "someone on the floor", True)  # urgent: told wherever it is
    ck.alerts._summary(third)  # the summary itself (ended() waits for agents on a thread of its own)
    titles = [p[1]["title"] for p in d.posts]
    assert titles[0] == "[High] Someone lying on the floor"
    summary = d.posts[-1][1]["description"]
    assert "Seen for the first time, told if still there on the next run: 1" in summary
    assert "Something new in the way" not in summary and "In record-only areas, not told: 1" in summary
    ck.patrol_settings.update(P.PatrolSettingsUpdate(events=ck.patrol_settings.events(),
                                                     compare=P.CompareSettings(persist=False)))
    assert ck._held(third, third.changes[0]) is None  # switched off: told at once


def test_a_map_drawn_again_is_told_with_the_routes_that_wait(tmp_path):
    d = FakeDiscord()
    al = Alerts(PatrolSettingsStore(tmp_path), d, lambda run, name: None)
    al.map_redrawn(["Night round", "Day round"])
    assert d.posts[0][1]["title"] == "The robot's map was drawn again in a new frame"
    assert "Night round, Day round" in d.posts[0][1]["description"]


def test_smoke_seen_again_is_told_briefly_without_the_mention(tmp_path):
    from amr_cockpit.protocol import SentryEvent, SentrySession
    st = PatrolSettingsStore(tmp_path)
    update(st, language="zh-TW", mention="<@42>")
    d = FakeDiscord()
    d.webhook = lambda: HOOK
    al = Alerts(st, d, lambda run, name: None)
    s = SentrySession(id="20261119-000000", trigger="manual", started=1, until=2)
    first = SentryEvent(id="e1", kind="smoke", at=1, from_x=0, from_y=0, heading=0)
    again = first.model_copy(update={"id": "e2", "again": True})
    assert al.sentry_event(s, first, None) and al.sentry_event(s, again, None)
    (c1, e1, _), (c2, e2, _) = d.posts
    assert c1 == "<@42>" and "冒煙或火光" in e1["title"] and "繼續哨兵" in e1["description"]
    assert c2 == "" and "又看到煙或火光" in e2["title"] and "沒有停下來" in e2["description"]


def test_somebody_lying_down_perhaps_is_told_without_the_mention_and_says_how_to_mark_a_thing(tmp_path):
    """2026-12-03: a thing taken for somebody can be marked from the page the title opens; lying down
    where it is marked, or that the agent cannot tell, is told without the mention."""
    from amr_cockpit.protocol import SentryEvent, SentrySession
    st = PatrolSettingsStore(tmp_path)
    update(st, language="zh-TW", mention="<@42>")
    d = FakeDiscord()
    d.webhook = lambda: HOOK
    al = Alerts(st, d, lambda run, name: None)
    s = SentrySession(id="20261203-000000", trigger="schedule", started=1, until=2)
    down = SentryEvent(id="e1", kind="person_down", at=1, x=4.6, y=2.0, from_x=4, from_y=5, heading=0)
    for ev in (SentryEvent(id="e0", kind="person", at=1, x=1, y=1, from_x=0, from_y=0, heading=0), down,
               down.model_copy(update={"id": "e2", "unsure": True}),
               down.model_copy(update={"id": "e3", "unsure": True, "standing": True})):
        assert al.sentry_event(s, ev, None)
    (c0, e0, _), (c1, e1, _), (c2, e2, _), (c3, e3, _) = d.posts
    assert c0 == "<@42>" and "之後就不會再報" in e0["description"]
    assert c1 == "<@42>" and "有人倒地" in e1["title"] and "不 @" in e1["description"]
    assert c2 == "" and "疑似有人倒地" in e2["title"] and "不確定" in e2["description"] and "不 @" in e2["description"]
    assert c3 == "" and "疑似有人倒地" in e3["title"] and "標過是固定的東西" in e3["description"]
    assert "按「這是固定的東西」" not in e3["description"]


def test_a_stuck_sentry_is_told_with_the_mention_other_pauses_without(tmp_path):
    from amr_cockpit.protocol import SentrySession
    st = PatrolSettingsStore(tmp_path)
    update(st, language="zh-TW", mention="<@42>")
    d = FakeDiscord()
    d.webhook = lambda: HOOK
    al = Alerts(st, d, lambda run, name: None)
    s = SentrySession(id="20261120-000000", trigger="schedule", started=1, until=2)
    al.sentry_paused(s, "stuck")
    al.sentry_paused(s, "someone")
    (c1, e1, _), (c2, _, _) = d.posts
    assert c1 == "<@42>" and "回不了充電座" in e1["description"] and c2 == ""


def test_a_robot_that_came_back_somewhere_else_and_cannot_get_home_is_told_as_lost_once(tmp_path):
    from amr_cockpit.protocol import SentrySession
    st = PatrolSettingsStore(tmp_path)
    update(st, language="zh-TW", mention="<@42>")
    d = FakeDiscord()
    d.webhook = lambda: HOOK
    jump = {"at": 100.0, "m": 11.6, "minutes": 4}
    al = Alerts(st, d, lambda run, name: None, jumped=lambda: jump)
    s = SentrySession(id="20261202-000000", trigger="schedule", started=1, until=2)
    al.sentry_paused(s, "stuck")
    al.autohome("home_failed", 80, tries=1)
    al.sentry_paused(s, "stuck")
    (c, e, _), = d.posts
    assert c == "<@42>" and "定位可能跑掉" in e["title"] and "4 分鐘" in e["description"] and "11.6 公尺" in e["description"]
    jump = None  # on its dock again: a failure after that is a failure
    al.autohome("home_failed", 80, tries=1)
    assert "回不了充電座（已試 1 次）" in d.posts[-1][1]["title"]
