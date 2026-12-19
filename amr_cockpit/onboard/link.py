"""The cockpit's end of the link with its robot's onboard agent (docs/onboard.md).

The agent on the robot asks for a lease every few seconds. Each answer says the cockpit is there and brings the
settings that changed (mirror.py), the sealed channels when they changed, the channels' key (secret.py) and what the
cockpit is doing, which the agent carries on with if the leases stop. When none has been asked for in LEASE_S, the
robot is on its own: the cockpit sends it nothing (gate.py) until the agent asks again, so the two never drive it at
once. After the agent took over, its records come back here (take_records).
"""
from __future__ import annotations

import hmac
import io
import json
import os
import re
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

from . import mirror, secret

LEASE_S = 120.0  # no lease asked for this long: the robot is on its own
ASK_S = 5.0  # how often the agent asks
RECORD_UPLOAD_MAX = 300_000_000  # bytes in one zip the agent sends; it sends a record at a time
RECORD_MAX = 2_000_000_000  # bytes unpacked, at most


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} onboard: {msg}", flush=True)


class OnboardLink:
    """`robot_host()`: the robot's address, the only one the key is given to (None: any). `doing()`: what the
    cockpit is doing, for the agent to carry on with. `channels()`: the channels as stored (notify.ChannelStore)."""

    def __init__(self, data_dir: Path, token: str, robot_host: Callable[[], str | None] = lambda: None,
                 doing: Callable[[], dict] = dict, channels: Callable[[], dict] = dict, lease_s: float = LEASE_S):
        self.data_dir, self.token, self.lease_s = data_dir, token, lease_s
        self.robot_host, self.doing, self.channels = robot_host, doing, channels
        self.dir = data_dir / "onboard"
        self.lock = threading.Lock()
        self.polled_at: float | None = None
        self.taken_back = False  # the user took the robot back from an agent that stopped asking
        self.on_own_since: float | None = None
        self.agent: dict = {}  # what the agent said of itself in its last ask
        self.refused: str | None = None  # the last address the key was not given to (said once in the log)
        self.changed: Callable[[bool], None] = lambda own: None  # told when the robot goes on its own or comes back

    # ---------- whose robot it is ----------
    def seen(self) -> bool:
        """Whether an agent ever asked for a lease here: without one, nothing changes from a cockpit without it."""
        return (self.dir / "seen").exists()

    def on_own(self, now: float | None = None) -> bool:
        """Whether the robot is on its own: an agent asked here before and has not in LEASE_S (or, since this
        cockpit started, not yet), or still drives it; and nobody took the robot back."""
        if self.taken_back or not self.seen():
            return False
        now = time.time() if now is None else now
        # the agent says it still drives the robot: it lets go on the answer it gets and says so on its next ask
        return self.polled_at is None or now - self.polled_at > self.lease_s or bool(self.agent.get("in_control"))

    def take_back(self) -> None:
        """The robot is the cockpit's again although the agent has not asked: it stopped, or cannot ask."""
        with self.lock:
            self.taken_back = True
        _log("taken back without the agent")
        self.check()

    def check(self) -> None:
        """Tells `changed` when the robot went on its own or came back since the last check (any thread, often)."""
        own = self.on_own()
        with self.lock:
            was = self.on_own_since is not None
            if own == was:
                return
            self.on_own_since = time.time() if own else None
        _log("the robot is on its own" if own else "the robot is the cockpit's again")
        self.changed(own)

    # ---------- the lease ----------
    def key(self) -> bytes:
        p = self.dir / "key"
        if not p.exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(secret.new_key())
        return p.read_bytes()

    def lease(self, client: str, ask: dict) -> dict:
        """The answer to an agent's ask: `ask` has `have` (its files' manifest), `channels` (the revision of the
        sealed channels it has) and `agent` (what it is doing: in control, records waiting)."""
        now = time.time()
        with self.lock:
            self.polled_at = now
            self.taken_back = False
            self.agent = ask.get("agent") or {}
        if not self.seen():
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "seen").write_text(str(now))
            _log(f"an agent asked from {client} for the first time")
        self.check()
        send, gone = mirror.changes(self.data_dir, ask.get("have") or {})
        out: dict = {"lease_s": self.lease_s, "ask_s": ASK_S, "now": now, "tz": local_zone(), "doing": self.doing(),
                     "send": send, "gone": gone}
        host = self.robot_host()
        if host is not None and host != client and self.refused != client:
            self.refused = client
            _log(f"an agent asks from {client}, not the robot's address {host}: it gets no key for the channels")
        if secret.available() and (host is None or host == client):
            key = self.key()
            out["key"] = secret.seal(secret.link_key(self.token), key, b"key")
            doc = json.dumps(self.channels(), sort_keys=True).encode()
            rev = hmac.new(key, doc, "sha256").hexdigest()[:16]  # changes with them, says nothing of them
            if ask.get("channels") != rev:
                out["channels"] = {"rev": rev, "sealed": secret.seal(key, doc, b"channels")}
        return out

    # ---------- the agent's records ----------
    def take_records(self, data: bytes) -> tuple[list[str], dict[str, list[str]]]:
        """Brings in a zip of the agent's runs and sessions, each a folder that is not here yet (one that is, is
        left as it is); and `schedule_done.json`, the scheduled times it handled. The folders taken, e.g.
        ["patrol/runs/20261218-230500", "sentry/20261218-220001"], and those times (scheduler.Scheduler.done)."""
        taken: dict[str, bool] = {}  # folder -> bring it in
        done: dict[str, list[str]] = {}
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > RECORD_MAX:
                raise ValueError("records too large")
            for info in z.infolist():
                name = info.filename
                if name == DONE_FILE:
                    got = json.loads(z.read(info))
                    done = {str(k): [str(t) for t in v] for k, v in got.items() if isinstance(v, list)}
                    continue
                folder = record_folder(name)
                if info.is_dir() or folder is None:
                    continue
                if folder not in taken:
                    taken[folder] = not (self.data_dir / folder).exists()
                    if not taken[folder]:
                        _log(f"{folder} is here already: the robot's is left out")
                if taken[folder]:
                    dest = self.data_dir / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(z.read(info))
        got = sorted(f for f, yes in taken.items() if yes)
        if got:
            _log(f"took the robot's records: {', '.join(got)}")
        return got, done


