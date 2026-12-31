"""Cute mode: someone crouches in front of the robot and claps their hands toward it, the way one calls a dog, and
the robot answers like a pleased dog would (docs/cute.md).

The call, seen with every sensor the robot has:
- Crouching: the front camera's person (the robot's own detector, or the cockpit's) whose head is lower than
  `crouch_height_m`. From a little way off, how high their head is comes from where the top of their box sits in
  the picture and how far away they are. A camera 7.5 cm up sees the top of a crouching person's head only from
  about 1.5 m; nearer, the depth (ToF) camera, which looks ahead and up, measures the highest point of them. With
  neither, a box cut off at the top does not count as crouching.
- Clapping: the middle of their box (where hands in front of a crouching body are) changing from frame to frame,
  in beats: `claps` hand movements within `window_s`, at least a fifth of a second and at most a second apart,
  while the rest of them keeps still. Someone walking moves all over, and the lidar says they move.
- Toward the robot: they are in front of it, within `max_range_m` and `cone_deg`, and their hands move in front of
  them as the camera sees them; the camera cannot tell which way a face looks, so this is as near as it gets.
- How far, from the lidar cluster their legs (or knees) make in that direction.

The answer, with what a round robot has: turning, a little driving, its two lights and its voice. The front
light is its eyes and the back light its tail. Every motion goes through the drive loop (teleop.start_steer),
with the safety checks of driving by keys and its gentle speeding up:
1. notice: it stops what it does and its eyes open (the front light comes up);
2. turn: it turns to face them, smoothly;
3. tilt: a small turn to one side and back, as a dog tilts its head;
4. come: it comes over, slowly, to `approach_m` from them, its tail glowing;
5. bow: it stands, its eyes dim and come up again, the play bow of a body that cannot lower its front;
6. wag: it sways from side to side, the tail light blinking with each swing;
7. paw: a little step toward them, a double blink and its bark, a lifted paw;
8. linger: it waits, facing them, eyes breathing, then puts its lights back as they were.

It watches while the robot is idle: not driving, not on a patrol, a capture, following or a command of its own.
Anything else that drives the robot ends a greeting at once. On the dock it answers with its eyes, tail and voice
only, unless `from_dock` lets it leave the dock to come over. After a greeting it waits `cooldown_s`.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np

from . import follow_me as fm
from .adapters.base import Camera, Intrinsics, RobotAdapter
from .asked import only_while
from .files import write_text
from .geometry import to_robot, to_world, wrap
from .lights import set_lamp
from .protocol import CuteLive, CutePerson, CuteSettings

TICK_S = 0.1
FRESH_S = 0.5
# Clapping: the middle of the box, made this many pixels square; a frame's change over the last one (0-255); a beat
# is a change above both neighbours and above the higher of these; beats this far apart (s).
CROP, MOTION_MIN, MOTION_K, BEAT_GAP = 24, 6.0, 0.4, (0.2, 1.0)
BODY_STILL = 1.0  # the box's top and bottom thirds change less than the middle (a robot's detector box jitters,
# 2026-11-12: at 0.6 no clap was ever counted); whether they walk is the lidar's to say
STILL_MPS = 0.3  # the lidar sees them move slower than this
TOF_NEAR_M = 0.35  # depth points this near where they stand are theirs
# Driving the greeting: turn rate per rad off, how close counts as facing, how long each part may take at most.
K_W, MAX_W, FACING, TURN_S, COME_S = 1.5, 0.7, math.radians(4), 6.0, 15.0
EYES, DIM = 255, 90  # front light: open, and lowered in the bow


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} cute: {msg}", flush=True)


class CuteSettingsStore:
    """data/cute/settings.json; missing or unreadable means the defaults."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "cute" / "settings.json"
        self.lock = threading.Lock()

    def get(self) -> CuteSettings:
        try:
            return CuteSettings.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return CuteSettings()

    def put(self, s: CuteSettings) -> CuteSettings:
        with self.lock:
            write_text(self.path, s.model_dump_json(indent=1))
        return s


# ---------- seeing the call ----------

