"""Manual driving loop (20 Hz): keys -> velocity -> safety limits -> robot.

Rules:
- One controller at a time. If the controller stops reporting keys for 0.3 s the keys count as
  released, so a closed tab, a lost connection or a switched window stops the robot.
- No motion when lidar data is older than 0.5 s.
- No manual driving on the dock (use depart), while the robot runs its own command, while it reports
  an error, or while it carries a shelf (the safety box only covers the robot body).
- With a rear blind spot, reversing only goes back along the straight path just driven (max 30 cm).
- Keep-out zones count as obstacles. The robot's own navigation is cancelled when the body is about to touch
  one: the robot keeps rolling for a while after a cancel, so waiting for contact stops it well inside.
- Retrace (back onto the dock along the way out) is cancelled by any drive key.
"""
from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from . import retrace, safety
from . import zones as zone_ops
from .adapters.base import CommandResult, RobotAdapter
from .asked import wanted
from .files import write_text
from .geometry import to_robot, to_world, wrap
from .protocol import Note, Retrace, TeleopState, Zone

TICK = 0.05
KEY_TIMEOUT = 0.3
SCAN_MAX_AGE = 0.5
ACCEL_V, ACCEL_W = 0.4, 1.2  # speeding up is limited (m/s², rad/s²); slowing down is immediate
DEFAULT_V, DEFAULT_W = 0.2, 0.4
# Reversing with a rear blind spot is capped at this (m/s); what the lidar cannot see behind is filled in from
# the walls on the map and what it saw in the last seconds, and the driver watches the rear camera.
BLIND_REVERSE_MAX = 0.1
REDOCK_SEC = 3.0  # charging this long after leaving counts as back on the dock
ESTOP_AGAIN_S = 2.0  # a command still running this long after it was cancelled in an emergency stop is cancelled again
SPIN_BLOCKED_S = 2.0  # a turn on the spot held up this long by something in the way ends
# ...and one without the robot's pose this long (it stands meanwhile): the link to a Kachaka drops for about 6 s at
# the same few places (16 times in 100 minutes on 2026-11-21, as where its Wi-Fi changes access points), which ended
# turns at 80 of 90 degrees
SPIN_STALE_S = 10.0
SPIN_MIN_W = 0.12  # rad/s: the slowest a turn gets as it nears its end
# Following a line the server asked for (a capture plan's leg): it aims at the line FOLLOW_AHEAD_M beyond where it
# is nearest to it, turns on the spot first when that is more than FOLLOW_TURN_FIRST off its heading, and slows over
# the last FOLLOW_SLOW_M. It never goes back along the line, so where the line crosses itself it keeps its place.
FOLLOW_AHEAD_M = 0.35
FOLLOW_TURN_FIRST = math.radians(45)
FOLLOW_K_W = 2.0  # rad/s of turning per rad off the aim
FOLLOW_MAX_W = 0.8
FOLLOW_SLOW_M = 0.4
FOLLOW_MIN_V = 0.05
FOLLOW_ARRIVE_M = 0.1  # this close to the end: there
FOLLOW_OFF_M = 0.7  # this far from the line: given up (the robot's own navigation takes over)
FOLLOW_BLOCKED_S = 5.0  # held up this long by something in the way, or without a pose: given up
FOLLOW_BACK_M, FOLLOW_SEEK_M = 0.2, 1.5  # where on the line it may be: this far behind its place, this far ahead
# Steering for the server (follow_me.py): the speeds it asks for, checked like driving by keys. Something in the
# way holds it up for as long as it is there; it is the server that decides when to give up.
# Held up, it turns on the spot toward where it was going, or, with no room to turn, creeps on straight at this.
STEER_CREEP_V = 0.08
ZONE_ALERT_SEC = 8.0
# How far ahead the navigation watchdog looks: one second at the speed the robot is actually doing, then
# NAV_MARGIN_M further on. On 2026-11-08 a Kachaka going home at 0.40 m/s was cancelled the moment its body touched
# a zone and stopped 38 cm inside it. On 2026-11-09, carrying a shelf at 0.40 m/s and cancelled once one second of
# driving reached a zone, it still took 0.37 m to stop and ended 9 cm inside: the margin covers that.
NAV_LOOKAHEAD_S, NAV_STEP_S = 1.0, 0.1
NAV_MARGIN_M, NAV_MOVING = 0.25, 0.05  # the margin counts while moving faster than NAV_MOVING (m/s)
# A command that starts with the body this close to a zone (typically: the watchdog stopped it there) may swing a
# corner up to NAV_SWING_M deeper than it started while turning to leave; without this it could never drive away.
NAV_NEXT_TO_M, NAV_SWING_M = 0.05, 0.10
KEYS = ("up", "down", "left", "right")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def _ramp(target: float, current: float, step: float) -> float:
    """Limit speeding up; slowing down, stopping and reversing take effect at once."""
    if target * current < 0 or abs(target) <= abs(current):
        return target
    return min(target, current + step) if target > 0 else max(target, current - step)


