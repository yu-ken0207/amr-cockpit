"""The lookout (docs/assistant.md, What it keeps an eye on): while the assistant runs a task and the robot is off its
dock, somebody lying on the floor and smoke or flames are noticed, whatever the task is about.

It asks what the sentry asks (sentry.py) about the front camera's picture, in turn: smoke, and somebody down, of the two parts
of the floor band in one picture (as sure as one after the other, and twice as often). It does so beside the task, one question at a time, and gives way to the
assistant's own questions. It watches only: a yes makes `wanted` true, which cuts the step short that is driving, and
the assistant's loop then calls `see_to`, so that the robot is only ever driven from one place.

`see_to`: a second look, standing still. Smoke: from where it is. Somebody lying: of the same part of the picture, then of
the whole picture from GUARD_M away. A no: the task goes on, and it is not asked again from about there; a second no about
the same spot, seen from elsewhere, counts as cannot tell. A yes: told at
once with the photo (an incident), and the task waits, the robot facing it, until a person has it go on or sends it to its
dock, or nobody has for GUARD_S. Cannot tell: told as perhaps, without the mention; for somebody lying the task waits the
same way, but only for MAYBE_S, and goes on when nobody answers; for smoke it goes on.

Not on the dock, where the front camera would keep the lidar turning; nor while a patrol, the sentry or a guard has the
robot, which watch for themselves; nor with nothing to answer the questions.
"""
from __future__ import annotations

import io
import math
import re
import threading
import time
import traceback
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PIL import Image

from . import addressed, holding, privacy, sighting
from . import protocol as P
from .asks import WithLooker
from .geometry import wrap
from .sentry import (AGAIN_S, ASK_TIMEOUT_S, DOWN_BAND, DOWN_PART, DOWN_Q, FRESH_S, GUARD_M, GUARD_S, KNOWN_S, PERSON_M, SETTLE_S, SMOKE_KNOWN_M,
                     SMOKE_KNOWN_TURN, SMOKE_Q, floor_halves, too_dark)

if TYPE_CHECKING:
    from .actions import Doer
    from .server import Cockpit

TICK_S = 0.25
PAUSE_S = 0.5  # between a question's answer and the next one
STILL_S = 5.0  # the same view again: asked about it this often
YIELD_S = 10.0  # it gives way to the assistant's own questions, but not for longer than this
NO_DOWN_M = 1.0  # somebody lying: after a no, not asked again from within this of there, looking that way
LYING_M = 1.0  # somebody lying reaches this far from their middle
NEARER_M, LEGS = 2.0, 3  # it goes this much nearer to somebody lying at a time, and looks where they are again
MAYBE_S = 120.0  # somebody lying perhaps: the task waits this long for a person, then goes on
GAP_PX = 8  # black, between the two parts of the floor band
LATE_M = 1.0  # the answer took so long that the robot is this far from where the picture was taken
MOVED_M, TURNED = 0.3, math.radians(10)  # it went aside further than this: back before the task goes on
# A yes cuts these steps short, and they are done again after it. The others are over in a moment, and doing them twice
# would show (saying something, a message, a move of so many centimetres): what was seen is seen to after them.
CUTS = {"goto", "point", "home", "go_back", "goto_thing", "explore", "approach", "other_side", "find", "guide", "deliver", "follow",
        "move_shelf", "return_shelf", "wait", "ask", "watch"}
FROM_ANYWHERE = {"goto", "point", "home", "go_back", "find", "deliver", "move_shelf", "return_shelf"}  # of those, the ones begun again from where it stands
LIES = "somebody lying on the floor"  # as the model that finds things in a picture is asked for them
GO_HOME = re.compile(r"\s*(回去|回家|回充電座|回去充電|go home|(go )?back to (the|your) dock|戻って|充電ドックに戻って)[\s。.!！~～]*", re.I)

