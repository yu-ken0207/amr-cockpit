"""Patrol events and reactions: the settings, which alert goes out when, and the Discord messages themselves."""
import io
import urllib.error

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import discord as discord_mod
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.alerts import Alerts
from amr_cockpit.config import Config
from amr_cockpit.discord import Discord
from amr_cockpit.patrol_settings import PatrolSettingsStore, SettingsError
from amr_cockpit.protocol import PatrolEventType, PatrolFinding, PatrolLook, PatrolRun, PatrolRunStop, PatrolSettingsUpdate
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
    assert [e.id for e in s.events] == ["person_down", "smoke_fire", "new_object", "gone", "door_open", "after_hours"]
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
    ev = al.verdict(run, "s1", "person_down", "someone on the floor", live_run=True)
    assert ev.id == "person_down" and len(d.posts) == 1
    content, embed, image = d.posts[0]
    assert content == "@here" and embed["title"] == "[High] Someone lying on the floor" and image == b"masked jpg"
    assert "closer look" in embed["description"]
    assert al.verdict(run, "s1", "person_down", "again", True) is None and len(d.posts) == 1  # once per spot
    assert al.verdict(run, "s1", "new_object", "a box", True).id == "new_object" and len(d.posts) == 1  # not live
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
    al.ended(run_with_a_stop(outcome="completed", ended=60))
    assert "Nothing found" in d.posts[0][1]["description"] and d.posts[0][1]["color"] == 0x30D158
    update(st, summary=False, language="zh-TW")
    al.ended(run_with_a_stop(outcome="completed", ended=60))
    assert len(d.posts) == 1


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