def head_height(box, intr: Intrinsics, cam: Camera, dist: float) -> float | None:
    """How high the top of a person's head is (m above the floor), from their box and how far along the floor
    they are; None when the box reaches the top of the picture (the head may be above it)."""
    x, y, w, h = box
    if y <= 2:
        return None
    fx, cx, fy, cy = intr.K[0], intr.K[2], intr.K[4], intr.K[5]
    yn = (y - cy) / fy
    up = math.atan(-yn) - cam.pitch  # above level
    return cam.z + dist * math.tan(up)


class ClapMeter:
    """Hands clapping in front of a body: beats of change in the middle of the box while the rest keeps still."""

    def __init__(self):
        self.last: np.ndarray | None = None
        self.series: deque = deque(maxlen=120)  # (t, middle's change, rest's change)

    def reset(self) -> None:
        self.last = None
        self.series.clear()

    def add(self, t: float, crop: np.ndarray) -> None:
        """`crop`: the person's box, grey, made (3 * CROP, CROP): its top, middle and bottom thirds."""
        crop = crop.astype(np.float32)
        if self.last is not None:
            d = np.abs(crop - self.last)
            mid = float(d[CROP:2 * CROP].mean())
            rest = float(np.concatenate([d[:CROP], d[2 * CROP:]]).mean())
            self.series.append((t, mid, rest))
        self.last = crop

    def beats(self, now: float, window: float) -> int:
        pts = [(t, m, r) for t, m, r in self.series if now - t <= window]
        if len(pts) < 3:
            return 0
        mids = np.array([m for _, m, _ in pts])
        floor = max(MOTION_MIN, MOTION_K * float(mids.max()))  # beats stand out from the frames between
        times = []
        for i in range(1, len(pts) - 1):
            t, m, r = pts[i]
            if m > floor and m >= pts[i - 1][1] and m > pts[i + 1][1] and r < BODY_STILL * m:
                times.append(t)
        if len(times) < 2:
            return len(times)
        gaps = np.diff(times)
        ok = (gaps >= BEAT_GAP[0]) & (gaps <= BEAT_GAP[1])
        best = run = 1  # the longest run of beats in rhythm
        for g in ok:
            run = run + 1 if g else 1
            best = max(best, run)
        return best