def local_zone() -> str:
    """This machine's time zone, for the agent to keep the same clock (the robot's may be set to another zone): its
    name where the system has one, else its offset as a POSIX TZ ("<+08>-8")."""
    tz = os.environ.get("TZ", "")
    if tz:
        return tz
    try:
        real = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in real:
            return real.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    off = -(time.altzone if time.daylight and time.localtime().tm_isdst else time.timezone)
    h, m = divmod(abs(off) // 60, 60)
    sign = "+" if off >= 0 else "-"
    name = f"{sign}{h:02d}{m:02d}" if m else f"{sign}{h:02d}"
    return f"<{name}>{'-' if off >= 0 else '+'}{h}" + (f":{m:02d}" if m else "")


DONE_FILE = "schedule_done.json"
_RUN = re.compile(r"[A-Za-z0-9_.-]{1,80}")
_SESSION = re.compile(r"\d{8}-\d{6}")


def record_folder(name: str) -> str | None:
    """The record a file in the agent's zip belongs to: a patrol run's or sentry session's folder; None: neither."""
    parts = name.split("/")
    if len(parts) >= 4 and parts[:2] == ["patrol", "runs"] and _RUN.fullmatch(parts[2]) and parts[2] not in (".", ".."):
        rest = parts[3:]
        folder = "/".join(parts[:3])
    elif len(parts) >= 3 and parts[0] == "sentry" and _SESSION.fullmatch(parts[1]):
        rest = parts[2:]
        folder = "/".join(parts[:2])
    else:
        return None
    return folder if all(p not in ("", ".", "..") for p in rest) else None
