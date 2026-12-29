"""Standing orders (docs/assistant.md, Standing orders): "when this, do that", said once and kept.

A model is asked only when an order is made: it turns the sentence into when and what. When the time comes or the
thing happens, what was agreed is done as it is, with no model deciding:

  a time      the steps run as a plan of their own, on the scheduler patrols use (scheduler.py), so they wait for the
              battery and give way to people as a patrol does; what a look answered, and what failed, is sent when over.
  somebody    seen by the robot's own person detector, now or after the work hours: a message with a masked photo,
              words, a photo, a light. The robot does not move for it. The sentry and the guard tell of people by
              themselves, so nothing is told twice while one of them is on.
  the battery at or below a level: what runs is stood down and the robot goes home, as the cockpit does by itself at
              [autohome] battery, which always holds: an order can only send it home earlier.

An order may hold once ("this time"): it is gone once done, or for the battery once the robot is back on its dock.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

from . import actions
from . import protocol as P
from .adapters.base import CommandResult

if TYPE_CHECKING:
    from .server import Cockpit

MAX = 50
TICK_S = 1.0
SEEN_TICKS, SEEN_SCORE, FRESH_S = 3, 0.6, 2.0  # somebody in this many looks running
QUIET_S = 600.0  # after an order of somebody seen was carried out, not again for this long
DRIVEN_S = 60.0  # driven by hand this lately: whoever drives has it
ANSWER = """A robot carried out a standing order and read something for it. Give what the order asks for from what was read, in {language}: one or
two short sentences for a notification, only what was asked, nothing that was not read. Answer with JSON only: {{"answer": "..."}}"""
PAGE = "agent:order:"  # how an order holds the controls: as an agent, so a person takes them at once
AT_ONCE = {"notify", "speak", "photo", "lights"}  # what may be done when somebody is seen
NOT_LATER = {"order", "order_delete", "ask", "records", "robot"}  # what needs somebody there, or a model
SAY = {
    "en": {"person": "Somebody was seen: {where}", "battery": "Battery {n}%: going back to the dock", "done": "Done: {text}",
           "failed": "Not finished: {text}", "why": "Order: {text}", "skipped": "Not done ({at}): {text}"},
    "zh-TW": {"person": "偵測到人員：{where}", "battery": "電量 {n}%，回充電座", "done": "完成：{text}",
              "failed": "未完成：{text}", "why": "長期指令：{text}", "skipped": "未執行（{at}）：{text}"},
    "ja": {"person": "人を見つけました：{where}", "battery": "バッテリー {n}%、充電ドックに戻ります", "done": "完了：{text}",
           "failed": "完了できませんでした：{text}", "why": "継続の指示：{text}", "skipped": "実行しませんでした（{at}）：{text}"},
}

WHY = {  # the assistant's reasons (actions.REASONS), in words; the cockpit's own notes are in alerts.TEXT
    "en": {"blocked": "the way was blocked", "unreachable": "it could not get there", "stuck": "it got stuck",
           "keep_out": "it is in a keep-out zone", "battery_low": "the battery was low", "low_battery": "the battery was low",
           "estop": "somebody pressed the emergency stop", "taken_over": "somebody took the controls", "cancelled": "somebody stopped it",
           "no_camera": "the camera gave no picture", "robot_error": "the robot reported an error", "no_answer": "the vision model gave no answer",
           "timeout": "it took too long", "max_minutes": "it took too long", "busy": "the robot was busy", "not_supported": "the robot cannot do it",
           "unknown_place": "a place, route or shelf in it is gone", "not_in_view": "it could not see it", "too_dark": "it was too dark", "name_taken": "that name is used already", "not_allowed": "only an admin may do that", "too_far": "it would have gone further than it may on its own", "not_moved": "it had not moved", "bad_answer": "it no longer fits this robot",
           "shelf_not_docked": "it could not pick up the shelf", "shelf_not_set_down": "it could not set the shelf down",
           "shelf_not_there": "the shelf did not get there",
           "shelf_under": "the shelf is set down, but the robot cannot get out from under it"},
    "zh-TW": {"blocked": "路線被擋住", "unreachable": "無法到達", "stuck": "卡住", "keep_out": "位於禁行區", "battery_low": "電量不足",
              "low_battery": "電量不足", "estop": "有人按下緊急停止", "taken_over": "有人改為手動控制", "cancelled": "有人按下停止",
              "no_camera": "鏡頭無畫面", "robot_error": "機器人回報錯誤", "no_answer": "看圖模型沒有回應", "timeout": "花費時間過長",
              "max_minutes": "花費時間過長", "busy": "機器人正在執行其他工作", "not_supported": "此機器人不支援",
              "unknown_place": "指令中的地點、路線或家具已不存在", "not_in_view": "畫面中看不到", "too_dark": "太暗", "name_taken": "已有同名的地點", "not_allowed": "只有管理員可以這樣做", "too_far": "超出可自行移動的範圍", "not_moved": "沒有移動過", "bad_answer": "指令已不適用於此機器人",
              "shelf_not_docked": "無法載起架子", "shelf_not_set_down": "無法放下架子", "shelf_not_there": "架子沒有送到",
              "shelf_under": "架子已放下，但機器人無法從架子下方離開"},
    "ja": {"blocked": "道がふさがっていました", "unreachable": "たどり着けませんでした", "stuck": "動けなくなりました",
           "keep_out": "進入禁止エリアです", "battery_low": "バッテリー不足", "low_battery": "バッテリー不足",
           "estop": "緊急停止が押されました", "taken_over": "手動操作に切り替わりました", "cancelled": "停止が押されました",
           "no_camera": "カメラの映像がありません", "robot_error": "ロボットがエラーを報告しました", "no_answer": "画像モデルの回答がありません",
           "timeout": "時間がかかりすぎました", "max_minutes": "時間がかかりすぎました", "busy": "ロボットは別の作業中でした",
           "not_supported": "このロボットにはできません", "unknown_place": "指示の場所・ルート・棚がなくなっています", "not_in_view": "画面に見えませんでした", "too_dark": "暗すぎました", "name_taken": "同じ名前の場所がある", "not_allowed": "管理者だけができます", "too_far": "自分で動ける範囲を超えます", "not_moved": "動いていませんでした",
           "bad_answer": "このロボットに合わなくなりました", "shelf_not_docked": "棚を載せられませんでした",
           "shelf_not_set_down": "棚を置けませんでした", "shelf_not_there": "棚は届いていません",
           "shelf_under": "棚は置きましたが、ロボットが棚の下から出られません"},
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} order: {msg}", flush=True)


class OrderStore:
    """data/assistant/orders.json"""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "assistant" / "orders.json"
        self.lock = threading.RLock()
        try:
            self.orders = P.StandingOrders.model_validate_json(self.path.read_text(encoding="utf-8")).orders
        except (OSError, ValueError):
            self.orders: list[P.StandingOrder] = []

    def all(self) -> list[P.StandingOrder]:
        with self.lock:
            return list(self.orders)

    def get(self, oid: str) -> P.StandingOrder | None:
        return next((o for o in self.all() if o.id == oid), None)

    def add(self, o: P.StandingOrder) -> bool:
        with self.lock:
            if len(self.orders) >= MAX:
                return False
            self.orders.append(o)
            self._save()
        return True

    def change(self, oid: str, **what) -> P.StandingOrder | None:
        with self.lock:
            for i, o in enumerate(self.orders):
                if o.id == oid:
                    self.orders[i] = o.model_copy(update=what)
                    self._save()
                    return self.orders[i]
        return None

    def remove(self, oid: str) -> bool:
        with self.lock:
            left = [o for o in self.orders if o.id != oid]
            gone = len(left) < len(self.orders)
            self.orders = left
            if gone:
                self._save()
        return gone

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(P.StandingOrders(orders=self.orders).model_dump_json(indent=1), encoding="utf-8")
        tmp.replace(self.path)


def fits(when: P.OrderWhen, steps: list[P.AssistantStep], today: date | None = None) -> str:
    """Why an order cannot be kept as it was made, or ""."""
    dos = {s.do for s in steps}
    if when.kind == "time":
        if not when.times:
            return "a time without times"
        if when.date and when.date < (today or date.today()).isoformat():
            return "that day is over"
        if not steps or dos & NOT_LATER:
            return f"cannot be done by itself later: {', '.join(sorted(dos & NOT_LATER)) or 'nothing to do'}"
    elif when.kind == "person":
        if not steps or dos - AT_ONCE:
            return f"cannot be done on seeing somebody: {', '.join(sorted(dos - AT_ONCE)) or 'nothing to do'}"
    elif when.below is None:
        return "a battery order without a level"
    elif dos - {"home", "notify", "speak"}:
        return f"at low battery it only goes home: {', '.join(sorted(dos))}"
    return ""


def in_words(o: P.StandingOrder) -> str:
    """An order, for the models."""
    w = o.when
    when = (f"at {', '.join(w.times)} " + (f"on {w.date}" if w.date else f"on days {w.days} (0 Monday)") if w.kind == "time"
            else "on seeing somebody" + (" after work hours" if w.hours == "after_hours" else "") if w.kind == "person"
            else f"at {w.below}% battery")
    return f"{o.text} [{when}{', once' if o.once else ''}{'' if o.on else ', switched off'}]"


class Orders:
    """Keeps the orders and carries them out. `ck`: the cockpit they are for."""

    def __init__(self, ck: Cockpit, data_dir: Path):
        self.ck, self.store = ck, OrderStore(data_dir)
        self.closed = threading.Event()
        self.seen = 0  # looks running with somebody in them
        self.seen_t = 0.0  # the detection counted last
        self.told: dict[str, float] = {}  # order -> when it was last carried out on seeing somebody
        self.sent: set[str] = set()  # battery orders carried out since the robot was last on its dock
        self.began = 0.0  # when the plan of a time order began
        self.out: set[str] = set()  # orders for this time out, seen off the dock since they were made

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="orders").start()

    def close(self) -> None:
        self.closed.set()

    def _loop(self) -> None:
        while not self.closed.wait(TICK_S):
            try:
                self.tick()
            except Exception:  # noqa: BLE001  the next round tries again
                _log("failed:\n" + traceback.format_exc())

    def add(self, text: str, when: P.OrderWhen, steps: list[P.AssistantStep], once: bool, by: str, lang: str) -> P.StandingOrder | None:
        if when.kind == "battery":  # the cockpit goes home at its own level whatever is ordered: only earlier can be
            when = when.model_copy(update={"below": max(when.below or 0, self.ck.cfg.autohome_battery + 1)})
        o = P.StandingOrder(id=uuid.uuid4().hex[:8], text=text[:200], when=when, steps=steps, by=by[:100], lang=lang,
                            once=once or bool(when.date), made=time.time())
        if not self.store.add(o):
            return None
        _log(f"made: {in_words(o)}")
        return o

    # ---------- a time ----------
    def timed(self) -> list:
        """The time orders switched on, as the scheduler wants them."""
        out = []
        for o in self.store.all():
            if o.on and o.when.kind == "time":
                w = o.when
                out.append(SimpleNamespace(id=o.id, name=o.text, schedule=P.CaptureSchedule(
                    enabled=True, once=[f"{w.date}T{t}" for t in w.times] if w.date else [],
                    times=[] if w.date else w.times, days=w.days)))
        return out

    def run(self, oid: str) -> CommandResult:
        """Its time has come and nothing holds the robot."""
        from .assistant import checked  # noqa: PLC0415
        ck, o = self.ck, self.store.get(oid)
        if o is None:
            return CommandResult(ok=True)
        plan = checked(json.dumps({"reply": "", "steps": [_bare(s) for s in o.steps]}), ck._assistant_context())
        if plan.problem or not plan.steps:  # a place or route gone since
            self._over(o, plan.problem or "bad_answer", "failed", "")
            return CommandResult(ok=True)
        page, began = PAGE + o.id, time.time()
        if (owner := ck.teleop.owner) is not None:
            ck.teleop.drop(owner)  # a page left open with the controls: nobody has driven for a minute (the blocker)
        if not ck.teleop.take(page) or not ck.assistant.run(page, plan.steps, o.by, o.text, o.lang):
            ck.teleop.drop(page)
            return CommandResult(ok=False, detail="patrol_running")
        self.began = began
        _log(f"carrying out: {o.text}")
        return CommandResult(ok=True)

    def ended(self, page: str, live: P.AssistantLive) -> None:
        """An order's plan is over, however it ended."""
        o = self.store.get(page.removeprefix(PAGE))
        ck = self.ck
        stays = live.why in ("taken_over", "estop", "cancelled", "low_battery") or (
            live.state == "done" and live.steps and live.steps[-1].do in actions.HANDED_OVER)
        if not stays and not ck._on_dock():
            ck.go_home()  # wherever it ended, nobody is there to send it home
        if o is None:
            return
        seen = [t for t in live.turns if t.who == "assistant" and t.at >= self.began]
        photo = next((t.photo for t in reversed(seen) if t.photo), None)
        why = "" if live.state == "done" else live.why or live.state
        said = [t.text for t in seen]
        if read := [r.found for s, r in ck.assistant.reports() if s.do in actions.READS and r.found]:
            said.append(self._in_words(o, read))
        self._over(o, why, "done" if not why else "failed", "\n".join(said),
                   (ck.assistant.photos / photo).read_bytes() if photo else None)

    def _in_words(self, o: P.StandingOrder, read: list[str]) -> str:
        """What it read (the battery, the records...) as the answer; as it was read when no model answers."""
        from .assistant import LANGUAGES  # noqa: PLC0415
        facts = "\n".join(read)
        try:
            return str(json.loads(self.ck.models.ask("decide", ANSWER.format(language=LANGUAGES.get(o.lang, "English")),
                                                     f"The standing order: {o.text}\nWhat was read just now:\n{facts}"))["answer"])[:500]
        except Exception as e:  # noqa: BLE001  told all the same
            _log(f"no words for what it read: {type(e).__name__}")
            return facts[:500]

    def _over(self, o: P.StandingOrder, why: str, how: str, said: str, photo: bytes | None = None) -> None:
        self.store.change(o.id, last=time.time(), last_why=why[:40], done=o.done + (not why), last_said=said[:500])
        words = self._why(why, o.lang) if why else ""
        self.ck.alerts.channels.post(False, {"title": SAY[o.lang][how].format(text=o.text)[:250],
                                             "description": "\n".join(x for x in (said, words) if x)[:1500]}, photo)
        _log(f"{how}{f' ({why})' if why else ''}: {o.text}")
        if o.once:
            self.store.remove(o.id)

    def skipped(self, item, slot: datetime, outcome: str, code: str) -> None:
        """Its time went by without it (the scheduler): the reason is a note code."""
        o = self.store.get(item.id)
        if o is None:
            return
        self.store.change(o.id, last=slot.timestamp(), last_why=code[:40], last_said="")
        self.ck.alerts.channels.post(False, {"title": SAY[o.lang]["skipped"].format(at=f"{slot:%m-%d %H:%M}", text=o.text)[:250],
                                             "description": self._why(code, o.lang)})
        if o.once:
            self.store.remove(o.id)

    @staticmethod
    def _why(code: str, lang: str) -> str:
        from .alerts import TEXT  # noqa: PLC0415
        return WHY[lang].get(code) or TEXT.get(lang, TEXT["en"])["why"].get(code, code.replace("_", " "))

    # ---------- somebody seen, the battery ----------
    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        orders = [o for o in self.store.all() if o.on]
        if self.ck.on_own():
            return
        self._people([o for o in orders if o.when.kind == "person"], now)
        self._battery([o for o in orders if o.when.kind == "battery"], now)

    def _people(self, orders: list[P.StandingOrder], now: float) -> None:
        ck = self.ck
        t, found = ck.robot.get("detection")
        if t == self.seen_t:
            return
        self.seen_t = t
        there = now - t <= FRESH_S and any(d.get("label") == "person" and d.get("score", 0) >= SEEN_SCORE for d in found or [])
        self.seen = self.seen + 1 if there else 0
        if self.seen < SEEN_TICKS or ck.sentry.live is not None or ck.guard.live is not None:
            return
        for o in orders:
            if now - self.told.get(o.id, 0.0) < QUIET_S or (o.when.hours == "after_hours" and not ck.patrol_settings.after_hours(now)):
                continue
            self.told[o.id] = now
            self._at_once(o, "person", {"where": ck._place_near(*ck.robot.get("pose")[1][:2]) or "-"})

    def _battery(self, orders: list[P.StandingOrder], now: float) -> None:
        ck = self.ck
        t, s = ck.robot.get("status")
        if not s or s.get("battery") is None or now - t > 15.0:
            return
        if s["power"] in ("charging", "full"):
            for o in orders:
                if o.once and o.id in self.out:  # for this time out, and it is back
                    self.store.remove(o.id)
            self.sent.clear()
            self.out.clear()
            return
        self.out |= {o.id for o in orders}
        due = [o for o in orders if s["battery"] <= o.when.below and o.id not in self.sent]
        p = ck.route.progress
        if not due or ck.teleop.estop is not None or now - ck.teleop.drove_at < DRIVEN_S or ck.sentry.guarding() \
                or (p is not None and p.kind == "home"):
            return
        self.sent |= {o.id for o in due}
        ck.assistant.stop("low_battery")
        ck.stand_down("battery")
        ck.teleop.hand_over()
        went = ck.go_home().ok
        for o in due:
            self._at_once(o, "battery", {"n": s["battery"]}, "" if went else "route_failed")

    def _at_once(self, o: P.StandingOrder, title: str, words: dict, why: str = "") -> None:
        """What an order does the moment its thing happens; a photo is masked as the assistant's always are."""
        ck, said = self.ck, SAY[o.lang]
        head = said[title].format(**words)
        task = time.strftime("%Y%m%d-%H%M%S")
        photo = None
        if title == "person" and {s.do for s in o.steps} & {"photo", "notify"} and (got := ck.assistant.do._frame()) is not None:
            photo = (ck.assistant.photos / task / ck.assistant.do._keep(task, got[0])).read_bytes()
        for s in o.steps:
            try:
                if s.do == "notify":
                    ck.alerts.channels.post(False, {"title": head[:250], "description": said["why"].format(text=o.text)}, photo)
                elif s.do == "speak" and "speech" in ck.robot.features:
                    threading.Thread(target=ck.robot.speak, args=((s.text or "")[:200],), daemon=True).start()
                elif s.do == "lights":
                    ck._light(s.light or "front", 255 if s.on is not False else 0)
            except Exception as e:  # noqa: BLE001  one part of it must not keep the others from being done
                why = why or f"{type(e).__name__}"
        self.store.change(o.id, last=time.time(), last_why=why[:40], done=o.done + (not why), last_said=head[:500])
        _log(f"{head} ({o.text})")
        if o.once:
            self.store.remove(o.id)


def _bare(s: P.AssistantStep) -> dict:
    """A step as a model gives it: without how it went, and without what the names add."""
    return s.model_dump(exclude={"status", "reason", "note", "name", "x", "y", "yaw"}, exclude_defaults=True)