SAY = {
    "en": {"person_down": "Somebody is lying on the floor, {where}. The robot has stopped.",
           "smoke": "There is smoke or a fire, {where}. The robot has stopped.",
           "told": "A notification has been sent.", "untold": "No notification was sent: no channel is set up.",
           "waits": "The task is on hold. Choose “Go on with the task” or “Back to the dock”; after {minutes} minutes without an answer it goes back.",
           "maybe_person_down": "Somebody may be lying on the floor, {where}; it could not tell from nearer.",
           "maybe_smoke": "There may be smoke, {where}; it could not tell.", "fixed": "Somebody marked a fixed thing here.",
           "maybe_waits": "The task is on hold. Choose “Go on with the task” or “Back to the dock”; after {minutes} minutes without an answer it goes on.",
           "maybe_nobody": "Nobody answered for {minutes} minutes. The task goes on.",
           "on": "The task goes on.", "again": "Smoke or a fire again, {where}, perhaps the same.",
           "home": "The task has ended and the robot goes back to its dock.",
           "nobody": "Nobody answered for {minutes} minutes. The task was not finished, and the robot goes back to its dock.",
           "left": "{done} of {of} steps were done, the rest were not.",
           "held": "The task is on hold. Choose “Go on with the task” or “Back to the dock” first."},
    "zh-TW": {"person_down": "看到有人倒在地上，位置：{where}。機器人已停下。", "smoke": "看到煙霧或火光，位置：{where}。機器人已停下。",
              "told": "已發出通知。", "untold": "尚未設定通知管道，沒有發出通知。",
              "waits": "任務暫停中，請選擇「繼續任務」或「回充電座」。{minutes} 分鐘內無人處理，會自動回充電座。",
              "maybe_person_down": "疑似有人倒地，位置：{where}。靠近查看後仍無法確定。",
              "maybe_smoke": "疑似有煙霧或火光，位置：{where}。停下查看後仍無法確定。", "fixed": "此處已標示為固定物品。",
              "maybe_waits": "任務暫停中，請選擇「繼續任務」或「回充電座」。{minutes} 分鐘內無人回應，會繼續任務。",
              "maybe_nobody": "{minutes} 分鐘內無人回應，任務繼續。",
              "on": "任務繼續。", "again": "再次看到煙霧或火光，位置：{where}，可能是同一處。",
              "home": "任務已結束，機器人回充電座。", "nobody": "{minutes} 分鐘內無人處理，任務未完成，機器人回充電座。",
              "left": "已完成 {done}/{of} 步，其餘未執行。", "held": "任務暫停中，請先選擇「繼續任務」或「回充電座」。"},
    "ja": {"person_down": "人が床に倒れています。場所：{where}。ロボットは停止しました。", "smoke": "煙か炎が見えます。場所：{where}。ロボットは停止しました。",
           "told": "通知を送りました。", "untold": "通知先が設定されていないため、通知は送っていません。",
           "waits": "作業は中断しています。「作業を続ける」か「充電ドックへ」を選んでください。{minutes} 分間返事がなければ自動で戻ります。",
           "maybe_person_down": "人が倒れているかもしれません。場所：{where}。近くで見ても判断できませんでした。",
           "maybe_smoke": "煙か炎かもしれません。場所：{where}。止まって見ても判断できませんでした。", "fixed": "ここは固定物として登録されています。",
           "maybe_waits": "作業は中断しています。「作業を続ける」か「充電ドックへ」を選んでください。{minutes} 分間返事がなければ作業を続けます。",
           "maybe_nobody": "{minutes} 分間返事がなかったため、作業を続けます。",
           "on": "作業を続けます。", "again": "また煙か炎が見えます。場所：{where}。同じものかもしれません。",
           "home": "作業を終了し、充電ドックに戻ります。", "nobody": "{minutes} 分間返事がなかったため、作業を終えずに充電ドックに戻ります。",
           "left": "{of} 手順のうち {done} まで完了し、残りは行っていません。", "held": "作業は中断しています。先に「作業を続ける」か「充電ドックへ」を選んでください。"},
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} lookout: {msg}", flush=True)


@dataclass
class Seen:
    """What a first yes was about."""
    kind: str  # person_down, smoke
    jpg: bytes
    pose: tuple[float, float, float]
    sides: tuple[int, ...] = (0,)  # person_down: the parts of the floor band asked about, 0 left, 1 right
    note: str = ""


@dataclass
class Place:
    """Something told about, or found not to be there: seen from (x, y) looking `way`, or lying there (no way)."""
    kind: str
    x: float
    y: float
    way: float | None
    at: float
    side: int = 0


