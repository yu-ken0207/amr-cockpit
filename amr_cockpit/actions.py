"""What the assistant may do, and doing it (docs/assistant.md, What it can do; What each step reports).

The list a model is given is made from the robot: the actions every robot with a map has, those its features allow
(docking, speech, a camera, lights, shelves; looking needs a vision model), and the adapter's own (`actions()`).
Each step runs through the cockpit as if a page had sent it, so keep-out zones, the safety stop and whoever drives
all hold, and comes back as one StepReport with a fixed reason code.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from . import privacy, records
from . import protocol as P

if TYPE_CHECKING:
    from .adapters.base import RobotAdapter
    from .server import Cockpit

DOCK = "home"  # the place id of the dock
GO_S = 900.0  # a move that has not ended in this long has failed
PATROL_S = 4 * 3600.0
SHELF_S = 900.0
POLL_S = 0.5
TURN_W = 0.6  # rad/s, as find turns
SETTLE_S = 0.8  # after a turn, before a picture: the camera catches up
FRAME_OLD_S = 1.5
LOOK_SYSTEM = """You look at a photo from a mobile robot's camera and answer a question about it.
The robot is indoors{where}. The camera is {height} cm above the floor and looks straight ahead, so tall things are
cut off and seen from below. Say only what the photo shows: do not guess what kind of place it is or who people are
(a customer, staff, a counter); say "a person", "a desk", "a partition".
Answer with JSON only: {{"answer": "<a short answer in {language}>", "sure": true or false}}.
"sure" is false when the photo does not show enough to tell (too dark, blocked, too far, the wrong side): say so
in "answer" and what would help. Never guess."""

# reason codes, and what the decision model is told about each group
# How each of look_around's four looks is labelled, in the language of the page.
AROUND = {"zh-TW": "左轉 {}°：", "ja": "左に {}°：", "en": "{}° to the left: "}

REASONS = {
    "blocked": "way", "unreachable": "way", "stuck": "way",
    "keep_out": "safety", "battery_low": "safety", "estop": "safety", "on_dock": "safety",
    "taken_over": "person", "cancelled": "person",
    "no_camera": "robot", "robot_error": "robot", "no_answer": "robot",
    "not_supported": "cannot", "no_channel": "cannot",
    "timeout": "time",
    "interrupted": "said",
}
ADVICE = {
    "way": ("something may be in the way and may move: put a wait of 20 to 30 s before trying the same place again, "
            "never try again at once; after two failures at the same place, tell the person and go on with the rest or end"),
    "safety": "never try the same way again",
    "person": "a person took over: the plan has ended",
    "robot": "try once more, then report",
    "cannot": "tell the person it cannot be done; do not make up another way",
    "time": "report; decide whether going on is worth it",
    "said": "the person said something while it ran: do what they said",
}
NOTE_REASON = {  # the cockpit's own note codes, as reasons
    "route_blocked": "blocked", "obstacle_stop": "blocked", "spin_blocked": "blocked", "follow_blocked": "blocked",
    "no_route": "unreachable", "place_missing": "unreachable", "unknown_place": "unreachable",
    "route_stuck": "stuck", "route_failed": "unreachable",  # a leg the robot would not take: no way it could plan
    "goal_in_zone": "keep_out", "nav_zone_stop": "keep_out", "zone_stop": "keep_out", "zone_inside": "keep_out",
    "goal_after_hours": "keep_out",
    "battery_low": "battery_low", "estop_active": "estop", "spin_estop": "estop", "on_dock": "on_dock",
    "not_owner": "taken_over", "someone_driving": "taken_over", "taken_over": "taken_over", "spin_cancelled": "cancelled",
    "cancelled": "cancelled",
    "no_frame": "no_camera", "no_camera": "no_camera",
    "not_supported": "not_supported",
    "route_timeout": "timeout",
}
RETRY = {"way", "robot", "time"}
READS = {"records", "status"}  # only read something: they run without Start and without the controls
HANDS_OFF = READS | {"ask", "notify", "wait"}  # need no controls: the robot does not do anything


@dataclass
class Action:
    do: str
    line: str  # for the model: what it does, with its JSON
    layer: str  # common, feature, robot
    big: bool = False  # adding one is a big change (it waits for Start again)


def catalog(r: RobotAdapter, can_look: bool, can_notify: bool = True) -> list[Action]:
    """The actions robot `r` is offered; looking needs a vision model (`can_look`), notifying a channel set up."""
    f = r.features
    out: list[Action] = []
    nav = "navigation" in f
    if nav:
        out.append(Action("goto", '{"do": "goto", "place": "<place id>"}: drive to a saved place (it leaves its dock '
                          "by itself first)", "common", big=True))
    out += [
        Action("wait", '{"do": "wait", "seconds": <1 to 600>}: wait where it is', "common"),
        Action("turn", '{"do": "turn", "degrees": <-360 to 360, positive to the left>} or {"do": "turn", "place": '
               '"<place id>"} to face a place: turn on the spot', "common"),
        Action("status", '{"do": "status"}: read where it is, its battery and what it is doing', "common"),
        Action("ask", '{"do": "ask", "question": "<to the person>", "options": ["<answer>", ...], "default": "<what '
               'it does if nobody answers>"}: ask whoever watches and wait for the answer (2 minutes at most)', "common"),
    ]
    if can_notify:
        out.append(Action("notify", '{"do": "notify", "text": "<message>"}: send a message to the notification channels, '
                          "with the latest photo", "common"))
    if r.cameras:
        out.append(Action("photo", '{"do": "photo"}: take a photo with the front camera and keep it', "feature"))
        if can_look:
            out += [
                Action("look", '{"do": "look", "question": "<about what the camera sees>"}: take a photo and answer '
                       "the question from it (open questions too); says when it cannot tell", "feature"),
                Action("look_around", '{"do": "look_around", "question": "<optional>"}: turn round on the spot, a '
                       "photo every 90 degrees, answering the question for each", "feature"),
            ]
    if "docking" in f:
        out.append(Action("home", '{"do": "home"}: go back to the dock and charge', "feature"))
    if "speech" in f:
        out.append(Action("speak", '{"do": "speak", "text": "<what to say>"}: say something out loud', "feature"))
    lights = [w for w in ("front", "back") if f"lights_{w}" in f]
    if lights:
        out.append(Action("lights", '{"do": "lights", "light": "' + '" or "'.join(lights) + '", "on": true or false}: '
                          "a light on or off", "feature"))
    if "shelves" in f and nav:
        out += [Action("move_shelf", '{"do": "move_shelf", "shelf": "<shelf id>", "place": "<place id>"}: carry a '
                       "shelf to a place and set it down there", "feature", big=True),
                Action("return_shelf", '{"do": "return_shelf", "shelf": "<shelf id>"}: take a shelf back home',
                       "feature")]
    if nav:
        out.append(Action("patrol", '{"do": "patrol", "route": "<route id>"}: run a saved patrol route from start to '
                          "end", "feature", big=True))
    out.append(Action("records", '{"do": "records", "about": "sentry|patrols|health|incidents|finds|deliveries", "span": '
                      '"last_night|today|yesterday|this_week|last_week|last_7_days|last_30_days"} (or "date": "YYYY-MM-DD" '
                      "for one day): read what the cockpit has on record (what the sentry saw, patrols and the stops "
                      "they missed, errors and battery, incidents...); the robot does not move", "common"))
    for a in robot_actions(r):
        out.append(Action("robot", f'{{"do": "robot", "action": "{a["name"]}", "args": {json.dumps(a.get("params", {}))}}}: '
                          f'{a["line"]}', "robot"))
    return out


def robot_actions(r: RobotAdapter) -> list[dict]:
    try:
        return list(r.actions())
    except Exception:  # noqa: BLE001  an adapter's own list must not break planning
        return []


def describe(r: RobotAdapter, name: str = "") -> str:
    """The robot, in a few lines for the model: what it is, how big, how fast, its cameras."""
    w, d = r.body.y1 - r.body.y0, r.body.x1 - r.body.x0
    cams = ", ".join(f"{c.role} camera {round(c.z * 100)} cm above the floor" for c in r.cameras) or "no camera"
    parts = [f"{name or r.name} ({r.kind}), {round(d * 100)} by {round(w * 100)} cm, at most "
             f"{r.max_linear:.1f} m/s; {cams}."]
    low = [c for c in r.cameras if c.z < 0.3]
    if low:
        parts.append("Its camera is close to the floor: it cannot see what is on a desk or a table, nor read things "
                     "hung on a wall up close.")
    if "speech" not in r.features:
        parts.append("It has no speaker.")
    return " ".join(parts)


def context(r: RobotAdapter, name: str, can_look: bool, places: list, routes: list, shelves: list, notes: dict,
            now: str, can_notify: bool = True) -> dict:
    """What the assistant's models are told about robot `r` (assistant.py)."""
    acts = catalog(r, can_look, can_notify)
    return {"robot": describe(r, name), "now": now, "time": datetime.now().strftime("%Y-%m-%d (%A) %H:%M"),
            "actions": [a.line for a in acts], "dos": [a.do for a in acts],
            "robot_actions": [a["name"] for a in robot_actions(r)],
            "places": [(p.id, p.name, notes.get(p.id, "")) for p in places if p.id != DOCK],
            "routes": [(rt.id, rt.name) for rt in routes],
            "shelves": [(sh.id, sh.name) for sh in shelves] if "shelves" in r.features else []}


