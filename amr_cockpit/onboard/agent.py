"""The robot's onboard agent (docs/onboard.md): it runs on the robot and asks the cockpit for a lease every few
seconds. While the answers come, it only keeps a copy of the settings (mirror.py) and of the sealed channels, and
knows what the cockpit is doing. When none has come for the lease's length, it takes the robot over: it starts a
cockpit of its own here, on that copy, which carries on with what the cockpit was doing (a patrol from the stop it
was at, the sentry), or else sends the robot home; scheduled patrols and the sentry's hours go on as set. When an
answer comes again it hands the robot back, at once, and then sends what it did to the cockpit.

The channels' key comes with each answer, sealed with the token, and is kept in memory only: on the robot's disk the
channels are sealed. Started again while the cockpit cannot be reached, it has no key, so what it sees is told
when its records come back.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import threading
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..files import write_text
from ..notify import KINDS, ChannelStore
from . import mirror, secret
from .gate import Gated
from .link import ASK_S, DONE_FILE, LEASE_S, RECORD_UPLOAD_MAX, record_folder

MAP_WAIT_S = 60.0  # after taking over, how long the map may take to come before it acts without
LET_GO_S = 20.0  # handing back: how long what runs may take to stop


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} onboard agent: {msg}", flush=True)


@dataclass
class AgentConfig:
    cockpit: str  # the cockpit's address, e.g. http://192.0.2.10:8960
    token: str  # the cockpit's [onboard] token
    robot: str = ""  # the robot's API; empty: as programs on the robot reach it (kachaka_api's own default)
    adapter: str = "kachaka"
    data_dir: Path = field(default_factory=lambda: Path("data"))
    timeout_s: float = 10.0  # one ask


def load(path: Path) -> AgentConfig:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    if not raw.get("cockpit") or not raw.get("token"):
        raise ValueError(f"{path}: needs cockpit and token")
    data = Path(path).parent / raw.get("data_dir", "data")
    return AgentConfig(cockpit=str(raw["cockpit"]).rstrip("/"), token=str(raw["token"]),
                       robot=str(raw.get("robot", "")), adapter=str(raw.get("adapter", "kachaka")),
                       data_dir=data.resolve(), timeout_s=float(raw.get("timeout_s", 10.0)))


class MemoryChannels(ChannelStore):
    """The channels in memory only, as the cockpit has them: never written to the robot's disk."""

    def __init__(self, doc: dict):  # noqa: super().__init__ would read and bring over files
        self.doc, self.lock, self.path = dict(doc), threading.Lock(), None

    def _write(self, doc: dict) -> None:
        self.doc = dict(doc)

    def all(self) -> dict[str, dict]:
        return {k: c for k, c in self.doc.items() if k in KINDS and isinstance(c, dict) and c.get("secret")}


