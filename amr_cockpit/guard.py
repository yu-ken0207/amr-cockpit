"""The guard (docs/guard.md): the robot stands at one place, on its dock or at a spot, and tells when somebody turns
up. It learns how the room looks to the lidar, then watches for clumps where the room was clear that are the size of
a person and keep moving. It looks at them with the lights off and asks whether a real person is there, tells on
the channels set up (notify.py), and only then turns its front light on.

While it stands guard nobody else has the robot (the server refuses their commands and drive keys, a scheduled
patrol waits and is skipped, the sentry stands down); the emergency stop works as ever."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import modes, privacy, sighting
from . import protocol as P
from .adapters.base import CommandResult, RobotAdapter
from .sentry import PERSON_Q, SAY, too_dark

TICK_S = 0.2  # the lidar is looked at this often
CELL = 0.1  # m: the room is kept as the lidar's hits on a grid this fine (map frame)
REACH_M = 8.0  # lidar points farther than this are left out (sparse, and far from where it guards)
CLUMP_M = 0.3  # points nearer each other than this, in the scan's order, make one clump
MATCH_M = 0.6  # a clump this near where somebody was is them still
MOVE_M = 0.15  # moved this far at least while it kept on: moving
LOST_S = 1.0  # a clump not seen this long before it counted is forgotten
SETTLE_S = 0.8  # standing still before a picture
FRESH_S = 1.5  # a camera frame older than this is not looked at
ASK_TIMEOUT_S = 15.0
TURN_W = 0.6  # rad/s
FACE_SLACK = math.radians(20)  # facing somebody: turned again once they are this far off the middle
LEG_TIMEOUT_S = 180.0
LIGHT_ON = 255
KEEP_DAYS = 30
SAFE = re.compile(r"^\d{8}-\d{6}$")
NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}\.jpg$")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} guard: {msg}", flush=True)


class GuardStore:
    """data/guard/<id>/: session.json, its photos, and in originals/ those before people were masked; kept KEEP_DAYS days."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "guard"

    def save(self, s: P.GuardSession) -> None:
        folder = self.dir / s.id
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "session.json.tmp"
        tmp.write_text(s.model_dump_json(indent=1), encoding="utf-8")
        tmp.replace(folder / "session.json")

    def session(self, sid: str) -> P.GuardSession | None:
        if not SAFE.fullmatch(sid):
            return None
        try:
            return P.GuardSession.model_validate_json((self.dir / sid / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def sessions(self, limit: int = 30) -> list[P.GuardSession]:
        """The latest first."""
        out = []
        for folder in sorted(self.dir.iterdir(), reverse=True) if self.dir.is_dir() else []:
            if (s := self.session(folder.name)) is not None:
                out.append(s)
                if len(out) >= limit:
                    break
        return out

    def save_photo(self, sid: str, name: str, jpg: bytes) -> None:
        folder = self.dir / sid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(jpg)

    def save_original(self, sid: str, name: str, jpg: bytes) -> None:
        """Readable by this account only: people can be told on it."""
        folder = self.dir / sid / "originals"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(jpg)

    def photo(self, sid: str, name: str, original: bool = False) -> Path | None:
        if not SAFE.fullmatch(sid) or not NAME.fullmatch(name):
            return None
        path = self.dir / sid / "originals" / name if original else self.dir / sid / name
        return path if path.is_file() else None

    def prune(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        for folder in self.dir.iterdir() if self.dir.is_dir() else []:
            try:
                started = time.mktime(time.strptime(folder.name, "%Y%m%d-%H%M%S"))
            except ValueError:
                continue
            if now - started > KEEP_DAYS * 86400:
                shutil.rmtree(folder, ignore_errors=True)


def to_map(scan, pose) -> np.ndarray:
    """The scan's points within REACH_M (base_link, in the scan's angular order) on the map."""
    pts = np.asarray(scan, dtype=float).reshape(-1, 2)
    pts = pts[np.hypot(pts[:, 0], pts[:, 1]) <= REACH_M]
    if not len(pts):
        return pts
    pts = pts[np.argsort(np.arctan2(pts[:, 1], pts[:, 0]))]
    x, y, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    return np.column_stack((x + c * pts[:, 0] - s * pts[:, 1], y + s * pts[:, 0] + c * pts[:, 1]))


class Room:
    """How the room looks to the lidar from where the robot stands: the grid cells (map frame) its points fell in
    while it learned, and the cells round them (the pose wobbles a little, turning most)."""

    def __init__(self):
        self.hit: set[tuple[int, int]] = set()

    def learn(self, pts: np.ndarray) -> None:
        if len(pts):
            self.hit.update(map(tuple, np.unique(np.floor(pts / CELL).astype(int), axis=0).tolist()))

    def settle(self) -> None:
        self.hit = {(i + di, j + dj) for i, j in self.hit for di in (-1, 0, 1) for dj in (-1, 0, 1)}

    def new(self, pts: np.ndarray) -> np.ndarray:
        """The points where the room was clear."""
        if not len(pts):
            return pts
        cells = np.floor(pts / CELL).astype(int).tolist()
        return pts[np.array([tuple(c) not in self.hit for c in cells])]


def clumps(pts: np.ndarray) -> list[tuple[tuple[float, float], float]]:
    """(centre, width) of each run of points, in the scan's order, each nearer the one before than CLUMP_M."""
    out = []
    if not len(pts):
        return out
    gaps = np.hypot(*np.diff(pts, axis=0).T) > CLUMP_M if len(pts) > 1 else np.array([], dtype=bool)
    starts = [0] + [int(i) + 1 for i in np.flatnonzero(gaps)]
    for a, b in zip(starts, starts[1:] + [len(pts)]):
        run = pts[a:b]
        width = float(np.hypot(*(run[-1] - run[0]))) if len(run) > 1 else 0.0
        out.append(((float(run[:, 0].mean()), float(run[:, 1].mean())), width))
    return out


@dataclass
class Track:
    """A clump of the size of a person followed from scan to scan."""
    first_t: float
    first: tuple[float, float]
    at: tuple[float, float]
    seen_t: float
    moved: float = 0.0
    counted: bool = False  # it kept moving: somebody perhaps

    def moving(self, now: float, keep_s: float) -> bool:
        return now - self.first_t >= keep_s and self.moved >= MOVE_M


class Tracks:
    """Clumps the size of a person, matched to where one was last, until one keeps moving."""

    def __init__(self):
        self.items: list[Track] = []

    def update(self, found: list[tuple[tuple[float, float], float]], s: P.GuardSettings, now: float) -> Track | None:
        """Takes in a scan's clumps; returns a track that has just come to count, if any."""
        sized = [c for c, w in found if s.min_width <= w <= s.max_width]
        free = list(self.items)
        for c in sized:
            near = min(free, key=lambda t: math.dist(t.at, c), default=None)
            if near is not None and math.dist(near.at, c) <= MATCH_M:
                free.remove(near)
                near.at, near.seen_t = c, now
                near.moved = max(near.moved, math.dist(near.first, c))
            else:
                self.items.append(Track(first_t=now, first=c, at=c, seen_t=now))
        self.items = [t for t in self.items if t.counted or now - t.seen_t <= LOST_S]
        for t in self.items:
            if not t.counted and t.moving(now, s.moving_s):
                t.counted = True
                return t
        return None

    def forget(self, track: Track) -> None:
        if track in self.items:
            self.items.remove(track)


class Guard:
    """`settings()`: (GuardSettings, SentrySettings: its line to say); `go(x, y, yaw)` drives the cockpit's own route
    there and `wait(timeout)` waits for it: (outcome, note); `go_home()`, `halt()`, `on_dock()`; `reachable(x, y)`: a
    way there from where the robot stands; `asks`; `people`: the cockpit's person detector, or None; `light(which,
    level)`; `say(text)`; `alerts`; `map_id()`; `lang()`; `estop()`: the emergency stop is on."""

    def __init__(self, robot: RobotAdapter, teleop, store: GuardStore,
                 settings: Callable[[], tuple[P.GuardSettings, P.SentrySettings]],
                 go: Callable[[float, float, float | None], CommandResult],
                 wait: Callable[[float], tuple[str, P.Note | None]], go_home: Callable[[], CommandResult],
                 halt: Callable[[], None], on_dock: Callable[[], bool], reachable: Callable[[float, float], bool],
                 asks, map_id: Callable[[], str | None], people=None, say: Callable[[str], object] | None = None,
                 alerts=None, light: Callable[[str, int], int] | None = None, lang: Callable[[], str] = lambda: "en",
                 estop: Callable[[], bool] = lambda: False):
        self.robot, self.teleop, self.store, self.kept_settings = robot, teleop, store, settings
        self.change: P.GuardChange | None = None  # different for this guard only (modes.py)
        self.go, self.wait, self.go_home, self.halt, self.on_dock = go, wait, go_home, halt, on_dock
        self.reachable, self.asks, self.map_id, self.people = reachable, asks, map_id, people
        self.say, self.alerts, self.light, self.lang, self.estop = say, alerts, light, lang, estop
        # held briefly only (never over a drive, a file or a question); `live` is read without it
        self.lock = threading.RLock()
        self.session: P.GuardSession | None = None
        self.live: P.GuardLive | None = None
        self.stopping = threading.Event()
        self.thread: threading.Thread | None = None
        self.lit = False
        self.told_at: list[tuple[float, float, float]] = []  # where somebody was told about: x, y, when

    def settings(self) -> tuple[P.GuardSettings, P.SentrySettings]:
        s, sentry = self.kept_settings()
        return modes.apply(s, self.change), sentry

    # ---------- from the page and the server ----------
    def state(self) -> P.GuardLive | None:
        return self.live

    def begin(self, msg: P.GuardStartMsg, now: float | None = None) -> CommandResult:
        """Start guarding (the server has checked nothing else has the robot)."""
        now = time.time() if now is None else now
        spot = None
        if msg.where == "spot":
            if msg.x is None or msg.y is None or msg.yaw is None:
                return CommandResult(ok=False, detail="guard_bad_spot")
            if not self.reachable(msg.x, msg.y):
                return CommandResult(ok=False, detail="guard_unreachable")
            spot = (round(msg.x, 3), round(msg.y, 3), round(math.remainder(msg.yaw, math.tau), 4))
        if self.map_id() is None:
            return CommandResult(ok=False, detail="guard_no_map")
        if msg.until is not None and msg.until <= now:
            return CommandResult(ok=False, detail="guard_bad_until")
        with self.lock:
            if self.session is not None:
                return CommandResult(ok=False, detail="guard_running")
            self.session = P.GuardSession(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), started=now,
                                          until=msg.until, where=msg.where, spot=spot, map_id=self.map_id())
            self.live = P.GuardLive(session=self.session.id, where=msg.where, spot=spot, phase="going", until=msg.until,
                                    agent=bool(self.asks.answerable), changed=modes.changed(self.kept_settings()[0], msg.change))
            self.change = msg.change
            self.stopping.clear()
            self.told_at = []
            session = self.session
        self.store.save(session)
        _log(f"started: {msg.where}{f' at {spot}' if spot else ''}, until {msg.until}")
        self.thread = threading.Thread(target=self._run, daemon=True, name="guard")
        self.thread.start()
        return CommandResult(ok=True)

    def stop(self) -> bool:
        """Stop guarding (anyone may): lights off, home from a spot. False when it was not guarding."""
        if self.session is None:
            return False
        self.stopping.set()
        self.halt()
        self.teleop.stop_spin()
        return True

    def close(self) -> None:
        self.stop()
        if self.thread is not None:
            self.thread.join(5)

    # ---------- its run ----------
    def _run(self) -> None:
        outcome, note = "ended", None
        self.robot.store.watch("page", +1)  # the lidar and the front camera stay awake, on the dock too
        try:
            outcome, note = self._guard()
        except Exception:  # noqa: BLE001  a guard that fails still ends tidily
            _log("failed:\n" + traceback.format_exc())
            outcome = "failed"
        finally:
            self.robot.store.watch("page", -1)
            self._lights(False)
            self._close(outcome, note)

    def _guard(self) -> tuple[str, P.Note | None]:
        s, _ = self.settings()
        spot = self.session.spot
        if spot is not None:
            if not self._to_spot(spot, "going"):
                return ("stopped", None) if self.stopping.is_set() else ("failed", P.Note(code="guard_unreachable"))
        elif not self.on_dock() and not self._home(True):
            return ("stopped", None) if self.stopping.is_set() else ("failed", P.Note(code="dock_failed"))
        while not self._over():
            charging = spot is not None and self.on_dock()
            if spot is not None and not charging and self._battery_low():
                _log("battery low: home to charge")
                self._update(phase="going")
                if not self._home(True):
                    return ("stopped", None) if self.stopping.is_set() else ("failed", P.Note(code="dock_failed"))
                with self.lock:
                    self.session.charges += 1
                self.store.save(self.session)
                continue
            if charging and self._charged():
                _log("charged: back to the spot")
                if not self._to_spot(spot, "returning"):
                    return ("stopped", None) if self.stopping.is_set() else ("failed", P.Note(code="guard_unreachable"))
                continue
            self._watch(charging)
        return ("stopped" if self.stopping.is_set() else "ended"), None

    def _over(self) -> bool:
        if self.stopping.is_set():
            return True
        until = self.session.until if self.session else None
        return until is not None and time.time() >= until

    def _watch(self, charging: bool) -> None:
        """Learns the room where it stands, then watches until it is over, or it is to go and charge or go back."""
        s, _ = self.settings()
        self._update(phase="learning", target=None)
        room, tracks = Room(), Tracks()
        end = time.time() + s.learn_s
        while time.time() < end and not self._over():
            if (scan := self._scan()) is not None:
                room.learn(scan)
            self._sleep(TICK_S)
        room.settle()
        self._update(phase="charging" if charging else "watching")
        _log(f"watching{' from the dock, charging' if charging else ''}: {len(room.hit)} cells learnt")
        while not self._over():
            if self.estop():
                self._sleep(TICK_S)
                continue
            s, _ = self.settings()
            if charging and self._charged():
                return
            if not charging and self.session.spot is not None and self._battery_low():
                return
            scan = self._scan()
            if scan is not None:
                track = tracks.update(clumps(room.new(scan)), s, time.time())
                if track is not None:
                    self._someone(track, tracks, room, charging)
                    self._update(phase="charging" if charging else "watching", target=None)
            self._sleep(TICK_S)

    # ---------- somebody ----------
    def _someone(self, track: Track, tracks: Tracks, room: Room, on_dock: bool) -> None:
        """Somebody perhaps: looked at, told, lit, watched until gone."""
        s, sentry = self.settings()
        x, y = track.at
        now = time.time()
        with self.lock:
            n = len(self.session.sightings) + 1
        sid = f"g{n}"
        quiet = any(math.hypot(x - tx, y - ty) <= s.same_m and now - t < s.quiet_min * 60 for tx, ty, t in self.told_at)
        self._update(phase="looking", target=(round(x, 2), round(y, 2)))
        _log(f"somebody perhaps at ({x:.2f}, {y:.2f}){' (told lately)' if quiet else ''}")
        if not on_dock and not quiet:
            self._face_point(x, y)
        in_view = self._in_view(x, y)
        if quiet or not in_view:
            sighting_ = P.GuardSighting(id=sid, at=now, x=round(x, 2), y=round(y, 2), verdict="unseen", by="lidar",
                                        quiet=quiet)
            self._add(sighting_)
            self._until_gone(track, tracks, room, sighting_, s, follow=False)
            return
        jpg, pose = self._picture()
        verdict, by = self._judge(jpg, pose)
        name = None
        sent = None
        originals: list[str] = []
        if jpg is not None:
            name = f"{sid}.jpg"
            sent, originals = self._keep(name, jpg, s)
        sighting_ = P.GuardSighting(id=sid, at=now, x=round(x, 2), y=round(y, 2), verdict=verdict, by=by, photo=name, originals=originals)
        self._add(sighting_)
        tell = verdict == "person" or (verdict == "unsure" and s.tell_unsure)
        if tell and self.alerts is not None:
            mention = s.mention_sure if verdict == "person" else s.mention_unsure
            if self.alerts.guard_event(self.session, sighting_, sent, mention):
                sighting_.told = True
                self._update(told=sum(1 for g in self.session.sightings if g.told))
            self.told_at.append((x, y, now))
        if tell:
            self._light_up(sighting_, s, sentry)
        self.store.save(self.session)
        self._until_gone(track, tracks, room, sighting_, s, follow=tell and s.follow and not on_dock)

    def _light_up(self, sighting_: P.GuardSighting, s: P.GuardSettings, sentry: P.SentrySettings) -> None:
        """Last: the front light, the line if set, and a second picture with the light on."""
        if s.lights:
            self._lights(True)
        if s.speak and self.say is not None:
            try:
                self.say(sentry.say or SAY.get(self.lang(), SAY["en"]))
            except Exception as e:  # noqa: BLE001  a line not said is no reason to stop guarding
                _log(f"could not speak: {e}")
        if not s.lights:
            return
        jpg, _ = self._picture()
        if jpg is None:
            return
        name = f"{sighting_.id}-lit.jpg"
        sent, originals = self._keep(name, jpg, s)
        sighting_.lit_photo = name
        sighting_.originals = [*sighting_.originals, *originals]
        if sighting_.told and self.alerts is not None:
            self.alerts.guard_lit(self.session, sighting_, sent)

    def _until_gone(self, track: Track, tracks: Tracks, room: Room, sighting_: P.GuardSighting, s: P.GuardSettings,
                    follow: bool) -> None:
        """Watches them (turning to keep them in view with `follow`) until the lidar has lost them `gone_s`."""
        while not self._over():
            scan = self._scan()
            now = time.time()
            if scan is not None:
                # the size of somebody only: turned, the room's walls show a few points between those it learnt
                near = [c for c, w in clumps(room.new(scan))
                        if s.min_width <= w <= s.max_width and math.dist(c, track.at) <= MATCH_M * 2]
                if near:
                    track.at = min(near, key=lambda c: math.dist(c, track.at))
                    track.seen_t = now
                    self._update(target=(round(track.at[0], 2), round(track.at[1], 2)))
                    if follow and not self._in_view(*track.at, slack=FACE_SLACK):
                        self._face_point(*track.at)
            if now - track.seen_t >= s.gone_s:
                break
            self._sleep(TICK_S)
        sighting_.left = time.time()
        tracks.forget(track)
        self._lights(False)
        spot = self.session.spot if self.session else None
        if follow and spot is not None and not self.on_dock():
            self._face(spot[2])
        self.store.save(self.session)
        _log(f"{sighting_.id}: gone")

    def _judge(self, jpg: bytes | None, pose) -> tuple[str, str]:
        """What the picture shows: the agent's word; without one, the robot's (and the cockpit's) detector. Too dark
        to tell is not lit up to make sure (the lights come last): somebody perhaps."""
        if jpg is None:
            return "unsure", "lidar"
        if too_dark(jpg):
            return "unsure", "dark"
        if self.asks.answerable:
            q = PERSON_Q.get(self.lang(), PERSON_Q["en"])
            # asked as the sentry's question (agents answer that kind), the guard's own id beside it
            ans = self.asks.ask("sentry", q, jpg, "front", pose, {"guard": self.session.id}, ASK_TIMEOUT_S)
            if ans is not None and ans.answer in ("yes", "no"):
                return ("person" if ans.answer == "yes" else "not_person"), "agent"
        return ("person" if self._detected(jpg) else "not_person"), "detector"

    def _detected(self, jpg: bytes) -> list[tuple[float, float, float, float]]:
        """People in the front camera, (x, y, w, h) in its pixels: the robot's own detector, then the cockpit's."""
        t, seen = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in seen or []
                 if d.get("label") == "person" and d.get("camera") == "front" and time.time() - t <= FRESH_S]
        if boxes:
            return boxes
        if self.people is None:
            return []
        try:
            return list(self.people(jpg))
        except Exception:  # noqa: BLE001
            return []

    def _keep(self, name: str, jpg: bytes, s: P.GuardSettings) -> tuple[bytes, list[str]]:
        """Keep a photo as the settings say, and the one before people were masked beside it. (the photo to send, [name] when
        there is such a one)."""
        assert self.session is not None
        sent = self._masked(jpg, s)
        self.store.save_photo(self.session.id, name, sent)
        if sent is jpg:
            return sent, []
        try:
            self.store.save_original(self.session.id, name, jpg)
        except OSError as e:  # the masked one is there, and somebody has to be told
            _log(f"original not kept: {type(e).__name__}")
            return sent, []
        return sent, [name]

    def _masked(self, jpg: bytes, s: P.GuardSettings) -> bytes:
        """As the photo is kept and sent: people masked, unless the settings say not."""
        if not s.mask_sent:
            return jpg
        boxes = self._detected(jpg)
        return privacy.mask(jpg, boxes) if boxes else jpg

    # ---------- the robot ----------
    def _scan(self) -> np.ndarray | None:
        t, scan = self.robot.get("scan")
        _, pose = self.robot.get("pose")
        if scan is None or pose is None or time.time() - t > FRESH_S or self.teleop.spin_status()[0]:
            return None  # not while it turns: the pose and the scan do not quite match then
        return to_map(scan, pose)

    def _in_view(self, x: float, y: float, slack: float = 0.0) -> bool:
        """Whether (x, y) is in the front camera's view, `slack` inside its edges."""
        _, pose = self.robot.get("pose")
        if pose is None:
            return False
        cam = next((c.yaw for c in self.robot.cameras if c.id == "front"), 0.0)
        off = math.remainder(math.atan2(y - pose[1], x - pose[0]) - pose[2] - cam, math.tau)
        return abs(off) <= max(0.0, sighting.fov(self.robot, "front") / 2 - 0.05 - slack)

    def _face_point(self, x: float, y: float) -> None:
        _, pose = self.robot.get("pose")
        if pose is not None:
            self._face(math.atan2(y - pose[1], x - pose[0]))

    def _face(self, yaw: float) -> None:
        _, pose = self.robot.get("pose")
        if pose is None or self.stopping.is_set():
            return
        turn = math.remainder(yaw - pose[2], math.tau)
        if abs(turn) < math.radians(10) or not self.teleop.start_spin(math.copysign(TURN_W, turn), abs(turn)):
            return
        while self.teleop.spin_status()[0] and not self.stopping.is_set():
            time.sleep(0.05)

    def _picture(self) -> tuple[bytes | None, tuple | None]:
        self._sleep(SETTLE_S)
        t, jpg = self.robot.get("front")
        _, pose = self.robot.get("pose")
        if jpg is None or pose is None or time.time() - t > FRESH_S:
            return None, None
        return jpg, tuple(pose)

    def _lights(self, on: bool) -> None:
        if self.light is None or on == self.lit:
            return
        try:
            self.light("front", LIGHT_ON if on else 0)
            self.lit = on
            self._update(lit=on)
        except Exception as e:  # noqa: BLE001  the robot's link drops an answer now and then
            _log(f"front light {'on' if on else 'off'}: {type(e).__name__}")

    def _to_spot(self, spot, phase: str) -> bool:
        """To its spot, facing the way set: two tries."""
        self._update(phase=phase, target=None)
        for _ in range(2):
            if self.stopping.is_set():
                return False
            r = self.go(spot[0], spot[1], spot[2])
            if r.ok and self.wait(LEG_TIMEOUT_S)[0] == "arrived":
                self._face(spot[2])
                return True
            _log(f"could not get to the spot: {r.detail or 'no route'}")
        return False

    def _home(self, guarding: bool = False) -> bool:
        """`guarding`: part of the guard, so being stopped ends it (once over, the drive home is what is left to do)."""
        for _ in range(2):
            if guarding and self.stopping.is_set():
                return False
            r = self.go_home()
            if r.ok:
                self.wait(LEG_TIMEOUT_S)
            if self.on_dock():
                return True
        return self.on_dock()

    def _battery(self) -> int | None:
        _, status = self.robot.get("status")
        return status.get("battery") if status else None

    def _battery_low(self) -> bool:
        b = self._battery()
        return b is not None and b <= self.settings()[0].home_at

    def _charged(self) -> bool:
        b = self._battery()
        return b is not None and b >= self.settings()[0].back_at

    def _sleep(self, secs: float) -> None:
        self.stopping.wait(secs)

    # ---------- its record ----------
    def _add(self, sighting_: P.GuardSighting) -> None:
        with self.lock:
            self.session.sightings.append(sighting_)
            if self.live is not None:
                marks = [P.GuardMark(x=g.x, y=g.y, verdict=g.verdict) for g in self.session.sightings]
                self.live = self.live.model_copy(update={"sightings": len(marks), "marks": marks})
        self.store.save(self.session)

    def _update(self, **changes) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update=changes)

    def _close(self, outcome: str, note: P.Note | None) -> None:
        with self.lock:
            session = self.session
            if session is None:
                return
            session.ended, session.outcome, session.note = time.time(), outcome, note
        if not self.on_dock():  # home (a failed spot too)
            self._update(phase="going_home", target=None)
            self._home()
        self.store.save(session)
        with self.lock:
            self.session, self.live, self.change = None, None, None
        _log(f"ended: {outcome}")
        if self.alerts is not None and outcome == "failed":
            self.alerts.guard_failed(session)
