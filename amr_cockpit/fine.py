"""The assistant's small moves and measurements (docs/assistant.md, Small steps): a little forward or back, how far things
are, where something in the picture stands, turning to it, going up to it, seeing it from another side.

The whole jobs of the cockpit go between saved places; these are for what nobody saved a place for. Each is short (LEG_M
at most, BACK_M backwards), goes at the cockpit's own speeds and is held up by anything in the way and by keep-out zones,
as driving by keys is. A step the assistant added on its own (`own`) keeps within ROAM_M of where the robot had been sent.

Where something stands comes from the vision model's box in the picture (its bearing) and the lidar (how far). On 25
questions about 24 photos of an office at night, gemma4 12b and 31b both named the right spot 16 times of 18, within half a
percent of the picture's width, and said each of the 7 things that were not there was not (2026-12-23).
"""
from __future__ import annotations

import json
import math
import time
from typing import TYPE_CHECKING, Callable

import numpy as np

from . import protocol as P
from . import sighting
from .geometry import wrap
from .route_runner import Finish

if TYPE_CHECKING:
    from .server import Cockpit

LEG_M, BACK_M = 1.0, 0.5  # one move at most
ROAM_M = 2.0  # what it does of its own accord stays this near where it was sent
FAST, SLOW = 0.2, 0.08  # m/s
HELD_S = 3.0  # no further for this long: something is in the way
NEAR_M = 0.5  # going up to something ends this far from it, unless told otherwise
LEGS = 4  # moves of one approach
TURNS = 4  # looks, a quarter turn apart, for something that is not ahead
AGAIN_DEG = 12.0  # turned by more than this to face something: looked at once more from there, it was at the picture's edge
AGAIN_S = 600.0  # an agent sends a step at a time: after this long without one it begins anew
TRAIL_MAX, TRAIL_S = 10, 1800.0  # where it stood before, to go back to
AHEAD_M = 0.05  # beside the body, what still counts as ahead of it

LOCATE = """You find one thing in a photo from a mobile robot's camera, {height} cm above the floor. Answer with JSON only:
{{"found": true or false, "box_2d": [ymin, xmin, ymax, xmax]}}, each 0 to 1000 of the picture's height and width, tight
around that one thing. "found" is false, with no box, when it is not in the picture: never box something else for it. With
more than one, the one that fits the words best, else the nearest."""

SHUT_BY = """The robot was stopped by something close ahead of it. Its camera is {height} cm above the floor. Look at the floor right ahead: \
does it run on into the distance, or does something cross it? What crosses it is what stopped the robot, so a sill or a frame across the floor \
with a dark or see-through area above it is a closed glass door, not an open one. Reply JSON {{"floor": "runs on"|"is crossed", \
"kind": "door"|"wall"|"furniture"|"thing"|"person"|"none", "what": "what crosses it, a few words", "sure": true|false}}"""
SHUT_Q = "What is in the way?"
SHUT_DOOR = ("What is in the way looks to be a door that is closed, perhaps of glass: what is seen through it is on the other side. The robot is outside, "
             "cannot open it, and does not get in by trying again. Say that the door is closed, and leave out what needed going in.")