class Lookout:
    cuts = CUTS

    def __init__(self, ck: Cockpit, doer: Doer):
        self.ck, self.doer = ck, doer
        self.asks = WithLooker(ck.asks, lambda: ck.models, lambda: ck.assistant.lang, job="watch")
        self.lock = threading.Lock()
        self.seen: Seen | None = None
        self.answer: tuple[str, str] | None = None  # while on hold: (continue or home, who)
        self.answered = threading.Event()
        self.over = threading.Event()  # the task is
        self.doubted: list[Seen] = []  # somebody lying: a first yes in this task that was none on the second look
        self.waits = False  # somebody said to wait while it was on hold for a perhaps: it stays where it is
        self.known: list[Place] = []  # told about within KNOWN_S
        self.nothing: list[Place] = []  # a first yes that was none
        self.again_at = 0.0  # when smoke seen again was last told
        self.maybe_at: dict[str, float] = {}  # and what it could not tell, by kind
        self.asked: dict[int, tuple[float, float, float]] = {}  # question -> where the robot was when it was last asked
        self.asked_at = 0.0

    # ---------- for the assistant ----------
    def begin(self) -> None:
        """A task runs from now on."""
        self.over = threading.Event()
        self.seen, self.answer, self.asked, self.doubted = None, None, {}, []
        threading.Thread(target=self._watch, args=(self.over,), daemon=True, name="lookout").start()

    def end(self) -> None:
        self.over.set()

    @property
    def wanted(self) -> bool:
        """Something was seen, and waits to be seen to."""
        return self.seen is not None

    @property
    def told_on(self) -> bool:
        """Somebody had the task go on from what was seen last."""
        return self.answer is not None and self.answer[0] == "continue"

    def see_to(self, page: str, cut: P.AssistantStep | None) -> str:
        """Look again, tell, and wait for somebody: "on" (the task goes on), "home" (a person said so) or "nobody" (none
        answered). Also "on" when the task was stopped meanwhile. `cut`: the step cut short for it, which is done again."""
        a, s = self.ck.assistant, self.seen
        assert s is not None
        self.answer, self.waits = None, False
        stood = self._pose()
        self.ck._halt()
        _log(f"{s.kind} seen: looking again")
        try:
            how = self._docked(s) if self.ck._on_dock() else self._smoke(s) if s.kind == "smoke" else self._down(s, page)
            if how != "on":
                self.over.set()  # the task is: it only goes home now
            elif not a.stopping and not self.waits:
                self._back(page, stood, cut)
            return how
        finally:
            a._set(hold=None)
            self.asked = {}
            self.seen = None

    def decide(self, then: str, by: str) -> bool:
        """A person's choice while the task is on hold: "continue" or "home". False when it is not."""
        a = self.ck.assistant.live
        if a is None or a.hold is None:
            return False
        self.ck.incidents.robot_told("assistant", a.task, a.hold.target, by, then)
        self._answered(then, by)
        return True

    # ---------- watching ----------
    def _may(self) -> bool:
        """Off its dock (known, not guessed), the task its only user, and something to answer the questions."""
        ck = self.ck
        _, status = ck.robot.get("status")
        return (ck.assistant.limits.lookout and status is not None and not ck._on_dock() and ck.patrol.live is None and ck.guard.live is None
                and not ck.sentry.out() and not ck.sentry.guarding() and self.asks.answerable)

    def _watch(self, over: threading.Event) -> None:
        store, streaming, turn = self.ck.robot.store, False, 0
        try:
            while not over.wait(TICK_S) and not self.ck.closed.is_set():
                try:
                    if (may := self._may()) != streaming:  # watched only while it may: on the dock the lidar would turn for it
                        store.watch("page", +1 if may else -1)
                        streaming = may
                    if may and self.seen is None and self._free():
                        turn = self._ask_next(turn, over)
                except Exception:  # noqa: BLE001  the watch must go on
                    _log("watch failed:\n" + traceback.format_exc())
        finally:
            if streaming:
                store.watch("page", -1)

    def _free(self) -> bool:
        """It may ask now: not turning (a blur), a moment after the last, nor while a model is busy with the assistant's own
        question, which the robot mostly stands still for."""
        since = time.monotonic() - self.asked_at
        return since >= PAUSE_S and not self.ck.teleop.spin_status()[0] and (not self.ck.models.asking or since >= YIELD_S)

    def _ask_next(self, turn: int, over: threading.Event) -> int:
        """The next question (0 smoke, 1 somebody down) whose view is a new one; which comes after it."""
        t, jpg = self.ck.robot.get("front")
        pose = self._pose()
        if jpg is None or pose is None or time.time() - t > FRESH_S:
            return turn
        still = time.monotonic() - self.asked_at < STILL_S
        for k in (turn, 1 - turn):
            if still and (was := self.asked.get(k)) is not None and not _moved(was, pose):
                continue
            kind = "person_down" if k else "smoke"
            sides = tuple(side for side in ((0, 1) if k else (0,)) if not self._seen_to(kind, pose, side))
            if not sides or (k and too_dark(jpg)):
                continue
            self.asked[k] = pose
            said, note = self._ask(DOWN_Q, _floor(jpg, sides), pose) if k else self._ask(SMOKE_Q, jpg, pose)
            self.asked_at = time.monotonic()
            if said == "yes" and not over.is_set():
                self._spotted(Seen(kind, jpg, pose, sides, note))
            return 1 - k
        return turn

    def _spotted(self, s: Seen) -> None:
        """A first yes. Smoke once somebody had the task go on from some: maybe the same, as how far off smoke is cannot be
        measured. Told briefly after a second yes, at most every AGAIN_S, and the robot goes on (as the sentry)."""
        now = time.time()
        if s.kind != "smoke" or not any(p.kind == "smoke" and now - p.at <= KNOWN_S for p in self.known):
            self.seen = s
            return
        if now - self.again_at < AGAIN_S:
            return
        t, jpg = self.ck.robot.get("front")
        pose = self._pose()
        if jpg is None or pose is None or self._ask(SMOKE_Q, jpg, pose)[0] != "yes":
            return
        self.again_at = now
        self._keep_place("smoke", pose)
        self._tell("smoke", jpg, pose, None, s.note, again=True)

    def _ask(self, question: dict, jpg: bytes, pose) -> tuple[str | None, str]:
        """(yes, no, unsure, or None with no answer; a few words)."""
        a = self.ck.assistant
        got = self.asks.ask("sentry", question.get(a.lang, question["en"]), jpg, "front", pose, {"task": a.live.task if a.live else ""}, ASK_TIMEOUT_S)
        return (got.answer, got.note) if got is not None and got.answer in ("yes", "no", "unsure") else (None, "")

    # ---------- a second look ----------
    def _docked(self, s: Seen) -> str:
        """It got onto its dock with the last of its way: it looks no more."""
        self._keep_place(s.kind, s.pose)
        return self._maybe(s.kind, s.jpg, s.pose, None, s.note)

    def _smoke(self, s: Seen) -> str:
        late = _moved(s.pose, self._pose() or s.pose, LATE_M, math.inf)  # it may be out of view from here
        self._turn(wrap(s.pose[2] - (self._pose() or s.pose)[2]))  # it may have turned on before it stopped
        jpg, pose = self._picture()
        said, note = self._ask(SMOKE_Q, jpg, pose) if jpg is not None else (None, "")
        if said == "no" and not late:
            return self._none(s, pose)
        pose = pose or s.pose
        self._keep_place("smoke", pose)
        if said != "yes":
            return self._maybe("smoke", jpg or s.jpg, pose, None, s.note)
        return self._hold("smoke", jpg, pose, None, note or s.note)

    def _down(self, s: Seen, page: str) -> str:
        """Of the same part of a still picture first (on the move they are blurred; a
        no: once more, facing it), then of the whole picture from GUARD_M: the sentry has taken shoes and bags by a wall for
        somebody in a part of one, and not in the whole. Not in the whole, and still in its middle enlarged: cannot tell. By the
        robot's own light where it is dark: a picture too dark to tell from was told as perhaps (2026-12-29, of an empty floor by the dock)."""
        if _moved(s.pose, self._pose() or s.pose, LATE_M, math.inf) and self._mine(page) and not self._loaded():
            self._drive(*s.pose)
        self._turn(wrap(s.pose[2] - (self._pose() or s.pose)[2]))
        jpg, pose = self._picture(lit=True)
        if jpg is not None:
            for side in s.sides:
                part, box = floor_halves(jpg)[side]
                if (got := self._ask(DOWN_Q, part, pose))[0] != "no":
                    break
            said, note = got
            if said == "no" and not self._loaded() and (there := self._where(s.jpg)) is not None:  # where they were in the first
                self._turn(wrap(s.pose[2] + there[0] - (self._pose() or s.pose)[2]))
                box, (jpg, at) = None, self._picture(lit=True)
                said, note = self._ask(DOWN_Q, floor_middle(jpg), at) if jpg is not None else (None, "")
            if said == "no":
                return self._none(s, pose)
            s.note = note or s.note
        else:
            box, pose = None, s.pose
        x, y = self._near(page, box, pose)
        if self.ck.assistant.stopping:
            return "on"
        jpg, pose = self._picture(lit=True)
        said, note = self._ask(DOWN_Q, jpg, pose) if jpg is not None and not too_dark(jpg) else (None, "")
        if said == "no" and self._ask(DOWN_Q, floor_middle(jpg), pose)[0] in ("yes", "unsure"):
            said = "unsure"  # small, or half behind something: seen only enlarged, so told as perhaps
        if said == "no":
            return self._none(s, s.pose)
        pose = pose or s.pose
        self._keep_place("person_down", (x, y, 0.0), lying=True)
        fixed = said == "yes" and self.ck.sentry_store.marked(self.ck.map_id, (x, y), time.time())
        if said != "yes" or fixed:
            return self._maybe("person_down", jpg or s.jpg, pose, (x, y), note or s.note, fixed)
        return self._hold("person_down", jpg, pose, (x, y), note or s.note)

    def _near(self, page: str, part, pose) -> tuple[float, float]:
        """To GUARD_M from somebody lying, facing them, and where they are. Where: the model that looks finds them in the
        picture, and the lidar how far off (the nearest thing that way). When either cannot, it only turns to face them."""
        jpg, at = self._picture(lit=True)
        b = sighting.bearing(self.ck.robot, jpg, part) if jpg is not None and part is not None else 0.0
        for leg in range(LEGS + 1):
            pose = at or pose
            b, d = (jpg is not None and self._where(jpg)) or (b, None)
            x, y = pose[0] + (d or GUARD_M) * math.cos(pose[2] + b), pose[1] + (d or GUARD_M) * math.sin(pose[2] + b)
            far = 0.0 if d is None else d - GUARD_M
            if far <= MOVED_M or leg == LEGS or not self._mine(page) or self._loaded():
                break
            m = min(far, NEARER_M)
            if self._drive(pose[0] + m * math.cos(pose[2] + b), pose[1] + m * math.sin(pose[2] + b), pose[2] + b) is not None:
                break  # no way nearer: from where it is
            b = 0.0  # it faces them now
            jpg, at = self._picture(lit=True)
        now = self._pose() or pose
        self._turn(wrap(math.atan2(y - now[1], x - now[0]) - now[2]))
        return x, y

    def _where(self, jpg: bytes) -> tuple[float, float | None] | None:
        """(bearing, how far or None) of somebody lying in the picture; None when they are not found in it."""
        try:
            box = self.doer._box(LIES, jpg, "front", False)
        except Exception as e:  # noqa: BLE001  it can do without
            _log(f"where they are: no answer ({type(e).__name__})")
            return None
        if box is None:
            return None
        x, y, w, h = box
        a, b = (sighting.bearing(self.ck.robot, jpg, (x + w * f, y, 0, h)) for f in (0.15, 0.85))
        return sighting.bearing(self.ck.robot, jpg, box), self.doer._distance(min(a, b), max(a, b))

    # ---------- what came of it ----------
    def _none(self, s: Seen, pose) -> str:
        _log(f"{s.kind}: no, on a still picture")
        pose = pose or s.pose
        if s.kind == "person_down":
            spot = next((p for was in self.doubted if (p := _both_saw(self.ck.robot, was, s)) is not None), None)
            if spot is not None:
                _log("person_down: seen there before too, so perhaps")
                self.doubted = []
                self._keep_place("person_down", (*spot, 0.0), lying=True)
                fixed = self.ck.sentry_store.marked(self.ck.map_id, spot, time.time())
                return self._maybe("person_down", s.jpg, pose, spot, s.note, fixed)
            self.doubted.append(s)
        self.nothing = [p for p in self.nothing if time.time() - p.at <= KNOWN_S]
        self.nothing += [Place(s.kind, p[0], p[1], p[2], time.time(), side) for p in (s.pose, pose) for side in s.sides]
        return "on"

    def _maybe(self, kind: str, jpg: bytes | None, pose, xy, note: str, fixed: bool = False) -> str:
        """Cannot tell, or a fixed thing is marked there: told so, at most every AGAIN_S. For somebody lying perhaps the task waits
        a little; for the others, and once the robot is on its dock, it goes on."""
        if time.time() - self.maybe_at.get(kind, 0) < AGAIN_S:
            _log(f"{kind} perhaps, once more: not told")
            return "on"
        self.maybe_at[kind] = time.time()
        if kind == "person_down" and not fixed and not self.ck._on_dock():
            return self._hold(kind, jpg, pose, xy, note, sure=False)
        where, photo, told, _ = self._tell(kind, jpg, pose, xy, note, sure=False, fixed=fixed)
        self._say(self._t(f"maybe_{kind}", where=where), self._t("fixed") if fixed else "", self._t("told" if told else "untold"), self._t("on"), photo=photo)
        return "on"

    def _hold(self, kind: str, jpg: bytes | None, pose, xy, note: str, sure: bool = True) -> str:
        """Told at once, and the task waits for somebody; not `sure`: a shorter while, and then it goes on."""
        wait = GUARD_S if sure else MAYBE_S
        a, minutes, maybe = self.ck.assistant, max(1, round(wait / 60)), "" if sure else "maybe_"
        now = time.time()
        self.answered.clear()
        where, photo, told, target = self._tell(kind, jpg, pose, xy, note, sure=sure, waits=minutes)
        a._set(hold=P.AssistantHold(kind=kind, target=target, where=where, since=now, until=now + wait, sure=sure))
        self._say(self._t(maybe + kind, where=where), self._t("told" if told else "untold"), self._t(maybe + "waits", minutes=minutes), photo=photo)
        _log(f"{kind}{'' if sure else ' perhaps'}: on hold")
        heard = 0
        while not a.stopping and not self.ck.closed.is_set():
            self.answered.wait(TICK_S)
            heard = self._hear(heard, sure)
            if self.waits:  # somebody is there and wants it to stay: until they say to go on (assistant._hold)
                return "on"
            if self.ck.teleop.drove_at > now:  # by hand: a person has the robot, and the task is over as it is on the way
                a.stop("taken_over")
            if self.answer is not None:
                then, by = self.answer
                _log(f"{by or 'somebody'}: {then}")
                self._say(self._t("on") if then == "continue" else self._t("home") + self._left())
                return "on" if then == "continue" else "home"
            if time.time() - now >= wait:
                _log("nobody answered")
                if not sure:
                    self._say(self._t("maybe_nobody", minutes=minutes))
                    return "on"
                self._say(self._t("nobody", minutes=minutes) + self._left())
                self.ck.alerts.lookout_unanswered(kind, where, a.live.goal, a.live.chat, minutes)
                return "nobody"
        return "on"

    def _hear(self, heard: int, sure: bool = True) -> int:
        """Something said instead of pressing: the two choices and a stop are taken in words too; anything else is heard once the task
        goes on, as what was said while it ran."""
        a, held, stop = self.ck.assistant, False, False
        with a._lock:
            for who, text in a._said[heard:]:
                then = "continue" if holding.is_go_on(text) else "home" if GO_HOME.fullmatch(text) else None
                if then is None:
                    self.waits = self.waits or not sure and holding.is_wait(text)
                    held, stop = True, stop or addressed.is_stop(text)
                    continue
                a._said.remove((who, text))
                self._answered(then, who)
            heard = len(a._said)
        if stop:
            a.stop()
        elif held and self.answer is None and not self.waits:
            self._say(self._t("held"))
        return heard

    def _answered(self, then: str, by: str) -> None:
        self.answer = (then, by)
        self.answered.set()

    def _back(self, page: str, stood, cut: P.AssistantStep | None) -> None:
        """To where the task left off, when what comes next is done from there."""
        now = self._pose()
        if stood is None or now is None or (cut is not None and cut.do in FROM_ANYWHERE) or not _moved(stood, now, MOVED_M, TURNED):
            return
        if self._mine(page) and not self._loaded():
            self._drive(*stood)

    def _left(self) -> str:
        steps = self.ck.assistant.live.steps
        gap = " " if self.ck.assistant.lang == "en" else ""
        return gap + self._t("left", done=sum(s.status == "ok" for s in steps), of=len(steps))

    def _tell(self, kind: str, jpg: bytes | None, pose, xy, note: str, sure: bool = True, fixed: bool = False,
              again: bool = False, waits: int = 0) -> tuple[str, str | None, bool, str]:
        """Keeps the photo with the task and tells: (where, in words; the photo; whether a message went out; the incident's
        target, which says where so that it can be marked as a fixed thing later). `waits`: minutes the task waits for somebody."""
        ck, live = self.ck, self.ck.assistant.live
        x, y = xy or pose[:2]
        where = ck.report_where(ck.map_id).near(x, y)
        photo = f"{live.task}/{self.doer._keep(live.task, jpg, pose)}" if jpg is not None else None
        sent = jpg
        if jpg is not None and ck.patrol_settings.sentry().mask_sent and (people := self.doer._people(jpg)):
            sent = privacy.mask(jpg, people)
        target = f"{kind} {x:.2f} {y:.2f}"
        told = ck.alerts.lookout(kind, note, where, live.goal, live.chat, live.task, target, photo, sent, sure=sure, fixed=fixed, again=again,
                                 waits=waits)
        _log(f"told of {kind}{'' if sure else ' perhaps'}{' again' if again else ''}: {'sent' if told else 'no channel'}")
        if again:
            self._say(self._t("again", where=where), self._t("on"), photo=photo)
        return where, photo, told, target

    # ---------- helpers ----------
    def _t(self, key: str, **kw) -> str:
        return SAY.get(self.ck.assistant.lang, SAY["en"])[key].format(**kw)

    def _say(self, *parts: str, photo: str | None = None) -> None:
        self.ck.assistant._say(("" if self.ck.assistant.lang in ("zh-TW", "ja") else " ").join(p for p in parts if p), photo=photo)

    def _pose(self) -> tuple[float, float, float] | None:
        return self.doer._pose()

    def _picture(self, lit: bool = False) -> tuple[bytes | None, tuple[float, float, float] | None]:
        """A picture taken standing still. `lit`: with the light on where it is dark, for this picture only (a Kachaka puts its light
        out when it turns, so once for them all is not enough)."""
        if lit:
            with self.doer._lit(P.AssistantStep(do="look"), lambda: self.ck.assistant.stopping):
                return self._picture()
        time.sleep(SETTLE_S)
        t, jpg = self.ck.robot.fresh("front", FRESH_S)
        pose = self._pose()
        return (jpg, pose) if jpg is not None and pose is not None else (None, pose)

    def _mine(self, page: str) -> bool:
        return not self.ck.assistant.stopping and self.ck.teleop.take(page)

    def _loaded(self) -> bool:
        """With a shelf on board it stays where it is."""
        _, status = self.ck.robot.get("status")
        return bool(status and status.get("shelf"))

    def _drive(self, x: float, y: float, yaw: float) -> P.StepReport | None:
        return self.doer._drive_to(x, y, yaw, "", lambda: self.ck.assistant.stopping)

    def _turn(self, by: float) -> None:
        if abs(by) >= TURNED and not self.ck.assistant.stopping and not self._loaded():
            self.doer._spin(by, lambda: self.ck.assistant.stopping)

    def _keep_place(self, kind: str, pose, lying: bool = False) -> None:
        now = time.time()
        self.known = [p for p in self.known if now - p.at <= KNOWN_S] + [Place(kind, pose[0], pose[1], None if lying else pose[2], now)]

    def _seen_to(self, kind: str, pose, side: int) -> bool:
        """Looked at again and nothing, or told about, from about here looking about this way; somebody lying who was told
        about: when they are in this part of the picture."""
        now, fov = time.time(), sighting.fov(self.ck.robot)
        near = lambda p, m: math.dist((p.x, p.y), pose[:2]) <= m and abs(wrap(p.way - pose[2])) <= SMOKE_KNOWN_TURN  # noqa: E731
        if any(p.kind == kind and p.side == side and now - p.at <= KNOWN_S and near(p, NO_DOWN_M if kind == "person_down" else SMOKE_KNOWN_M)
               for p in self.nothing):
            return True
        for p in self.known:
            if p.kind != kind or now - p.at > KNOWN_S:
                continue
            if p.way is not None:
                if near(p, SMOKE_KNOWN_M):
                    return True
                continue
            d, b = math.dist((p.x, p.y), pose[:2]), wrap(math.atan2(p.y - pose[1], p.x - pose[0]) - pose[2])
            wide = math.atan2(LYING_M, max(d, 0.1))  # how far to either side of their middle they reach
            low, high = (-fov * (DOWN_PART - 0.5), fov / 2) if side == 0 else (-fov / 2, fov * (DOWN_PART - 0.5))
            if d <= GUARD_M + PERSON_M and low - wide <= b <= high + wide:
                return True
        return False


