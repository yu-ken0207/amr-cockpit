"""How the robot has been: battery, whether it could be reached, errors, charging and patrols, over time.

A sample a minute, and an event the moment something changes: the robot cannot be reached or is back, an error
shows or clears, charging starts or stops, the cockpit starts. One file a day (data/health/YYYY-MM-DD.jsonl, local
dates), kept HEALTH_DAYS days. The page shows a window of it (Health): the battery over time, when the robot could
not be reached, had an error or was patrolling, and which errors keep coming back. Only time the cockpit ran is
counted: while it was off, nothing was watching.
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from . import protocol as P

SAMPLE_S = 60.0
CHECK_S = 2.0
STALE_S = 10.0  # no status from the robot for this long: it cannot be reached
OFFLINE_TELL_S = 600.0  # unreachable this long, it is told (a reboot or a short Wi-Fi drop is not)
JUMP_OUT_S = 60.0  # out of reach this long (a restart of its own, not a short Wi-Fi drop)...
JUMP_M = 3.0  # ...and back this far from where it stood, off its dock: it may not know where it is any more
STARTUP_S = 15.0  # the robot gets this long to report after the cockpit starts, before anything is written down
HEALTH_DAYS = 90
MAX_POINTS = 1500  # a window is shown in at most this many steps
MAX_EVENTS = 300
CHARGE_KNOWN = 0.5  # of the percents still to charge, how many must have been seen charging to say how long it takes
DRAIN_DAYS = 14  # battery use while driving is measured over this many days...
DRAIN_MIN_MIN = 20.0  # ...from at least this many minutes of it, or taken as DRAIN_DEFAULT
DRAIN_DEFAULT = 1.0  # % a minute: a Kachaka Pro patrolling or driving to a place, 2026-11-09 to 11 (0.93 and 1.00)


class HealthLog:
    def __init__(self, data_dir: Path, robot, patrolling: Callable[[], bool],
                 offline: Callable[[bool, float], None] = lambda back, since: None):
        """`offline(back, since)`: told when the robot has been unreachable for OFFLINE_TELL_S since `since`
        (back False), and when it answers again after that (back True). On 2026-11-14 a power cut left the office
        Wi-Fi down for two days, and four scheduled patrols went by with nobody told."""
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.dir = Path(data_dir) / "health"
        self.robot = robot
        self.patrolling = patrolling
        self.offline = offline
        self.lock = threading.Lock()
        self._per_percent: tuple[float, dict[int, float]] | None = None  # when it was worked out, minutes of charging by percent
        self.last: dict | None = None  # what the last check saw
        self.texts: dict[int, dict[str, str]] = {}
        self.down_since: float | None = None  # unreachable since (the cockpit's start, when it never answered)
        self.down_told = False
        self.stood: tuple[float, float] | None = None  # where the robot last said it stood, while it answered
        self.back: tuple[float, float, tuple[float, float]] | None = None  # back at, after this long, from there
        # Back off its dock and somewhere else than it stood: {"at", "m", "minutes"}, until it charges again. On
        # 2026-12-02 a Kachaka restarted itself 11 m from its dock (it does every night, about 03:05, for four
        # minutes), said afterwards it stood 11.5 m further west, and no way home was found from there.
        self.jumped: dict | None = None

    def close(self) -> None:
        """End the loops start() began, within a round (the server's shutdown, and tests)."""
        self.closed.set()

    def start(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._prune()
        self._write({"t": time.time(), "event": "started"})
        threading.Thread(target=self._loop, daemon=True, name="health").start()

    # ---------- recording ----------
    def _loop(self) -> None:
        self.closed.wait(STARTUP_S)  # not yet heard from is not out of reach
        next_sample, day = 0.0, date.today()
        while not self.closed.is_set():
            now = time.time()
            try:
                seen = self.check(now)
                if now >= next_sample:
                    self._write({"t": now, **seen})
                    next_sample = now + SAMPLE_S
                if date.today() != day:
                    day = date.today()
                    self._prune()
            except Exception as e:  # noqa: BLE001  a bad read must not end the record
                print(f"{time.strftime('%H:%M:%S')} health: {type(e).__name__}: {e}", flush=True)
            self.closed.wait(CHECK_S)

    def check(self, now: float) -> dict:
        """What the robot looks like now; changes since the last check are written down as events."""
        status_t, status = self.robot.get("status")
        up = status is not None and now - status_t <= STALE_S
        status = status if up else None
        seen = {
            "up": up,
            "battery": status.get("battery") if status else None,
            "power": status.get("power") if status else None,
            "errors": sorted({int(e["code"]) for e in (status or {}).get("errors") or []}),
            "patrol": bool(self.patrolling()),
            "command": bool(status and status.get("command")),
        }
        before = self.last
        self.last = seen
        self._jump(up, now, seen["power"] in ("charging", "full"))
        self._tell_offline(up, now)
        if before is None:
            return seen
        if before["up"] != up:
            self._write({"t": now, "event": "reachable" if up else "unreachable"})
        if not up:
            return seen
        new = [c for c in seen["errors"] if c not in before["errors"]]
        gone = [c for c in before["errors"] if c not in seen["errors"]] if before["up"] else []
        if new:
            self._write({"t": now, "event": "error", "codes": new, "texts": {str(c): self._texts(c) for c in new}})
        if gone:
            self._write({"t": now, "event": "error_cleared", "codes": gone})
        charging = seen["power"] in ("charging", "full")
        if before["up"] and before["power"] is not None and (before["power"] in ("charging", "full")) != charging:
            self._write({"t": now, "event": "charging" if charging else "discharging", "battery": seen["battery"]})
        return seen

    def _jump(self, up: bool, now: float, charging: bool) -> None:
        """Where the robot says it stands, before it went silent and after: see `jumped`."""
        if not up:
            return
        at, pose = self.robot.get("pose")
        if charging:
            self.jumped = self.back = None
        elif self.down_since is not None and self.stood is not None and now - self.down_since >= JUMP_OUT_S:
            self.back = (now, now - self.down_since, self.stood)
        if pose is None or now - at > STALE_S:
            return
        if self.back is not None and at >= self.back[0]:  # the first it says since it is back
            _, out, stood = self.back
            self.back = None
            m = math.hypot(pose[0] - stood[0], pose[1] - stood[1])
            if m >= JUMP_M:
                self.jumped = {"at": now, "m": round(m, 1), "minutes": round(out / 60)}
                print(f"{time.strftime('%H:%M:%S')} health: back after {out / 60:.0f} min and {m:.1f} m from where "
                      f"it stood ({stood[0]:.2f}, {stood[1]:.2f}) -> ({pose[0]:.2f}, {pose[1]:.2f})", flush=True)
        self.stood = (float(pose[0]), float(pose[1]))

    def _tell_offline(self, up: bool, now: float) -> None:
        if not up:
            if self.down_since is None:
                self.down_since = now
            if not self.down_told and now - self.down_since >= OFFLINE_TELL_S:
                self.down_told = True
                self.offline(False, self.down_since)
            return
        if self.down_told:
            self.offline(True, self.down_since)
        self.down_since, self.down_told = None, False

    def _texts(self, code: int) -> dict[str, str]:
        if code not in self.texts:
            try:
                self.texts[code] = dict(self.robot.error_texts(code) or {})
            except Exception:  # noqa: BLE001  the robot could not say
                self.texts[code] = {}
        return self.texts[code]

    def _write(self, row: dict) -> None:
        path = self.dir / f"{datetime.fromtimestamp(row['t']).date().isoformat()}.jsonl"
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")

    def _prune(self) -> None:
        cut = (date.today() - timedelta(days=HEALTH_DAYS)).isoformat()
        for p in self.dir.glob("*.jsonl"):
            if p.stem < cut:
                p.unlink(missing_ok=True)

    # ---------- reading ----------
    def rows(self, since: float, until: float) -> list[dict]:
        first, last = datetime.fromtimestamp(since).date(), datetime.fromtimestamp(until).date()
        out = []
        day = first
        while day <= last:
            path = self.dir / f"{day.isoformat()}.jsonl"
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # a line cut short when the machine went off
                if since <= row.get("t", 0) <= until:
                    out.append(row)
            day += timedelta(days=1)
        return out

    def drain_per_min(self, now: float | None = None) -> float:
        """Battery used a minute while driving (a patrol or a command), from consecutive samples off the charger."""
        until = time.time() if now is None else now
        used = minutes = 0.0
        prev = None
        for r in self.rows(until - DRAIN_DAYS * 86400, until):
            if r.get("battery") is None:
                continue
            if prev is not None and 30 < r["t"] - prev["t"] < 400 and r.get("power") == prev.get("power") == "discharging" \
                    and (r.get("patrol") or r.get("command")):
                used += prev["battery"] - r["battery"]
                minutes += (r["t"] - prev["t"]) / 60
            prev = r
        return used / minutes if minutes >= DRAIN_MIN_MIN and used > 0 else DRAIN_DEFAULT

    def minutes_to_full(self, level: int, now: float | None = None) -> float | None:
        """How long charging from `level` to full takes, from how long each percent took over the last days (the last ones take
        longer); None while too little of it has been seen. Worked out anew every quarter of an hour."""
        until = time.time() if now is None else now
        if self._per_percent is None or until - self._per_percent[0] > 900:
            minutes: dict[int, float] = {}
            gained: dict[int, int] = {}
            prev = None
            for r in self.rows(until - DRAIN_DAYS * 86400, until):
                if r.get("battery") is None:
                    continue
                if prev is not None and 30 < r["t"] - prev["t"] < 400 and r.get("power") == prev.get("power") == "charging":
                    b, up = prev["battery"], r["battery"] - prev["battery"]
                    for k in range(b, b + max(up, 1)):
                        minutes[k] = minutes.get(k, 0.0) + (r["t"] - prev["t"]) / 60 / max(up, 1)
                        gained[k] = gained.get(k, 0) + (up > 0)
                prev = r
            self._per_percent = until, {k: minutes[k] / gained[k] for k in minutes if gained[k]}
        known = self._per_percent[1]
        ahead = [known[k] for k in range(level, 100) if k in known]
        return sum(ahead) / len(ahead) * (100 - level) if len(ahead) >= CHARGE_KNOWN * (100 - level) else None

    def window(self, hours: float, now: float | None = None) -> P.HealthDoc:
        until = time.time() if now is None else now
        since = until - hours * 3600
        return summarize(self.rows(since, until), since, until)


def summarize(rows: list[dict], since: float, until: float) -> P.HealthDoc:
    """A window of the record: samples in steps (at most MAX_POINTS), the events, and the errors that came back."""
    step = max(SAMPLE_S, (until - since) / MAX_POINTS)
    step = float(min((s for s in (60, 120, 300, 600, 900, 1800, 3600) if s >= step), default=3600))
    samples = [r for r in rows if "event" not in r]
    events = [r for r in rows if "event" in r]
    buckets: dict[int, list[dict]] = {}
    for r in samples:
        buckets.setdefault(int((r["t"] - since) // step), []).append(r)
    points = []
    for k in sorted(buckets):
        rs = buckets[k]
        battery = next((r["battery"] for r in reversed(rs) if r.get("battery") is not None), None)
        points.append(P.HealthPoint(
            t=since + k * step, battery=battery,
            up=sum(r["up"] for r in rs) / len(rs),
            charging=sum(r.get("power") in ("charging", "full") for r in rs) / len(rs),
            patrol=sum(bool(r.get("patrol")) for r in rs) / len(rs),
            error=sum(bool(r.get("errors")) for r in rs) / len(rs)))
    errors: dict[int, P.HealthErrorSummary] = {}
    for e in events:
        if e["event"] != "error":
            continue
        for code in e.get("codes", []):
            texts = (e.get("texts") or {}).get(str(code), {})
            got = errors.get(code)
            if got is None:
                errors[code] = P.HealthErrorSummary(code=code, texts=texts, times=1, last=e["t"])
            else:
                errors[code] = got.model_copy(update={"times": got.times + 1, "last": max(got.last, e["t"]),
                                                      "texts": got.texts or texts})
    batteries = [r["battery"] for r in samples if r.get("up") and r.get("battery") is not None]
    return P.HealthDoc(
        since=since, until=until, step=step, points=points,
        events=[P.HealthEvent(t=e["t"], kind=e["event"], codes=e.get("codes", []), battery=e.get("battery"),
                              texts={str(k): v for k, v in (e.get("texts") or {}).items()})
                for e in sorted(events, key=lambda e: -e["t"])[:MAX_EVENTS]],
        errors=sorted(errors.values(), key=lambda e: (-e.times, -e.last)),
        samples=len(samples),
        up_share=sum(r["up"] for r in samples) / len(samples) if samples else None,
        patrol_minutes=sum(bool(r.get("patrol")) for r in samples) * SAMPLE_S / 60,
        battery_low=min(batteries) if batteries else None,
    )