def reason_of(code: str) -> str:
    return code if code in REASONS else NOTE_REASON.get(code, "robot_error" if code else "")


def report(result: str, reason: str = "", note: str = "", found: str = "", photo: str | None = None,
           new: bool = False, started: float = 0.0, robot: str = "") -> P.StepReport:
    reason = reason_of(reason) if result in ("failed", "stopped") else reason
    return P.StepReport(result=result, reason=reason, retry=REASONS.get(reason, "") in RETRY, note=note[:300],
                        found=found[:records.MAX_CHARS], photo=photo, new=new, robot=robot,
                        seconds=round(time.monotonic() - started, 1) if started else 0.0)


class Doer:
    """Does one step at a time as page `page`, for the assistant (assistant.py)."""

    def __init__(self, ck: Cockpit, photos: Path, lang: Callable[[], str]):
        self.ck, self.photos, self.lang = ck, photos, lang

    def __call__(self, page: str, step: P.AssistantStep, stopped: Callable[[], bool], task: str) -> P.StepReport:
        t0 = time.monotonic()
        ck = self.ck
        if step.do not in {a.do for a in catalog(ck.robot, ck.models.can_look(), ck.alerts.channels.ready())} | {"point"}:
            return report("failed", "not_supported", f"this robot cannot {step.do}", started=t0, robot=self.robot_now())
        if step.do not in HANDS_OFF and not ck.teleop.take(page):
            return report("stopped", "taken_over", "somebody else has the controls", started=t0)
        try:
            rep = getattr(self, f"_{step.do}")(page, step, stopped, task)
        except Exception as e:  # noqa: BLE001  one action's bug ends that step, not the cockpit
            rep = report("failed", "robot_error", f"{type(e).__name__}: {e}")
        if rep.result != "stopped" and stopped():
            rep = report("stopped", "interrupted", "stopped while it ran")
        return rep.model_copy(update={"seconds": round(time.monotonic() - t0, 1), "robot": self.robot_now()})

    # ---------- helpers ----------
    def robot_now(self) -> str:
        ck = self.ck
        _, status = ck.robot.get("status")
        _, pose = ck.robot.get("pose")
        bits = []
        if pose is not None:
            near = self.nearest(pose[0], pose[1])
            if near:
                bits.append(f"near {near}")
        if status is not None:
            if status.get("battery") is not None:
                bits.append(f"battery {status['battery']}%")
            bits.append({"charging": "on its dock, charging", "full": "on its dock, charged"}.get(status["power"], "off its dock"))
            if status.get("shelf"):
                bits.append(f"carrying shelf {status['shelf']}")
        if (busy := ck.busy_with()) is not None:
            bits.append(busy.replace("_", " "))
        return ", ".join(bits)

    def _where(self) -> str:
        """For the vision model: the saved place the robot is near, with its line from Settings › Places."""
        _, pose = self.ck.robot.get("pose")
        near = self.nearest(pose[0], pose[1]) if pose is not None else ""
        if not near:
            return ""
        best = min(self.ck.places, key=lambda p: math.hypot(p.x - pose[0], p.y - pose[1]))
        note = self.ck.place_notes.all().get(best.id, "")
        return f", near the place called {near}" + (f" ({note})" if note else "")

    def nearest(self, x: float, y: float) -> str:
        best = min(self.ck.places, key=lambda p: math.hypot(p.x - x, p.y - y), default=None)
        if best is None:
            return ""
        dist = math.hypot(best.x - x, best.y - y)
        return best.name if dist < 1.5 else f"{best.name} ({dist:.0f} m away)"

    def _failed(self, res: P.ResultMsg | None) -> str:
        if res is None or res.ok:
            return ""
        e = res.error
        return (e.note.code if e and e.note else "") or (e.detail if e else "") or "robot_error"

    def _wait_route(self, stopped, note: str) -> P.StepReport:
        ck = self.ck
        if ck.own_home == ck.route.run_id:  # the robot's own way home: no route to watch
            ok = ck._route_end(GO_S)[0] == "arrived"
            return report("ok", note=note) if ok else report("failed", "robot_error", "did not reach the dock")
        run, end = ck.route.run_id, time.monotonic() + GO_S
        while True:
            outcome, why = ck.route.wait(run, POLL_S)
            if outcome == "arrived":
                return report("ok", note=note)
            if outcome != "running":
                code = outcome if outcome == "cancelled" else (why.code if why else "route_failed")
                if code == "cancelled" and stopped():
                    return report("stopped", "interrupted", "stopped on the way")
                return report("stopped" if reason_of(code) in ("taken_over", "cancelled") else "failed", code,
                              f"{note}: {code.replace('_', ' ')}")
            if stopped():
                ck.route.cancel()
                return report("stopped", "interrupted", "stopped on the way")
            if time.monotonic() > end:
                ck.route.cancel()
                return report("failed", "timeout", f"{note}: took too long")

    def _leave_dock(self, stopped) -> P.StepReport | None:
        ck = self.ck
        if not ck._on_dock():
            return None
        ck.teleop.depart(None)
        if not wait_while(ck._on_dock, stopped, 30.0):
            return report("stopped", "interrupted") if stopped() else report("failed", "robot_error", "could not leave the dock")
        time.sleep(2.0)  # it has left the dock: let it settle before it is sent on
        return None

    def _frame(self) -> tuple[bytes, tuple] | None:
        t, jpg = self.ck.robot.get("front")
        _, pose = self.ck.robot.get("pose")
        if jpg is None or time.time() - t > FRAME_OLD_S:
            return None
        return jpg, tuple(pose) if pose is not None else ()

    def _keep(self, task: str, jpg: bytes) -> str:
        """Keep a photo for the drawer, people masked as patrol photos are."""
        d = self.photos / task
        d.mkdir(parents=True, exist_ok=True)
        name = f"{len(list(d.glob('*.jpg'))) + 1:02d}.jpg"
        boxes = self._people(jpg)
        (d / name).write_bytes(privacy.mask(jpg, boxes) if boxes else jpg)
        return name

    def _people(self, jpg: bytes) -> list:
        """People to mask, as in patrol photos: those the robot saw, and always those the cockpit's own detector finds
        in this frame and in each tile of it. On 2026-12-22 the robot saw only the person near it, and one seated in
        a cubicle further off was kept unmasked; the tiles find people a few dozen pixels tall (50 ms a photo)."""
        _, det = self.ck.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == "front"]
        if self.ck.people is not None:
            try:
                boxes += list(self.ck.people(jpg, True))
            except Exception:  # noqa: BLE001  the robot's own boxes still apply
                pass
        return boxes

    def _spin(self, angle: float, stopped) -> P.StepReport | None:
        """Turn by `angle` (rad, positive left); None when it went."""
        ck = self.ck
        if abs(angle) < math.radians(3):
            return None
        if ck._on_dock():
            return report("failed", "on_dock", "it cannot turn on its dock; leave it first")
        if not ck.teleop.start_spin(math.copysign(TURN_W, angle), abs(angle)):
            return report("failed", "robot_error", "the turn was refused")
        while ck.teleop.spin_status()[0]:
            if stopped():
                ck.teleop.stop_spin()
                return report("stopped", "interrupted")
            time.sleep(0.05)
        result = ck.teleop.spin_status()[2]
        if result and result != "spin_done":
            return report("stopped" if result == "spin_cancelled" else "failed", result, result.replace("_", " "))
        return None

    def _look_at(self, task: str, question: str) -> P.StepReport:
        got = self._frame()
        if got is None:
            return report("failed", "no_camera", "the camera gave no picture")
        jpg, _ = got
        name = self._keep(task, jpg)
        cam = next((c for c in self.ck.robot.cameras if c.role == "front"), None)
        from .assistant import LANGUAGES  # noqa: PLC0415
        system = LOOK_SYSTEM.format(height=round((cam.z if cam else 0.1) * 100), language=LANGUAGES.get(self.lang(), "English"),
                                    where=self._where())
        try:
            doc = json.loads(self.ck.assistant.models.ask("look", system, question, [jpg]))
            answer, sure = str(doc.get("answer", "")).strip(), doc.get("sure", True) is not False
        except Exception as e:  # noqa: BLE001
            return report("failed", "no_answer", f"the vision model gave no answer ({type(e).__name__})", photo=name)
        if not answer:
            return report("failed", "no_answer", "the vision model gave no answer", photo=name)
        return report("ok" if sure else "unsure", note=answer, found=f"{question} {answer}", photo=name, new=True)

    # ---------- the actions ----------
    def _goto(self, page, step, stopped, task):
        if (r := self._leave_dock(stopped)) is not None:
            return r
        if why := self._failed(self.ck.handle(page, P.GotoMsg(t="goto", id=step.place or ""))):
            return report("failed", why, f"could not set off for {step.name or step.place}: {why.replace('_', ' ')}")
        return self._wait_route(stopped, f"went to {step.name or step.place}")

    def _point(self, page, step, stopped, task):
        if (r := self._leave_dock(stopped)) is not None:
            return r
        msg = P.GotoPoseMsg(t="goto_pose", x=step.x or 0.0, y=step.y or 0.0, yaw=step.yaw, name=step.name)
        if why := self._failed(self.ck.handle(page, msg)):
            return report("failed", why, f"could not set off: {why.replace('_', ' ')}")
        return self._wait_route(stopped, f"went to {step.name or 'the point'}")

    def _home(self, page, step, stopped, task):
        if self.ck._on_dock():
            return report("ok", note="already on its dock")
        if why := self._failed(self.ck.handle(page, P.HomeMsg(t="home"))):
            return report("failed", why, f"could not set off home: {why.replace('_', ' ')}")
        return self._wait_route(stopped, "went back to the dock")

    def _wait(self, page, step, stopped, task):
        wait_while(lambda: True, stopped, step.seconds or 5.0)
        return report("ok", note=f"waited {round(step.seconds or 5)} s")

    def _turn(self, page, step, stopped, task):
        _, pose = self.ck.robot.get("pose")
        if step.place:
            p = next((p for p in self.ck.places if p.id == step.place), None)
            if p is None or pose is None:
                return report("failed", "unreachable", f"no place {step.place}")
            angle = wrap(math.atan2(p.y - pose[1], p.x - pose[0]) - pose[2])
            what = f"turned to face {p.name}"
        else:
            angle = math.radians(step.degrees or 0.0)
            what = f"turned {abs(round(step.degrees or 0))}° {'left' if angle > 0 else 'right'}"
        return self._spin(angle, stopped) or report("ok", note=what)

    def _status(self, page, step, stopped, task):
        now = self.robot_now()
        return report("ok", note=now, found=now, new=True)

    def _records(self, page, step, stopped, task):
        return report("ok", note="read the records", found=records.read(self.ck, step, self.lang()), new=True)

    def _ask(self, page, step, stopped, task):
        answer = self.ck.assistant.ask_person(step, stopped)  # waits, with the drawer showing the question
        if answer is None:
            return report("stopped", "interrupted")
        choice, by, timed_out = answer
        if timed_out:
            return report("ok", note=f"nobody answered: {step.default}", found=f"Nobody answered in time; do what you "
                          f"said you would: {step.default}", new=True)
        return report("ok", note=f"{by or 'somebody'} answered: {choice}", found=f"The person answered: {choice}", new=True)

    def _notify(self, page, step, stopped, task):
        ck = self.ck
        if not ck.alerts.channels.ready():
            return report("failed", "no_channel", "no notification channel is set up")
        d = self.photos / task
        last = sorted(d.glob("*.jpg"))[-1] if task and d.exists() and any(d.glob("*.jpg")) else None
        ck.alerts.channels.post(False, {"title": (step.text or "")[:250]}, last.read_bytes() if last else None)
        return report("ok", note="message sent")

    def _photo(self, page, step, stopped, task):
        if why := self._failed(self.ck.handle(page, P.PhotoMsg(t="photo"))):
            return report("failed", "no_camera", "the camera gave no photo")
        got = self._frame()
        name = self._keep(task, got[0]) if got else None
        return report("ok", note="took a photo", photo=name)

    def _look(self, page, step, stopped, task):
        return self._look_at(task, step.question or "What do you see?")

    def _look_around(self, page, step, stopped, task):
        lines, photo, sure = [], None, False
        turned = AROUND.get(self.lang(), AROUND["en"])
        for k in range(4):
            if k and (r := self._spin(math.pi / 2, stopped)) is not None:
                return r
            time.sleep(SETTLE_S)
            r = self._look_at(task, step.question or "What do you see?")
            if r.result == "failed":
                return r
            if r.result == "ok" and not sure:  # the photo that answers it is the one shown
                sure, photo = True, r.photo
            photo = photo or r.photo
            lines.append(turned.format(k * 90) + r.note)
        return report("ok" if sure else "unsure", note="looked around", found="\n".join(lines), photo=photo, new=True)

    def _speak(self, page, step, stopped, task):
        if why := self._failed(self.ck.handle(page, P.SpeakMsg(t="speak", text=(step.text or "")[:200]))):
            return report("failed", why, f"could not speak: {why.replace('_', ' ')}")
        wait_while(lambda: True, stopped, min(12.0, 1.0 + len(step.text or "") / 6))  # while it says it
        return report("ok", note=f"said: {step.text}")

    def _lights(self, page, step, stopped, task):
        msg = P.LightsMsg(t="lights", which=step.light or "front", intensity=255 if step.on is not False else 0)
        if why := self._failed(self.ck.handle(page, msg)):
            return report("failed", why, f"the light did not change: {why.replace('_', ' ')}")
        return report("ok", note=f"{step.light or 'front'} light {'on' if step.on is not False else 'off'}")

    def _move_shelf(self, page, step, stopped, task):
        return self._shelf(page, P.MoveShelfMsg(t="move_shelf", shelf=step.shelf or "", location=step.place or ""),
                           stopped, f"carried {step.shelf} to {step.name or step.place}")

    def _return_shelf(self, page, step, stopped, task):
        return self._shelf(page, P.ReturnShelfMsg(t="return_shelf", shelf=step.shelf or ""), stopped,
                           f"took {step.shelf} back home")

    def _shelf(self, page, msg, stopped, note):
        ck = self.ck
        if why := self._failed(ck.handle(page, msg)):
            return report("failed", why, f"{note.split(' ')[0]} failed: {why.replace('_', ' ')}")

        def moving() -> bool:
            _, status = ck.robot.get("status")
            return ck.shelf_mover.shelf is not None or bool(status and status["command"])
        time.sleep(1.0)
        if not wait_while(moving, stopped, SHELF_S):
            return report("stopped", "interrupted") if stopped() else report("failed", "timeout", f"{note}: took too long")
        return report("ok", note=note)

    def _patrol(self, page, step, stopped, task):
        ck = self.ck
        if why := self._failed(ck.handle(page, P.PatrolStartMsg(t="patrol_start", route=step.route or ""))):
            return report("failed", why, f"the route did not start: {why.replace('_', ' ')}")
        wait_while(lambda: ck.patrol.live is not None, stopped, PATROL_S)
        if stopped():
            return report("stopped", "interrupted")
        return report("ok", note=f"ran {step.name or step.route}", found=f"The patrol {step.name or step.route} ended; "
                      "its records are in Patrol history.", new=False)

    def _robot(self, page, step, stopped, task):
        names = {a["name"] for a in robot_actions(self.ck.robot)}
        if step.action not in names:
            return report("failed", "not_supported", f"this robot has no action {step.action}")
        res = self.ck.robot.do_action(step.action, step.args)
        return report("ok", note=f"did {step.action}") if res.ok else report("failed", res.detail or "robot_error",
                                                                              res.detail or f"{step.action} failed")


def wrap(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


def wait_while(cond: Callable[[], bool], stopped: Callable[[], bool], timeout: float) -> bool:
    """Wait while `cond()` holds; False when it still held after `timeout`, or someone stopped it."""
    end = time.monotonic() + timeout
    while cond():
        if stopped() or time.monotonic() > end:
            return False
        time.sleep(POLL_S)
    return True


PHOTO_NAME = re.compile(r"\d{2}\.jpg")  # the photos a task keeps
