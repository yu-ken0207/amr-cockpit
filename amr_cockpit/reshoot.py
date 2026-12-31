"""Auto re-shoot (docs/capture.md, Auto re-shoot): a capture plan's run, then re-shoots of what is still not
photographed clearly, every run's photos taken together, until enough is (`target`) or the rounds are used up.

After each run the runs so far are put together as one set (CaptureRunner.merge) and worked out as one: what counts
as photographed clearly, and where a turn would show what does not from a direction not seen yet, never where a run
could not turn. The next run turns only there, nearest first. Between runs the robot stays where it is, unless its
battery is under `charge_below`: then it charges on its dock up to `charge_to` first. Done, it goes home.
"""
from __future__ import annotations

import math
import re
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, get_args

from . import protocol as P
from .adapters.base import CommandResult, RobotAdapter
from .asked import only_while
from .files import write_text

POLL_S = 0.5
HOME_S = 300.0  # the way home: given up after this long
CHARGE_MAX_S = 4 * 3600.0  # charging up: given up after this long
NOT_CHARGING_S = 60.0  # home, but not charging this long: given up
SERIES_ID = re.compile(r"^\d{8}-\d{6}$")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} auto re-shoot: {msg}", flush=True)


def nearest_first(points: list[tuple[float, float]], start: tuple[float, float] | None) -> list[tuple[float, float]]:
    """The points in the order a walk from `start` to the nearest one not yet visited takes them."""
    left, out = list(points), []
    at = start or (left[0] if left else None)
    while left:
        k = min(range(len(left)), key=lambda i: math.dist(at, left[i]))
        at = left.pop(k)
        out.append(at)
    return out


