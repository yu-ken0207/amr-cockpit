"""The robot on its own when it cannot reach the cockpit (docs/onboard.md): the lease, the gate, the sealed
channels, the copy of the settings, taking over, handing back and the records that come back."""
import io
import os
import secrets as tokens
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.onboard import mirror, secret
from amr_cockpit.onboard.agent import Agent, AgentConfig, MemoryChannels
from amr_cockpit.onboard.gate import Gated
from amr_cockpit.onboard.link import OnboardLink, record_folder
from amr_cockpit.patrol import PatrolStore
from amr_cockpit.protocol import PatrolRun
from amr_cockpit.scheduler import Scheduler, patrol_jobs
from amr_cockpit.server import Cockpit, Shared, create_app

from test_scheduler import FRI, Clock, records, route

pytest.importorskip("cryptography")

TOKEN = tokens.token_urlsafe(24)  # the [onboard] token: made for each run
CHANNELS = {"discord": {"on": True, "secret": "https://discord.example/api/webhooks/1/abcdef", "mention": "",
                        "target": ""}}


# ---------- sealing ----------
def test_sealed_opens_with_the_key_and_its_label_only():
    key = secret.new_key()
    sealed = secret.seal(key, b"hello", b"channels")
    assert b"hello" not in sealed.encode()
    assert secret.open_sealed(key, sealed, b"channels") == b"hello"
    with pytest.raises(ValueError):
        secret.open_sealed(key, sealed, b"key")
    with pytest.raises(ValueError):
        secret.open_sealed(secret.new_key(), sealed, b"channels")
    assert secret.link_key(TOKEN) == secret.link_key(TOKEN) != secret.link_key(TOKEN + "x")


# ---------- the copy of the settings ----------
def test_the_copy_brings_settings_over_and_never_the_channels_or_records(tmp_path):
    ours, theirs = tmp_path / "cockpit", tmp_path / "robot"
    (ours / "patrol" / "routes").mkdir(parents=True)
    (ours / "patrol" / "routes" / "night.json").write_text("{}")
    (ours / "patrol" / "channels.json").write_text(json.dumps(CHANNELS))
    (ours / "patrol" / "runs" / "r1").mkdir(parents=True)
    (ours / "patrol" / "runs" / "r1" / "run.json").write_text("{}")
    (theirs / "zones").mkdir(parents=True)
    (theirs / "zones" / "old.json").write_text("{}")
    send, gone = mirror.changes(ours, mirror.manifest(theirs))
    assert list(send) == ["patrol/routes/night.json"] and gone == ["zones/old.json"]
    mirror.apply(theirs, send, gone)
    assert (theirs / "patrol" / "routes" / "night.json").exists() and not (theirs / "zones" / "old.json").exists()
    assert not (theirs / "patrol" / "channels.json").exists()
    assert mirror.changes(ours, mirror.manifest(theirs)) == ({}, [])


def test_the_copy_writes_nowhere_but_its_files(tmp_path):
    mirror.apply(tmp_path, {"../evil.json": "e30=", "patrol/channels.json": "e30=", "patrol/routes/../x.json": "e30="},
                 ["../../etc/passwd"])
    assert list(tmp_path.rglob("*")) == []


# ---------- whose robot it is ----------
def test_on_its_own_only_after_an_agent_asked_and_then_stopped(tmp_path):
    told = []
    link = OnboardLink(tmp_path, TOKEN, lease_s=30)
    link.changed = told.append
    assert not link.on_own()  # no agent ever: nothing changes
    link.lease("192.0.2.5", {})
    assert not link.on_own() and told == []
    link.polled_at -= 31
    assert link.on_own()
    link.check()
    assert told == [True]
    link.lease("192.0.2.5", {"agent": {"in_control": True}})
    assert link.on_own()  # it lets go on this answer, and says so on its next ask
    link.lease("192.0.2.5", {"agent": {"in_control": False}})
    assert not link.on_own() and told == [True, False]
    link.polled_at -= 31
    link.check()
    link.take_back()
    assert not link.on_own() and told == [True, False, True, False]


def test_a_cockpit_started_again_waits_for_the_agent(tmp_path):
    OnboardLink(tmp_path, TOKEN).lease("192.0.2.5", {})
    again = OnboardLink(tmp_path, TOKEN)
    assert again.on_own()  # until the agent asks: it may be driving the robot
    again.lease("192.0.2.5", {})
    assert not again.on_own()


def test_the_gate_refuses_commands_while_the_robot_is_on_its_own():
    robot, own = MockAdapter(), {"now": False}
    gated = Gated(robot, lambda: own["now"])
    assert gated.features == robot.features and gated.get("status") is not None
    own["now"] = True
    assert gated.return_home() == CommandResult(ok=False, detail="robot_on_its_own")
    assert gated.set_velocity(0.2, 0.0) is None
    assert gated.body == robot.body  # reading goes on
    gated.notify = 5
    assert robot.notify == 5 and gated.wrapped is robot