SAY = {
    "en": {"moved": "went {m} {way}", "forward": "forward", "back": "back", "short": "{m} of {asked}, then something was in the way", "door": "it looks like a closed door",
           "ahead": "ahead", "left": "left", "right": "right", "behind": "behind", "clear": "nothing within {m}", "blind": "cannot see",
           "free": "{m} free {way}", "way_ok": "{m} {way} is free", "way_no": "only {m} free {way}",
           "far": "{name}: {m} to drive, about {t}", "no_way": "no way to {name}",
           "at": "{what}: {dir}, {m} away", "at_dir": "{what}: {dir}, distance unknown", "none": "Not in view: {what}",
           "straight": "straight ahead", "to_left": "{deg}° to the left", "to_right": "{deg}° to the right",
           "faced": "facing {what}", "no_nearer": " (it goes no nearer without being told to: that is over 2 m from where it was sent)", "near": "{m} from {what}", "round": "looking at {what} from another side",
           "returned": "back where it was", "nowhere": "it has not moved lately", "person": "the person"},
    "zh-TW": {"moved": "已{way} {m}", "forward": "前進", "back": "後退", "short": "只走了 {m}（要走 {asked}），前方有東西擋住", "door": "看起來是關著的門",
              "ahead": "前方", "left": "左側", "right": "右側", "behind": "後方", "clear": "{m} 內沒有東西", "blind": "看不到",
              "free": "{way}還有 {m}", "way_ok": "{way} {m} 可以通行", "way_no": "{way}只能再走 {m}",
              "far": "到「{name}」要走 {m}，約 {t}", "no_way": "沒有路可以到「{name}」",
              "at": "{what}：{dir}，距離 {m}", "at_dir": "{what}：{dir}，量不到距離", "none": "畫面中沒有{what}",
              "straight": "正前方", "to_left": "左邊 {deg}°", "to_right": "右邊 {deg}°",
              "faced": "已對準{what}", "no_nearer": "（再靠近就離目的地超過 2 公尺，要有人同意）", "near": "距離{what} {m}", "round": "已換到另一個角度看{what}",
              "returned": "已回到剛才的位置", "nowhere": "最近沒有移動過", "person": "人"},
    "ja": {"moved": "{m} {way}しました", "forward": "前進", "back": "後退", "short": "{asked}のうち {m} で、何かにふさがれました", "door": "閉まったドアのようです",
           "ahead": "前方", "left": "左", "right": "右", "behind": "後方", "clear": "{m} 以内に何もありません", "blind": "見えません",
           "free": "{way}はあと {m}", "way_ok": "{way} {m} は通れます", "way_no": "{way}は {m} までです",
           "far": "「{name}」まで {m}、約 {t}", "no_way": "「{name}」への道がありません",
           "at": "{what}：{dir}、{m} 先", "at_dir": "{what}：{dir}、距離は不明", "none": "画面にありません：{what}",
           "straight": "正面", "to_left": "左 {deg}°", "to_right": "右 {deg}°",
           "faced": "{what}の方を向きました", "no_nearer": "（これ以上は目的地から2 mを超えるため、許可が必要です）", "near": "{what}まで {m}", "round": "別の角度から{what}を見ています",
           "returned": "さっきの位置に戻りました", "nowhere": "最近は動いていません", "person": "人"},
}


def metres(m: float, lang: str) -> str:
    m = abs(m)
    unit = {"zh-TW": ("公分", "公尺")}.get(lang, ("cm", "m"))
    return f"{round(m * 100)} {unit[0]}" if m < 0.995 else f"{m:.1f} {unit[1]}"


def minutes(s: float, lang: str) -> str:
    m = max(1, round(s / 60))
    return f"{m} 分鐘" if lang == "zh-TW" else f"{m} 分" if lang == "ja" else f"{m} min"