def _both_saw(robot, a: Seen, b: Seen) -> tuple[float, float] | None:
    """A spot on the floor that both pictures had in the part somebody was seen in, about the middle of those there are; None when
    they looked at different ones. How far off somebody is does not show, so every distance they show from is tried."""
    spots = [(b.pose[0] + d * math.cos(b.pose[2] + turn), b.pose[1] + d * math.sin(b.pose[2] + turn))
             for turn in _sides(robot, b.sides) for d in _STEPS]
    both = [p for p in spots if _has(robot, a, p)]
    return both[len(both) // 2] if both else None


_STEPS = tuple(0.5 * k for k in range(2, 11))  # 1 to 5 m


def _sides(robot, sides: tuple[int, ...]) -> list[float]:
    """The bearings of the middles of these parts of the picture."""
    off = sighting.fov(robot) * (1 - DOWN_PART) / 2
    return [off if side == 0 else -off for side in sides]


def _has(robot, s: Seen, p: tuple[float, float]) -> bool:
    d, b = math.dist(s.pose[:2], p), wrap(math.atan2(p[1] - s.pose[1], p[0] - s.pose[0]) - s.pose[2])
    return _STEPS[0] <= d <= _STEPS[-1] and any(abs(b - mid) <= sighting.fov(robot) * DOWN_PART / 2 for mid in _sides(robot, s.sides))


def _floor(jpg: bytes, sides: tuple[int, ...]) -> bytes:
    """These parts of the floor band, in one picture one above the other."""
    parts = [Image.open(io.BytesIO(part)) for part, _ in (floor_halves(jpg)[side] for side in sides)]
    both, y, buf = Image.new("RGB", (parts[0].width, sum(p.height + GAP_PX for p in parts) - GAP_PX)), 0, io.BytesIO()
    for p in parts:
        both.paste(p, (0, y))
        y += p.height + GAP_PX
    both.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def floor_middle(jpg: bytes) -> bytes:
    """The middle of the floor band, as large as sentry.floor_halves has its two parts: for somebody it faces."""
    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    (w, h), buf = im.size, io.BytesIO()
    part = im.crop((round(w * (0.5 - DOWN_PART / 2)), round(h * DOWN_BAND[0]), round(w * (0.5 + DOWN_PART / 2)), round(h * DOWN_BAND[1])))
    part.resize((part.width * 2, part.height * 2), Image.LANCZOS).save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _moved(a, b, m: float = 0.1, turn: float = math.radians(5)) -> bool:
    return math.dist(a[:2], b[:2]) > m or abs(wrap(a[2] - b[2])) > turn


def where_told(target: str) -> tuple[float, float] | None:
    """Where somebody lying was told about, from the incident's target (`_tell`); None for anything else."""
    kind, *at = target.split(" ")
    return (float(at[0]), float(at[1])) if kind == "person_down" and len(at) == 2 else None