# ---------- the lease over HTTP ----------
def make(tmp_path, host=None):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok", onboard_token=TOKEN, onboard_lease_s=30,
                 adapter_options={"host": host} if host else {})
    ck = Cockpit(cfg, MockAdapter())
    ck.refresh_map()
    return ck, TestClient(create_app(ck))


def ask(c, body=None, token=TOKEN):
    return c.post("/api/onboard/lease", json=body or {}, headers={"Authorization": f"Bearer {token}"})


def test_the_lease_needs_the_token_and_brings_the_sealed_channels_and_key(tmp_path):
    ck, c = make(tmp_path)
    ck.channels._write(CHANNELS)
    assert ask(c, token="wrong").status_code == 401
    assert c.post("/api/onboard/lease", json={}).status_code == 401
    got = ask(c).json()
    assert got["lease_s"] == 30 and got["doing"]["patrol"] is None
    assert "discord.example" not in json.dumps(got)  # sealed
    key = secret.open_sealed(secret.link_key(TOKEN), got["key"], b"key")
    assert json.loads(secret.open_sealed(key, got["channels"]["sealed"], b"channels")) == CHANNELS
    again = ask(c, {"channels": got["channels"]["rev"]}).json()
    assert "channels" not in again and again["key"]  # unchanged: not sent again


def test_the_key_goes_only_to_the_robots_address(tmp_path):
    ck, c = make(tmp_path, host="192.0.2.84")
    got = ask(c).json()  # TestClient asks from "testclient"
    assert "key" not in got and "channels" not in got and got["lease_s"] == 30


def test_while_on_its_own_the_cockpit_sends_nothing_and_starts_nothing(tmp_path):
    ck, c = make(tmp_path)
    ask(c)
    ck.onboard.polled_at -= 31
    assert ck.on_own()
    assert ck.robot.return_home().detail == "robot_on_its_own"
    assert ck.busy_with() == "robot_on_its_own" and ck.departure_blocker() == ("robot_on_its_own", False)
    c.post("/api/login", json={"password": "tok"})
    assert c.post("/api/onboard/take-back").json()["on_own"] is False
    assert ck.robot.return_home().ok


