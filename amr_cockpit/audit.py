"""The audit log: who signed in, drove, started or stopped what, and changed which setting, when and from where
(docs/audit.md). What only shows something is not kept; nor are the bodies of requests (passwords, tokens).

One JSON line an entry, a file a month under data/audit/, kept for a year. Driving by hand is one entry from taking
the controls to letting go, with how far the robot went, not every key.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .protocol import AuditEntry

KEEP_MONTHS = 12  # this month and the twelve before it
DRIVE_TICK_S = 1.0
# messages from the page that are not kept: many a second, only showing something, or kept as a drive
QUIET_MESSAGES = frozenset({"ping", "keys", "speed", "tof", "frames_seen", "state_seen", "take", "drop", "assistant_view"})
# previews, cameras, what a page overhears (a stop or a sentence of it is kept as one typed); sign-in said apart
QUIET_PATHS = re.compile(r"/api/(route|webrtc/[^/]+|assistant/overhear|login|login/phone)")


def _log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), f"audit: {msg}", flush=True)


def device(user_agent: str) -> str:
    """The kind of device and browser, from a User-Agent: what a security review asks, no more."""
    ua = user_agent or ""
    system = next((name for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                          ("Windows", "Windows"), ("Macintosh", "Mac"), ("CrOS", "ChromeOS"),
                                          ("Linux", "Linux")) if key in ua), "")
    browser = next((name for key, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                           ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
                                           ("python", "Python"), ("curl/", "curl")) if key in ua), "")
    return " ".join(x for x in (system, browser) if x) or (ua[:40] if ua else "")


class AuditLog:
    """`pose()` is where the robot is (x, y, yaw) or None, `owner()` the page that has the controls, if any: a drive
    is kept from one to the other."""

    def __init__(self, data_dir: Path, pose: Callable[[], tuple | None] = lambda: None,
                 owner: Callable[[], str | None] = lambda: None):
        self.dir = Path(data_dir) / "audit"
        self.pose, self.owner = pose, owner
        self.lock = threading.Lock()
        self.pages: dict[str, dict] = {}  # page id -> who, role, ip, device
        self.drive: dict | None = None  # the page driving: since, how far, the last pose
        self.closed = threading.Event()
        self.prune()

    # ---------- keeping ----------
    def record(self, who: str, role: str, ip: str, dev: str, action: str, what: str = "", detail: str = "",
               ok: bool = True, at: float | None = None) -> AuditEntry:
        e = AuditEntry(at=round(time.time() if at is None else at, 3), who=who, role=role, ip=ip, device=dev,
                       action=action, what=what[:200], detail=detail[:500], ok=ok)  # type: ignore[arg-type]
        line = e.model_dump_json() + "\n"
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.dir / f"{datetime.fromtimestamp(e.at):%Y-%m}.jsonl", "a", encoding="utf-8") as f:
                f.write(line)
        return e

    def page(self, client: str, who: str, role: str, ip: str, dev: str) -> None:
        """A page connected: its messages and drives are kept as this person's."""
        with self.lock:
            self.pages[client] = {"who": who, "role": role, "ip": ip, "dev": dev}

    def page_gone(self, client: str) -> None:
        self.tick()  # a drive it had ends now
        with self.lock:
            self.pages.pop(client, None)

    def message(self, client: str, kind: str, detail: dict | None = None, ok: bool = True) -> None:
        """A message from a page that changes something: a command, the stop button, a setting of the moment."""
        if kind in QUIET_MESSAGES:
            return
        with self.lock:
            p = self.pages.get(client)
        if p is None:
            return
        text = json.dumps(detail, ensure_ascii=False, separators=(",", ":")) if detail else ""
        self.record(p["who"], p["role"], p["ip"], p["dev"], "command", kind, text, ok)

    # ---------- drives ----------
    def tick(self, now: float | None = None) -> None:
        """Follow the page with the controls: how far it drives, and the drive kept once it lets go."""
        now = time.time() if now is None else now
        owner = self.owner()
        pose = self.pose()
        with self.lock:
            d = self.drive
            if d is not None and pose is not None and d["last"] is not None:
                d["m"] += math.hypot(pose[0] - d["last"][0], pose[1] - d["last"][1])
            if d is not None:
                d["last"] = pose or d["last"]
            ended = d if d is not None and d["client"] != owner else None
            if ended is not None:
                self.drive = None
            started = owner is not None and owner in self.pages and (self.drive is None)
            if started:
                self.drive = {"client": owner, "since": now, "m": 0.0, "last": pose, **self.pages[owner]}
        if ended is not None:
            self.record(ended["who"], ended["role"], ended["ip"], ended["dev"], "drive", "drive",
                        json.dumps({"from": round(ended["since"], 1), "to": round(now, 1), "m": round(ended["m"], 1)}),
                        at=ended["since"])

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="audit").start()

    def close(self) -> None:
        self.closed.set()

    def _loop(self) -> None:
        last_prune = time.time()
        while not self.closed.wait(DRIVE_TICK_S):
            try:
                self.tick()
                if time.time() - last_prune > 86400:
                    last_prune = time.time()
                    self.prune()
            except Exception as e:  # noqa: BLE001  the next round tries again
                _log(f"{type(e).__name__}: {e}")

    # ---------- reading ----------
    def prune(self, now: float | None = None) -> None:
        """Months older than a year go."""
        d = datetime.fromtimestamp(time.time() if now is None else now)
        oldest = d.year * 12 + d.month - 1 - KEEP_MONTHS
        for f in self.dir.glob("*.jsonl") if self.dir.is_dir() else []:
            m = re.fullmatch(r"(\d{4})-(\d{2})\.jsonl", f.name)
            if m and int(m[1]) * 12 + int(m[2]) - 1 < oldest:
                f.unlink(missing_ok=True)

    def entries(self, since: float, until: float, who: str | None = None, action: str | None = None,
                limit: int = 5000) -> list[AuditEntry]:
        """Newest first, at most `limit`."""
        a, b = datetime.fromtimestamp(since), datetime.fromtimestamp(until)
        months = []
        y, m = a.year, a.month
        while (y, m) <= (b.year, b.month):
            months.append(f"{y:04d}-{m:02d}.jsonl")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        out: list[AuditEntry] = []
        for name in months:
            path = self.dir / name
            if not path.exists():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    e = AuditEntry.model_validate_json(line)
                except ValueError:
                    continue
                if since <= e.at < until and (who is None or e.who == who) and (action is None or e.action == action):
                    out.append(e)
        out.sort(key=lambda e: e.at, reverse=True)  # a drive is written when it ends, dated when it began
        return out[:limit]

def to_csv(entries: list[AuditEntry]) -> bytes:
    """A spreadsheet's worth, oldest first, with a BOM so it opens right."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["time", "who", "role", "ip", "device", "action", "what", "detail", "ok"])
    for e in reversed(entries):
        w.writerow([datetime.fromtimestamp(e.at).isoformat(timespec="seconds"), e.who, e.role, e.ip, e.device, e.action,
                    e.what, e.detail, "yes" if e.ok else "no"])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
