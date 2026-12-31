"""Send the robot home when it is off its dock with nothing driving it, or its battery runs low.

A robot that runs flat away from its dock needs someone on site, so this runs even with no page open, and over
every mode: it does not ask what has the robot, only whether the robot is being driven.

  left standing   off the dock and for `away_sec` no command ran, no route was driven and nobody drove: whatever
                  has it is stood down and it goes home. On 2026-11-25 a patrol's route died between two stops,
                  the patrol stayed "running" all night, and the robot stood there until its battery was flat.
  low battery     at `threshold` or lower it goes home whatever runs, once nobody has driven it by hand for
                  `idle_sec`; a mode gets LOW_GRACE_S to end by itself, and a drive home already under way is left.
  again           still off the dock `retry_sec` after it was sent, with nothing driving it: sent again, as often
                  as it takes; the first time that is told as a failure.
  flat            at `flat` or lower off the dock: told, once.

An emergency stop is someone's wish that it stand where it is: it is not moved (and told when nearly flat).
With the cockpit not running, nothing here can do any of this, and the robot's own return has to. A Kachaka's
(auto homing, on by default) was measured on 2026-11-26: sent to a place 1.9 m from its dock and left with no program
connected to it, it was back on the dock within 30 minutes, and a second time within 10. With the cockpit connected it
did not go: not in ten minutes that morning, nor in three and a half hours the night before. So the two do not
overlap: the cockpit's watch while it runs, the robot's own once it does not.

A cockpit that runs but hangs is the one case neither covers: still connected, it keeps the robot's own return
from acting, and its own watch does nothing. So each round of the watch tells systemd it is alive (alive below);
the unit's WatchdogSec restarts a cockpit that has stopped saying so, and the restarted one watches again.

So is "stay" (the page's button, for a demonstration say): it is not sent home for standing there, until STAY_HOUR
the next morning or until it is back on its dock; at low battery it goes home all the same.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import Callable

from .adapters.base import CommandResult, RobotAdapter
from .files import write_text
from .protocol import AutoHome
from .teleop import Teleop

STALE_S = 15.0  # a status older than this is of a robot that does not answer: nothing can be asked of it
LOW_GRACE_S = 60.0  # at low battery, what has the robot gets this long to end by itself before it is stood down
DRIVEN_S = 5.0  # driven by hand this recently, it is being driven
STAY_HOUR = 6  # asked to stay, it does until this hour comes round (local time)
ROLLING = (0.02, 0.05)  # m/s, rad/s: faster than this it is being driven, by whatever (following someone sends speeds)


def alive() -> None:
    """Tell systemd's watchdog this process is alive (sd_notify WATCHDOG=1). Nothing when not run by systemd with
    a watchdog set."""
    to = os.environ.get("NOTIFY_SOCKET")
    if not to:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(b"WATCHDOG=1", "\0" + to[1:] if to.startswith("@") else to)
    except OSError:
        pass  # said again next round


class AutoHomeWatch:
    """`go_home` is the cockpit's way home (routed around keep-out zones). `busy`: a mode has the robot, or a route
    is being driven. `driving`: something of the cockpit's is moving it now. `homing`: that is the way home.
    `stand_down(why)`: every mode lets go of the robot ("battery" or "idle"). `kept`: why it may stand where it is
    for now (a reason), or None. `tell(kind, **what)`: say what was done ("going_home", "home_failed", "flat")."""

    def __init__(self, robot: RobotAdapter, teleop: Teleop, go_home: Callable[[], CommandResult],
                 busy: Callable[[], bool] = lambda: False, threshold: int = 20, idle_sec: float = 60,
                 driving: Callable[[], bool] | None = None, homing: Callable[[], bool] = lambda: False,
                 stand_down: Callable[[str], None] = lambda why: None, kept: Callable[[], str | None] = lambda: None,
                 tell: Callable[..., None] = lambda kind, **what: None,
                 away_sec: float = 600, retry_sec: float = 300, flat: int = 10, kept_in: Path | None = None):
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.robot, self.teleop, self.go_home, self.busy = robot, teleop, go_home, busy
        self.driving, self.homing = driving or busy, homing
        self.stand_down, self.kept, self.tell = stand_down, kept, tell
        self.threshold, self.idle_sec = threshold, idle_sec
        self.away_sec, self.retry_sec, self.flat = away_sec, retry_sec, flat
        self.enabled = {"battery", "docking"} <= set(robot.features) and threshold > 0
        self.state = AutoHome(state="idle" if self.enabled else "off", threshold=threshold)
        self.active_at = time.time()  # when the robot was last on its dock or being driven
        self.low_since: float | None = None
        self.tries, self.tried_at, self.flat_told = 0, 0.0, False  # since it was last on its dock
        self.away_in: int | None = None  # seconds until it is sent home for standing there, while that is counted
        self.kept_in = kept_in  # where "stay" is kept over a restart
        self.stay_until: float | None = None
        if kept_in is not None and kept_in.exists():
            try:
                self.stay_until = json.loads(kept_in.read_text(encoding="utf-8")).get("stay_until")
            except (OSError, ValueError, AttributeError):  # damaged: it goes home as if nobody had asked it to stay
                print(f"{time.strftime('%H:%M:%S')} autohome: {kept_in.name} cannot be read and is left out", flush=True)

    def stay(self, on: bool, now: float | None = None) -> None:
        """Asked to stay where it stands (or no longer)."""
        now = time.time() if now is None else now
        until = None
        if on:
            at = time.localtime(now)
            until = time.mktime((at.tm_year, at.tm_mon, at.tm_mday + (at.tm_hour >= STAY_HOUR), STAY_HOUR, 0, 0, 0, 0, -1))
        self.stay_until = until
        if self.kept_in is not None:
            write_text(self.kept_in, json.dumps({"stay_until": until}))
        print(f"{time.strftime('%H:%M:%S')} autohome: " + (f"asked to stay until {time.strftime('%m-%d %H:%M', time.localtime(until))}"
                                                            if on else "no longer asked to stay"), flush=True)

    def view(self) -> AutoHome:
        """The state, for the page."""
        return self.state.model_copy(update={"away_in": self.away_in, "stay_until": self.stay_until})

    def close(self) -> None:
        """End the loops start() began, within a round (the server's shutdown, and tests)."""
        self.closed.set()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="autohome").start()

    def _loop(self) -> None:
        while not self.closed.is_set():
            self.closed.wait(5)
            alive()  # each round, whatever the robot: a round that never ends is a cockpit to be restarted
            if not self.enabled:
                continue
            try:
                self.check()
            except Exception as e:  # noqa: BLE001  the watch over everything else must not end on a bug of its own
                print(f"{time.strftime('%H:%M:%S')} autohome: check failed: {type(e).__name__}: {e}", flush=True)

    def check(self) -> None:
        at, s = self.robot.get("status")
        now = time.time()
        if not s or s["battery"] is None or now - at > STALE_S:
            return
        idle = AutoHome(state="idle", threshold=self.threshold)
        self.away_in = None
        if self.stay_until is not None and now >= self.stay_until:
            self.stay(False)
        if s["power"] in ("charging", "full"):
            self.state, self.active_at, self.low_since = idle, now, None
            self.tries, self.flat_told = 0, False
            if self.stay_until is not None:  # home: the next time out it is asked afresh
                self.stay(False)
            return
        battery = s["battery"]
        _, odom = self.robot.get("odom")
        rolling = bool(odom) and (abs(odom.get("v") or 0.0) > ROLLING[0] or abs(odom.get("w") or 0.0) > ROLLING[1])
        moving = bool(s["command"]) or rolling or self.driving() or now - self.teleop.drove_at < DRIVEN_S
        if moving:
            self.active_at = now
        if battery <= self.flat and not self.flat_told:
            self.flat_told = True
            self.tell("flat", battery=battery, stopped=self.teleop.estop is not None)
        low = battery <= self.threshold
        if low:
            self.low_since = self.low_since or now
        elif battery > self.threshold + 5:
            self.low_since = None
            if self.state.state != "idle" and not self.tries:
                self.state = idle
        if self.teleop.estop is not None:
            return  # someone stopped the robot on purpose
        if self.tries:  # sent home since it left the dock, and not there
            if moving or now - max(self.active_at, self.tried_at) < self.retry_sec:
                return
            why = "battery" if low else "idle"
        elif low:
            quiet = now - self.teleop.drove_at
            if quiet < self.idle_sec:
                self.state = AutoHome(state="waiting", reason="idle_wait", seconds=int(self.idle_sec - quiet),
                                      threshold=self.threshold)
                return
            if self.homing() or ((s["command"] or self.busy()) and now - self.low_since < LOW_GRACE_S):
                self.state = AutoHome(state="waiting", reason="command_running", threshold=self.threshold)
                return
            why = "battery"
        elif self.stay_until is not None or self.kept() is not None:
            return
        elif now - self.active_at >= self.away_sec:
            why = "idle"
        else:
            self.away_in = int(self.away_sec - (now - self.active_at))
            return
        if self.tries == 1:  # the tries after it are not told: nearly flat is (on 2026-12-02, forty in a night)
            self.tell("home_failed", why=why, battery=battery, tries=self.tries)
        try:
            self.stand_down(why)
            self.teleop.hand_over()
            ok = self.go_home().ok
        except Exception:  # noqa: BLE001  network trouble: tried again after retry_sec
            ok = False
        self.tries, self.tried_at, self.active_at = self.tries + 1, now, now
        if self.tries == 1:
            self.tell("going_home", why=why, battery=battery, sent=ok, away_min=round(self.away_sec / 60),
                      retry_min=round(self.retry_sec / 60), floor=self.threshold)
        if low:
            self.state = AutoHome(state="sent" if ok else "waiting", reason="sent" if ok else "failed", threshold=self.threshold)
        print(f"{time.strftime('%H:%M:%S')} {'battery ' + str(battery) + '%' if why == 'battery' else 'left standing off the dock'}"
              f": return home {'sent' if ok else 'failed'} ({self.tries})", flush=True)
