"""Patrols: a route of stops driven one after another, with photos at each stop and a record of every run.

The server drives, so a run goes on with no page open. Each stop is reached with the cockpit's own routing, so
keep-out zones hold. A stop that cannot be reached is recorded with the reason and a photo of what was ahead,
and the run goes on to the next one. Someone taking over with a drive key pauses the run; Resume heads for the
same stop again. Every run ends at the dock, except after an emergency stop.

A route needs one full trial run (every stop reached, back on the dock) before it may run on a schedule. The
trial is tied to a fingerprint of the stops, the keep-out zones and the robot's saved places: change any of
those and a new trial is due.

Records are plain files: data/patrol/routes/<id>.json and data/patrol/runs/<run id>/ (run.json, track.json,
photos/, annotations.json). Trail photos are kept TRAIL_KEEP_DAYS, everything else about a run RUN_KEEP_DAYS.

Agents can watch a run through `emit` (started, arrived, photo, finding, ended) and fetch the unmasked frame of a
stop or finding photo from memory while the run is live and for RAW_KEEP_S after it; unmasked frames are never
written. Their verdicts are kept in annotations.json beside the run, so the run record itself is never rewritten.

A verdict or finding that matches a live event set to "take a closer look" (docs/patrol-v2.md) makes the run stop,
turn to the spot (and drive up to it when it can), photograph it with every camera and then carry on.

With the trail option a run records every camera on the way (recording.py) and ends with its coverage: how much of
what the lidar saw near the path the cameras photographed (coverage.json beside the run). A completed run of a
route that has no look points for the way it is now works them out (where to stop and turn to photograph what the
cameras missed); later runs drive to them on the way, leg by leg.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

import numpy as np

from . import compare, lights, privacy
from . import coverage as cv
from .adapters.base import CommandResult, Place, RobotAdapter
from .asked import only_while
from .corridor import BAND, BaselineStore, Corridor
from .files import write_text
from .geometry import wrap
from .onway import OnTheWay
from pydantic import TypeAdapter

from .protocol import (CompareSettings, Note, PatrolAnnotation, PatrolChange, PatrolCoverageCells, PatrolEventStop,
                       PatrolEventType, PatrolFinding, PatrolLive, PatrolLook, PatrolLookPlan, PatrolRoute, PatrolRun, PatrolSeen,
                       KeepOut, PatrolRunStop, PatrolStop, PatrolStopState, PatrolTrack, PatrolTrial)
from .recording import Recorder, look_plan
from .route_runner import RouteRunner, onward

POLL_S = 0.2
FRAME_WAIT_S = 1.5  # how long to wait for a fresh camera frame at a stop
FRAME_MAX_AGE_S = 1.0
LIGHT_ON = 255
CHECK_LIGHT_S, CHECK_TIMEOUT_S = 1.0, 40.0  # a check's light, before its photo; how long its agent may take
RAW_KEEP_S = 600  # unmasked frames stay in memory this long after a run ends, for agents still reviewing it
TRAIL_KEEP_DAYS = 30
RUN_KEEP_DAYS = 365
ANNOTATIONS = TypeAdapter(list[PatrolAnnotation])
SEEN = TypeAdapter(list[PatrolSeen])
SAFE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


def left_out(s: PatrolStopResult) -> bool:
    """A stop in a zone that is closed after hours: not gone to on purpose, so nothing was missed."""
    return s.state == "skipped" and s.reason is not None and s.reason.code == "goal_after_hours"


RESULT_NOTES = {"no_route", "goal_in_zone", "goal_after_hours", "place_missing"}
STOP_PHOTO = re.compile(r"^\d+-stop-(\w+)\.jpg$")
LOOK_APPROACH_M = 1.5  # a closer look stands this far from the spot...
LOOK_MAX_M = 6.0  # ...when it is no farther than this from the robot; otherwise the robot only turns to it
SHUT_TURN = math.radians(20)  # farther off than this, it turns to the way that was shut before the photo of it
LOOK_SHOTS = 3  # photos per camera, a second apart
LOOK_MAX_PER_RUN = 3
LIVE_PER_MIN = 10  # changes the fast layer hands to agents a minute, at most (an agent takes seconds over each)
SETTLE_S = 0.6  # at a look point, wait this long after turning so the frames are from after the turn


class PatrolHooks:
    """What the cockpit hears from a run (its alerts); nothing by default."""

    def events(self, started: float) -> list[PatrolEventType]:
        """What a run that starts at `started` watches for."""
        return []

    def finding(self, run: PatrolRun, f: PatrolFinding, live_run: bool) -> None:
        pass

    def look_done(self, run: PatrolRun, look: PatrolLook) -> None:
        pass

    def change(self, run: PatrolRun, change: PatrolChange, live_run: bool = False) -> None:
        pass

    def ended(self, run: PatrolRun) -> None:
        pass

    def check_failed(self, run: PatrolRun, stop: PatrolStop, result) -> None:
        pass


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def _boxes(rec, mine, ref, c) -> tuple:
    """Where a change stands in its photo and in the reference photo (compare.box_in_photo), each or None."""
    def box(f):
        view = rec.cams.get(f.camera) if f is not None else None
        return compare.box_in_photo(f, c.x, c.y, c.size, *view) if view else None

    return box(mine), box(ref)


def geometry(route: PatrolRoute, zones: list[KeepOut], places: list[Place]) -> str:
    """Fingerprint of what a trial run proves: where the stops are, the keep-out zones, the saved places used.
    Zones kept out of only after hours are not in it: they take stops out at night, which a daytime trial cannot
    prove anything about, and a new one would otherwise stop the schedule until a trial run."""
    where = {p.id: (round(p.x, 2), round(p.y, 2), round(p.theta, 2)) for p in places}
    stops = [("place", s.place, where.get(s.place)) if s.place else
             ("point", round(s.x, 2), round(s.y, 2), None if s.yaw is None else round(s.yaw, 2)) for s in route.stops]
    fences = sorted((z.id, round(z.x1, 2), round(z.y1, 2), round(z.x2, 2), round(z.y2, 2)) for z in zones
                    if not z.after_hours)
    return hashlib.sha256(json.dumps([route.map_id, stops, fences]).encode()).hexdigest()[:16]


def _event_stop(s: PatrolStop, there: bool = True) -> PatrolEventStop:
    """`there` False: the photo is not of the stop, so what is to be looked at there is no question for it."""
    return PatrolEventStop(id=s.id, name=s.name, note=s.note if there else "", x=s.x, y=s.y, cameras=list(s.cameras))


class PatrolStore:
    """Routes and run records on disk."""

    def __init__(self, data_dir: Path):
        root = self.root = Path(data_dir) / "patrol"
        self.routes_dir, self.runs_dir = root / "routes", root / "runs"
        self.lock = threading.Lock()

    def routes(self) -> list[PatrolRoute]:
        out = []
        for p in sorted(self.routes_dir.glob("*.json")):
            try:
                out.append(PatrolRoute.model_validate_json(p.read_text(encoding="utf-8")))
            except ValueError:
                _log(f"patrol route file {p.name} is unreadable; skipped")
        return out

    def route(self, route_id: str) -> PatrolRoute | None:
        p = self.routes_dir / f"{route_id}.json"
        if not SAFE.match(route_id) or not p.exists():
            return None
        return PatrolRoute.model_validate_json(p.read_text(encoding="utf-8"))

    def save_route(self, route: PatrolRoute) -> None:
        with self.lock:
            write_text(self.routes_dir / f"{route.id}.json", route.model_dump_json(indent=1))

    def delete_route(self, route_id: str) -> bool:
        p = self.routes_dir / f"{route_id}.json"
        if not SAFE.match(route_id) or not p.exists():
            return False
        p.unlink()
        return True

    def new_run_id(self, at: float | None = None) -> str:
        """Named after when it ran (or was due), so names sort by time."""
        base = time.strftime("%Y%m%d-%H%M%S", time.localtime(at))
        rid, n = base, 1
        while (self.runs_dir / rid).exists():
            n += 1
            rid = f"{base}-{n}"
        (self.runs_dir / rid / "photos").mkdir(parents=True)
        return rid

    def save_run(self, run: PatrolRun) -> None:
        with self.lock:
            write_text(self.runs_dir / run.id / "run.json", run.model_dump_json(indent=1, exclude={"annotations", "seen"}))

    def run(self, run_id: str) -> PatrolRun | None:
        p = self.runs_dir / run_id / "run.json"
        if not SAFE.match(run_id) or not p.exists():
            return None
        run = PatrolRun.model_validate_json(p.read_text(encoding="utf-8"))
        return run.model_copy(update=self._apart(run_id))

    def runs(self, limit: int = 200) -> list[PatrolRun]:
        out = []
        for d in sorted(self.runs_dir.glob("*"), reverse=True)[:limit]:
            try:
                run = PatrolRun.model_validate_json((d / "run.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append(run.model_copy(update=self._apart(d.name)))
        return out

    def runs_since(self, since: float) -> list[PatrolRun]:
        """Every run started at `since` or later (ids are the start time), oldest first, with what was judged of it."""
        first = time.strftime("%Y%m%d-%H%M%S", time.localtime(since))
        out = []
        for d in sorted(self.runs_dir.glob("*")):
            if d.name < first:
                continue
            try:
                run = PatrolRun.model_validate_json((d / "run.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append(run.model_copy(update=self._apart(d.name)))
        return out

    def _apart(self, run_id: str) -> dict:
        """What is kept in files of its own: written while the run's own file is."""
        return {"annotations": self.annotations(run_id), "seen": self.seen(run_id)}

    def seen(self, run_id: str) -> list[PatrolSeen]:
        try:
            return SEEN.validate_json((self.runs_dir / run_id / "seen.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def saw(self, run_id: str, s: PatrolSeen) -> None:
        """Keep what a stop's photo shows against an earlier run's; one of the same photo replaces it."""
        with self.lock:
            kept = [x for x in self.seen(run_id) if x.id != s.id]
            write_text(self.runs_dir / run_id / "seen.json", SEEN.dump_json(kept + [s], indent=1).decode())

    def annotations(self, run_id: str) -> list[PatrolAnnotation]:
        try:
            return ANNOTATIONS.validate_json((self.runs_dir / run_id / "annotations.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def annotate(self, run_id: str, a: PatrolAnnotation) -> None:
        """Keep a verdict; one from the same source about the same target replaces the earlier one."""
        with self.lock:
            kept = [x for x in self.annotations(run_id) if (x.target, x.by) != (a.target, a.by)]
            write_text(self.runs_dir / run_id / "annotations.json", ANNOTATIONS.dump_json(kept + [a], indent=1).decode())

    def save_photo(self, run_id: str, name: str, jpg: bytes) -> None:
        (self.runs_dir / run_id / "photos" / name).write_bytes(jpg)

    def save_track(self, run_id: str, track: PatrolTrack) -> None:
        write_text(self.runs_dir / run_id / "track.json", track.model_dump_json())

    def track(self, run_id: str) -> PatrolTrack | None:
        p = self.runs_dir / run_id / "track.json"
        if not SAFE.match(run_id) or not p.exists():
            return None
        return PatrolTrack.model_validate_json(p.read_text(encoding="utf-8"))

    def previous(self, route_id: str, before_id: str) -> PatrolRun | None:
        """The last run of a route before this one that drove and compared the corridor."""
        for run in self.runs():
            if run.route == route_id and run.id < before_id and not run.baseline and run.outcome in ("completed", "incomplete"):
                return run
        return None

    def save_coverage(self, run_id: str, cells: PatrolCoverageCells, data: dict) -> None:
        write_text(self.runs_dir / run_id / "coverage.json", json.dumps({"cells": cells.model_dump(mode="json"), "data": data}))

    def save_change_cells(self, run_id: str, cells: dict[str, list]) -> None:
        write_text(self.runs_dir / run_id / "changes.json", json.dumps(cells))

    def change_cells(self, run_id: str) -> dict[str, list]:
        try:
            return json.loads((self.runs_dir / run_id / "changes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def accepted(self, route_id: str) -> dict[str, set]:
        """Cells someone marked normal, per kind of change (new: something belongs there; gone: it may be away)."""
        out: dict[str, set] = {"new": set(), "gone": set()}
        try:
            raw = json.loads((self.root / "accepted" / f"{route_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return out
        for a in raw:
            out.setdefault(a["kind"], set()).update(tuple(c) for c in a["cells"])
        return out

    def accepted_entries(self, route_id: str) -> list[dict]:
        try:
            return json.loads((self.root / "accepted" / f"{route_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def save_accepted(self, route_id: str, entries: list[dict]) -> None:
        write_text(self.root / "accepted" / f"{route_id}.json", json.dumps(entries))

    def accept(self, route_id: str, kind: str, cells: list, run_id: str) -> None:
        path = self.root / "accepted" / f"{route_id}.json"
        with self.lock:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = []
            raw.append({"kind": kind, "cells": cells, "run": run_id, "at": time.time()})
            write_text(path, json.dumps(raw))

    def save_looks(self, run_id: str, arrays: dict[str, np.ndarray]) -> None:
        """Look features of the run's frames (look.py): names and features, float16. Kept as long as the trail."""
        if arrays:
            tmp = self.runs_dir / run_id / "looks.tmp.npz"
            np.savez(tmp, **arrays)
            tmp.replace(self.runs_dir / run_id / "looks.npz")

    def looks(self, run_id: str) -> dict[str, np.ndarray] | None:
        if not SAFE.match(run_id):
            return None
        try:
            with np.load(self.runs_dir / run_id / "looks.npz") as z:
                return {"names": z["names"], "features": z["features"]}
        except (OSError, ValueError, KeyError):
            return None

    def save_scans(self, run_id: str, arrays: dict[str, np.ndarray]) -> None:
        """The run's lidar per cell (hits and free space, rows of i, j, n), for comparing runs."""
        if arrays:
            tmp = self.runs_dir / run_id / "scan.tmp.npz"
            np.savez_compressed(tmp, **arrays)
            tmp.replace(self.runs_dir / run_id / "scan.npz")

    def scans(self, run_id: str) -> dict[str, np.ndarray] | None:
        if not SAFE.match(run_id):
            return None
        try:
            with np.load(self.runs_dir / run_id / "scan.npz") as z:
                return {k: z[k] for k in z.files}
        except (OSError, ValueError):
            return None

    def coverage(self, run_id: str) -> tuple[PatrolCoverageCells, dict] | None:
        """A run's coverage cells and what working out look points from it needs; None if it has none."""
        if not SAFE.match(run_id):
            return None
        try:
            raw = json.loads((self.runs_dir / run_id / "coverage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return PatrolCoverageCells(**raw["cells"]), raw.get("data", {})

    def photo(self, run_id: str, name: str) -> Path | None:
        if not SAFE.match(run_id) or not SAFE.match(name):
            return None
        p = self.runs_dir / run_id / "photos" / name
        return p if p.is_file() else None

    def prune(self, now: float | None = None) -> None:
        """Delete trail photos older than TRAIL_KEEP_DAYS and whole runs older than RUN_KEEP_DAYS."""
        now = time.time() if now is None else now
        for d in sorted(self.runs_dir.glob("*")):
            run = self.run(d.name)
            if run is None or run.outcome == "running":
                continue
            age_days = (now - (run.ended or run.started)) / 86400
            if age_days > RUN_KEEP_DAYS:
                shutil.rmtree(d, ignore_errors=True)
                _log(f"patrol run {run.id} is over {RUN_KEEP_DAYS} days old; deleted")
            elif age_days > TRAIL_KEEP_DAYS and not run.trail_cleared:
                photos = list((d / "photos").glob("trail-*.jpg"))
                for p in photos:
                    p.unlink(missing_ok=True)
                (d / "looks.npz").unlink(missing_ok=True)  # the frames' look features go with them
                track = self.track(run.id)
                if track is not None:
                    self.save_track(run.id, track.model_copy(update={
                        "points": [p.model_copy(update={"photo": None}) for p in track.points],
                        "frames": [f.model_copy(update={"photo": None}) if (f.photo or "").startswith("trail-") else f
                                   for f in track.frames]}))
                self.save_run(run.model_copy(update={"trail_cleared": True}))
                if photos:
                    _log(f"patrol run {run.id}: {len(photos)} trail photos over {TRAIL_KEEP_DAYS} days old; deleted")

    def close_unfinished(self) -> None:
        """Runs still marked running after a restart ended with the server: say so."""
        for run in self.runs(limit=20):
            if run.outcome == "running":
                self.save_run(run.model_copy(update={"outcome": "aborted", "ended": run.ended or time.time(),
                                                     "reason": Note(code="server_restart")}))


class PatrolRunner:
    """Drives one patrol at a time on a thread. The callables come from the cockpit: going to a stop and going
    home (both routed around keep-out zones), the route fingerprint, the lights and the battery floor.
    `set_light(which, intensity)` returns what that light was; `lights` lists the ones the robot has.
    `people(jpg)` is the cockpit's own person detector (see people.py), or None when it is not installed."""

    def __init__(self, robot: RobotAdapter, store: PatrolStore, route: RouteRunner,
                 go_stop: Callable[[PatrolStop], CommandResult], go_home: Callable[[], CommandResult],
                 fingerprint: Callable[[PatrolRoute], str], set_light: Callable[[str, int], int] | None = None,
                 lights: tuple[str, ...] = (), battery_floor: int = 15, baselines: BaselineStore | None = None,
                 walls: Callable[[], np.ndarray] = lambda: np.empty((0, 2)), emit: Callable[..., None] = lambda **e: None,
                 people: Callable[[bytes], list] | None = None,
                 go_look: Callable[[float, float, float], CommandResult] | None = None,
                 hooks: PatrolHooks | None = None, zones: Callable[[], list[KeepOut]] = lambda: [],
                 compare_settings: Callable[[], CompareSettings] = CompareSettings,
                 map_move: Callable[[str, str], object | None] = lambda old, new: None, look_model=None,
                 ask: Callable[..., object] | None = None):
        self.robot, self.store, self.route = robot, store, route
        self.map_move = map_move  # maps.Move from an old map to a new one, for records made before a map was redone
        self.look_model = look_model  # look.py, when its weights are installed
        self.live_cmp = None  # (compare.LiveShape, reference frames, reference run id) while the fast layer is on
        self.live_changes: list[PatrolChange] = []
        self.live_cells: dict[str, list] = {}
        self.live_at = 0.0
        self.live_times: list[float] = []
        self.zones = zones  # today's keep-out zones, which look points keep away from
        self.compare_settings = compare_settings
        self.go_look = go_look  # drive to a point and face a heading, for closer looks
        self.ask = ask  # asks.Asks.ask: a question about a photo for an agent, for a stop's checks
        self.hooks = hooks or PatrolHooks()
        self.wanted: list[tuple] = []  # looks asked for: event, target, x, y, yaw, wait_s, note
        self.looked: set[tuple[str, str]] = set()
        self.shot_from: dict[str, tuple[float, float, float]] = {}  # stop id -> where its photos were taken
        self.plan: PatrolLookPlan | None = None  # the route's look points, while they match it
        self.stop_refs: dict[str, tuple[str, dict[str, str]]] = {}  # stop id -> earlier run and its photo per camera
        self.legs_done: set[int] = set()
        self.looks_done = self.looks_missed = 0
        self.go_stop, self.go_home, self.fingerprint = go_stop, go_home, fingerprint
        self.set_light, self.lights, self.battery_floor = set_light, lights, battery_floor
        self.baselines, self.walls, self.emit, self.people = baselines, walls, emit, people
        self.way: OnTheWay | None = None
        self.raw: dict[str, bytes] = {}  # unmasked stop and finding photos of the latest run, by name
        self.raw_until = 0.0  # ...kept until then once that run has ended
        self.lock = threading.Lock()
        self.live: PatrolLive | None = None
        self.run: PatrolRun | None = None
        self.flags: set[str] = set()  # pause, skip, end, abort
        self.abort_note: Note | None = None
        self.wake = threading.Event()
        self.last_pose = None
        self.onboard = False  # this is the robot's own agent (docs/onboard.md): its runs say so

    # ---------- control (any thread) ----------
    def start(self, route: PatrolRoute, trigger: str = "manual") -> CommandResult:
        if not route.stops:
            return CommandResult(ok=False, detail="no stops")
        with self.lock:
            if self.live is not None:
                return CommandResult(ok=False, detail="patrol_running")
            run_id = self.store.new_run_id()
            now = time.time()
            trial = not route.validated
            self.run = PatrolRun(id=run_id, route=route.id, name=route.name, map_id=route.map_id, trial=trial,
                                 trigger=trigger, started=now, outcome="running", onboard=self.onboard,
                                 stops=[PatrolRunStop(id=s.id, name=s.name, x=s.x, y=s.y, note=s.note, state="not_started")
                                        for s in route.stops])
            self.live = PatrolLive(run=run_id, route=route.id, name=route.name, trial=trial, trigger=trigger,
                                   phase="driving", index=0, started=now,
                                   stops=[PatrolStopState(id=s.id, name=s.name, x=s.x, y=s.y, state="pending")
                                          for s in route.stops])
            self.flags, self.abort_note, self.last_pose = set(), None, None
            self.raw, self.raw_until = {}, 0.0
            self.wanted, self.looked, self.shot_from = [], set(), {}
            self.plan = route.look if route.look is not None and route.look.geometry == self.fingerprint(route) else None
            self.legs_done, self.looks_done, self.looks_missed = set(), 0, 0
            self.live_cmp, self.live_changes, self.live_at, self.live_times = None, [], 0.0, []
            self.live_cells: dict[str, list] = {}
            self.wake.clear()
        self.store.save_run(self.run)
        self.stop_refs = self._stop_refs(route, now)
        _log(f"patrol {route.name} ({run_id}) started, {trigger}{', trial' if trial else ''}")
        self._event("started", stops=[_event_stop(s) for s in route.stops], events=self.hooks.events(self.run.started))
        threading.Thread(target=self._drive, args=(route,), daemon=True, name="patrol").start()
        return CommandResult(ok=True)

    def _stop_refs(self, route: PatrolRoute, started: float) -> dict[str, tuple[str, dict[str, str]]]:
        """For each stop, the latest earlier run of the route at the same time of day that photographed it: agents
        compare this run's photos with those (patrol-v2.md)."""
        want, out = {s.id for s in route.stops}, {}
        for r in self.store.runs(limit=200):
            if r.route != route.id or r.started >= started or not compare.same_time(r.started, started):
                continue
            for s in r.stops:
                cams = {m.group(1): p for p in s.photos if (m := STOP_PHOTO.match(p))}
                if s.id in want and s.id not in out and s.state == "reached" and cams:
                    out[s.id] = (r.id, cams)
            if len(out) == len(want):
                break
        return out

    def pause(self, why: str = "patrol_driver") -> bool:
        with self.lock:
            if self.live is None or "pause" in self.flags:
                return False
            self.flags.add("pause")
            self.live = self.live.model_copy(update={"paused": Note(code=why)})
        self._halt()
        return True

    def resume(self) -> None:
        with self.lock:
            self.flags.discard("pause")
            if self.live is not None:
                self.live = self.live.model_copy(update={"paused": None})
        self.wake.set()

    def skip(self) -> None:
        self._flag("skip")

    def look(self, event: str, target: str, x: float | None = None, y: float | None = None, yaw: float | None = None,
             wait_s: float = 0.0, note: str = "") -> bool:
        """Ask the run for a closer look at a spot (or, without a position, at where a stop's photos were taken), then
        facing `yaw` if given, after standing `wait_s`. Once per event and spot, at most LOOK_MAX_PER_RUN times a run."""
        with self.lock:
            if self.live is None or (event, target) in self.looked or len(self.looked) >= LOOK_MAX_PER_RUN:
                return False
            self.looked.add((event, target))
            self.wanted.append((event, target, x, y, yaw, wait_s, note))
        self._flag("look")
        return True

    def end(self) -> None:
        self._flag("end")

    def abort(self, why: str) -> None:
        with self.lock:
            self.abort_note = Note(code=why)
        self._flag("abort")

    def _flag(self, name: str) -> None:
        with self.lock:
            if self.live is None:
                return
            self.flags.add(name)
            if name in ("end", "abort"):
                self.flags.discard("pause")
        self._halt()
        self.wake.set()

    def _halt(self) -> None:
        self.route.cancel()
        try:
            self.robot.cancel()
        except Exception as e:  # noqa: BLE001  the run notices through the route outcome anyway
            _log(f"cancel for the patrol failed: {type(e).__name__}")

    def _has(self, name: str) -> bool:
        with self.lock:
            return name in self.flags

    def _take(self, name: str) -> bool:
        with self.lock:
            had = name in self.flags
            self.flags.discard(name)
            return had

    # ---------- the run (patrol thread) ----------
    def _drive(self, route: PatrolRoute) -> None:
        restore: dict[str, int] = {}
        recording = route.options.trail
        uses_back = any("back" in s.cameras for s in route.stops) or (
            recording and "back" in {c.id for c in self.robot.cameras})
        watching = {"page"} | ({"back"} if uses_back else set())
        geometry_at_start = self.fingerprint(route)
        corridor = None
        if route.options.obstacles and self.baselines is not None:
            corridor = Corridor(self.walls(), self.baselines.load(route.id, route.map_id))
        run_id = self.run.id
        recorder = Recorder(self.robot, self._save_photo, self.walls(), look=self.look_model,
                            stored=lambda name: (p.read_bytes() if (p := self.store.photo(run_id, name)) else None)) \
            if recording else None
        self.way = OnTheWay(self.robot, self._save_photo, route.options, corridor, on_find=self._found, recorder=recorder)
        if recorder is not None:
            try:
                self.live_cmp = self._live_start(route, self.run, recorder.reach)
            except Exception:  # noqa: BLE001  the fast layer is a help, not the run
                _log("patrol fast layer failed to start:\n" + traceback.format_exc())
        for name in watching:  # keep the lidar and the cameras the stops need running with no page open: held from
            self.robot.store.watch(name, +1)  # here to the finally below, with nothing between that could fail
        try:
            if route.options.light:  # the back light only when the back camera works
                for which in [w for w in self.lights if w == "front" or (w == "back" and uses_back)]:
                    if (before := self._lamp(which, LIGHT_ON)) is not None:
                        restore[which] = before
            try:
                self._stops(route)
            except Exception:  # noqa: BLE001  a bug ends the run, not the way home
                _log("patrol failed:\n" + traceback.format_exc())
                with self.lock:
                    self.flags.add("end")
                    self.abort_note = self.abort_note or Note(code="route_failed")
            if not self._has("abort"):
                self._home(len(route.stops), route)
        except Exception:  # noqa: BLE001  a bug must not leave the run marked running
            _log("patrol failed:\n" + traceback.format_exc())
            with self.lock:
                self.flags.add("abort")
                self.abort_note = self.abort_note or Note(code="route_failed")
        finally:
            for name in watching:
                self.robot.store.watch(name, -1)
            for which, before in restore.items():
                self._lamp(which, before)
            self._finish(route, geometry_at_start)

    def _lamp(self, which: str, level: int) -> int | None:
        return lights.set_lamp(self.set_light, which, level, _log) if self.set_light is not None else None

    def _stops(self, route: PatrolRoute) -> None:
        i = 0
        while i < len(route.stops):
            if self._has("pause"):
                self._phase("paused", i)
                self._wait_paused()
            if self._take("look") and not (self._has("end") or self._has("abort")):
                self._looks(route, i)
                continue  # then on to the same stop
            if self._take("skip"):
                self._skip(i, Note(code="patrol_skipped"))
                i += 1
                continue
            if self._has("end") or self._has("abort"):
                return
            if self._battery_low():
                with self.lock:
                    self.flags.add("end")
                    self.abort_note = Note(code="battery_low")
                return
            if self._cover(route, i):
                continue  # cut short at a look point: handled at the top
            stop = route.stops[i]
            self._stop_state(i, "driving")
            self._phase("driving", i)
            with only_while(lambda: not self.flags & {"pause", "skip", "end", "abort", "look"}):
                result = self.go_stop(stop)
            if not result.ok and self._interrupted():
                continue  # paused, ended... while the way was planned: handled at the top
            if result.ok:
                self.way.leg(route.stops[i - 1].name if i else "", stop.name, self.route.planned)
            if not result.ok:
                self._skip(i, Note(code=result.detail if result.detail in RESULT_NOTES else "route_failed"), stop)
                i += 1
                continue
            outcome, why = self._follow(self.route.run_id)
            with self.lock:
                interrupted = bool(self.flags & {"pause", "skip", "end", "abort", "look"})
            if interrupted:
                continue  # handled at the top
            if outcome == "cancelled":  # someone else cancelled the robot's command: treat it as taking over
                self.pause("patrol_driver")
                continue
            if outcome != "arrived":
                self._skip(i, why or Note(code="route_failed"), stop, onward(self.route.planned, self.robot.get("pose")[1]))
                i += 1
                continue
            self._stop_state(i, "here")
            self._phase("at_stop", i)
            self._event("arrived", stop=_event_stop(stop))
            if not self._sleep(stop.dwell):
                continue
            photos = self._photos(i, stop.cameras, "stop", stop)
            self._reach(i, photos, self._checks(i, stop, route) if stop.checks else [])
            i += 1

    def _home(self, index: int, route: PatrolRoute) -> None:
        while True:
            if self._has("pause"):
                self._phase("paused", index)
                self._wait_paused()
            if self._has("abort"):
                return
            if self._take("look") and not self._has("end"):
                self._looks(route, index)
                continue
            if not self._has("end") and self._cover(route, len(route.stops)):
                continue
            self._phase("going_home", index)
            with only_while(lambda: not self.flags & {"pause", "look", "abort"}):
                result = self.go_home()
            if not result.ok:
                if self.flags & {"pause", "look", "abort"}:
                    continue  # while the way was planned: handled at the top
                self._note_home(False)
                return
            self.way.leg(self.run.stops[-1].name if self.run.stops else "", "", self.route.planned)
            outcome, _ = self._follow(self.route.run_id)
            if self._has("pause") or self._has("look"):
                continue
            if self._has("abort"):
                return
            self._note_home(outcome == "arrived")
            return

    def _cover(self, route: PatrolRoute, leg: int) -> bool:
        """The look points on the way to stop `leg` (or home, after the last stop): drive to each and photograph
        every heading with every camera. True when a pause, skip, end or closer look cut it short; the look
        points left on this leg are then left out."""
        if leg in self.legs_done:
            return False
        self.legs_done.add(leg)
        rec = self.way.recorder if self.way is not None else None
        if self.plan is None or rec is None or self.go_look is None:
            return False
        for k, p in enumerate(self.plan.points):
            if p.leg != leg:
                continue
            if self._interrupted():
                return True
            self._phase("covering", leg)
            shot = False
            for yaw in p.yaws:
                if not self._go_look(p.x, p.y, yaw) or self._interrupted():
                    break
                time.sleep(SETTLE_S)
                shot = bool(rec.capture(k)) or shot
            with self.lock:
                if shot:
                    self.looks_done += 1
                else:
                    self.looks_missed += 1
            if not shot:
                _log(f"patrol: look point {k + 1} ({p.x:.1f}, {p.y:.1f}) not reached")
        return self._interrupted()

    def _interrupted(self) -> bool:
        with self.lock:
            return bool(self.flags & {"pause", "skip", "end", "abort", "look"})

    def _looks(self, route: PatrolRoute, index: int) -> None:
        """Take the closer looks asked for: drive up to or turn to each spot, photograph it, record it."""
        with self.lock:
            wanted, self.wanted = self.wanted, []
        for event, target, x, y, yaw, wait_s, note in wanted:
            while True:
                if self._has("pause"):
                    self._phase("paused", index)
                    self._wait_paused()
                if self._has("end") or self._has("abort"):
                    return
                self._phase("looking", index)
                outcome = self._look_at(target, x, y)
                if yaw is not None and self.go_look is not None and (pose := self.robot.get("pose")[1]) is not None:
                    if self._go_look(pose[0], pose[1], yaw, closer=True) and outcome == "here":
                        outcome = "turned"
                if not self._has("pause"):
                    break  # else somebody drove it meanwhile: there again
            end = time.monotonic() + wait_s
            while time.monotonic() < end and not (self._has("end") or self._has("abort")):
                time.sleep(min(0.2, end - time.monotonic()))
            if self._has("end") or self._has("abort"):
                return
            back = "back" in {c.id for c in self.robot.cameras}
            restore = None
            if back:
                self.robot.store.watch("back", +1)
            try:
                if back and route.options.light and "back" in self.lights:
                    restore = self._lamp("back", LIGHT_ON)
                photos = self._look_photos(len(self.run.looks) + 1, [c.id for c in self.robot.cameras])
            finally:
                if back:
                    self.robot.store.watch("back", -1)
                if restore is not None:
                    self._lamp("back", restore)
            look = PatrolLook(at=time.time(), event=event, target=target, x=x, y=y, outcome=outcome, photos=photos,
                              yaw=yaw, wait_s=wait_s, note=note)
            with self.lock:
                self.run = self.run.model_copy(update={"looks": self.run.looks + [look]})
                run = self.run
            self.store.save_run(run)
            _log(f"patrol: closer look for {event} at {target} ({outcome}, {len(photos)} photos)")
            self._event("looked", look=look)
            try:
                self.hooks.look_done(run, look)
            except Exception:  # noqa: BLE001  an alert that fails must not stop the run
                _log("patrol look alert failed:\n" + traceback.format_exc())

    def _look_at(self, target: str, x: float | None, y: float | None) -> str:
        """Drive up to the spot or turn to it; with no position, go back to where the stop's photos were taken."""
        _, pose = self.robot.get("pose")
        if self.go_look is None or pose is None:
            return "here"
        if x is None or y is None:
            where = self.shot_from.get(target)
            if where is None:
                return "here"
            return "approached" if self._go_look(*where, closer=True) else "here"
        d, yaw = math.hypot(x - pose[0], y - pose[1]), math.atan2(y - pose[1], x - pose[0])
        if LOOK_APPROACH_M < d <= LOOK_MAX_M and self._go_look(x - LOOK_APPROACH_M * math.cos(yaw),
                                                               y - LOOK_APPROACH_M * math.sin(yaw), yaw, closer=True):
            return "approached"
        _, pose = self.robot.get("pose")
        yaw = math.atan2(y - pose[1], x - pose[0])
        return "turned" if self._go_look(pose[0], pose[1], yaw, closer=True) else "here"

    def _go_look(self, x: float, y: float, yaw: float, closer: bool = False) -> bool:
        """`closer`: for a closer look asked for, which another one asked for meanwhile does not end."""
        ends = {"pause", "end", "abort"} | (set() if closer else {"skip", "look"})
        with only_while(lambda: not (self.flags & ends)):
            result = self.go_look(x, y, yaw)
        if not result.ok:
            return False
        if self.way is not None:  # off the leg's route on purpose: not a detour
            self.way.reroute(self.route.planned)
        outcome, _ = self._follow(self.route.run_id)
        return outcome == "arrived"

    def _look_photos(self, n: int, cameras: list[str]) -> list[str]:
        names = []
        for k in range(LOOK_SHOTS):
            if k:
                time.sleep(1.0)
            for cam in cameras:
                jpg = self._frame(cam)
                if jpg is None:
                    continue
                _, det = self.robot.get("detection")
                boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == cam]
                name = f"look-{n}-{cam}-{k + 1}.jpg"
                self._covers(cam, name, self._save_photo(name, jpg, boxes, True))
                names.append(name)
        return names

    def _frame(self, cam: str) -> bytes | None:
        deadline = time.time() + FRAME_WAIT_S
        t, jpg = self.robot.get(cam)
        while (jpg is None or time.time() - t > FRAME_MAX_AGE_S) and time.time() < deadline:
            time.sleep(0.1)
            t, jpg = self.robot.get(cam)
        return None if jpg is None or time.time() - t > FRAME_MAX_AGE_S else jpg

    def _follow(self, run: int) -> tuple[str, Note | None]:
        while True:
            outcome, why = self.route.wait(run, POLL_S)
            self._odometer()
            if self.way is not None:
                self.way.observe()
                self._live_check()
            if outcome != "running":
                return outcome, why

    def _sleep(self, seconds: float) -> bool:
        """Stand still; False if paused, skipped or ended meanwhile."""
        end = time.time() + seconds
        while time.time() < end:
            with self.lock:
                if self.flags & {"pause", "skip", "end", "abort", "look"}:
                    return False
            time.sleep(min(POLL_S, max(0.0, end - time.time())))
        return True

    def _wait_paused(self) -> None:
        while self._has("pause") and not (self._has("end") or self._has("abort")):
            self.wake.wait(POLL_S)
            self.wake.clear()

    def _battery_low(self) -> bool:
        _, status = self.robot.get("status")
        return bool(status) and status["battery"] is not None and status["power"] not in ("charging", "full") \
            and status["battery"] <= self.battery_floor

    def _odometer(self) -> None:
        _, pose = self.robot.get("pose")
        if pose is None:
            return
        if self.last_pose is not None:
            d = math.hypot(pose[0] - self.last_pose[0], pose[1] - self.last_pose[1])
            if d < 1.0:  # a relocalisation jump is not driving
                with self.lock:
                    self.run.distance += d
        self.last_pose = pose

    def _photos(self, i: int, cameras: list[str], what: str, stop: PatrolStop) -> list[str]:
        """Save each camera's latest frame, people masked. Names say which stop, why and which camera."""
        names = []
        known = {c.id for c in self.robot.cameras}
        _, pose = self.robot.get("pose")
        if pose is not None:
            self.shot_from[stop.id] = (pose[0], pose[1], pose[2])
        for cam in cameras:
            if cam not in known:
                continue
            jpg = self._frame(cam)
            if jpg is None:
                _log(f"patrol: no fresh {cam} frame at stop {i + 1}")
                continue
            _, det = self.robot.get("detection")
            boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == cam]
            name = f"{i + 1:02d}-{what}-{cam}.jpg"
            self._covers(cam, name, self._save_photo(name, jpg, boxes, True))
            names.append(name)
            ref_run, ref_cams = self.stop_refs.get(stop.id, (None, {}))
            ref = ref_cams.get(cam) if what == "stop" else None
            self._event("photo", stop=_event_stop(stop, what == "stop"), camera=cam, photo=name, purpose=what,
                        ref_run=ref_run if ref else None, ref_photo=ref)
        return names

    def _covers(self, cam: str, name: str, masked: list) -> None:
        if self.way is not None and self.way.recorder is not None:
            self.way.recorder.add_photo(cam, name, masked)

    def _save_photo(self, name: str, jpg: bytes, boxes: list, keep_raw: bool) -> list[tuple[int, int, int, int]]:
        """The one place a run's photo is written: people masked first, both those the robot saw and those the
        cockpit's own detector finds in this very frame; the unmasked frame only kept in memory. Returns the
        areas masked (x0, y0, x1, y1), which comparing looks leaves out."""
        people = list(boxes) + self._people(jpg)
        self.store.save_photo(self.run.id, name, privacy.mask(jpg, people))
        if keep_raw:
            with self.lock:
                self.raw[name] = jpg
        return privacy.regions(people, *privacy.size(jpg)) if people else []

    def _people(self, jpg: bytes) -> list:
        if self.people is None:
            return []
        try:
            return self.people(jpg)
        except Exception:  # noqa: BLE001  the robot's own boxes still apply; a broken detector must not stop the run
            _log("people detector failed:\n" + traceback.format_exc())
            return []

    def raw_photo(self, run_id: str, name: str) -> bytes | None:
        """The unmasked frame of a stop or finding photo, while its run is live or just ended; else None."""
        with self.lock:
            if self.run is None or self.run.id != run_id or (self.live is None and time.time() > self.raw_until):
                return None
            return self.raw.get(name)

    def live_coverage(self, run_id: str) -> PatrolCoverageCells | None:
        """What the run being driven has covered so far; None for any other run."""
        with self.lock:
            live = self.live is not None and self.run is not None and self.run.id == run_id
            way = self.way
        if not live or way is None or way.recorder is None:
            return None
        target, got = way.recorder.cells(final=False)
        return way.recorder.cells_doc(target, got)

    def live_findings(self, run_id: str) -> list[PatrolFinding]:
        with self.lock:
            live = self.live is not None and self.run is not None and self.run.id == run_id
        return list(self.way.findings) if live and self.way is not None else []

    def _found(self, f: PatrolFinding) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update={"findings": self.live.findings + 1})
            run = self.run
        self._event("finding", finding=f)
        self._hook("finding", run.model_copy(update={"findings": list(self.way.findings) if self.way else []}), f, True)

    def _hook(self, name: str, *args) -> None:
        try:
            getattr(self.hooks, name)(*args)
        except Exception:  # noqa: BLE001  an alert that fails must not stop the run
            _log(f"patrol {name} alert failed:\n" + traceback.format_exc())

    def _event(self, event: str, **fields) -> None:
        try:
            self.emit(event=event, at=time.time(), run=self.run.id, route=self.run.route, **fields)
        except Exception as e:  # noqa: BLE001  nobody watching must never stop a run
            _log(f"patrol event {event} failed: {type(e).__name__}: {e}")

    # ---------- bookkeeping ----------
    def _phase(self, phase: str, index: int) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update={"phase": phase, "index": index})

    def _stop_state(self, i: int, state: str, note: Note | None = None) -> None:
        with self.lock:
            if self.live is None:
                return
            stops = list(self.live.stops)
            stops[i] = stops[i].model_copy(update={"state": state, "note": note})
            self.live = self.live.model_copy(update={"stops": stops})

    def _record(self, i: int, **update) -> None:
        with self.lock:
            stops = list(self.run.stops)
            stops[i] = stops[i].model_copy(update={"at": time.time(), **update})
            self.run = self.run.model_copy(update={"stops": stops})
            run = self.run
        self.store.save_run(run)

    def _skip(self, i: int, why: Note, stop: PatrolStop | None = None, yaw: float | None = None) -> None:
        """`stop` given: it was unreachable, so photograph what was ahead; nothing is in the way of one closed after hours.
        `yaw`: which way it could not go on; a robot that tried again and again looks anywhere (2026-12-29, along the hall
        and not at the door that was shut)."""
        pose = self.robot.get("pose")[1]
        if yaw is not None and pose is not None and self.go_look is not None and abs(wrap(yaw - pose[2])) > SHUT_TURN and not self._interrupted():
            self._go_look(pose[0], pose[1], yaw)
        photos = self._photos(i, ["front"], "ahead", stop) if stop is not None and why.code != "goal_after_hours" else []
        _log(f"patrol stop {i + 1} skipped: {why.code}")
        self._stop_state(i, "skipped", why)
        self._record(i, state="skipped", reason=why, photos=photos)

    def _reach(self, i: int, photos: list[str], checks: list | None = None) -> None:
        self._stop_state(i, "reached")
        self._record(i, state="reached", photos=photos, checks=checks or [])

    def _checks(self, i: int, stop: PatrolStop, route: PatrolRoute) -> list:
        """A stop's checks: for each, face its way, light the front if it wants and the lights are not on anyway,
        photograph it, and ask an agent. A "no" is an alert (hooks.check_failed)."""
        from .protocol import PatrolCheckResult
        out = []
        for k, c in enumerate(stop.checks):
            if self._interrupted():
                break
            _, pose = self.robot.get("pose")
            if c.yaw is not None and pose is not None and self.go_look is not None:
                self._go_look(pose[0], pose[1], c.yaw)
            restore = None
            if c.light and not route.options.light and "front" in self.lights:
                restore = self._lamp("front", LIGHT_ON)
                time.sleep(CHECK_LIGHT_S)  # the camera's exposure settles
            jpg = self._frame("front")
            if restore is not None:
                self._lamp("front", restore)
            name = None
            if jpg is not None:
                _, det = self.robot.get("detection")
                boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == "front"]
                name = f"{i + 1:02d}-check{k + 1}-front.jpg"
                self._save_photo(name, jpg, boxes, True)
            _, pose = self.robot.get("pose")
            ans = None
            if jpg is not None and self.ask is not None:
                ans = self.ask("check", c.question, jpg, "front", tuple(pose) if pose is not None else None,
                               {"run": self.run.id, "stop": stop.id, "check": c.id}, CHECK_TIMEOUT_S)
            seen_person = c.kind == "nobody" and jpg is not None and bool(boxes)
            ok = False if seen_person else (None if ans is None or ans.answer == "unsure" else ans.answer == c.expect)
            r = PatrolCheckResult(id=c.id, kind=c.kind, question=c.question, photo=name,
                                  answer=ans.answer if ans else None, note=(ans.note if ans else "")
                                  or ("person detected" if seen_person else ""), by=ans.by if ans else None, ok=ok)
            out.append(r)
            _log(f"patrol stop {i + 1} check {c.kind}: {r.answer or 'no answer'}" + (f" ({r.note})" if r.note else ""))
            if ok is False:
                with self.lock:
                    run = self.run
                self.hooks.check_failed(run, stop, r)
        return out

    def _note_home(self, docked: bool) -> None:
        with self.lock:
            self.run = self.run.model_copy(update={"docked": docked})
        if not docked:
            _log("patrol: could not get back to the dock")

    def _finish(self, route: PatrolRoute, geometry_at_start: str) -> None:
        with self.lock:
            run, flags, note = self.run, set(self.flags), self.abort_note
        reached = all(s.state == "reached" or left_out(s) for s in run.stops)
        if "abort" in flags:
            outcome, reason = "aborted", note
        elif "end" in flags:
            outcome, reason = "aborted", note or Note(code="patrol_ended")
        else:
            outcome, reason = ("completed" if reached else "incomplete"), (None if run.docked else Note(code="home_failed"))
        way, recording = self.way, bool(self.way and self.way.corridor and self.way.corridor.recording)
        rec = way.recorder if way is not None else None
        findings: list[PatrolFinding] = []
        coverage = None
        if way is not None:
            before = self.store.previous(route.id, run.id)
            findings = way.finish(before.findings if before else [])
            self.store.save_track(run.id, PatrolTrack(points=way.points, frames=list(rec.frames) if rec else []))
            if recording and outcome == "completed" and self.baselines is not None:
                self.baselines.save(route.id, route.map_id, way.corridor.seen, run.id)
                _log(f"patrol {run.name}: corridor baseline recorded ({len(way.corridor.seen)} cells)")
        if rec is not None:
            try:
                target, got = rec.cells(final=True)
                coverage = rec.summary(target, got, self.looks_done, self.looks_missed)
                self.store.save_coverage(run.id, rec.cells_doc(target, got), rec.data())
                self.store.save_scans(run.id, rec.scan_arrays())
                self.store.save_looks(run.id, rec.look_arrays())
            except Exception:  # noqa: BLE001  the run's record matters more than its coverage
                _log("patrol coverage failed:\n" + traceback.format_exc())
        compared, changes = 0, []
        if rec is not None and coverage is not None and outcome in ("completed", "incomplete"):
            try:
                compared, changes = self._compare(route, run, rec)
            except Exception:  # noqa: BLE001
                _log("patrol comparison failed:\n" + traceback.format_exc())
        if compared:  # compared with earlier runs: that replaces the corridor's comparison with the trial run
            findings = [f for f in findings if f.kind != "obstacle"]
        run = run.model_copy(update={"outcome": outcome, "reason": reason, "ended": time.time(), "findings": findings,
                                     "baseline": recording, "coverage": coverage, "compared": compared,
                                     "changes": changes})
        self.store.save_run(run)
        if run.trial and outcome == "completed" and run.docked:
            self._validate(route.id, run, geometry_at_start)
        if rec is not None and coverage is not None and outcome == "completed":
            self._plan_looks(route.id, run, rec, geometry_at_start)
        with self.lock:
            self.run, self.live = run, None
            self.raw_until = time.time() + RAW_KEEP_S
        for f in findings:
            if f.kind == "obstacle":  # the others were sent as they happened
                self._event("finding", finding=f)
                self._hook("finding", run, f, False)
        for c in changes:
            if c.judged and not c.live:  # the fast layer's went out as they were seen
                self._event("change", change=c)
            if not c.live:
                self._hook("change", run, c, False)
        self._event("ended", outcome=outcome)
        self._hook("ended", run)
        _log(f"patrol {run.name} ({run.id}) {outcome}{f' ({reason.code})' if reason else ''}, "
             f"{sum(s.state == 'reached' for s in run.stops)}/{len(run.stops)} stops, {run.distance:.1f} m")

    def _refs(self, route: PatrolRoute, run: PatrolRun) -> tuple[list, dict]:
        """The route's earlier completed runs at the same time of day with their lidar per cell (moved onto this
        run's map when it was made again since), latest first; and those moves."""
        refs, moves = [], {}
        for r in self.store.runs(limit=400):
            if r.route != route.id or r.id == run.id or r.outcome != "completed" or r.started >= run.started \
                    or not compare.same_time(r.started, run.started):
                continue
            rows = self.store.scans(r.id)
            if rows is None or not len(rows.get("free", ())):
                continue
            if r.map_id and run.map_id and r.map_id != run.map_id:  # made on a map since made again
                move = self.map_move(r.map_id, run.map_id)
                if move is None:
                    continue
                rows, moves[r.id] = compare.moved_rows(rows, move), move
            refs.append((r, rows))
            if len(refs) >= compare.REFS:
                break
        return refs, moves

    def _live_start(self, route: PatrolRoute, run: PatrolRun, reach: float):
        """The fast layer, when it is switched on, something new in the way is looked for while driving, and there
        are runs to compare with: the reference lidar over the ground the reference runs drove (checked within the
        run's reach of the robot, as the end compares within reach of the path), and the latest one's frames for
        photos."""
        settings = self.compare_settings()
        if not settings.live:
            return None
        if not any(e.id == "new_object" and e.live for e in self.hooks.events(run.started)):
            _log(f"patrol {run.name}: not comparing while driving: something new in the way is not looked for "
                 "while driving")
            return None
        refs, moves = self._refs(route, run)
        paths = []
        for r, _ in refs:
            stored = self.store.coverage(r.id)
            pts = [(x, y) for x, y, _ in (stored[1].get("path", []) if stored else [])]
            if pts:
                m = moves.get(r.id)
                paths.append(m.points(np.array(pts)) if m is not None else np.array(pts))
        if not refs or not paths:
            return None
        box = cv.Grid.around(np.vstack(paths), cv.COVER_M + 1.0)
        live = compare.LiveShape([compare.Snapshot.of(r.id, rows, box) for r, rows in refs], box, settings.min_size,
                                 reach, self.store.accepted(route.id)["new"])
        latest = refs[0][0].id
        track = self.store.track(latest)
        frames = list(track.frames) if track else []
        m = moves.get(latest)
        if m is not None:
            frames = [f.model_copy(update=dict(zip(("x", "y"), m.point(f.x, f.y))) | {"yaw": m.yaw(f.yaw)}) for f in frames]
        _log(f"patrol {run.name}: comparing while driving, with {len(refs)} earlier runs")
        return live, frames, latest

    def _live_check(self) -> None:
        """Every LIVE_EVERY_S: new changes near the robot go to agents straight away, at most LIVE_PER_MIN a minute,
        the ones in the way first, then the largest; the rest are offered again on the next checks."""
        rec = self.way.recorder if self.way is not None else None
        now = time.time()
        if self.live_cmp is None or rec is None or now - self.live_at < compare.LIVE_EVERY_S:
            return
        self.live_at = now
        _, pose = self.robot.get("pose")
        if pose is None or rec.scans is None:
            return
        self.live_times = [t for t in self.live_times if now - t < 60]
        room = LIVE_PER_MIN - len(self.live_times)
        if room <= 0:
            return
        live, ref_frames, ref_run = self.live_cmp
        found = live.check(rec.scans, pose[0], pose[1])
        if not found:
            return
        ahead = [tuple(p) for p in self.way.path] if self.way.path is not None else []
        path = np.array([(x, y) for x, y, _ in rec.path] + ahead)
        offered =[(len(path) > 0 and float(cv.path_distance(c.cells, path).min()) <= BAND, c) for c in found]
        offered.sort(key=lambda o: (not o[0], -o[1].size))
        fovs = {cam: m.fov for cam, m in rec.mounts.items()}
        with rec.lock:
            frames = list(rec.frames)
        for in_way, c in offered[:room]:
            live.hand(c)
            self.live_times.append(now)
            mine = compare.best_frame(frames, c.x, c.y, fovs)
            ref = compare.best_frame(ref_frames, c.x, c.y, fovs, near_to=mine) if mine is not None else None
            box, ref_box = _boxes(rec, mine, ref, c)
            ch = PatrolChange(id=f"l{len(self.live_changes) + 1}", kind=c.kind, x=c.x, y=c.y, size=c.size, in_way=in_way,
                              photo=mine.photo if mine else None, ref_run=ref_run if ref else None,
                              ref_photo=ref.photo if ref else None, box=box, ref_box=ref_box, judged=True, live=True)
            with self.lock:
                self.live_changes.append(ch)
                run = self.run.model_copy(update={"changes": list(self.live_changes)})
            self.live_cells[ch.id] = [list(x) for x in c.cells]
            self._event("change", change=ch)
            self._hook("change", run, ch, True)

    def live_changes_of(self, run_id: str) -> list[PatrolChange]:
        with self.lock:
            live = self.live is not None and self.run is not None and self.run.id == run_id
            return list(self.live_changes) if live else []

    def _compare(self, route: PatrolRoute, run: PatrolRun, rec: Recorder) -> tuple[int, list[PatrolChange]]:
        """This run against the route's earlier runs at the same time of day (compare.py): how many it was compared
        with, and the changes, largest first, the first few marked for agents to judge. Changes the fast layer
        handed out while driving keep their ids and verdicts."""
        refs, moves = self._refs(route, run)
        if not refs or len(rec.path) < 2:
            return 0, list(self.live_changes)
        path = np.array([(x, y) for x, y, _ in rec.path])
        box, near = compare.region(np.vstack([path[::3], path[-1:]]), rec.reach)  # every 30 cm is close enough
        now = compare.Snapshot.of(run.id, rec.scan_arrays(), box)
        snaps = [compare.Snapshot.of(r.id, rows, box) for r, rows in refs]
        settings = self.compare_settings()
        found = compare.changes(now, snaps, near, box, settings.min_size, self.store.accepted(route.id))
        frames, fovs = list(rec.frames), {cam: m.fov for cam, m in rec.mounts.items()}
        tracks: dict[str, PatrolTrack | None] = {}
        out, cells = [], {}
        for k, c in enumerate(found):
            mine = compare.best_frame(frames, c.x, c.y, fovs)
            ref_run = c.refs[0] if c.refs else None
            ref = None
            if ref_run is not None and mine is not None:
                if ref_run not in tracks:
                    tracks[ref_run] = self.store.track(ref_run)
                    m = moves.get(ref_run)
                    if m is not None and tracks[ref_run] is not None:  # its photos' poses on the current map
                        tracks[ref_run] = tracks[ref_run].model_copy(update={"frames": [
                            f.model_copy(update=dict(zip(("x", "y"), m.point(f.x, f.y))) | {"yaw": m.yaw(f.yaw)})
                            for f in tracks[ref_run].frames]})
                ref = compare.best_frame(tracks[ref_run].frames if tracks[ref_run] else [], c.x, c.y, fovs, near_to=mine)
            in_way = c.kind == "new" and float(cv.path_distance(c.cells, path).min()) <= BAND  # its near edge counts
            cid = f"c{k + 1}"
            box, ref_box = _boxes(rec, mine, ref, c)
            out.append(PatrolChange(id=cid, kind=c.kind, x=c.x, y=c.y, size=c.size, in_way=in_way, varies=c.varies,
                                    photo=mine.photo if mine else None, ref_run=ref_run,
                                    ref_photo=ref.photo if ref else None, box=box, ref_box=ref_box,
                                    judged=k < settings.judged))
            cells[cid] = [list(x) for x in c.cells]
        out += self._look_changes(route, run, rec, refs, moves, [(c.x, c.y) for c in out], settings, len(out))
        live = list(self.live_changes)
        for k, c in enumerate(out):  # seen while driving already: the same change, judged then
            same = next((l for l in live if l.kind == c.kind and math.hypot(l.x - c.x, l.y - c.y) < compare.LIVE_SAME_M),
                        None)
            if same is not None:
                live.remove(same)
                cells[same.id] = cells.pop(c.id, self.live_cells.get(same.id, []))
                out[k] = c.model_copy(update={"id": same.id, "judged": True, "live": True,
                                               "photo": same.photo or c.photo, "ref_run": same.ref_run or c.ref_run,
                                               "ref_photo": same.ref_photo or c.ref_photo})
        for l in live:  # noticed while driving, not there at the end (someone walking by): kept, with its verdict
            cells[l.id] = self.live_cells.get(l.id, [])
        out += live
        self.store.save_change_cells(run.id, cells)
        _log(f"patrol {run.name}: compared with {len(snaps)} earlier runs, {sum(c.kind == 'new' for c in out)} new, "
             f"{sum(c.kind == 'gone' for c in out)} gone, {sum(c.kind == 'look' for c in out)} looks")
        return len(snaps), out

    def _look_changes(self, route, run, rec: Recorder, refs, moves, skip, settings, first: int) -> list[PatrolChange]:
        """Looks against the latest reference run that kept its look features (compare.look_changes)."""
        mine = self.store.looks(run.id)
        if mine is None:
            return []
        for r, _ in refs:
            theirs = self.store.looks(r.id)
            track = self.store.track(r.id)
            if theirs is None or track is None:
                continue
            frames = track.frames
            m = moves.get(r.id)
            if m is not None:  # its photos' poses on the current map
                frames = [f.model_copy(update=dict(zip(("x", "y"), m.point(f.x, f.y))) | {"yaw": m.yaw(f.yaw)})
                          for f in frames]
            sizes = {}
            for f in rec.frames:
                if f.camera not in sizes and f.photo and (p := self.store.photo(run.id, f.photo)):
                    sizes[f.camera] = privacy.size(p.read_bytes())
            feats = lambda z: {str(n): z["features"][k] for k, n in enumerate(z["names"])}  # noqa: E731
            normal = self.store.accepted(route.id).get("look", set())  # places someone said look different anyway
            found = [c for c in compare.look_changes(list(rec.frames), feats(mine), frames, feats(theirs), rec.grid,
                                                     {cam: mt.fov for cam, mt in rec.mounts.items()}, sizes, skip,
                                                     settings.min_size)
                     if cv.cell_of(c.x, c.y) not in normal]
            trial = not settings.looks
            return [PatrolChange(id=f"c{first + k + 1}", kind="look", x=c.x, y=c.y, size=c.size, photo=c.photo,
                                 ref_run=r.id, ref_photo=c.ref_photo, trial=trial,
                                 judged=not trial and first + k < settings.judged) for k, c in enumerate(found)]
        return []

    def _plan_looks(self, route_id: str, run: PatrolRun, rec: Recorder, geometry_at_start: str) -> None:
        """Work out the route's look points from this run, unless it has some for the way it is now."""
        current = self.store.route(route_id)
        if current is None or self.fingerprint(current) != geometry_at_start:
            return
        if current.look is not None and current.look.geometry == geometry_at_start:
            return
        try:
            got = look_plan(list(rec.frames), rec.data(), self.walls(), self.zones(), [s.at for s in run.stops])
        except Exception:  # noqa: BLE001
            _log("patrol look points failed:\n" + traceback.format_exc())
            return
        if got is None:
            return
        points, before, after = got
        plan = PatrolLookPlan(points=points, run=run.id, geometry=geometry_at_start, at=time.time(),
                              before=round(before, 3), expected=round(after, 3))
        self.store.save_route(current.model_copy(update={"look": plan}))
        _log(f"patrol {run.name}: {len(points)} look points, coverage {before:.0%} on the way, {after:.0%} expected")

    def _validate(self, route_id: str, run: PatrolRun, geometry_at_start: str) -> None:
        """A full trial: record it on the route, unless the route or its surroundings changed during the run."""
        current = self.store.route(route_id)
        if current is None or self.fingerprint(current) != geometry_at_start:
            _log("patrol trial done, but the route, zones or places changed meanwhile: not counted")
            return
        self.store.save_route(current.model_copy(update={"trial": PatrolTrial(run=run.id, at=time.time(),
                                                                               geometry=geometry_at_start)}))
