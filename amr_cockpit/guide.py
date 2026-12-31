"""Show someone the way (docs/guide.md): the person standing in front is asked to follow, and the robot drives ahead
of them to a saved place or a point on the map, watching that they keep up.

It sees them as follow mode does (follow_me.Senses): the cameras say who is a person, the lidar keeps hold of where
they are, and odometry carries it from one moment to the next. Behind the robot the back camera looks all the time,
with the cockpit's person detector (people.py): a Kachaka's lidar does not see straight back.

It drives with the cockpit's own routes (route_runner.py), round keep-out zones, with the robot's own obstacle
avoidance in charge, as patrols do. When they fall more than `wait_m` behind, or are seen by nothing for
`lost_after_s`, it stops and waits, saying "This way"; once they are within `lead_m` again it goes on. Waiting for
someone it cannot see, it turns round once looking for them (`search`); after `give_up_s` it gives up. There, it
says so and goes back where it set off from, to its dock, or stays (`after`).
"""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from . import follow_me as fm
from . import modes
from .adapters.base import CommandResult, RobotAdapter
from .asked import only_while
from .files import write_text
from .geometry import to_robot, to_world, wrap
from .protocol import FollowTarget, GuideChange, GuideEnd, GuideLive, GuideSettings
from .route_runner import Finish, RouteRunner

TICK_S = 0.1
ACQUIRE_S, ACQUIRE_TICKS = 10.0, 2  # someone in front for this many looks running; nobody for ACQUIRE_S: it ends
LIDAR_ONLY_S = 6.0  # kept by the lidar alone this long where a camera should see them: not them (a chair, say)
CAMERA_SEES = (0.8, 4.0)  # m: where a camera is expected to see a person (closer, only legs; farther, too small)
FOUND_AGAIN_M = 1.5  # found again: at most this much farther than start_range_m
SAY_AGAIN_S = 12.0  # waiting for them: "This way" again this often
SEARCH_W = 0.5  # rad/s
DOCK_S = 15.0  # leaving the dock: given up after this long
STALE_S = 3.0  # no lidar or odometry for this long: it ends
END_SHOWN_S = 15.0
SAY = {
    "start": {"en": "Please stand in front of me.", "zh-TW": "請站到我的前方。", "ja": "前に立ってください。"},
    "follow": {"en": "Please follow me.", "zh-TW": "好的，請跟我來。", "ja": "ついてきてください。"},
    "this_way": {"en": "This way, please.", "zh-TW": "這邊走。", "ja": "こちらです。"},
    "here": {"en": "Here we are: {place}.", "zh-TW": "到了，這裡是{place}。", "ja": "{place}に着きました。"},
    "arrived": {"en": "Here we are.", "zh-TW": "已到達。", "ja": "着きました。"},
    "lost": {"en": "I can't see you, so I'll stop here.", "zh-TW": "找不到您，先停在這裡等候。",
             "ja": "見失ったので、ここで終わります。"},
    "nobody": {"en": "There is nobody in front of me.", "zh-TW": "前方沒有人。", "ja": "前に誰もいません。"},
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} guide: {msg}", flush=True)