class SeriesStore:
    """data/capture/series/<id>.json."""

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "capture" / "series"
        self.lock = threading.Lock()

    def save(self, s: P.CaptureSeries) -> None:
        if not SERIES_ID.match(s.id):
            raise ValueError("bad series id")
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            write_text(self.root / f"{s.id}.json", s.model_dump_json(indent=1))

    def all(self, limit: int = 30) -> list[P.CaptureSeries]:
        if not self.root.exists():
            return []
        out = []
        for f in sorted(self.root.glob("*.json"), reverse=True)[:limit]:
            try:
                out.append(P.CaptureSeries.model_validate_json(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def close_unfinished(self) -> None:
        """Series the server ran when it stopped: they ended then."""
        for s in self.all(limit=100):
            if s.outcome == "running":
                self.save(s.model_copy(update={"outcome": "stopped", "ended": s.ended or time.time(),
                                               "note": P.Note(code="server_restart")}))


class AutoReshoot:
    """For the server. `start_capture(settings, points, parent, plan_id, stay)` starts a capture run as
    Cockpit.start_capture does, on `capture` (the CaptureRunner); `go_home()` starts the way to the dock and
    `route_done(timeout)` waits for it."""

    def __init__(self, robot: RobotAdapter, capture, store: SeriesStore, start_capture: Callable[..., CommandResult],
                 go_home: Callable[[], CommandResult], route_done: Callable[[float], str]):
        self.robot, self.capture, self.store = robot, capture, store
        self.start_capture, self.go_home, self.route_done = start_capture, go_home, route_done
        self.lock = threading.Lock()
        self.live: P.CaptureSeriesLive | None = None
        self.stopping: str | None = None  # "home" or "halt", once asked to stop

    def start(self, plan_id: str, auto: P.CaptureAuto) -> CommandResult:
        with self.lock:
            if self.live is not None:
                return CommandResult(ok=False, detail="capture_running")
        r = self.start_capture(None, plan_id=plan_id, stay=True)
        if not r.ok:
            return r
        first = self.capture.live
        now = time.time()
        series = P.CaptureSeries(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), plan=plan_id,
                                 name=first.name if first else plan_id, auto=auto, started=now, outcome="running")
        with self.lock:
            self.stopping = None
            self.live = P.CaptureSeriesLive(id=series.id, plan=plan_id, name=series.name, round=0, rounds=auto.rounds, share=None,
                                            target=auto.target, phase="capturing", since=now)
        self.store.save(series)
        threading.Thread(target=self._go, args=(series, first.run if first else None), daemon=True,
                         name="reshoot").start()
        _log(f"{series.name}: target {auto.target:.0%}, {auto.rounds} re-shoots at most")
        return CommandResult(ok=True)

    def stop(self, home: bool) -> None:
        """Ends it: `home` goes home (the page's End capture); otherwise it stays where it is. The run it drives
        now is stopped by whoever stops this, as any capture run is."""
        with self.lock:
            if self.live is not None and self.stopping is None:
                self.stopping = "home" if home else "halt"

    def state(self) -> P.CaptureSeriesLive | None:
        with self.lock:
            return self.live

    # ---------- the series ----------
    def _go(self, series: P.CaptureSeries, run_id: str | None) -> None:
        auto, outcome, note, home = series.auto, "failed", None, True
        try:
            while run_id is not None:
                run = self._wait(run_id)
                series = series.model_copy(update={"runs": [*series.runs, run_id]})
                self.store.save(series)
                if run is None or run.outcome != "completed" or self.stopping:
                    outcome, note = "stopped", run.note if run is not None else None
                    home = self.stopping == "home" and (run is None or run.outcome == "completed")
                    break
                self._phase("working_out")
                runs = [r for r in (self.capture.store.run(i) for i in series.runs) if r is not None]
                into = series.merged if series.merged and series.merged not in series.runs else None
                merged = runs[0] if len(runs) == 1 else self.capture.merge(runs, into=into)
                q = merged.quality
                share = q.clear / q.targets if q is not None and q.targets else 0.0
                series = series.model_copy(update={"merged": merged.id, "shares": [*series.shares, round(share, 3)]})
                self.store.save(series)
                with self.lock:
                    self.live = self.live.model_copy(update={"share": round(share, 3)})
                k = len(series.runs) - 1
                _log(f"after run {k + 1}: {share:.0%} photographed clearly"
                     + (f", {len(q.respins)} places to turn at again" if q is not None else ""))
                if share >= auto.target:
                    outcome = "reached"
                    break
                if k >= auto.rounds:
                    outcome = "rounds_used"
                    break
                _, pose = self.robot.get("pose")
                points = nearest_first([tuple(p) for p in (q.respins if q is not None else [])],
                                       (pose[0], pose[1]) if pose is not None else None)
                if not points:
                    outcome = "no_more"
                    break
                if self.stopping:
                    outcome, home = "stopped", self.stopping == "home"
                    break
                charged = self._charge(auto)
                if charged is not None:
                    outcome, note, home = charged
                    break
                r = self.start_capture(run.settings, points=points, parent=series.runs[0], stay=True)
                if not r.ok:
                    outcome, note = "failed", P.Note(code=r.detail) if r.detail in get_args(P.NoteCode) else None
                    _log(f"the re-shoot did not start: {r.detail}")
                    break
                if self.stopping:  # whoever stops this stops the run after it: they may have found none yet
                    self.capture.stop(home=self.stopping == "home")
                live = self.capture.live
                run_id = live.run if live is not None else None
                with self.lock:
                    self.live = self.live.model_copy(update={"round": k + 1, "phase": "capturing", "since": time.time(),
                                                             "battery": None, "charge_to": None})
            series = self._final_set(series)
            if home and not self._docked():
                self._phase("returning")
                with only_while(lambda: self.stopping != "halt"):
                    went = self.go_home()
                if went.ok:
                    self.route_done(HOME_S)
        except Exception:  # noqa: BLE001  a bug must not leave the series marked running
            _log("failed:\n" + traceback.format_exc())
            outcome = "failed"
        finally:
            series = series.model_copy(update={"ended": time.time(), "outcome": outcome, "note": note})
            self.store.save(series)
            with self.lock:
                self.live = None
            _log(f"{series.name} ended: {outcome}, {len(series.runs)} runs"
                 + (f", {series.shares[-1]:.0%} clear" if series.shares else ""))

    def _final_set(self, series: P.CaptureSeries) -> P.CaptureSeries:
        """Every run with photos in the set, the last one too when it was stopped short: they are photos all the same."""
        runs = [r for r in (self.capture.store.run(i) for i in series.runs) if r is not None and r.photos > 0]
        current = self.capture.store.run(series.merged) if series.merged else None
        if len(runs) < 2 or (current is not None and current.merged == [r.id for r in runs]):
            return series
        self._phase("working_out")
        into = series.merged if series.merged and series.merged not in series.runs else None
        merged = self.capture.merge(runs, into=into)
        series = series.model_copy(update={"merged": merged.id})
        self.store.save(series)
        return series

    def _wait(self, run_id: str) -> P.CaptureRun | None:
        """Until the run is over; how it is kept."""
        while True:
            live = self.capture.live
            if live is None or live.run != run_id:
                return self.capture.store.run(run_id)
            time.sleep(POLL_S)

    def _charge(self, auto: P.CaptureAuto) -> tuple[str, P.Note | None, bool] | None:
        """Under charge_below: home, and charging up to charge_to. None once it may go on; else how the series ends."""
        battery = self._battery()
        if battery is None or battery >= auto.charge_below:
            return None
        _log(f"battery {battery} %: charging up to {auto.charge_to} % first")
        with self.lock:
            self.live = self.live.model_copy(update={"phase": "charging", "since": time.time(), "battery": battery,
                                                     "charge_to": auto.charge_to})
        if not self._docked():
            with only_while(lambda: self.stopping != "halt"):
                went = self.go_home()
            if not went.ok or self.route_done(HOME_S) != "arrived":
                return "failed", P.Note(code="home_failed"), False
        t0, off_since = time.time(), None
        while not self.stopping:
            battery = self._battery()
            with self.lock:
                self.live = self.live.model_copy(update={"battery": battery})
            if battery is not None and battery >= auto.charge_to:
                return None
            if not self._docked():
                off_since = off_since or time.time()
                if time.time() - off_since > NOT_CHARGING_S:
                    return "failed", P.Note(code="dock_failed"), False
            else:
                off_since = None
            if time.time() - t0 > CHARGE_MAX_S:
                return "failed", P.Note(code="battery_low"), False
            time.sleep(POLL_S)
        return "stopped", None, False  # on its dock already

    def _battery(self) -> int | None:
        _, status = self.robot.get("status")
        return status["battery"] if status else None

    def _docked(self) -> bool:
        _, status = self.robot.get("status")
        return bool(status) and status["power"] in ("charging", "full")

    def _phase(self, phase: str) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update={"phase": phase, "since": time.time()})