def body_crop(img, box) -> np.ndarray | None:
    """The person's box from a BGR image as grey (3 * CROP, CROP): top, middle and bottom thirds stacked."""
    try:
        import cv2
    except ImportError:
        return None
    x, y, w, h = (int(round(v)) for v in box)
    x0, y0 = max(0, x + w // 6), max(0, y)
    x1, y1 = min(img.shape[1], x + w - w // 6), min(img.shape[0], y + h)
    if x1 - x0 < 6 or y1 - y0 < 9:
        return None
    grey = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, (CROP, 3 * CROP), interpolation=cv2.INTER_AREA)


# ---------- the greeting ----------

def eased(t: float, T: float) -> float:
    """0 to 1 over T s, starting and ending gently."""
    return 0.5 - 0.5 * math.cos(math.pi * min(max(t / T, 0.0), 1.0)) if T > 0 else 1.0


def swing(angle: float, T: float, t: float) -> float:
    """The turn rate (rad/s) that turns by `angle` over T s, gently in and out (a half sine)."""
    if T <= 0 or not 0 <= t <= T:
        return 0.0
    return angle * math.pi / (2 * T) * math.sin(math.pi * t / T)


class CuteMode:
    """Watches for the call and plays the greeting, for the server. `light(which, level)` sets a light and returns
    what it was; `busy()` says something else has the robot; `depart()` leaves the dock (the server's own)."""

    def __init__(self, robot: RobotAdapter, teleop, store: CuteSettingsStore, people=None,
                 walls: Callable[[], np.ndarray] = lambda: np.empty((0, 2)),
                 light: Callable[[str, int], int] | None = None, busy: Callable[[], bool] = lambda: False,
                 depart: Callable[[], object] = lambda: None):
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.robot, self.teleop, self.store = robot, teleop, store
        self.walls, self.light, self.busy, self.depart = walls, light, busy, depart
        self.people = people.twin() if people is not None and hasattr(people, "twin") else people
        self.lock = threading.Lock()
        self.settings = store.get()
        self.live: CuteLive | None = None
        self.playing = False
        self.stop_flag = False
        self.last: float | None = None
        self.meter = ClapMeter()
        self.since: float | None = None  # when the call was first seen running
        self.who: float | None = None  # bearing of the person being watched
        self.target: tuple[float, float] | None = None  # them, in the odometry frame, during a greeting
        self.cmd = (0.0, 0.0)
        self.frame_t = 0.0
        self.intrinsics: dict[str, Intrinsics | None] = {}
        self.depth = None
        self.depth_tried = 0.0
        self.place: tuple[float, float] | None = None  # where the watched person was at the last look
        self.place_t = 0.0
        self.front_level = 0  # the front light, as the greeting set it
        self.moving = False  # the greeting drives (it started steering)
        self.lit: dict[str, int] = {}  # what the greeting last set each light to
        self.logged = 0.0
        self.seen_t = 0.0  # when someone was last in front
        self.tof_on = False  # the depth camera's stream kept coming, while someone is in front

    @property
    def available(self) -> bool:
        front = next((c for c in self.robot.cameras if c.role == "front"), None)
        return (self.robot.lidar is not None and front is not None
                and ("object_detection" in self.robot.features or self.people is not None))

    def close(self) -> None:
        """End the loops start() began, within a round (the server's shutdown, and tests)."""
        self.closed.set()

    def start(self) -> None:
        if self.available:
            threading.Thread(target=self._watch_loop, daemon=True, name="cute").start()

    def settings_changed(self, s: CuteSettings) -> None:
        with self.lock:
            self.settings = s
            if not s.enabled and not self.playing:
                self.live = None
        if not s.enabled:
            self.stop()

    def state(self) -> CuteLive | None:
        with self.lock:
            live = self.live
        if live is not None and self.playing:
            live = live.model_copy(update={"note": self.teleop.note})
        return live

    def try_now(self) -> bool:
        """Play the greeting now, to whoever stands in front (or straight ahead)."""
        if self.playing or not self.available:
            return False
        seen = self._look(time.time())
        self.playing, self.stop_flag = True, False
        threading.Thread(target=self._play, args=(seen,), daemon=True, name="cute-play").start()
        return True

    def stop(self) -> None:
        if self.playing:
            self.stop_flag = True
            self.teleop.stop_steer()

    # ---------- watching ----------
    def _watch_loop(self) -> None:
        while not self.closed.is_set():
            t0 = time.time()
            try:
                self._watch_tick(t0)
            except Exception as e:  # noqa: BLE001  watching must go on
                _log(f"watching failed: {type(e).__name__}: {e}")
            self.closed.wait(max(0.0, TICK_S - (time.time() - t0)))

    def _watch_tick(self, now: float) -> None:
        s = self.settings
        if not s.enabled or self.playing:
            self._watch_tof(False)
            return
        if self._idle_reason() is not None:
            self.meter.reset()
            self.since = None
            with self.lock:
                self.live = CuteLive(state="watching", last=self.last)
            return
        seen = self._look(now)
        person = seen[0] if seen else None
        self._watch_tof(person is not None or now - self.seen_t < 5.0)
        if person is not None:
            self.seen_t = now
        with self.lock:
            self.live = CuteLive(state="watching", person=person, last=self.last)
        if person is None:
            self.since = None
            return
        if now - self.logged > 1.0:  # what it makes of them, once a second, to tune the settings by
            self.logged = now
            recent = [(m, r) for t, m, r in self.meter.series if now - t <= s.window_s]
            mid = np.median([m for m, _ in recent]) if recent else 0.0
            rest = np.median([r for _, r in recent]) if recent else 0.0
            _log(f"sees someone {person.distance:.2f} m off, head {person.height} m "
                 f"({'crouching' if person.crouched else 'not crouching'}), {person.claps} claps "
                 f"(change: middle {mid:.1f}, rest {rest:.1f}, {len(recent)} frames)")
        calling = person.crouched and person.claps >= s.claps
        self.since = (self.since or now) if calling else None
        cooled = self.last is None or now - self.last >= s.cooldown_s
        if calling and cooled and now - self.since >= s.hold_s:
            _log(f"called: crouched ({person.height} m), {person.claps} claps, {person.distance:.1f} m away")
            self.since = None
            self.playing, self.stop_flag = True, False  # before the thread runs: the next tick must not start another, and a stop now counts
            threading.Thread(target=self._play, args=(seen,), daemon=True, name="cute-play").start()

    def _watch_tof(self, on: bool) -> None:
        """The depth camera sends only while watched; watched only while someone is in front, so the robot still
        rests on its dock when nobody is there."""
        on = on and "depth_camera" in self.robot.features
        if on != self.tof_on:
            self.tof_on = on
            self.robot.store.watch("tof", +1 if on else -1)

    def _idle_reason(self) -> str | None:
        _, status = self.robot.get("status")
        t = self.teleop
        if self.busy():
            return "busy"
        if t.estop is not None or (status and (status["errors"] or status["command"] or status["shelf"])):
            return "busy"
        if t.sent != (0.0, 0.0) or time.time() - t.drove_at < 3.0:
            return "driving"
        return None

    def _look(self, now: float):
        """The person to watch (CutePerson) and their place (odometry frame), or None."""
        front = next((c for c in self.robot.cameras if c.role == "front"), None)
        intr = self._intrinsics(front.id) if front else None
        odom_t, odom = self.robot.get("odom")
        scan_t, pts = self.robot.get("scan")
        if intr is None or odom is None or now - odom_t > FRESH_S:
            return None
        jpg_t, jpg = self.robot.get(front.id)
        if jpg is None or now - jpg_t > FRESH_S:
            return None
        boxes = self._boxes(now, front, jpg)
        if not boxes:
            self.meter.reset()
            return None
        o = tuple(odom["pose"])
        _, pose = self.robot.get("pose")
        walls = self.walls()
        walls_base = np.empty((0, 2))
        if pose is not None and len(walls):
            near = walls[np.hypot(walls[:, 0] - pose[0], walls[:, 1] - pose[1]) < fm.LIDAR_RANGE_M]
            walls_base = to_robot(near, *pose) if len(near) else walls_base
        fresh_scan = pts is not None and now - scan_t <= FRESH_S
        lidar = fm.lidar_people(pts, walls_base) if fresh_scan else np.empty((0, 2))
        s = self.settings
        best = None
        for box, dist in boxes:
            bearing, feet = fm.box_ray(box, intr, front, fm._undistorter(intr))
            if abs(bearing) > math.radians(s.cone_deg):
                continue
            xy = None
            if len(lidar):
                b = np.arctan2(lidar[:, 1], lidar[:, 0])
                k = int(np.argmin(np.abs(fm._angle(b - bearing))))
                if abs(wrap(float(b[k]) - bearing)) < fm.BEARING_MATCH:
                    xy = (float(lidar[k, 0]), float(lidar[k, 1]))
            rng = math.hypot(xy[0] - front.x, xy[1] - front.y) if xy else (dist or feet)
            if rng is None or rng > s.max_range_m:
                continue
            if xy is None:
                xy = (front.x + rng * math.cos(bearing), front.y + rng * math.sin(bearing))
            if best is None or rng < best[1]:
                best = (box, rng, bearing, xy)
        if best is None:
            self.meter.reset()
            return None
        box, rng, bearing, xy = best
        if self.who is not None and abs(wrap(bearing - self.who)) > math.radians(8):
            self.meter.reset()  # someone else
        self.who = bearing
        if jpg_t != self.frame_t:
            self.frame_t = jpg_t
            crop = body_crop(fm._decode(jpg), box)
            if crop is not None:
                self.meter.add(jpg_t, crop)
        height = head_height(box, intr, front, rng)
        tof = self._tof_height(now, xy)  # up close the camera sees no head, but the depth camera does
        if tof is not None and (height is None or tof > height):
            height = tof
        crouched = height is not None and height < s.crouch_height_m
        moving = self._moving(xy, o)
        claps = 0 if moving else self.meter.beats(now, s.window_s)
        world = tuple(to_world(np.array([xy]), *o)[0])
        person = CutePerson(distance=round(math.hypot(*xy), 2), bearing=round(math.atan2(xy[1], xy[0]), 3),
                            height=round(height, 2) if height is not None else None, crouched=crouched,
                            claps=claps, box=tuple(round(v, 1) for v in box))
        return person, (float(world[0]), float(world[1]))

    def _boxes(self, now: float, cam: Camera, jpg: bytes):
        if "object_detection" in self.robot.features:
            det_t, det = self.robot.get("detection")
            if det is None or now - det_t > FRESH_S:
                return []
            return [((d["x"], d["y"], d["w"], d["h"]), d["dist"]) for d in det
                    if d["label"] == "person" and d["camera"] == cam.id]
        if self.people is None:
            return []
        return [(tuple(b), 0.0) for b in self.people(jpg)]

    def _moving(self, xy, odom) -> bool:
        """The lidar's (or camera's) place for them moved faster than STILL_MPS since the last look."""
        now = time.time()
        world = tuple(to_world(np.array([xy]), *odom)[0])
        prev, prev_t = self.place, self.place_t
        self.place, self.place_t = world, now
        if prev is None or now - prev_t > 1.0:
            return False
        return math.dist(prev, world) / max(now - prev_t, 1e-3) > STILL_MPS

    def _tof_height(self, now: float, xy) -> float | None:
        """How high the highest thing the depth camera sees of them is (m), or None."""
        if "depth_camera" not in self.robot.features:
            return None
        if self.depth is None:
            if now - self.depth_tried < 2.0:
                return None
            self.depth_tried = now
            try:
                self.depth = self.robot.depth_camera()
            except Exception:  # noqa: BLE001  not ready yet
                return None
            if self.depth is None:
                return None
        tof_t, frame = self.robot.get("tof")
        if frame is None or now - tof_t > FRESH_S:
            return None
        w, h = frame["w"], frame["h"]
        d = np.frombuffer(frame["data"], dtype=np.uint16).reshape(h, w).astype(np.float32) / 1000.0
        key = (id(self.depth), w, h)
        if key not in fm._RAYS:
            fm._RAYS[key] = fm._rays(self.depth.intrinsics, w, h)
        ok = (d > 0.05) & (d < fm.TOF_MAX_M)
        p = fm._RAYS[key][ok] * d[ok][:, None] @ self.depth.R.T + self.depth.t
        near = (np.hypot(p[:, 0] - xy[0], p[:, 1] - xy[1]) < TOF_NEAR_M) & (p[:, 2] > 0.2)
        if near.sum() < 12:
            return None
        return round(float(np.percentile(p[near, 2], 98)), 2)  # not the odd stray point

    def _intrinsics(self, cam_id: str) -> Intrinsics | None:
        if cam_id not in self.intrinsics:
            try:
                self.intrinsics[cam_id] = self.robot.camera_info(cam_id)
            except Exception:  # noqa: BLE001
                return None
        return self.intrinsics[cam_id]

    # ---------- the greeting ----------
    def _play(self, seen) -> None:
        s = self.settings
        restore: dict[str, int] = {}
        try:
            self.moving, self.front_level = False, 0
            self.lit = {}
            self.target = seen[1] if seen else None
            self._step("notice", seen[0] if seen else None)
            _, status = self.robot.get("status")
            on_dock = bool(status) and status["power"] in ("charging", "full")
            if on_dock and s.from_dock:
                with only_while(lambda: not self.stop_flag):
                    self.depart()
                deadline = time.time() + 10
                while time.time() < deadline and not self.stop_flag:
                    _, status = self.robot.get("status")
                    if status and status["power"] not in ("charging", "full") and not status["command"]:
                        on_dock = False
                        time.sleep(0.5)
                        fm.clear_of_dock(self.robot, self.teleop, lambda: self.stop_flag)
                        break
                    time.sleep(TICK_S)
            moving = self.moving = not on_dock and self.teleop.start_steer(self._steer)
            self._eyes(restore, s, EYES, 0.6)
            self._phase_turn(moving)
            self._phase_tilt(moving, s)
            self._phase_come(moving, restore, s)
            self._phase_bow(restore, s)
            self._phase_wag(moving, restore, s)
            self._phase_paw(moving, restore, s)
            self._phase_linger(restore, s)
        except _Stopped:
            _log("greeting stopped")
        except Exception as e:  # noqa: BLE001  a bug must not leave the robot moving
            _log(f"greeting failed: {type(e).__name__}: {e}")
        finally:
            self.cmd = (0.0, 0.0)
            self.teleop.stop_steer()
            for which, before in restore.items():
                set_lamp(self.light, which, before, _log)
            self.last = time.time()
            self.meter.reset()
            with self.lock:
                self.playing = False
                self.live = CuteLive(state="watching", last=self.last) if self.settings.enabled else None
            _log("greeting over")

    def _step(self, step: str, person: CutePerson | None = None) -> None:
        with self.lock:
            prev = self.live.person if self.live else None
            self.live = CuteLive(state="playing", step=step, person=person or prev, last=self.last)

    def _wait(self, secs: float, each: Callable[[float], None] | None = None) -> None:
        """Wait `secs`, calling each(t since start) every tick; raises _Stopped if stopped or taken over."""
        t0 = time.time()
        while True:
            t = time.time() - t0
            if self.stop_flag or (self.teleop.estop is not None):
                raise _Stopped
            if self.moving and not self.teleop.steer_status()[0]:
                raise _Stopped  # a drive key, a command of the robot's own or an error ended the steering
            if each is not None:
                each(min(t, secs))
            if t >= secs:
                return
            time.sleep(TICK_S / 2)

    def _bearing(self) -> tuple[float, float] | None:
        """Where they are now (base_link: bearing, distance), following them with the lidar."""
        if self.target is None:
            return None
        _, odom = self.robot.get("odom")
        scan_t, pts = self.robot.get("scan")
        if odom is None:
            return None
        o = tuple(odom["pose"])
        if pts is not None and time.time() - scan_t < FRESH_S:
            people = fm.lidar_people(pts, np.empty((0, 2)))
            if len(people):
                world = to_world(people, *o)
                d = np.hypot(world[:, 0] - self.target[0], world[:, 1] - self.target[1])
                i = int(np.argmin(d))
                if d[i] < 0.5:
                    self.target = (float(world[i, 0]), float(world[i, 1]))
        rel = to_robot(np.array([self.target]), *o)[0]
        return math.atan2(rel[1], rel[0]), float(math.hypot(*rel))

    def _steer(self, now: float, odom: dict) -> tuple[float, float]:
        return self.cmd

    def _phase_turn(self, moving: bool) -> None:
        self._step("turn")
        self._face(moving, TURN_S)

    def _face(self, moving: bool, most_s: float) -> None:
        """Turn to face them, smoothly (a wag never ends quite where it began)."""
        if not moving or self.target is None:
            return
        t0 = time.time()
        while time.time() - t0 < most_s:
            bd = self._bearing()
            if bd is None or abs(bd[0]) < FACING:
                break
            self.cmd = (0.0, max(-MAX_W, min(MAX_W, K_W * bd[0])))
            self._wait(TICK_S)
        self.cmd = (0.0, 0.0)
        self._wait(0.3)

    def _phase_tilt(self, moving: bool, s: CuteSettings) -> None:
        self._step("tilt")
        a, T = math.radians(s.tilt_deg), 0.7
        if moving and a > 0:
            self._wait(T, lambda t: setattr(self, "cmd", (0.0, swing(a, T, t))))
            self.cmd = (0.0, 0.0)
            self._wait(0.6)
            self._wait(T, lambda t: setattr(self, "cmd", (0.0, swing(-a, T, t))))
            self.cmd = (0.0, 0.0)
        else:
            self._wait(1.4)
        self._wait(0.3)

    def _phase_come(self, moving: bool, restore, s: CuteSettings) -> None:
        if not (moving and s.approach and self.target is not None):
            return
        self._step("come")
        t0 = time.time()
        while time.time() - t0 < COME_S:
            bd = self._bearing()
            if bd is None:
                break
            b, d = bd
            gap = d - s.approach_m
            if gap <= 0.05:
                break
            w = max(-MAX_W, min(MAX_W, K_W * b))
            v = 0.0 if abs(b) > math.radians(45) else min(s.speed, 0.6 * gap) * math.cos(b) * eased(time.time() - t0, 1.0)
            self.cmd = (max(0.0, v), w)
            if s.lights:  # the tail glowing slowly
                self._set(restore, "back", LIGHT_TAIL * (0.5 - 0.5 * math.cos(math.tau * (time.time() - t0) / 2.0)))
            self._wait(TICK_S)
        self.cmd = (0.0, 0.0)
        self._wait(0.5)

    def _phase_bow(self, restore, s: CuteSettings) -> None:
        self._step("bow")
        self._eyes(restore, s, DIM, 0.6)
        self._wait(0.5)
        self._eyes(restore, s, EYES, 0.6)
        self._wait(0.2)

    def _phase_wag(self, moving: bool, restore, s: CuteSettings) -> None:
        if s.wags <= 0:
            return
        self._step("wag")
        a, P = math.radians(s.wag_deg), s.wag_period_s
        for k in range(s.wags):  # each wag: a quarter of the way one side, back through to the other, and back
            for share, sign in ((0.25, 1), (0.5, -2), (0.25, 1)):
                T = P * share
                self._set_tail(restore, s, LIGHT_TAIL if sign > 0 else 0)
                if moving and a > 0:
                    self._wait(T, lambda t, T=T, sign=sign: setattr(self, "cmd", (0.0, swing(sign * a, T, t))))
                else:
                    self._wait(T)
            self.cmd = (0.0, 0.0)
        self._set_tail(restore, s, 0)
        self._wait(0.3)

    def _phase_paw(self, moving: bool, restore, s: CuteSettings) -> None:
        self._step("paw")
        self._face(moving, 3.0)
        if moving:
            self._wait(0.6, lambda t: setattr(self, "cmd", (0.1 * math.sin(math.pi * t / 0.6), 0.0)))
            self.cmd = (0.0, 0.0)
        if s.speak and s.bark and "speech" in self.robot.features:
            threading.Thread(target=fm._quiet, args=(self.robot.speak, s.bark), daemon=True).start()
        for _ in range(2):
            self._eyes(restore, s, 0, 0.0)
            self._wait(0.12)
            self._eyes(restore, s, EYES, 0.0)
            self._wait(0.15)

    def _phase_linger(self, restore, s: CuteSettings) -> None:
        self._step("linger")
        self._wait(s.linger_s, lambda t: self._eyes(restore, s, int(EYES * (0.75 + 0.25 * math.cos(math.tau * t / 2.0))), 0.0)
                   if s.lights else None)

    # ---------- lights ----------
    def _set(self, restore, which: str, level: int) -> None:
        if self.light is None or f"lights_{which}" not in self.robot.features:
            return
        level = max(0, min(255, int(level)))
        last = self.lit.get(which)
        if last is not None and abs(level - last) < 8 and level not in (0, 255):
            return  # not worth a message to the robot
        try:
            before = self.light(which, level)
        except Exception as e:  # noqa: BLE001  without the light it greets all the same
            _log(f"the {which} light did not change: {type(e).__name__}")
            return
        self.lit[which] = level
        restore.setdefault(which, before)

    def _eyes(self, restore, s: CuteSettings, level: int, T: float) -> None:
        if not s.lights:
            return
        if T <= 0:
            self._set(restore, "front", level)
            self.front_level = level
            return
        start = self.front_level
        self._wait(T, lambda t: self._set(restore, "front", start + (level - start) * eased(t, T)))
        self.front_level = level

    def _set_tail(self, restore, s: CuteSettings, level: int) -> None:
        if s.lights:
            self._set(restore, "back", level)


LIGHT_TAIL = 255


class _Stopped(Exception):
    pass