class Teleop:
    def __init__(self, robot: RobotAdapter, zones: Callable[[], list[Zone]] = lambda: [],
                 walls: Callable[[], np.ndarray] = lambda: np.empty((0, 2)),
                 nav_goal: Callable[[], tuple[float, float] | None] = lambda: None,
                 shelf_body: Callable[[str], safety.Body | None] = lambda shelf: None, kept: Path | None = None):
        """`kept`: the file an emergency stop is kept in, so it holds over a restart of the cockpit."""
        self.closed = threading.Event()  # set by close(): the loops start() began end
        self.robot = robot
        self.shelf_body = shelf_body  # the footprint with that shelf on board, when known
        self.zones = zones
        self.nav_goal = nav_goal  # where the robot's current command ends, when the cockpit knows
        self.walls = walls  # occupied map cells (map frame), for what the lidar cannot see
        self.body = robot.body
        self.rear_blind = bool(robot.lidar and robot.lidar.rear_blind)
        self.memory = safety.PointMemory(robot.lidar) if robot.lidar else None
        self.lock = threading.Lock()
        self.owner: str | None = None
        self.keys = dict.fromkeys(KEYS, False)
        self.keys_at = 0.0
        self.amount = (1.0, 1.0)  # how far a touch stick pushes speed and steering (keys: all the way)
        # Last time a drive key was actually held. Counted from startup: after a restart nobody knows when the
        # robot was last driven, so whoever was driving still gets the full idle time before it goes home.
        self.drove_at = time.time()
        self.max_v = min(DEFAULT_V, robot.max_linear)
        self.max_w = min(DEFAULT_W, robot.max_angular)
        self.cmd = (0.0, 0.0)  # after acceleration limits, before safety
        self.sent = (0.0, 0.0)  # actually sent
        self.scale, self.note = 1.0, None
        self.manual_active = False
        self.last_scan_t = 0.0
        self.dock_odom = None  # dock outline in the odometry frame, recorded on depart
        self.dock_left = False
        self.dock_charging_since = None
        self.dock_pts = np.empty((0, 2))
        self.dock_pose = None  # odometry pose on the dock, for retrace
        self.retracing = None  # {"arrived_at": float | None}
        self.retrace_ready, self.retrace_reason = False, None
        self.nav_cmd = None
        self.nav_exempt: set[str] = set()  # zones the robot was inside when its command started
        self.nav_next_to: dict[str, float] = {}  # zones the body was touching when it started, and how deep
        self.zone_alert, self.zone_alert_at = None, 0.0
        self.kept, self.keeping = kept, threading.Lock()  # held while that file is written
        self.estop: dict | None = self._kept_estop()  # {"by": client id, "since": unix time}
        self.spinning: dict | None = None  # a turn on the spot the server asked for (start_spin)
        self.spin_result: str | None = None  # how the last one ended
        self.spin_turned = 0.0  # and how far it had turned (rad)
        self.following: dict | None = None  # a line the server asked it to drive along (start_follow)
        self.follow_result: str | None = None  # how the last one ended
        # robot command already cancelled during this stop, and when
        self.estop_cancelled: tuple[str, float] | None = None
        # Held while a speed, or the end of manual control, is on its way to the robot. `let_go` counts the ends: a
        # speed worked out before one is not sent after it (_send).
        self.sending = threading.Lock()
        self.let_go = self.round = 0
        self.steering: dict | None = None  # speeds the server asks for each tick (start_steer)
        self.steer_result: str | None = None  # how the last steering ended

    # ---------- the emergency stop, over a restart ----------
    def _kept_estop(self) -> dict | None:
        if self.kept is None or not self.kept.exists():
            return None
        _log("the emergency stop from before the restart still holds, until it is released")
        try:
            d = json.loads(self.kept.read_text(encoding="utf-8"))
            return {"by": str(d["by"]), "since": float(d["since"])}
        except (OSError, ValueError, KeyError, TypeError):  # there was one, whatever became of the file
            return {"by": "", "since": time.time()}

    def _keep_estop(self) -> None:
        """Writes the emergency stop as it is now, or takes the file away. It holds here whether this works or not."""
        if self.kept is None:
            return
        try:
            with self.keeping:
                estop = self.estop
                if estop is None:
                    self.kept.unlink(missing_ok=True)
                else:
                    write_text(self.kept, json.dumps(estop))
        except OSError as e:
            _log(f"the emergency stop could not be kept for a restart: {type(e).__name__}: {e}")

    # ---------- called by the server ----------
    def take(self, client: str) -> bool:
        with self.lock:
            if self.owner is None:
                self.owner = client
            return self.owner == client

    def drop(self, client: str) -> None:
        with self.lock:
            if self.owner != client:
                return
            self.owner = None
            self.keys = dict.fromkeys(KEYS, False)
        self._release_robot()

    def set_keys(self, client: str, keys: dict) -> None:
        """Held keys, and how far (0 to 1) a touch stick pushes speed (`v`) and steering (`w`); keys push all the way."""
        with self.lock:
            if self.owner == client:
                self.keys = {k: bool(keys.get(k)) for k in KEYS}
                self.amount = (min(max(float(keys.get("v", 1.0)), 0.0), 1.0), min(max(float(keys.get("w", 1.0)), 0.0), 1.0))
                self.keys_at = time.time()
                if any(self.keys.values()):
                    self.drove_at = self.keys_at

    def set_speed(self, client: str, v: float, w: float) -> None:
        with self.lock:
            if self.owner == client:
                self.max_v = min(max(v, 0.05), self.robot.max_linear)
                self.max_w = min(max(w, 0.1), self.robot.max_angular)

    def is_owner(self, client: str) -> bool:
        with self.lock:
            return self.owner == client

    def depart(self, client: str | None):
        """Leave the dock. Record the dock outline first: it may sit below the lidar, and the call can
        time out while the robot still drives off. client=None means the server itself asks (cute.py)."""
        if client is not None and not self.is_owner(client):
            return None
        _, odom = self.robot.get("odom")
        _, status = self.robot.get("status")
        if not (status and status["power"] == "charging"):
            _log("depart pressed while not on the dock; nothing recorded")
        elif odom is None or self.robot.dock is None:
            _log("depart pressed without odometry or dock size; nothing recorded")
        else:
            with self.lock:
                self.dock_odom = to_world(safety.dock_outline(self.body, self.robot.dock), *odom["pose"])
                self.dock_pose = odom["pose"]
                self.dock_left, self.dock_charging_since = False, None
            _log(f"dock recorded at odom x={odom['pose'][0]:.3f} y={odom['pose'][1]:.3f}")
        self.manual_active = True
        if not wanted():
            return CommandResult(ok=False, detail="cancelled")
        result = self.robot.depart_dock()
        if not wanted():  # stopped while it was asked: it may have come after the stop
            self.robot.cancel()
        return result

    def latch(self, client: str) -> None:
        """No motion from here on until release_estop(). Waits for nothing, not even the robot."""
        with self.lock:
            if self.estop is None:
                self.estop = {"by": client, "since": time.time()}
            self.keys = dict.fromkeys(KEYS, False)
            self.retracing = None
            if self.spinning is not None:
                self.spin_turned = self.spinning["turned"]
                self.spinning, self.spin_result = None, "spin_estop"
            if self.following is not None:
                self.following, self.follow_result = None, "follow_estop"
            if self.steering is not None:
                self.steering, self.steer_result = None, "steer_estop"
            self.cmd = self.sent = (0.0, 0.0)

    def emergency_stop(self, client: str) -> None:
        """Latch, and end manual control. Anyone may call it."""
        self.latch(client)
        try:
            with self.sending:  # after a speed that is on its way: the robot stands when this has gone out
                self.let_go += 1
                self.manual_active = False
                self.robot.release()
        except Exception as e:  # noqa: BLE001  the latch already holds; the server also cancels
            _log(f"release during emergency stop failed: {type(e).__name__}")
        self._keep_estop()

    def release_estop(self) -> None:
        with self.lock:
            self.estop = None
            self.estop_cancelled = None
            self.note = None
        self._keep_estop()

    def hand_over(self, client: str | None = None) -> bool:
        """Before a robot command (navigation, return home): stop manual control.
        client=None means the server itself asks (low battery)."""
        with self.lock:
            if client is not None and self.owner != client:
                return False
            self.keys = dict.fromkeys(KEYS, False)
            self.retracing = None
        self._release_robot()
        return True

    def start_retrace(self, client: str) -> tuple[bool, Note | None]:
        _, odom = self.robot.get("odom")
        with self.lock:
            if self.owner != client:
                return False, None
            ok, reason = retrace.ready(self.dock_pose, odom["pose"] if odom else None)
            if ok:
                self.retracing = {"arrived_at": None}
        if ok:
            _log(f"retrace started ({retrace.offset(self.dock_pose, odom['pose'])[0] * 100:.1f} cm from the dock)")
        return ok, reason

    def cancel_retrace(self, client: str) -> None:
        with self.lock:
            if self.owner == client and self.retracing is not None:
                self.retracing = None
                self.note = Note(code="retrace_cancelled")
                _log("retrace cancelled")

    def _can_begin(self) -> bool:
        """Off the dock, with no command of the robot's own and no shelf on board: the safety box covers the robot
        alone, and what it carries would brush past what the robot clears."""
        _, status = self.robot.get("status")
        return not (status and (status["power"] in ("charging", "full") or status["command"] or status["shelf"]))

    def _moving(self) -> bool:
        """(the lock held) A turn, a line, a retrace or steering is on, or an emergency stop."""
        return (self.spinning is not None or self.following is not None or self.retracing is not None
                or self.steering is not None or self.estop is not None)

    def start_spin(self, w: float, angle: float = math.tau) -> bool:
        """Turn on the spot by `angle` (rad) at `w` (rad/s; its sign is the way round), checked like driving by keys:
        it slows or waits for anything in the way. A drive key from whoever drives, an emergency stop, the robot
        busy with a command of its own, or something in the way for SPIN_BLOCKED_S ends it; `spin_status()` then
        says how. Refused while another turn, a retrace or an emergency stop is on, on the dock, or with a
        shelf on board."""
        if not self._can_begin():
            return False
        with self.lock:
            if self._moving() or not wanted():
                return False
            w = math.copysign(min(abs(w), self.robot.max_angular), w)
            self.spinning = {"w": w, "angle": abs(angle), "turned": 0.0, "yaw": None, "blocked_since": None,
                             "stale_since": None, "stop": False}
            self.spin_result, self.spin_turned = None, 0.0
        return True

    def stop_spin(self, wait: float = 1.0) -> None:
        """End a turn. The control loop does it, so nothing else sends the robot a speed meanwhile; it is over (the
        robot released) when this returns, or after `wait` s if the loop does not run."""
        with self.lock:
            if self.spinning is None:
                return
            self.spinning["stop"] = True
        deadline = time.time() + wait
        while time.time() < deadline:
            with self.lock:
                if self.spinning is None:
                    return
            time.sleep(TICK / 2)
        with self.lock:
            if self.spinning is None:
                return
            self.spin_turned = self.spinning["turned"]
            self.spinning, self.spin_result = None, "spin_cancelled"
        self._release_robot()

    def start_follow(self, points: list[tuple[float, float]], speed: float) -> bool:
        """Drive along `points` (map frame) at up to `speed` m/s, checked like driving by keys. Ends at the last
        point, or given up (FOLLOW_OFF_M off the line, held up FOLLOW_BLOCKED_S, no pose); a drive key, an emergency
        stop or a command of the robot's own ends it too; `follow_status()` then says how. Refused when a turn, a
        retrace, another line or an emergency stop is on, on the dock, with a shelf on board, or for less than two
        points."""
        pts = np.asarray(points, dtype=float).reshape(-1, 2)
        if len(pts) < 2:
            return False
        if not self._can_begin():
            return False
        with self.lock:
            if self._moving() or not wanted():
                return False
            arc = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
            self.following = {"pts": pts, "arc": arc, "speed": min(abs(speed), self.robot.max_linear), "at": 0.0,
                              "blocked_since": None, "stale_since": None, "stop": False}
            self.follow_result = None
        return True

    def stop_follow(self, wait: float = 1.0) -> None:
        """End a line, as stop_spin ends a turn."""
        with self.lock:
            if self.following is None:
                return
            self.following["stop"] = True
        deadline = time.time() + wait
        while time.time() < deadline:
            with self.lock:
                if self.following is None:
                    return
            time.sleep(TICK / 2)
        with self.lock:
            if self.following is None:
                return
            self.following, self.follow_result = None, "follow_cancelled"
        self._release_robot()

    def start_steer(self, steer: Callable[[float, dict], tuple[float, float] | None]) -> bool:
        """Drive at the speeds `steer(now, odom)` gives each tick (m/s, rad/s; None stands still), checked like
        driving by keys and held up by anything in the way. A drive key from whoever drives, an emergency stop, a
        command of the robot's own or a robot error ends it, and `steer_status()` says how; so does stop_steer().
        Refused while a turn, a line, a retrace or an emergency stop is on, on the dock, or with a shelf on board."""
        if not self._can_begin():
            return False
        with self.lock:
            if self._moving() or not wanted():
                return False
            self.steering = {"fn": steer, "stop": False}
            self.steer_result = None
        return True

    def stop_steer(self, wait: float = 1.0) -> None:
        """End steering, as stop_spin ends a turn."""
        with self.lock:
            if self.steering is None:
                return
            self.steering["stop"] = True
        deadline = time.time() + wait
        while time.time() < deadline:
            with self.lock:
                if self.steering is None:
                    return
            time.sleep(TICK / 2)
        with self.lock:
            if self.steering is None:
                return
            self.steering, self.steer_result = None, "steer_cancelled"
        self._release_robot()

    def moves_it(self) -> bool:
        """The cockpit itself moves the robot, or is about to: a turn, a drive to a point, the way back."""
        return any(x is not None for x in (self.spinning, self.following, self.steering, self.retracing))

    def steer_status(self) -> tuple[bool, str | None]:
        """(steering now, how the last steering ended)."""
        with self.lock:
            return self.steering is not None, self.steer_result

    def follow_status(self) -> tuple[bool, str | None]:
        """(driving along a line now, how the last one ended)."""
        with self.lock:
            return self.following is not None, self.follow_result

    def spin_status(self) -> tuple[bool, float, str | None]:
        """(turning now, how far this turn or the last one turned in rad, how the last one ended)."""
        with self.lock:
            s = self.spinning
            return s is not None, s["turned"] if s else self.spin_turned, self.spin_result

    def state(self) -> TeleopState:
        with self.lock:
            return TeleopState(
                owner=self.owner, max_v=self.max_v, max_w=self.max_w,
                sent=(round(self.sent[0], 3), round(self.sent[1], 3)), scale=self.scale, note=self.note,
                dock=[(round(float(x), 3), round(float(y), 3)) for x, y in self.dock_pts],
                retrace=Retrace(active=self.retracing is not None, ready=self.retrace_ready, reason=self.retrace_reason),
                zone_alert=self.zone_alert,
            )

    def blind_points(self) -> np.ndarray:
        """What stands where the lidar cannot see (base_link): points it saw lately, and walls on the map."""
        _, odom = self.robot.get("odom")
        _, pose = self.robot.get("pose")
        seen = self.memory.blind_points(odom["pose"]) if (self.memory is not None and odom is not None) else np.empty((0, 2))
        return np.vstack([seen, self._walls_behind(pose)])

    # ---------- loop ----------
    def close(self) -> None:
        """End the loops start() began, within a round (the server's shutdown, and tests)."""
        self.closed.set()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="teleop").start()

    def _loop(self) -> None:
        while not self.closed.is_set():
            t0 = time.time()
            try:
                self._tick()
            except Exception as e:  # noqa: BLE001  a failed send must not kill the loop
                self.note = Note(code="send_failed", params={"error": type(e).__name__})
            self.closed.wait(max(0.0, TICK - (time.time() - t0)))

    def _send(self, v: float, w: float) -> tuple[float, float]:
        """A speed to the robot; what was sent: nothing when this round's speed was overtaken by an emergency stop or
        by manual control ending (on 2026-12-31 a simulated robot got one more speed after an emergency stop)."""
        with self.sending:
            if self.estop is not None or self.let_go != self.round:
                return 0.0, 0.0
            self.manual_active = True
            self.robot.set_velocity(v, w)
            return v, w

    def _tick(self) -> None:
        self.round = self.let_go
        now = time.time()
        odom_t, odom = self.robot.get("odom")
        _, status = self.robot.get("status")
        scan_t, pts = self.robot.get("scan")
        _, pose = self.robot.get("pose")
        if odom is not None:
            if self.memory is not None and pts is not None and scan_t != self.last_scan_t:
                self.memory.add(scan_t, pts, odom["pose"])
                self.last_scan_t = scan_t
        dock = self._update_dock(odom, status)
        zones = self.zones() if pose is not None else []
        motion = (odom["v"], odom["w"]) if odom and now - odom_t < 0.5 else None
        self._watch_navigation(status, pose, zones, now, motion)
        with self.lock:
            owner = self.owner
            keys = self.keys if now - self.keys_at < KEY_TIMEOUT else dict.fromkeys(KEYS, False)
            amount_v, amount_w = self.amount
            max_v, max_w = self.max_v, self.max_w
            if self.robot.dock is not None:
                self.retrace_ready, self.retrace_reason = retrace.ready(self.dock_pose, odom["pose"] if odom else None)
            retracing = self.retracing
            spinning = self.spinning
            estop = self.estop
        if estop is not None:
            self._hold_still(status)
            return
        if spinning is not None:  # before the owner check: the server turns the robot, nobody need be driving
            self._tick_spin(now, odom, odom_t, status, keys, scan_t, pts, pose, zones, dock)
            return
        with self.lock:
            following, steering = self.following, self.steering
        if following is not None:  # likewise
            self._tick_follow(now, odom, odom_t, status, keys, scan_t, pts, pose, zones, dock)
            return
        if steering is not None:  # likewise
            self._tick_steer(now, odom, odom_t, status, keys, scan_t, pts, pose, zones, dock)
            return
        if owner is None:
            with self.lock:
                self.note = None  # notes are for whoever drives
            return
        if retracing is not None:
            self._tick_retrace(now, odom, status, keys, scan_t, pts)
            return

        reverse_speed = min(max_v / 2, BLIND_REVERSE_MAX) if self.rear_blind else max_v / 2
        target_v = amount_v * (max_v if keys["up"] else (-reverse_speed if keys["down"] else 0.0))
        target_w = amount_w * ((max_w if keys["left"] else 0.0) - (max_w if keys["right"] else 0.0))
        if target_v < 0:
            target_w = -target_w  # reverse like a car: left swings the rear to the left
        note = None
        moving = bool(target_v or target_w)
        if status and status["command"] and moving:
            target_v = target_w = 0.0
            note = Note(code="command_running", params={"command": status["command"]})
        elif status and status["errors"] and moving:
            target_v = target_w = 0.0
            note = Note(code="robot_error", params={"codes": ", ".join(str(e["code"]) for e in status["errors"])})
        elif status and status["shelf"] and moving:
            target_v = target_w = 0.0
            note = Note(code="carrying_shelf")
        elif status and status["power"] in ("charging", "full") and moving:
            target_v = target_w = 0.0
            note = Note(code="on_dock")

        cv = _ramp(target_v, self.cmd[0], ACCEL_V * TICK)
        cw = _ramp(target_w, self.cmd[1], ACCEL_W * TICK)

        if (cv or cw) and self.robot.lidar is not None and (pts is None or now - scan_t > SCAN_MAX_AGE):
            v, w, scale = 0.0, 0.0, 0.0
            note = Note(code="waking" if self.robot.waking() else "scan_stale")
        else:
            parts = [dock, self.memory.blind_points(odom["pose"]) if (self.memory and odom) else np.empty((0, 2)),
                     self._walls_behind(pose)]
            if pts is not None:
                parts.append(pts)
            actual = (odom["v"], odom["w"]) if odom and now - odom_t < 0.5 else None
            v, w, scale = safety.limit(cv, cw, np.vstack(parts), self.body, actual)
            zone_scale = 1.0
            if zones and pose is not None:
                zpts = zone_ops.boundary_points(zones, pose)
                if len(zpts):
                    v, w, zone_scale = safety.limit(v, w, zpts, self.body, actual)
                    scale *= zone_scale
                if not note and zone_ops.containing(zones, pose[0], pose[1]):
                    note = Note(code="zone_inside")
            if scale < 1.0 and not note:
                if zone_scale < 1.0:
                    note = Note(code="zone_slow" if scale > 0 else "zone_stop")
                else:
                    note = Note(code="obstacle_slow" if scale > 0 else "obstacle_stop")

        if v or w or self.sent != (0.0, 0.0):
            v, w = self._send(v, w)
        with self.lock:
            self.cmd, self.sent, self.scale, self.note = (cv, cw), (v, w), scale, note

    def _hold_still(self, status) -> None:
        """During an emergency stop: send nothing, and cancel any command the robot starts on its own."""
        cmd, now = status["command"] if status else None, time.time()
        if not cmd:
            self.estop_cancelled = None
        elif self.estop_cancelled is None or self.estop_cancelled[0] != cmd or now - self.estop_cancelled[1] > ESTOP_AGAIN_S:
            self.estop_cancelled = (cmd, now)
            try:
                self.robot.cancel()
            except Exception as e:  # noqa: BLE001
                _log(f"cancel during emergency stop failed: {type(e).__name__}")
        with self.lock:
            self.cmd = self.sent = (0.0, 0.0)
            self.scale, self.note = 1.0, Note(code="estop_active")

    def _ahead(self, pose, motion: tuple[float, float] | None) -> list:
        """The pose now and where the robot will be within NAV_LOOKAHEAD_S at its current speed and turn rate,
        then NAV_MARGIN_M straight on (what it takes to stop). The look-ahead stops where the current command
        ends, so a route corner next to a zone (the robot slows down and turns there) is not taken for driving
        into it; and a turn towards that end stops once it faces it, so turning onto the next leg of a route is
        not taken for a circle that swings into a zone beside the corner."""
        poses = [tuple(pose)]
        if motion is None:
            return poses
        v, w = motion
        goal = self.nav_goal()
        limit = math.inf if goal is None else math.hypot(goal[0] - pose[0], goal[1] - pose[1])
        x, y, th = pose
        travelled = 0.0
        for _ in range(round(NAV_LOOKAHEAD_S / NAV_STEP_S)):
            travelled += abs(v) * NAV_STEP_S
            if travelled > limit:
                return poses
            turn = w
            if goal is not None:
                off = wrap(math.atan2(goal[1] - y, goal[0] - x) - th)
                if off * w > 0:  # turning towards the end: no further than facing it
                    turn = math.copysign(min(abs(w), abs(off) / NAV_STEP_S), w)
            x, y, th = safety.advance(x, y, th, v, turn, NAV_STEP_S)
            poses.append((x, y, th))
        if abs(v) > NAV_MOVING:
            sign = 1.0 if v > 0 else -1.0
            for _ in range(round(NAV_MARGIN_M / 0.05)):
                travelled += 0.05
                if travelled > limit:
                    break
                x, y = x + sign * 0.05 * math.cos(th), y + sign * 0.05 * math.sin(th)
                poses.append((x, y, th))
        return poses

    def _nav_body(self, status) -> safety.Body:
        """What the robot's own command moves: the body, or the body with the shelf it carries."""
        shelf = status["shelf"] if status else None
        return (self.shelf_body(shelf) if shelf else None) or self.body

    def _breaches(self, pose, zones: list[Zone], motion: tuple[float, float] | None, body: safety.Body) -> set[str]:
        """Zones the body is about to enter (or swing deeper than NAV_SWING_M into, when it started next to one)."""
        poses = self._ahead(pose, motion)
        out = set()
        for z in zones:
            if z.id in self.nav_exempt:
                continue
            if z.id in self.nav_next_to and zone_ops.clearance(z, pose, body) > NAV_NEXT_TO_M:
                del self.nav_next_to[z.id]  # clear of it now: strict again
            allowed = min(self.nav_next_to[z.id], 0.0) - NAV_SWING_M if z.id in self.nav_next_to else 0.0
            if any(zone_ops.clearance(z, p, body) <= allowed for p in poses):
                out.add(z.id)
        return out

    def _watch_navigation(self, status, pose, zones: list[Zone], now: float,
                          motion: tuple[float, float] | None = None) -> None:
        """Cancel the robot's own command before its body reaches a keep-out zone."""
        cmd = status["command"] if status else None
        body = self._nav_body(status)
        if cmd != self.nav_cmd:
            self.nav_cmd = cmd
            # A zone the robot is really inside may be crossed (to get out); one it is touching may be grazed.
            self.nav_exempt = zone_ops.containing(zones, pose[0], pose[1]) if cmd and pose is not None else set()
            start = {z.id: zone_ops.clearance(z, pose, body) for z in zones} if cmd and pose is not None else {}
            self.nav_next_to = {k: c for k, c in start.items() if k not in self.nav_exempt and c <= NAV_NEXT_TO_M}
        if cmd and pose is not None and zones:
            hits = self._breaches(pose, zones, motion, body)
            if hits:
                self.nav_exempt |= hits
                try:
                    self.robot.cancel()
                except Exception as e:  # noqa: BLE001
                    _log(f"cancel after entering a keep-out zone failed: {type(e).__name__}")
                with self.lock:
                    self.zone_alert, self.zone_alert_at = Note(code="nav_zone_stop"), now
                _log(f"robot command {cmd} about to enter keep-out zone {sorted(hits)}; cancelled")
        if self.zone_alert is not None and now - self.zone_alert_at > ZONE_ALERT_SEC:
            with self.lock:
                self.zone_alert = None

    def _tick_retrace(self, now, odom, status, keys, scan_t, pts) -> None:
        v = w = 0.0
        done, note = False, Note(code="retrace_running")
        if any(keys.values()):
            done, note = True, Note(code="retrace_cancelled")
        elif status and status["power"] == "charging":
            done, note = True, Note(code="retrace_done")
        elif odom is None or pts is None or now - scan_t > SCAN_MAX_AGE:
            done, note = True, Note(code="retrace_stale")
        else:
            v, w, st = retrace.command(self.dock_pose, odom["pose"])
            if st == "arrived":
                self.retracing["arrived_at"] = self.retracing["arrived_at"] or now
                note = Note(code="retrace_arrived")
                if now - self.retracing["arrived_at"] > retrace.WAIT_CHARGE_SEC:
                    done, note = True, Note(code="retrace_no_charge")
            elif isinstance(st, Note):
                done, note = True, st
            else:
                obstacles = np.vstack([pts, self.memory.blind_points(odom["pose"]) if self.memory else np.empty((0, 2))])
                clear = retrace.without_dock(obstacles, self.dock_pose, odom["pose"], self.body, self.robot.dock)
                if safety.limit(v, w, clear, self.body)[2] < 1.0:
                    v = w = 0.0
                    done, note = True, Note(code="retrace_obstacle")
        if v or w or self.sent != (0.0, 0.0):
            v, w = self._send(v, w)
        with self.lock:
            self.cmd, self.sent, self.scale, self.note = (0.0, 0.0), (v, w), 1.0, note
            if done:
                self.retracing = None
        if done:
            _log(f"retrace finished: {note.code}")
            if status and status["power"] == "charging":
                self._release_robot()  # hand back to the robot so it keeps charging

    def _tick_spin(self, now, odom, odom_t, status, keys, scan_t, pts, pose, zones, dock) -> None:
        s = self.spinning
        done = None
        if s["stop"] or any(keys.values()):
            done = "spin_cancelled"  # asked to stop, or whoever drives takes over
        elif status and status["errors"]:
            done = "spin_robot_error"
        elif status and status["command"]:
            done = "spin_busy"
        elif odom is None or now - odom_t > SCAN_MAX_AGE:
            s["stale_since"] = s["stale_since"] or now
            if now - s["stale_since"] > SPIN_STALE_S:
                done = "spin_stale"
        else:
            s["stale_since"] = None
            yaw = odom["pose"][2]
            if s["yaw"] is not None:
                s["turned"] += abs(wrap(yaw - s["yaw"]))
            s["yaw"] = yaw
            if s["turned"] >= s["angle"]:
                done = "spin_done"
        w = cw = 0.0
        if done is None and s["stale_since"] is None:
            left = s["angle"] - s["turned"]
            target = math.copysign(min(abs(s["w"]), max(SPIN_MIN_W, 1.5 * left)), s["w"])  # ease into the end
            cw = _ramp(target, self.cmd[1], ACCEL_W * TICK)
            scale = 0.0
            if self.robot.lidar is None or (pts is not None and now - scan_t <= SCAN_MAX_AGE):
                parts = [dock, self.memory.blind_points(odom["pose"]) if self.memory else np.empty((0, 2)),
                         self._walls_behind(pose)]
                if pts is not None:
                    parts.append(pts)
                actual = (odom["v"], odom["w"])
                _, w, scale = safety.limit(0.0, cw, np.vstack(parts), self.body, actual)
                if zones and pose is not None:
                    zpts = zone_ops.boundary_points(zones, pose)
                    if len(zpts):
                        _, w, zone_scale = safety.limit(0.0, w, zpts, self.body, actual)
                        scale *= zone_scale
            if scale <= 0.0:
                w = 0.0
                s["blocked_since"] = s["blocked_since"] or now
                if now - s["blocked_since"] > SPIN_BLOCKED_S:
                    done = "spin_blocked"
            else:
                s["blocked_since"] = None
        if done is not None:
            w = cw = 0.0
        if w or self.sent != (0.0, 0.0):
            _, w = self._send(0.0, w)
        with self.lock:
            self.cmd, self.sent, self.scale = (0.0, cw), (0.0, w), 1.0
            self.note = Note(code="spin_running" if done is None else done)
        if done is not None:
            _log(f"turn on the spot ended: {done} after {math.degrees(s['turned']):.0f} deg")
            # released before the turn counts as over: a command started once it is over must not be cut off by
            # the release (2026-11-10, a Kachaka's return home that followed was interrupted, error 10001)
            self._release_robot()
            with self.lock:
                self.spin_turned = s["turned"]
                self.spinning, self.spin_result = None, done

    def _tick_follow(self, now, odom, odom_t, status, keys, scan_t, pts, pose, zones, dock) -> None:
        f = self.following
        done = None
        tv = tw = 0.0
        if f["stop"] or any(keys.values()):
            done = "follow_cancelled"
        elif status and status["errors"]:
            done = "follow_robot_error"
        elif status and status["command"]:
            done = "follow_busy"
        elif pose is None or odom is None or now - odom_t > SCAN_MAX_AGE:
            f["stale_since"] = f["stale_since"] or now
            if now - f["stale_since"] > FOLLOW_BLOCKED_S:
                done = "follow_stale"
        else:
            f["stale_since"] = None
            x, y, th = pose
            line, arc = f["pts"], f["arc"]
            a, ab = line[:-1], np.diff(line, axis=0)
            n2 = np.maximum((ab ** 2).sum(axis=1), 1e-12)
            u = np.clip(((x - a[:, 0]) * ab[:, 0] + (y - a[:, 1]) * ab[:, 1]) / n2, 0.0, 1.0)
            s = arc[:-1] + u * np.sqrt(n2)
            d = np.hypot(a[:, 0] + ab[:, 0] * u - x, a[:, 1] + ab[:, 1] * u - y)
            d = np.where((s >= f["at"] - FOLLOW_BACK_M) & (s <= f["at"] + FOLLOW_SEEK_M), d, np.inf)
            k = int(np.argmin(d))
            if np.isfinite(d[k]):
                f["at"] = max(f["at"], float(s[k]))
            end, total = line[-1], float(arc[-1])
            to_end = math.hypot(end[0] - x, end[1] - y)
            if to_end < FOLLOW_ARRIVE_M or (total - f["at"] < FOLLOW_ARRIVE_M and to_end < 2 * FOLLOW_ARRIVE_M):
                done = "follow_done"
            elif not np.isfinite(d[k]) or d[k] > FOLLOW_OFF_M:
                done = "follow_off"
            else:
                aim_s = min(total, f["at"] + FOLLOW_AHEAD_M)
                j = int(np.clip(np.searchsorted(arc, aim_s), 1, len(arc) - 1))
                seg = arc[j] - arc[j - 1]
                gx, gy = line[j - 1] + (line[j] - line[j - 1]) * ((aim_s - arc[j - 1]) / seg if seg > 0 else 0.0)
                err = wrap(math.atan2(gy - y, gx - x) - th)
                max_w = min(FOLLOW_MAX_W, self.robot.max_angular)
                tw = max(-max_w, min(max_w, FOLLOW_K_W * err))
                if abs(err) <= FOLLOW_TURN_FIRST:
                    slow = max(FOLLOW_MIN_V, f["speed"] * min(1.0, (total - f["at"]) / FOLLOW_SLOW_M))
                    tv = min(f["speed"], slow) * math.cos(err)
        v = w = 0.0
        cv = cw = 0.0
        if done is None and f["stale_since"] is None:
            cv = _ramp(tv, self.cmd[0], ACCEL_V * TICK)
            cw = _ramp(tw, self.cmd[1], ACCEL_W * TICK)
            scale = 0.0
            if self.robot.lidar is None or (pts is not None and now - scan_t <= SCAN_MAX_AGE):
                parts = [dock, self.memory.blind_points(odom["pose"]) if self.memory else np.empty((0, 2)),
                         self._walls_behind(pose)]
                if pts is not None:
                    parts.append(pts)
                actual = (odom["v"], odom["w"])
                v, w, scale = safety.limit(cv, cw, np.vstack(parts), self.body, actual)
                if zones and pose is not None:
                    zpts = zone_ops.boundary_points(zones, pose)
                    if len(zpts):
                        v, w, zone_scale = safety.limit(v, w, zpts, self.body, actual)
                        scale *= zone_scale
            if scale <= 0.0:
                v = w = 0.0
                f["blocked_since"] = f["blocked_since"] or now
                if now - f["blocked_since"] > FOLLOW_BLOCKED_S:
                    done = "follow_blocked"
            else:
                f["blocked_since"] = None
        if done is not None:
            v = w = cv = cw = 0.0
        if v or w or self.sent != (0.0, 0.0):
            v, w = self._send(v, w)
        with self.lock:
            self.cmd, self.sent, self.scale = (cv, cw), (v, w), 1.0
            self.note = Note(code="follow_running" if done is None else done)
        if done is not None:
            _log(f"following a line ended: {done} at {f['at']:.1f} of {float(f['arc'][-1]):.1f} m")
            self._release_robot()  # before it counts as over, as for a turn
            with self.lock:
                self.following, self.follow_result = None, done

    def _tick_steer(self, now, odom, odom_t, status, keys, scan_t, pts, pose, zones, dock) -> None:
        st = self.steering
        done = None
        note = None
        if st["stop"]:
            done = "steer_cancelled"
        elif any(keys.values()):
            done = "steer_taken_over"
        elif status and status["errors"]:
            done = "steer_robot_error"
        elif status and status["command"]:
            done = "steer_busy"
        v = w = cv = cw = 0.0
        scale = 1.0
        if done is None:
            fresh = odom is not None and now - odom_t <= SCAN_MAX_AGE and (
                self.robot.lidar is None or (pts is not None and now - scan_t <= SCAN_MAX_AGE))
            want = st["fn"](now, odom) if fresh else None
            if not fresh:
                note = Note(code="waking" if self.robot.waking() else "scan_stale")
            if want is not None:
                tv = max(-self.robot.max_linear, min(self.robot.max_linear, want[0]))
                tw = max(-self.robot.max_angular, min(self.robot.max_angular, want[1]))
                cv = _ramp(tv, self.cmd[0], ACCEL_V * TICK)
                cw = _ramp(tw, self.cmd[1], ACCEL_W * TICK)
                parts = {"dock": dock, "remembered": self.memory.blind_points(odom["pose"]) if self.memory
                         else np.empty((0, 2)), "map walls": self._walls_behind(pose),
                         "lidar": pts if pts is not None else np.empty((0, 2))}
                allpts = np.vstack(list(parts.values()))
                actual = (odom["v"], odom["w"])
                zpts = zone_ops.boundary_points(zones, pose) if zones and pose is not None else np.empty((0, 2))

                def checked(cv, cw):
                    v, w, scale = safety.limit(cv, cw, allpts, self.body, actual)
                    zone_scale = 1.0
                    if len(zpts):
                        v, w, zone_scale = safety.limit(v, w, zpts, self.body, actual)
                        scale *= zone_scale
                    return v, w, scale, zone_scale
                v, w, scale, zone_scale = checked(cv, cw)
                if scale <= 0.0 and cv > 0.0 and cw != 0.0:  # going on is blocked: turn on the spot toward it first
                    tv2, tw2, s2, z2 = checked(0.0, cw)
                    if s2 > 0.0:
                        v, w, scale, zone_scale, cv = tv2, tw2, s2, z2, 0.0
                if scale <= 0.0 and cw != 0.0:  # no room to turn (against a wall): a little way on straight, if free
                    tv2, tw2, s2, z2 = checked(STEER_CREEP_V, 0.0)
                    if s2 > 0.0:
                        v, w, scale, zone_scale, cv, cw = tv2, tw2, s2, z2, STEER_CREEP_V, 0.0
                if scale <= 0.0 and now - st.get("logged", 0.0) > 2.0:
                    st["logged"] = now
                    held = [k for k, q in parts.items() if len(q) and safety.limit(cv, cw, q, self.body, actual)[2] <= 0]
                    near = min(((k, float(np.min(np.hypot(*q.T)))) for k, q in parts.items() if len(q)),
                               key=lambda o: o[1], default=None)
                    _log(f"steering held up at v {cv:.2f} w {cw:.2f}: by {', '.join(held) or ('zones' if zone_scale <= 0 else '?')}"
                         + (f"; nearest point {near[1]:.2f} m ({near[0]})" if near else ""))
                if scale < 1.0:
                    note = Note(code=("zone_slow" if scale > 0 else "zone_stop") if zone_scale < 1.0
                                else ("obstacle_slow" if scale > 0 else "obstacle_stop"))
        if v or w or self.sent != (0.0, 0.0):
            v, w = self._send(v, w)
        with self.lock:
            self.cmd, self.sent, self.scale = (cv, cw), (v, w), scale
            self.note = note
        if done is not None:
            _log(f"steering ended: {done}")
            self._release_robot()
            with self.lock:
                self.steering, self.steer_result = None, done

    def _update_dock(self, odom, status) -> np.ndarray:
        """Move the recorded dock into the current body frame. Forget it once the robot is back on the
        dock (charging for REDOCK_SEC after leaving) or more than 1.5 m away."""
        with self.lock:
            pts = np.empty((0, 2))
            if self.dock_odom is not None and odom is not None:
                on_dock = bool(status) and status["power"] == "charging"
                self.dock_left = self.dock_left or not on_dock
                if not (self.dock_left and on_dock):
                    self.dock_charging_since = None
                elif self.dock_charging_since is None:
                    self.dock_charging_since = time.time()
                pts = to_robot(self.dock_odom, *odom["pose"])
                redocked = self.dock_charging_since is not None and time.time() - self.dock_charging_since >= REDOCK_SEC
                far = np.min(np.hypot(pts[:, 0], pts[:, 1])) > safety.NEAR
                if redocked or far:
                    self.dock_odom, self.dock_pose, pts = None, None, np.empty((0, 2))
                    _log("dock forgotten: " + ("back on the dock" if redocked else "more than 1.5 m away"))
            self.dock_pts = pts
            return pts

    def _walls_behind(self, pose) -> np.ndarray:
        """Map walls near the robot where the lidar cannot see (base_link). Where it can see, it is trusted:
        the map may be out of date."""
        walls = self.walls()
        if not self.rear_blind or pose is None or not len(walls):
            return np.empty((0, 2))
        near = walls[np.hypot(walls[:, 0] - pose[0], walls[:, 1] - pose[1]) < safety.NEAR]
        local = to_robot(near, *pose)
        return local[safety.is_blind(local, self.robot.lidar)]

    def _release_robot(self) -> None:
        with self.lock:
            self.cmd = self.sent = (0.0, 0.0)
        with self.sending:
            self.let_go += 1
            if self.manual_active:
                self.robot.release()
                self.manual_active = False