class Agent:
    """`make_cockpit(channels)`: the cockpit it drives the robot with once on its own (tests give their own);
    `post(path, body, kind)`: one request to the cockpit, its answer as JSON (tests give their own)."""

    def __init__(self, cfg: AgentConfig, make_cockpit: Callable | None = None, post: Callable | None = None):
        self.cfg = cfg
        self.dir = cfg.data_dir / "onboard"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.make_cockpit = make_cockpit or self._cockpit
        self.post = post or self._post
        self.lease_s, self.ask_s = LEASE_S, ASK_S
        self.last_ok = time.time()  # starting counts as heard: this long from now without an answer, it takes over
        self.doing: dict = {}  # what the cockpit was doing, as its last answer said
        self.key: bytes | None = None  # the channels' key: in memory only
        self.ck = None  # its own cockpit while it drives the robot
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.sending = threading.Event()  # records are waiting to go
        self.reachable: bool | None = None
        self.winding: threading.Thread | None = None  # what ran while on its own, winding down after handing back

    # ---------- the loop ----------
    def run(self) -> None:
        _log(f"asking {self.cfg.cockpit} every {self.ask_s:g} s; on its own after {self.lease_s:g} s without an answer")
        threading.Thread(target=self._send_loop, daemon=True, name="onboard-records").start()
        while not self.closed.is_set():
            try:
                gave_back = self.round()
            except Exception as e:  # noqa: BLE001  a bad round must not end the agent
                _log(f"round failed: {type(e).__name__}: {e}")
                gave_back = False
            self.closed.wait(0.2 if gave_back else self.ask_s)  # handed back: say so at once

    def close(self) -> None:
        self.closed.set()
        self.sending.set()
        if self.ck is not None:
            self.hand_back()

    def round(self, now: float | None = None) -> bool:
        """One ask: an answer hands the robot back if it has it, and keeps the copy up to date; none for the
        lease's length, and it takes the robot over."""
        now = time.time() if now is None else now
        try:
            answer = self.post("/api/onboard/lease", json.dumps(self._ask()).encode(), "application/json")
        except (OSError, ValueError) as e:  # urllib's errors are OSErrors
            answer = None
            if self.reachable is not False:
                _log(f"the cockpit does not answer: {type(e).__name__}: {e}")
        self.reachable = answer is not None
        if answer is None:
            if self.ck is None and self.winding is None and now - self.last_ok > self.lease_s:
                self.take_over()
            return False
        self.last_ok = now
        gave_back = self.ck is not None
        if gave_back:
            self.hand_back()
        if self.winding is None:  # its files are its own until what ran here has wound down
            self._take(answer)
        if self._waiting():
            self.sending.set()
        return gave_back

    def _ask(self) -> dict:
        return {"have": mirror.manifest(self.cfg.data_dir), "channels": self._sealed().get("rev"),
                "agent": {"in_control": self.ck is not None, "records": len(self._waiting())}}

    def _take(self, answer: dict) -> None:
        self.lease_s = float(answer.get("lease_s", self.lease_s))
        self.ask_s = float(answer.get("ask_s", self.ask_s))
        self.doing = answer.get("doing") or {}
        mirror.apply(self.cfg.data_dir, answer.get("send") or {}, answer.get("gone") or [])
        if answer.get("key"):
            try:
                self.key = secret.open_sealed(secret.link_key(self.cfg.token), answer["key"], b"key")
            except ValueError:
                _log("the channels' key does not open with this token")
        if answer.get("channels"):
            write_text(self.dir / "channels.sealed", json.dumps(answer["channels"]), private=True)
        tz = answer.get("tz")
        if isinstance(tz, str) and tz and os.environ.get("TZ") != tz:  # scheduled times as the cockpit keeps them
            os.environ["TZ"] = tz
            time.tzset()
            _log(f"keeping the cockpit's time zone: {tz} (now {time.strftime('%H:%M')})")
        skew = time.time() - float(answer.get("now", time.time()))
        if abs(skew) > 60:
            _log(f"the robot's clock is {skew:+.0f} s off the cockpit's: scheduled times follow the robot's")

    def _sealed(self) -> dict:
        try:
            return json.loads((self.dir / "channels.sealed").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _channels(self) -> dict:
        sealed = self._sealed()
        if self.key is None or not sealed.get("sealed"):
            return {}
        try:
            return json.loads(secret.open_sealed(self.key, sealed["sealed"], b"channels"))
        except ValueError:
            return {}

    # ---------- taking over and handing back ----------
    def take_over(self) -> None:
        channels = self._channels()
        _log(f"no answer for {self.lease_s:g} s: the robot is on its own"
             f"{'' if channels else ' (no channels: what it sees is told when the records go back)'}")
        doing = dict(self.doing)
        with self.lock:
            self.ck = self.make_cockpit(channels)
        if doing.get("estop"):  # before anything here can drive: somebody stopped the robot, and it stays stopped
            self.ck.teleop.latch("cockpit")
        elif "estop" in doing:
            self.ck.teleop.release_estop()  # one kept here from an earlier time on its own, released since
        self.ck.start()
        threading.Thread(target=self._carry_on, args=(self.ck, doing), daemon=True, name="onboard-carry-on").start()

    def _carry_on(self, ck, doing: dict) -> None:
        """What the cockpit was doing, carried on: a patrol from the stop it was at, the sentry it had begun;
        else home. Scheduled patrols and the sentry's hours start by themselves. Stopped with the emergency stop, it
        stays where it is until somebody releases that at the cockpit."""
        if doing.get("estop"):
            _log("the emergency stop is on: staying where it is")
            return
        deadline = time.time() + MAP_WAIT_S
        while ck.map is None and time.time() < deadline and self.ck is ck:
            time.sleep(0.5)
        if self.ck is not ck:
            return
        p, s = doing.get("patrol"), doing.get("sentry")
        if p and doing.get("map") == ck.map_id:
            r = ck.start_patrol(p["route"], p.get("trigger", "manual"), from_stop=int(p.get("index", 0)))
            _log(f"carrying on with patrol {p['route']} from stop {int(p.get('index', 0)) + 1}: "
                 f"{'started' if r.ok else r.detail}")
            if r.ok:
                return
        if s:
            if s.get("trigger") == "manual":  # a scheduled one starts by itself, in its hours
                r = ck.sentry.begin()
                _log(f"carrying on with the sentry: {'started' if r.ok else r.detail}")
            return
        if not ck._on_dock():
            r = ck.go_home()
            _log(f"going home: {'sent' if r.ok else r.detail}")

    def hand_back(self) -> None:
        """The cockpit answers again: the robot is stopped and given back at once (nothing here commands it from
        then on, gate.py); what ran here winds down meanwhile, and its records and the scheduled times it handled
        go back once it has (_wind_down)."""
        with self.lock:
            ck, self.ck = self.ck, None
        if ck is None:
            return
        _log("the cockpit answers again: handing the robot back")
        ck.handing_back = True  # its commands are refused from here on (the robot is gated on it)
        ck.route.cancel()
        try:
            getattr(ck.robot, "wrapped", ck.robot).cancel()
        except Exception as e:  # noqa: BLE001  it may not answer: the cockpit drives it from here anyway
            _log(f"cancel failed: {type(e).__name__}")
        self.winding = threading.Thread(target=self._wind_down, args=(ck,), daemon=True, name="onboard-wind-down")
        self.winding.start()

    def _wind_down(self, ck) -> None:
        """What ran while on its own winds down after the robot was handed back; then its records can go."""
        ck._let_go("cockpit_back")
        ck.sentry.wake.set()
        deadline = time.time() + LET_GO_S
        while (ck.busy_with() not in (None, "robot_on_its_own") or ck.sentry.session is not None) \
                and time.time() < deadline:
            time.sleep(0.2)
        done = dict(ck.scheduler.done)
        ck.close()
        write_text(self.dir / "done.json", json.dumps(done))
        self.winding = None
        self.sending.set()

    # ---------- records ----------
    def _waiting(self) -> list[str]:
        """The records to send: its runs and sessions (the cockpit's are never copied here)."""
        if self.ck is not None or self.winding is not None:
            return []
        out = []
        for parent, depth in ((self.cfg.data_dir / "patrol" / "runs", "patrol/runs"), (self.cfg.data_dir / "sentry", "sentry")):
            if parent.is_dir():
                out += [f"{depth}/{d.name}" for d in sorted(parent.iterdir())
                        if d.is_dir() and record_folder(f"{depth}/{d.name}/x") is not None]
        return out

    def _send_loop(self) -> None:
        while not self.closed.is_set():
            self.sending.wait()
            self.sending.clear()
            if self.closed.is_set():
                return
            try:
                self.send_records()
            except (OSError, ValueError) as e:
                _log(f"records not sent yet: {type(e).__name__}: {e}")

    def send_records(self) -> None:
        """Each record in a zip of its own, the scheduled times with the first; a record the cockpit has is
        deleted here."""
        done_p = self.dir / "done.json"
        folders = self._waiting()
        if self.winding is not None:
            return
        if not folders and done_p.exists():
            folders = [None]
        for folder in folders:
            if self.ck is not None or self.winding is not None:
                return
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:  # photos are JPEG already
                if done_p.exists():
                    z.writestr(DONE_FILE, done_p.read_bytes())
                if folder is not None:
                    root = self.cfg.data_dir / folder
                    for f in sorted(root.rglob("*")):
                        if f.is_file():
                            z.write(f, f.relative_to(self.cfg.data_dir).as_posix())
            if buf.tell() > RECORD_UPLOAD_MAX:
                _log(f"{folder} is too large to send ({buf.tell() // 1_000_000} MB): kept here")
                continue
            got = self.post("/api/onboard/records", buf.getvalue(), "application/zip")
            done_p.unlink(missing_ok=True)
            if folder is not None:
                _log(f"sent {folder}{'' if folder in got.get('taken', []) else ' (the cockpit had it)'}")
                shutil.rmtree(self.cfg.data_dir / folder, ignore_errors=True)

    # ---------- the defaults: HTTP, and a cockpit for the robot ----------
    def _post(self, path: str, body: bytes, kind: str) -> dict:
        req = urllib.request.Request(self.cfg.cockpit + path, data=body, method="POST",
                                     headers={"Authorization": f"Bearer {self.cfg.token}", "Content-Type": kind})
        timeout = self.cfg.timeout_s if kind == "application/json" else max(self.cfg.timeout_s, 300)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise OSError(f"HTTP {e.code}") from None

    def _cockpit(self, channels: dict):
        from .. import adapters
        from ..config import Config
        from ..server import Cockpit, Shared
        options = {}
        if self.cfg.adapter == "kachaka":
            host, port = (self.cfg.robot, 26400) if self.cfg.robot else robot_inside()
            options = {"host": host, "port": port}
        cfg = Config(data_dir=self.cfg.data_dir, adapter=self.cfg.adapter, onboard=True, adapter_options=options)
        shared = Shared(cfg)
        shared.channels = MemoryChannels(channels)
        made: list = []  # the cockpit, once made: the robot refuses its commands once it hands the robot back
        robot = Gated(adapters.create(cfg.adapter, cfg.adapter_options), lambda: bool(made) and made[0].handing_back)
        made.append(Cockpit(cfg, robot, shared))
        return made[0]


def robot_inside() -> tuple[str, int]:
    """Where programs on a Kachaka reach its API: the default kachaka_api itself connects to."""
    import inspect

    import kachaka_api
    target = inspect.signature(kachaka_api.KachakaApiClient.__init__).parameters["target"].default
    host, _, port = str(target).rpartition(":")
    return host, int(port)