def test_records_come_back_once_and_only_where_records_go(tmp_path):
    ck, c = make(tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("patrol/runs/20261218-230500/run.json", "{}")
        z.writestr("patrol/runs/20261218-230500/photos/a.jpg", b"jpg")
        z.writestr("sentry/20261218-220001/session.json", "{}")
        z.writestr("sentry/standing.json", "[]")
        z.writestr("patrol/settings.json", "{}")
        z.writestr("patrol/runs/../../x.json", "{}")
        z.writestr("schedule_done.json", json.dumps({"night": ["2026-12-18T22:00"]}))
    up = lambda: c.post("/api/onboard/records", content=buf.getvalue(),
                        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/zip"})
    assert up().json()["taken"] == ["patrol/runs/20261218-230500", "sentry/20261218-220001"]
    assert (tmp_path / "patrol/runs/20261218-230500/photos/a.jpg").read_bytes() == b"jpg"
    assert not (tmp_path / "sentry/standing.json").exists() and not (tmp_path / "patrol/settings.json").exists()
    assert "2026-12-18T22:00" in ck.scheduler.done["night"]
    assert up().json()["taken"] == []  # here already: left as it is


def test_record_folders():
    assert record_folder("patrol/runs/20261218-230500-2/photos/a.jpg") == "patrol/runs/20261218-230500-2"
    assert record_folder("sentry/20261218-220001/session.json") == "sentry/20261218-220001"
    for bad in ("sentry/standing.json", "patrol/runs/../x/y", "sentry/x/session.json", "zones/a.json",
                "patrol/runs/r/../../x"):
        assert record_folder(bad) is None


# ---------- the scheduler while the robot is on its own ----------
def test_times_that_pass_while_on_its_own_are_left_to_the_robot(tmp_path):
    store = PatrolStore(tmp_path)
    r = route()
    store.save_route(r)
    clock, held, started = Clock(FRI), {"now": False}, []
    jobs = patrol_jobs(store, routes=lambda: [store.route(r.id)], start=lambda rid: started.append(rid) or
                       CommandResult(ok=True), blocker=lambda: None, now=clock)
    s = Scheduler(tmp_path / "patrol" / "schedule.json", [jobs], now=clock, held=lambda: held["now"])
    s.tick()
    held["now"] = True
    clock.go(minutes=10)  # 22:00 passes
    s.tick()
    assert started == [] and records(store) == []
    s.merge_done({"night": ["2026-11-13T22:00"]})  # the robot ran it
    clock.go(days=3)  # Monday 22:00 passes too, it did not run that one
    held["now"] = False
    s.tick()
    assert started == [] and records(store) == [("missed", "robot_on_its_own")]


# ---------- the agent ----------
class Line:
    """The way between the agent and the cockpit's app, which can be cut."""

    def __init__(self, client):
        self.client, self.up = client, True

    def __call__(self, path, body, kind):
        if not self.up:
            raise OSError("no route to host")
        r = self.client.post(path, content=body, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": kind})
        if r.status_code != 200:
            raise OSError(f"HTTP {r.status_code}")
        return r.json()


def test_the_agent_keeps_a_copy_and_the_key_in_memory_only(tmp_path):
    ck, c = make(tmp_path / "cockpit")
    ck.channels._write(CHANNELS)
    (tmp_path / "cockpit" / "zones").mkdir()
    (tmp_path / "cockpit" / "zones" / "z.json").write_text("{}")
    agent = Agent(AgentConfig(cockpit="", token=TOKEN, data_dir=tmp_path / "robot"), post=Line(c))
    agent.round()
    assert (tmp_path / "robot" / "zones" / "z.json").exists()
    assert agent.key is not None and agent._channels() == CHANNELS
    on_disk = b"".join(p.read_bytes() for p in (tmp_path / "robot").rglob("*") if p.is_file())
    assert b"discord.example" not in on_disk and agent.key not in on_disk
    assert Agent(agent.cfg, post=Line(c))._channels() == {}  # started again: no key until the cockpit answers


class FakeCockpit:
    def __init__(self, on_dock=True):
        self.map, self.map_id, self.calls = object(), "m", []
        self.sentry = self
        self.dock = on_dock

    def start_patrol(self, route, trigger, from_stop=0):
        self.calls.append(("patrol", route, trigger, from_stop))
        return CommandResult(ok=True)

    def begin(self):
        self.calls.append(("sentry",))
        return CommandResult(ok=True)

    def go_home(self):
        self.calls.append(("home",))
        return CommandResult(ok=True)

    def _on_dock(self):
        return self.dock


def test_the_agent_carries_on_with_what_the_cockpit_was_doing(tmp_path):
    agent = Agent(AgentConfig(cockpit="", token=TOKEN, data_dir=tmp_path))
    for doing, dock, want in (
            ({"map": "m", "patrol": {"route": "night", "index": 2, "trigger": "schedule"}}, True,
             [("patrol", "night", "schedule", 2)]),
            ({"map": "other", "patrol": {"route": "night", "index": 2}}, False, [("home",)]),
            ({"map": "m", "sentry": {"trigger": "manual", "until": 0}}, False, [("sentry",)]),
            ({"map": "m", "sentry": {"trigger": "schedule", "until": 0}}, False, []),  # it starts by itself
            ({"map": "m", "patrol": {"route": "night", "index": 2}, "estop": True}, False, []),  # stopped by somebody
            ({}, True, []), ({}, False, [("home",)])):
        ck = agent.ck = FakeCockpit(on_dock=dock)
        agent._carry_on(ck, doing)
        assert ck.calls == want, doing


def test_the_agent_takes_over_hands_back_and_sends_its_records(tmp_path):
    ck, c = make(tmp_path / "cockpit")
    ck.channels._write(CHANNELS)
    told = []
    ck.alerts.on_own = lambda own, since: told.append(own)  # nothing is sent out of a test
    ck.alerts.onboard_records = lambda folders: told.append(folders)
    line = Line(c)
    made = []

    def make_cockpit(channels):
        cfg = Config(data_dir=tmp_path / "robot", onboard=True)
        shared = Shared(cfg)
        shared.channels = MemoryChannels(channels)
        made.append(Cockpit(cfg, MockAdapter(), shared))
        made[-1].start = lambda: None  # no threads: what it does is tried above
        return made[-1]

    agent = Agent(AgentConfig(cockpit="", token=TOKEN, data_dir=tmp_path / "robot"), make_cockpit=make_cockpit,
                  post=line)
    agent.round()
    line.up = False
    agent.round(time.time() + 10)
    assert agent.ck is None  # not yet
    agent.round(time.time() + 200)
    assert agent.ck is made[0] and made[0].channels.all() == CHANNELS
    assert made[0].patrol.onboard and made[0].sentry.onboard
    ck.onboard.polled_at -= 200
    assert ck.on_own()
    # what it did meanwhile
    store = PatrolStore(tmp_path / "robot")
    rid = store.new_run_id()
    store.save_run(PatrolRun(id=rid, route="night", name="Night", trial=False, trigger="schedule", started=1.0,
                             ended=2.0, outcome="completed", onboard=True))
    made[0].scheduler.done = {"night": ["2026-12-18T22:00"]}
    line.up = True
    agent.round()
    assert agent.ck is None and made[0].handing_back
    assert agent._ask()["agent"]["in_control"] is False  # at once: what ran there winds down meanwhile
    assert agent.winding is None or agent.winding.join(10) is None
    agent.send_records()
    assert (tmp_path / "cockpit" / "patrol" / "runs" / rid / "run.json").exists()
    assert ck.patrol_store.run(rid).onboard
    assert not (tmp_path / "robot" / "patrol" / "runs" / rid).exists()
    assert "2026-12-18T22:00" in ck.scheduler.done["night"]
    agent.round()
    assert not ck.on_own()
    assert told == [True, [f"patrol/runs/{rid}"], False]


def test_the_cockpits_modes_let_go_when_the_robot_goes_on_its_own(tmp_path):
    ck, c = make(tmp_path)
    ask(c)
    let_go = []
    ck._let_go = lambda why="robot_on_its_own": let_go.append(why)
    ck.onboard.polled_at -= 31
    ck.onboard.check()
    deadline = time.time() + 2
    while not let_go and time.time() < deadline:
        time.sleep(0.02)
    assert let_go == ["robot_on_its_own"]
    assert ck.onboard_view().on_own and ck.onboard_view().since is not None


def test_the_token_must_be_long_enough(tmp_path):
    from amr_cockpit.config import load
    p = tmp_path / "c.toml"
    p.write_text('[onboard]\ntoken = "short"\n')
    with pytest.raises(ValueError):
        load(p)
    p.write_text(f'[onboard]\ntoken = "{TOKEN}"\nlease_s = 120\n')
    cfg = load(p)
    assert cfg.onboard_token == TOKEN and cfg.onboard_lease_s == 120


def test_on_the_robot_the_agent_reaches_its_api_where_kachaka_api_does():
    pytest.importorskip("kachaka_api")
    from amr_cockpit.onboard.agent import robot_inside
    host, port = robot_inside()
    assert host and port == 26400


def test_the_agent_keeps_the_cockpits_time_zone(tmp_path, monkeypatch):
    from amr_cockpit.onboard.link import local_zone
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        ck, c = make(tmp_path / "cockpit")
        monkeypatch.setattr("amr_cockpit.onboard.link.local_zone", lambda: "Asia/Taipei")
        agent = Agent(AgentConfig(cockpit="", token=TOKEN, data_dir=tmp_path / "robot"), post=Line(c))
        agent.round()
        assert os.environ["TZ"] == "Asia/Taipei" and time.strftime("%z") == "+0800"
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    monkeypatch.setenv("TZ", "<+0530>-5:30")
    assert local_zone() == "<+0530>-5:30"


def test_handing_back_stops_the_robot_at_once_and_its_cockpit_commands_it_no_more(tmp_path):
    from amr_cockpit.adapters.mock import MockAdapter as Mock
    agent = Agent(AgentConfig(cockpit="", token=TOKEN, data_dir=tmp_path, adapter="mock"))
    ck = agent.make_cockpit({})
    agent.ck = ck
    cancelled = []
    raw = ck.robot.wrapped
    raw.cancel = lambda: cancelled.append(time.time()) or CommandResult(ok=True)
    t = time.time()
    agent.hand_back()
    assert cancelled and cancelled[0] - t < 1.0 and agent.ck is None
    assert ck.robot.return_home().detail == "robot_on_its_own"  # what still runs there drives it no more
    if (winding := agent.winding) is not None:  # it may be over already
        winding.join(25)
    assert agent.winding is None and (tmp_path / "onboard" / "done.json").exists()
    assert isinstance(raw, Mock)


def test_an_emergency_stop_at_the_cockpit_holds_when_the_robot_is_on_its_own(tmp_path):
    ck, c = make(tmp_path / "cockpit")
    line, made = Line(c), []

    def make_cockpit(channels):
        made.append(Cockpit(Config(data_dir=tmp_path / "robot", web_dir=tmp_path / "web"), MockAdapter()))
        made[-1].start = lambda: None
        return made[-1]
    agent = Agent(AgentConfig(cockpit="", token=TOKEN, data_dir=tmp_path / "robot"), make_cockpit=make_cockpit, post=line)
    for stopped in (True, False):  # the second time on its own it was released: the first is not carried along
        ck.teleop.latch("ann") if stopped else ck.teleop.release_estop()
        line.up = True
        while agent.winding is not None:
            time.sleep(0.05)
        agent.round()
        while agent.winding is not None:
            time.sleep(0.05)
        agent.round()  # the one after handing back brings what the cockpit does now
        line.up = False
        agent.last_ok -= 1000
        agent.round()
        assert (made[-1].teleop.estop is not None) == stopped
    agent.close()
    ck.close()