class GuideSettingsStore:
    """data/guide/settings.json; missing or unreadable means the defaults."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "guide" / "settings.json"
        self.lock = threading.Lock()

    def get(self) -> GuideSettings:
        try:
            return GuideSettings.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return GuideSettings()

    def put(self, s: GuideSettings) -> GuideSettings:
        with self.lock:
            write_text(self.path, s.model_dump_json(indent=1))
        return s


class Guide:
    """For the server. `go(x, y, finish, name)` starts a cockpit route on `route`; `halt()` stops what the robot
    drives now; `go_back(start)` drives back where it set off from (the map pose, or None from the dock), and
    `go_home()` to the dock."""

    def __init__(self, robot: RobotAdapter, teleop, store: GuideSettingsStore, route: RouteRunner,
                 go: Callable[..., CommandResult], halt: Callable[[], None],
                 go_back: Callable[[tuple[float, float, float] | None], CommandResult],
                 go_home: Callable[[], CommandResult], people=None,
                 walls: Callable[[], np.ndarray] = lambda: np.empty((0, 2)), battery_floor: int = 15):
        self.robot, self.teleop, self.store, self.route = robot, teleop, store, route
        self.go, self.halt, self.go_back, self.go_home = go, halt, go_back, go_home
        self.battery_floor = battery_floor
        self.senses = fm.Senses(robot, people.twin() if people is not None and hasattr(people, "twin") else people,
                                walls)
        self.lock = threading.Lock()
        self.live: GuideLive | None = None
        self.end: GuideEnd | None = None
        self.track: fm.Track | None = None
        self.last_look: np.ndarray | None = None
        self.settings = GuideSettings()
        self.lang = "en"
        self.stop_reason: str | None = None

    @property
    def available(self) -> bool:
        """Guiding needs what following does, and something that sees behind the robot: a lidar that sees all round,
        or a back camera with the cockpit's person detector."""
        front = next((c for c in self.robot.cameras if c.role == "front"), None)
        back = next((c for c in self.robot.cameras if c.role == "back"), None)
        lidar = self.robot.lidar
        return (lidar is not None and front is not None and "navigation" in self.robot.features
                and ("object_detection" in self.robot.features or self.senses.people is not None)
                and (not lidar.rear_blind or (back is not None and self.senses.people is not None)))

    # ---------- called by the server ----------
    def start(self, goal: tuple[float, float], finish: Finish, name: str, lang: str,
              depart: Callable[[], CommandResult], change: GuideChange | None = None) -> CommandResult:
        """`change`: what is different this time only (modes.py)."""
        if not self.available:
            return CommandResult(ok=False, detail="guide_unavailable")
        _, status = self.robot.get("status")
        _, pose = self.robot.get("pose")
        on_dock = bool(status) and status["power"] in ("charging", "full")
        with self.lock:
            if self.live is not None:
                return CommandResult(ok=False, detail="guide_running")
            kept = self.store.get()
            self.settings, self.lang, self.stop_reason = modes.apply(kept, change), lang, None
            self.track, self.last_look = None, None
            self.senses.reset()
            self.live = GuideLive(phase="leaving_dock" if on_dock else "looking", since=time.time(), to_name=name,
                                  goal=(round(goal[0], 2), round(goal[1], 2)), target=None,
                                  changed=modes.changed(kept, change))
        if on_dock:
            r = depart()
            if not r.ok:
                with self.lock:
                    self.live = None
                return r
        start = None if on_dock or pose is None else tuple(pose)
        self.senses.watch("back", True)
        threading.Thread(target=self._run, args=(goal, finish, name, on_dock, start), daemon=True,
                         name="guide").start()
        _log(f"to {name}" + (", leaving the dock" if on_dock else ""))
        return CommandResult(ok=True)

    def stop(self, reason: str = "stopped") -> None:
        with self.lock:
            if self.live is not None and self.stop_reason is None:
                self.stop_reason = reason
        self.teleop.stop_spin()

    def state(self) -> tuple[GuideLive | None, GuideEnd | None]:
        with self.lock:
            live, end = self.live, self.end
        if live is not None and live.phase == "searching":
            live = live.model_copy(update={"note": self.teleop.note})
        return live, (end if end is not None and time.time() - end.at < END_SHOWN_S else None)

    # ---------- the run ----------
    def _run(self, goal, finish: Finish, name: str, on_dock: bool, start) -> None:
        reason = "stopped"
        try:
            if on_dock and not self._leave_dock():
                reason = "dock"
                return
            self._phase("looking")
            self._say("start")
            reason = self._acquire()
            if reason is None:
                self._say("follow")
                reason = self._lead(goal, finish, name)
        except Exception as e:  # noqa: BLE001  a bug must not leave the robot driving
            _log(f"failed: {type(e).__name__}: {e}")
            reason = "no_sensors"
        finally:
            self.teleop.stop_spin()
            if reason != "arrived":
                self.halt()
            self.senses.unwatch()
            with self.lock:
                reason = self.stop_reason or reason
                self.live, self.track = None, None
                self.end = GuideEnd(reason=reason, at=time.time())
            _log(f"ended: {reason}")
        if reason == "arrived":
            if name:
                self._say("here", place=name)
            else:
                self._say("arrived")
            after = self.settings.after
            if after == "home" or (after == "start" and start is None):
                self.go_home()
            elif after == "start":
                self.go_back(start)
        elif reason == "nobody":
            self._say("nobody")
            if on_dock:
                self.go_home()
        elif reason == "lost":
            self._say("lost")

    def _leave_dock(self) -> bool:
        deadline = time.time() + DOCK_S
        while time.time() < deadline and self.stop_reason is None:
            _, status = self.robot.get("status")
            if status and status["power"] not in ("charging", "full") and not status["command"]:
                time.sleep(0.5)  # settled off it
                return True
            time.sleep(TICK_S)
        return False

    def _acquire(self) -> str | None:
        """Who to guide: the nearest person in front, two looks running. None once found, or why it ends."""
        s, started, streak, stale = self.settings, time.time(), [], None
        while self.stop_reason is None:
            t0 = time.time()
            seen = self.senses.look(t0, tof=False, colours=s.same_person, back=True)
            if seen is None:
                stale = stale or t0
                if t0 - stale > STALE_S:
                    return "no_sensors"
                self._pause(t0)
                continue
            stale = None
            odom, sightings, lidar, _, _ = seen
            pick = fm.choose_start(sightings, odom, s)
            if pick is not None:
                streak = [p for p in streak if math.dist(p.xy, pick.xy) < 0.5] + [pick]
                if len(streak) >= ACQUIRE_TICKS:
                    with self.lock:
                        self._begin(t0, pick, lidar)
                    return None
            elif t0 - started > ACQUIRE_S:
                return "nobody"
            self._pause(t0)
        return self.stop_reason

    def _lead(self, goal, finish: Finish, name: str) -> str:
        """Drive there with them behind. The reason it ended."""
        s = self.settings
        run = self._drive(goal, finish, name)
        if run is None:
            return "no_route"
        self._phase("leading")
        waited_since = said = 0.0
        searched, heading, turned, stale = False, None, 0.0, None
        while self.stop_reason is None:
            t0 = time.time()
            if self.teleop.estop is not None:
                return "estop"
            _, status = self.robot.get("status")
            if status and status["battery"] is not None and status["battery"] < self.battery_floor:
                return "battery_low"
            phase = self.live.phase if self.live else "leading"
            if phase == "leading":
                outcome, _ = self.route.wait(run, 0)
                if outcome == "arrived":
                    return "arrived"
                if outcome == "failed":
                    return "route_failed"
                if outcome == "cancelled":
                    return "taken_over"  # someone else stopped the route: an emergency stop, a drive key
            seen = self.senses.look(t0, tof=False, colours=s.same_person, back=True)
            if seen is None:
                stale = stale or t0
                if t0 - stale > STALE_S:
                    return "no_sensors"
                self._pause(t0)
                continue
            stale = None
            odom, sightings, lidar, _, _ = seen
            gap = self._see(t0, odom, sightings, lidar)
            self._publish(t0, odom, goal)
            if phase == "leading":
                if gap is None or gap > s.wait_m:
                    _log("waiting for them" + (f", {gap:.1f} m behind" if gap is not None else ", out of sight"))
                    self.halt()
                    waited_since = said = t0
                    searched = False
                    self._say("this_way")
                    self._phase("waiting")
            elif phase == "waiting":
                if gap is not None and gap <= s.lead_m:
                    _log(f"going on, they are {gap:.1f} m behind")
                    run = self._drive(goal, finish, name)
                    if run is None:
                        return "no_route"
                    self._phase("leading")
                elif t0 - waited_since > s.give_up_s:
                    return "lost"
                elif gap is None and s.search and not searched and t0 - waited_since > s.lost_after_s:
                    with only_while(lambda: self.stop_reason is None):
                        turning = self.teleop.start_spin(SEARCH_W, math.tau)
                    if turning:
                        heading, turned, searched = odom[2], 0.0, True
                        self._phase("searching")
                elif t0 - said > SAY_AGAIN_S:
                    said = t0
                    self._say("this_way")
            elif phase == "searching":
                turned += abs(wrap(odom[2] - heading))
                heading = odom[2]
                if self.track is not None or not self.teleop.spin_status()[0] or turned >= math.tau:
                    self.teleop.stop_spin()
                    self._phase("waiting")
            self._pause(t0)
        return self.stop_reason or "stopped"

    def _drive(self, goal, finish: Finish, name: str) -> int | None:
        with only_while(lambda: self.stop_reason is None):
            r = self.go(goal[0], goal[1], finish, name)
        if not r.ok:
            _log(f"no way there: {r.detail}")
            return None
        return self.route.run_id

    # ---------- seeing ----------
    def _see(self, now: float, odom, sightings: list, lidar: np.ndarray) -> float | None:
        """Where they are now; how far behind (m, straight), or None when nobody is held."""
        s = self.settings
        with self.lock:
            if self.track is None:
                pick = self._pick(sightings, odom)
                if pick is None:
                    return None
                self._begin(now, pick, lidar)
            z, sources, cam = fm.associate(self.track, now, odom, sightings, lidar, np.empty((0, 2)), s)
            if z is not None:
                self.track.update(now, z, sources)
                if cam is not None and cam.look is not None and \
                        len([c for c in sightings if c.camera == cam.camera]) == 1:  # nobody else to be taken for them
                    t = self.track
                    t.look = cam.look if t.look is None else (1 - fm.LOOK_LEARN) * t.look + fm.LOOK_LEARN * cam.look
            else:
                self.track.coast(now)
            if self._gone(now, odom):
                self.last_look = self.track.look
                self.track = None
                _log("lost sight of them")
                return None
            self.last_look = self.track.look
            rel = to_robot(np.array([self.track.at(now)]), *odom)[0]
            return float(math.hypot(*rel))

    def _gone(self, now: float, odom) -> bool:
        """Seen by nothing for lost_after_s, or by the lidar alone for LIDAR_ONLY_S where a camera should see them."""
        t = self.track
        if now - t.last_seen() > self.settings.lost_after_s:
            return True
        rel = to_robot(np.array([t.at(now)]), *odom)[0]
        d, bearing = float(math.hypot(*rel)), math.atan2(rel[1], rel[0])
        camera_t = max(t.seen.get("camera", 0.0), t.seen.get("back_camera", 0.0))
        return self._camera_sees(bearing, d) and now - max(camera_t, t.seen.get("start", 0.0)) > LIDAR_ONLY_S

    def _camera_sees(self, bearing: float, d: float) -> bool:
        if not CAMERA_SEES[0] < d < CAMERA_SEES[1]:
            return False
        for cam in self.robot.cameras:  # with a person detector: the robot's own looks through the front camera only
            if self.senses.people is None and (cam.role != "front" or "object_detection" not in self.robot.features):
                continue
            intr = self.senses.intrinsics_of(cam.id)
            half = math.atan(intr.width / (2 * intr.K[0])) if intr else math.radians(45)
            if abs(wrap(bearing - cam.yaw)) < half - math.radians(5):
                return True
        return False

    def _pick(self, sightings: list, odom) -> fm.Sighting | None:
        """Them again: the same colours (when it knows them), the nearest within reach."""
        best, best_d = None, math.inf
        for c in sightings:
            if c.xy is None:
                continue
            sim = fm.same(self.last_look, c.look)
            if self.settings.same_person and self.last_look is not None and (sim is None or sim < fm.SAME):
                continue
            d = float(math.hypot(*to_robot(np.array([c.xy]), *odom)[0]))
            if d < best_d and d < self.settings.start_range_m + FOUND_AGAIN_M:
                best, best_d = c, d
        return best

    def _begin(self, now: float, pick: fm.Sighting, lidar: np.ndarray) -> None:
        """Holds self.lock."""
        x, y = pick.xy
        if len(lidar):
            d = np.hypot(lidar[:, 0] - x, lidar[:, 1] - y)
            i = int(np.argmin(d))
            if d[i] < fm.CAMERA_ON_LIDAR_M:
                x, y = float(lidar[i, 0]), float(lidar[i, 1])
        look = pick.look if pick.look is not None else self.last_look
        self.track = fm.Track(x=x, y=y, t=now, look=look, seen={pick.camera: now, "start": now})
        _log(f"guiding someone at ({x:.2f}, {y:.2f}) in odometry")

    def _publish(self, now: float, odom, goal) -> None:
        _, pose = self.robot.get("pose")
        with self.lock:
            if self.live is None:
                return
            left = round(math.dist((pose[0], pose[1]), goal), 1) if pose is not None else None
            target = None
            t = self.track
            if t is not None:
                rel = to_robot(np.array([t.at(now)]), *odom)[0]
                mx, my = to_world(np.array([rel]), *pose)[0] if pose is not None else t.at(now)
                target = FollowTarget(x=round(float(mx), 2), y=round(float(my), 2),
                                      distance=round(float(math.hypot(*rel)), 2),
                                      bearing=round(float(math.atan2(rel[1], rel[0])), 3),
                                      speed=round(math.hypot(t.vx, t.vy), 2),
                                      seen_by=sorted(k for k, v in t.seen.items()
                                                     if k != "start" and now - v < fm.FRESH_S))
            self.live = self.live.model_copy(update={"target": target, "left_m": left})

    def _phase(self, phase: str) -> None:
        with self.lock:
            if self.live is not None and self.live.phase != phase:
                self.live = self.live.model_copy(update={"phase": phase, "since": time.time()})

    @staticmethod
    def _pause(t0: float) -> None:
        time.sleep(max(0.0, TICK_S - (time.time() - t0)))

    def _say(self, what: str, **params) -> None:
        if not self.settings.speak or "speech" not in self.robot.features:
            return
        text = SAY[what].get(self.lang, SAY[what]["en"]).format(**params)
        threading.Thread(target=fm._quiet, args=(self.robot.speak, text), daemon=True, name="guide-say").start()