class Fine:
    """The small steps of actions.Doer, which has the rest of what they use."""
    ck: Cockpit
    lang: Callable[[], str]

    def _fine_start(self) -> None:
        self.task_now, self.task_at = "", 0.0
        self.trail: list[tuple[float, str, bool, tuple[float, float, float]]] = []  # before each step that moved it: when, the map, on its dock, where
        self.sent_to: tuple[float, float] | None = None  # where it was sent, or stood when the task began

    def _fine_task(self, task: str) -> None:
        pose, last, self.task_at = self._pose(), self.task_at, time.monotonic()
        if task != self.task_now or self.sent_to is None or self.task_at - last > AGAIN_S:
            self.task_now, self.sent_to = task, pose[:2] if pose is not None else None

    def _was(self, before: tuple[float, float, float] | None, docked: bool) -> None:
        """Keep where it stood before a step, when that step moved it: "go back to where you were"."""
        now = self._pose()
        if before is not None and now is not None and (math.dist(before[:2], now[:2]) > 0.1 or abs(wrap(before[2] - now[2])) > math.radians(5)):
            self.trail = [*self.trail, (time.time(), self.ck.map_id, docked, before)][-TRAIL_MAX:]

    def _arrived(self, pose) -> None:
        """Sent somewhere and there, or a person said to go on: from here on it is near here that it may move."""
        self.sent_to = tuple(pose[:2]) if pose is not None else None

    def _t(self, key: str, **kw) -> str:
        return SAY.get(self.lang(), SAY["en"])[key].format(**kw)

    def _m(self, m: float) -> str:
        return metres(m, self.lang())

    def _pose(self) -> tuple[float, float, float] | None:
        _, pose = self.ck.robot.get("pose")
        return tuple(pose) if pose is not None else None

    def _too_far(self, step: P.AssistantStep, x: float, y: float) -> P.StepReport | None:
        if step.own and self.sent_to is not None and math.dist(self.sent_to, (x, y)) > ROAM_M:
            from .actions import report  # noqa: PLC0415
            return report("failed", "too_far", f"that is more than {ROAM_M:.0f} m from where it was sent: ask the person before going there")
        return None

    # ---------- measuring ----------
    def _points(self) -> np.ndarray | None:
        """The lidar's points around the robot, with what it remembers of where it cannot see; None without a fresh scan."""
        t, pts = self.ck.robot.get("scan")
        if pts is None or time.time() - t > 2.0:
            return None
        return np.asarray(pts, dtype=float).reshape(-1, 2)

    def _gaps(self) -> dict[str, float | None] | None:
        """From the robot's outline to the nearest thing on each side (m): inf when there is none, None where it cannot see."""
        pts = self._points()
        if pts is None:
            return None
        b, lidar = self.ck.robot.body, self.ck.robot.lidar
        x, y = pts[:, 0], pts[:, 1]
        beside, along = (y > b.y0 - AHEAD_M) & (y < b.y1 + AHEAD_M), (x > b.x0) & (x < b.x1)
        near = lambda d: float(np.min(d)) if len(d) else math.inf  # noqa: E731
        return {"ahead": near(x[beside & (x > b.x1)] - b.x1), "left": near(y[along & (y > b.y1)] - b.y1),
                "right": near(b.y0 - y[along & (y < b.y0)]),
                "behind": None if lidar is not None and lidar.rear_blind else near(b.x0 - x[beside & (x < b.x0)])}

    def _measure(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        gaps = self._gaps()
        if gaps is None:
            return report("failed", "on_dock", "the lidar rests on the dock: it measures once it has left it") if self.ck._on_dock() \
                else report("failed", "robot_error", "the lidar gives nothing now")
        tall = self._depth_ahead()
        if tall is not None and gaps["ahead"] is not None and tall < gaps["ahead"] - 0.05:  # a table's edge, over the lidar
            gaps["ahead"] = tall
        line = lambda k, d: f"{self._t(k)} " + (self._t("blind") if d is None else self._m(d) if d < 8 else self._t("clear", m=self._m(8)))  # noqa: E731
        said = {"zh-TW": "，", "ja": "、"}.get(self.lang(), ", ").join(line(k, d) for k, d in gaps.items())
        return report("ok", note=said, found=f"From the robot's outline to the nearest thing: {said}", new=True)

    def _depth_ahead(self) -> float | None:
        """The nearest thing ahead that a depth camera sees up to its height, which a lidar near the floor looks under."""
        from .actions import wait_while  # noqa: PLC0415
        from .follow_me import depth_points  # noqa: PLC0415
        robot, t0 = self.ck.robot, time.time()
        if "depth_camera" not in robot.features or self.ck._on_dock():
            return None
        robot.store.watch("tof", +1)
        try:
            wait_while(lambda: robot.get("tof")[0] <= t0, lambda: False, 2.0)
            t, frame = robot.get("tof")
            if frame is None or t <= t0:
                return None
            pts = depth_points(frame, robot.depth_camera())
        except Exception:  # noqa: BLE001  the lidar's answer stands without it
            return None
        finally:
            robot.store.watch("tof", -1)
        b = robot.body
        d = np.sort(pts[(pts[:, 1] > b.y0) & (pts[:, 1] < b.y1) & (pts[:, 0] > b.x1), 0] - b.x1)
        return float(d[11]) if len(d) > 11 else None  # not a stray pixel

    def _check_way(self, page, step, stopped, task):
        """Whether it could drive that far straight on, or to a place and how far that is; nothing moves."""
        from .actions import report  # noqa: PLC0415
        ck, pose = self.ck, self._pose()
        if step.place:
            p = next((p for p in ck.places if p.id == step.place), None)
            if p is None or pose is None or ck.map is None:
                return report("failed", "unreachable", f"no way to tell for {step.place}")
            way = None if ck._goal_in_zone(p.x, p.y) else ck.plan(p.x, p.y, reach=True)
            said = (self._t("no_way", name=step.name or p.name) if way is None else self._t(
                "far", name=step.name or p.name, m=self._m(way.length), t=minutes(way.length / max(ck.robot.nav_speed, 0.05), self.lang())))
            return report("ok", note=said, found=said, new=True)
        m = step.meters or LEG_M
        gaps = self._gaps()
        side = "ahead" if m > 0 else "behind"
        if gaps is None or gaps[side] is None or pose is None:
            return report("unsure", "not_in_view", self._t("blind"), found=f"It cannot see {side}.", new=True)
        room = max(0.0, min(gaps[side] - AHEAD_M, self._zone_free(pose, math.copysign(max(abs(m), 0.1), m))))
        said = self._t("way_ok" if room >= abs(m) else "way_no", m=self._m(min(room, abs(m))), way=self._t(side))
        return report("ok", note=said, found=said, new=True)

    def _zone_free(self, pose, m: float) -> float:
        """How far along `m` (straight on, or back) before the body reaches a keep-out zone."""
        from . import zones as zone_ops  # noqa: PLC0415
        zones, d = self.ck.current_zones(), 0.0
        inside = zone_ops.containing(zones, pose[0], pose[1])
        while d < abs(m):
            s = math.copysign(d + 0.05, m)
            at = (pose[0] + s * math.cos(pose[2]), pose[1] + s * math.sin(pose[2]), pose[2])
            if any(zone_ops.clearance(z, at, self.ck.robot.body) <= 0 for z in zones if z.id not in inside):
                return d
            d += 0.05
        return math.inf

    # ---------- moving a little ----------
    def _straight(self, m: float, slow: bool, stopped) -> tuple[float, str]:
        """Drive `m` straight on (back when negative): (how far it went, why it ended early or "")."""
        teleop, way = self.ck.teleop, math.copysign(1.0, m)
        top = min(SLOW if slow else FAST, self.ck.robot.max_linear) * (0.5 if way < 0 and not slow else 1.0)
        begun: list[tuple[float, float, float]] = []

        def went(odom) -> float:
            if not begun or odom is None:
                return 0.0
            x0, y0, yaw = begun[0]
            return (odom["pose"][0] - x0) * math.cos(yaw) + (odom["pose"][1] - y0) * math.sin(yaw)

        def steer(now, odom):
            if not begun:
                begun.append(tuple(odom["pose"]))
            left = m - went(odom)
            if left * way <= 0.01:
                return 0.0, 0.0
            off = wrap(begun[0][2] - odom["pose"][2])
            # straightened only while nothing holds it up: held up, a turn asked for would be tried alone
            return way * max(0.03, min(top, 0.9 * abs(left))), max(-0.3, min(0.3, 1.5 * off)) if teleop.scale >= 1.0 else 0.0
        if not teleop.start_steer(steer):
            return 0.0, "robot_error"
        why, best, best_at = "", 0.0, time.monotonic()
        try:
            while True:
                time.sleep(0.05)
                _, odom = self.ck.robot.get("odom")
                d = went(odom) * way
                if d >= abs(m) - 0.012:
                    break
                if stopped():
                    why = "interrupted"
                    break
                on, result = teleop.steer_status()
                if not on:
                    why = {"steer_taken_over": "taken_over", "steer_robot_error": "robot_error"}.get(result or "", "cancelled")
                    break
                if d > best + 0.01:
                    best, best_at = d, time.monotonic()
                elif time.monotonic() - best_at > HELD_S:
                    why = "keep_out" if teleop.note is not None and teleop.note.code.startswith("zone") else "blocked"
                    break
        finally:
            teleop.stop_steer()
        time.sleep(0.4)  # it rolls out
        return went(self.ck.robot.get("odom")[1]), why

    def _moved(self, m: float, went: float, why: str) -> P.StepReport | None:
        """None when a leg went as asked, else the report of one that did not."""
        from .actions import report  # noqa: PLC0415
        if not why:
            return None
        if why in ("interrupted", "taken_over", "cancelled"):
            return report("stopped", why, f"stopped after {self._m(went)}")
        note = self._t("short", m=self._m(went), asked=self._m(m))
        return report("failed", why, note, found=note, new=True)

    def _told_door(self, r: P.StepReport, stopped, task: str) -> P.StepReport:
        """The report of a way that is shut, with a photo of what is ahead, and with the door named where a closed one is what
        shut it: a robot looks through the glass of one, and went on trying to get in (2026-12-29, three minutes at one, told
        as being in the room)."""
        try:
            with self._lit(P.AssistantStep(do="look"), stopped):
                got = self._frame("front")
            if got is None:
                return r
            r = r.model_copy(update={"photo": self._keep(task, *got, camera="front")})
            doc = {} if stopped() else json.loads(self.ck.assistant.models.ask("look", SHUT_BY.format(height=self._height()), SHUT_Q, [got[0]]))
        except Exception as e:  # noqa: BLE001  that it did not get there is what counts
            print(f"{time.strftime('%H:%M:%S')} assistant: not told what shut the way: {type(e).__name__}", flush=True)
            return r
        if doc.get("kind") != "door" or doc.get("floor") != "is crossed" or doc.get("sure") is not True:
            return r
        said = f"{r.note}{'; ' if self.lang() == 'en' else '，'}{self._t('door')}"
        return r.model_copy(update={"note": said, "found": f"{r.found or r.note}\n{SHUT_DOOR}", "new": True})

    def _height(self) -> int:
        cam = next((c for c in self.ck.robot.cameras if c.role == "front"), None)
        return round((cam.z if cam else 0.1) * 100)

    def _move(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        asked = step.meters or 0.0
        m = max(-BACK_M, min(LEG_M, asked))
        left = self.ck._on_dock()
        if left:
            if m < 0:
                return report("failed", "on_dock", "it cannot back off its dock")
            if (r := self._leave_dock(stopped)) is not None:
                return r
        pose = self._pose()
        if pose is not None:
            if (r := self._too_far(step, pose[0] + m * math.cos(pose[2]), pose[1] + m * math.sin(pose[2]))) is not None:
                return r
        went, why = self._straight(m, bool(step.slow), stopped)
        if (r := self._moved(m, went, why)) is not None:
            return self._told_door(r, stopped, task) if r.reason == "blocked" and m > 0 else r
        note = self._t("moved", m=self._m(went), way=self._t("forward" if m > 0 else "back"))
        less = f"{note}. It was asked for {asked} m: one step is {LEG_M} m forward or {BACK_M} m back at most, so give another." if m != asked else ""
        return report("ok", note=note + (" (it left its dock first)" if left and self.lang() == "en" else ""), found=less, new=bool(less))

    def _go_back(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        self.trail = [w for w in self.trail if time.time() - w[0] < TRAIL_S and w[1] == self.ck.map_id]
        if not self.trail:
            return report("failed", "not_moved", self._t("nowhere"))
        _, _, docked, (x, y, yaw) = self.trail[-1]
        if (r := self._too_far(step, x, y)) is not None:
            return r
        r = self._home(page, step, stopped, task) if docked else self._drive_to(x, y, yaw, self._t("returned"), stopped)
        if r is not None and r.result != "ok":
            return r
        self.trail = self.trail[:-1]
        return report("ok", note=self._t("returned"))

    def _drive_to(self, x: float, y: float, yaw: float, name: str, stopped) -> P.StepReport | None:
        """A route of the cockpit's to a point, then turned the way it should face; None when it got there."""
        from .actions import report  # noqa: PLC0415
        pose = self._pose()
        if pose is not None and math.dist(pose[:2], (x, y)) > 0.1:
            res = self.ck.go(x, y, Finish(kind="point", yaw=yaw), name[:60], reach=True)
            if not res.ok:
                return report("failed", res.detail or "route_failed", f"no way there: {(res.detail or 'refused').replace('_', ' ')}")
            r = self._wait_route(stopped, name)
            if r.result != "ok":
                return r
        pose = self._pose()
        return self._spin(wrap(yaw - pose[2]), stopped) if pose is not None else None

    # ---------- something in the picture ----------
    def _box(self, what: str, jpg: bytes, camera: str, person: bool) -> tuple[float, float, float, float] | None:
        """Where `what` is in the picture (x, y, w, h in pixels), or None: a person by the cockpit's own detector, anything
        else by the vision model. Raises when the model fails."""
        import io  # noqa: PLC0415

        from PIL import Image  # noqa: PLC0415
        if person:
            boxes = self._people(jpg, camera)
            if boxes:
                return max(boxes, key=lambda b: b[2] * b[3])
            if self.ck.people is not None:
                return None  # a detector that looked and saw nobody
        cam = next((c for c in self.ck.robot.cameras if c.id == camera), None)
        doc = json.loads(self.ck.assistant.models.ask("look", LOCATE.format(height=round((cam.z if cam else 0.1) * 100)),
                                                      f"Find: {what}", [jpg]))
        box = doc.get("box_2d")
        if doc.get("found") is not True or not isinstance(box, list) or len(box) != 4:
            return None
        y0, x0, y1, x1 = (max(0.0, min(1000.0, float(v))) / 1000 for v in box)
        w, h = Image.open(io.BytesIO(jpg)).size
        if x1 <= x0 or y1 <= y0:
            return None
        box = (x0 * w, y0 * h, (x1 - x0) * w, (y1 - y0) * h)
        return box

    def _seen(self, step: P.AssistantStep, camera: str = "front") -> tuple[float, float | None] | P.StepReport | None:
        """(its bearing from the robot's heading, how far it is from the robot's middle or None), None when it is not in the
        picture, or the report of a failure."""
        from .actions import report  # noqa: PLC0415
        got = self._frame(camera)
        if got is None:
            return report("failed", "no_camera", "the camera gave no picture")
        try:
            box = self._box(step.what or "person", got[0], camera, bool(step.person))
        except Exception as e:  # noqa: BLE001
            return report("failed", "no_answer", f"the vision model gave no answer ({type(e).__name__})")
        if box is None:
            return None
        robot = self.ck.robot
        x, y, w, h = box
        mid = sighting.bearing(robot, got[0], box, camera)
        a, b = (sighting.bearing(robot, got[0], (x + w * f, y, 0, h), camera) for f in (0.15, 0.85))
        return mid, self._distance(min(a, b), max(a, b))

    def _distance(self, low: float, high: float) -> float | None:
        """The nearest thing the lidar has between two bearings, from the robot's middle: two points at about the same
        distance, not one alone."""
        pts = self._points()
        if pts is None or not len(pts):
            return None
        middle, half = (low + high) / 2, max((high - low) / 2, math.radians(2.0))
        off = np.abs(np.angle(np.exp(1j * (np.arctan2(pts[:, 1], pts[:, 0]) - middle))))
        d = np.sort(np.hypot(pts[:, 0], pts[:, 1])[off <= half])
        d = d[d > 0.15]
        for k in range(len(d) - 1):
            if d[k + 1] - d[k] < 0.15:
                return float(d[k])
        return None

    def _name(self, step: P.AssistantStep) -> str:
        return step.what or self._t("person")

    def _where_is(self, what: str, bearing: float, dist: float | None) -> str:
        deg = round(math.degrees(bearing))
        where = self._t("straight") if abs(deg) < 6 else self._t("to_left" if deg > 0 else "to_right", deg=abs(deg))
        gap = None if dist is None else max(0.0, dist - self.ck.robot.body.x1)
        return self._t("at_dir", what=what, dir=where) if gap is None else self._t("at", what=what, dir=where, m=self._m(gap))

    def _locate(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        camera = step.camera or "front"
        with self._lit(step, stopped):
            got = self._seen(step, camera)
            name = self._keep(task, *f, camera=camera) if (f := self._frame(camera)) else None
        if isinstance(got, P.StepReport):
            return got
        if got is None:
            said = self._t("none", what=self._name(step))
            return report("unsure", "not_in_view", said, found=said, photo=name, new=True)
        said = self._where_is(self._name(step), *got)
        if camera == "front":
            self._saw(step, *got)
        return report("ok", note=said, found=said, photo=name, new=True)

    def _turn_to(self, step, stopped) -> tuple[float, float | None] | P.StepReport:
        """Turn until it is ahead, looking round for it when it is not in view: (bearing left over, how far), or why not."""
        from .actions import SETTLE_S, report  # noqa: PLC0415
        side, turned = 1, 0  # the other way round when something is too near to turn this way
        for k in range(TURNS):
            got = self._seen(step)
            if isinstance(got, P.StepReport):
                return got
            if got is not None:
                bearing, dist = got
                if (r := self._spin(bearing, stopped)) is not None:
                    return r
                if abs(math.degrees(bearing)) <= AGAIN_DEG:
                    return 0.0 if abs(bearing) >= math.radians(3) else bearing, dist
                time.sleep(SETTLE_S)
                again = self._seen(step)
                if isinstance(again, tuple):
                    return again if self._spin(again[0], stopped) is None else (again[0], again[1])
                return 0.0, dist
            r = self._spin(side * math.pi / 2, stopped)  # after the last look, back to how it stood
            if r is not None and r.reason == "blocked" and side == 1 and k + 1 < TURNS:
                side = -1
                r = self._spin(-(turned + 1) * math.pi / 2, stopped)
                turned = 0
            if r is not None:
                return r
            turned += 1
            time.sleep(SETTLE_S if k + 1 < TURNS else 0)
        said = self._t("none", what=self._name(step))
        return report("failed", "not_in_view", said, found=said, new=True)

    def _face(self, page, step, stopped, task):
        from .actions import SETTLE_S, report  # noqa: PLC0415
        if (r := self._leave_dock(stopped)) is not None:
            return r
        with self._lit(step, stopped):
            got = self._turn_to(step, stopped)
            if isinstance(got, P.StepReport):
                return got
            time.sleep(SETTLE_S)
            name = self._keep(task, *f) if (f := self._frame()) else None
        dist = got[1]
        self._saw(step, *got)
        what = self._name(step)
        note = self._t("faced", what=what) + (f"，{self._m(max(0.0, dist - self.ck.robot.body.x1))}" if dist and self.lang() == "zh-TW" else
                                              f", {self._m(max(0.0, dist - self.ck.robot.body.x1))}" if dist else "")
        return report("ok", note=note, found=note, photo=name, new=True)

    def _approach(self, page, step, stopped, task):
        """Up to something in legs, looking for it again before each: the lidar may have measured something beside it."""
        from .actions import SETTLE_S, report  # noqa: PLC0415
        if (r := self._leave_dock(stopped)) is not None:
            return r
        want, front = step.distance if step.distance is not None else NEAR_M, self.ck.robot.body.x1
        with self._lit(step, stopped):
            gap, name, left = None, None, False
            for k in range(LEGS + 1):
                got = self._turn_to(step, stopped)
                if isinstance(got, P.StepReport):
                    if k == 0 or got.result == "stopped":
                        return got
                    break  # so near that it is out of the picture
                gap = None if got[1] is None else got[1] - front
                leg = 0.4 if gap is None else min(LEG_M, gap - want)
                if (gap is not None and leg < 0.05) or k == LEGS:
                    break
                if (pose := self._pose()) is not None and (r := self._too_far(
                        step, pose[0] + leg * math.cos(pose[2]), pose[1] + leg * math.sin(pose[2]))) is not None:
                    leg = next((m for m in np.arange(leg, 0.15, -0.05) if self._too_far(
                        step, pose[0] + m * math.cos(pose[2]), pose[1] + m * math.sin(pose[2])) is None), None)
                    if leg is None and k == 0:
                        return r
                    left = True  # as near as it may go by itself
                    if leg is None:
                        break
                went, why = self._straight(leg, bool(step.slow) or (gap is not None and gap < 0.6), stopped)
                if why == "blocked" and gap is not None and gap - went < want + 0.25:
                    gap -= went
                    break  # as near as the safety stop lets it
                if (r := self._moved(leg, went, why)) is not None:
                    return r
                gap = None if gap is None else gap - went
                time.sleep(SETTLE_S)
            name = self._keep(task, *f) if (f := self._frame()) else None
        what = self._name(step)
        self._saw(step, 0.0, None if gap is None else gap + front)
        said = self._t("near", what=what, m=self._m(max(0.0, gap))) if gap is not None else self._t("faced", what=what)
        if left:
            said += self._t("no_nearer")
        return report("ok", note=said, found=said, photo=name, new=True)

    def _other_side(self, page, step, stopped, task):
        """Drive round to see something from another side, `degrees` round it, and face it."""
        from .actions import SETTLE_S, report  # noqa: PLC0415
        if (r := self._leave_dock(stopped)) is not None:
            return r
        with self._lit(step, stopped):
            got = self._turn_to(step, stopped)
        if isinstance(got, P.StepReport):
            return got
        pose = self._pose()
        if got[1] is None or pose is None:
            return report("failed", "not_in_view", self._t("at_dir", what=self._name(step), dir=self._t("straight")), new=True,
                          found="It sees it but cannot tell how far it is, so it cannot go round it.")
        tx, ty = pose[0] + got[1] * math.cos(pose[2] + got[0]), pose[1] + got[1] * math.sin(pose[2] + got[0])
        here, asked = math.atan2(pose[1] - ty, pose[0] - tx), step.degrees or 90.0
        far = None
        for deg in dict.fromkeys((asked, -asked, asked * 2 / 3, -asked * 2 / 3, asked / 2, -asked / 2)):
            for r_m in (max(got[1], 0.8), 1.2, 0.8):
                a = here + math.radians(deg)
                x, y = tx + r_m * math.cos(a), ty + r_m * math.sin(a)
                if self.ck._goal_in_zone(x, y) or self.ck.plan(x, y, reach=False) is None:
                    continue
                if (far := self._too_far(step, x, y)) is not None:
                    continue
                if (bad := self._drive_to(x, y, wrap(a + math.pi), self._name(step), stopped)) is not None:
                    return bad
                time.sleep(SETTLE_S)
                with self._lit(step, stopped):
                    if isinstance(got := self._seen(step), tuple) and self._spin(got[0], stopped) is None:  # its distance was a guess at first
                        time.sleep(SETTLE_S)
                    name = self._keep(task, *f) if (f := self._frame()) else None
                said = self._t("round", what=self._name(step))
                return report("ok", note=said, found=f"{said} ({round(deg)}°)", photo=name, new=True)
        return far or report("failed", "unreachable", "there is no way to another side of it")
