"""Slash commands in the assistant's drawer (docs/assistant.md, Slash commands): what they said is exactly what is
done, so no model is asked and nothing waits for Start.

The list is made from the robot, as the models' actions are (actions.py): the commands its features allow, with its
own places and routes to choose from, and one for each of the adapter's own actions. One that needs the robot runs as
a plan of one step that is started at once, so the controls, keep-out zones, the emergency stop and whatever else has
the robot hold as for any plan.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from . import actions
from . import protocol as P

if TYPE_CHECKING:
    from .server import Cockpit

MAX_ARG = 200
BUILT_IN = ("new", "go", "home", "stop", "patrol", "sentry", "photo", "look", "say", "status", "clear", "model")
TEXT = {
    "en": {"unknown": "There is no command /{name} on this robot. Type / to see them.",
           "bad": "/{name} has no \"{arg}\" to choose. Type /{name} and pick one.", "needs": "/{name} needs something after it.",
           "busy": "A task is running. /stop ends it first.", "stopped": "Stopped.", "paused": "Paused.", "nothing": "Nothing was running.",
           "battery": "Battery {n}%", "charging": "charging on its dock", "full": "charged, on its dock", "off": "off its dock",
           "at": "at {place}", "from": "{n} m from {place}", "idle": "doing nothing", "sep": ", ", "end": ".",
           "models": "Planning: {plan}\nDeciding: {decide}\nLooking: {look}", "none": "none", "what": "What do you see?",
           "doing": {"guard": "standing guard", "patrol": "on a patrol", "capture": "taking photos for a reconstruction",
                     "follow_me": "following somebody", "find": "looking for something", "delivery": "on a delivery", "guide": "showing somebody the way",
                     "own": "run by its onboard agent", "sentry": "on sentry duty", "route": "driving", "task": "doing the assistant's task"}},
    "zh-TW": {"unknown": "找不到 /{name}。輸入 / 可查看所有指令。",
              "bad": "找不到「{arg}」。輸入 /{name} 從清單選擇。", "needs": "/{name} 後方需輸入內容。",
              "busy": "有任務正在執行，請先輸入 /stop 停止。", "stopped": "已停止。", "paused": "已暫停。", "nothing": "目前沒有執行中的任務。",
              "battery": "電量 {n}%", "charging": "在充電座上充電", "full": "已充飽，在充電座上", "off": "不在充電座上",
              "at": "在{place}", "from": "距離{place}約 {n} 公尺", "idle": "沒有任務", "sep": "，", "end": "。",
              "models": "規劃：{plan}\n判斷：{decide}\n看圖：{look}", "none": "未設定", "what": "看到了什麼？",
              "doing": {"guard": "警戒中", "patrol": "巡檢中", "capture": "拍攝重建照片中", "follow_me": "跟隨中", "find": "尋找物品中",
                        "delivery": "送貨中", "guide": "帶路中", "own": "由機器人上的程式控制中", "sentry": "哨兵執行中", "route": "移動中", "task": "執行助理的任務中"}},
    "ja": {"unknown": "このロボットに /{name} というコマンドはありません。/ で一覧が出ます。",
           "bad": "/{name} に「{arg}」はありません。/{name} と入力して一覧から選んでください。", "needs": "/{name} の後に内容が必要です。",
           "busy": "作業中です。先に /stop で止めてください。", "stopped": "停止しました。", "paused": "一時停止しました。", "nothing": "実行中の作業はありません。",
           "battery": "バッテリー {n}%", "charging": "充電ドックで充電中", "full": "充電完了、充電ドックの上", "off": "充電ドックの外",
           "at": "{place}", "from": "{place}から約 {n} m", "idle": "作業なし", "sep": "、", "end": "。",
           "models": "計画：{plan}\n判断：{decide}\n画像：{look}", "none": "未設定", "what": "何が見えますか？",
           "doing": {"guard": "警戒中", "patrol": "巡回中", "capture": "再構成用の撮影中", "follow_me": "追従中", "find": "探し物中",
                     "delivery": "配達中", "guide": "案内中", "own": "ロボット上のプログラムが操作中", "sentry": "見回り中", "route": "移動中", "task": "アシスタントの作業中"}},
}


def listing(ck: Cockpit) -> list[P.SlashCommand]:
    """The commands this robot has now, in the order the drawer lists them."""
    r = ck.robot
    can = {a.do for a in actions.catalog(r, ck.models.can_look(), can_run=ck.assistant_modes())}
    places = [P.SlashChoice(id=p.id, name=p.name) for p in ck.places if p.id != actions.DOCK]
    routes = [P.SlashChoice(id=rt.id, name=rt.name) for rt in ck.patrol_store.routes() if rt.map_id == ck.map_id]
    C = P.SlashCommand
    out = [
        C(name="go", arg="choice", choices=places) if "goto" in can and places else None,
        C(name="home") if "home" in can else None,
        C(name="stop"),
        C(name="patrol", arg="choice", choices=routes) if "patrol" in can and routes else None,
        C(name="sentry") if "sentry" in can else None,
        C(name="photo") if "photo" in can else None,
        C(name="look", arg="text", optional=True) if "look" in can else None,
        C(name="say", arg="text") if "speak" in can else None,
        *(C(name=n) for n in ("status", "new", "clear", "model")),
    ]
    for a in actions.robot_actions(r):
        if a["name"] not in BUILT_IN:  # one value can be typed after it; an action of more is left to the models
            out.append(C(name=a["name"], line=a["line"], arg="text" if len(a.get("params") or {}) == 1 else "none", optional=True))
    names = {c.name.casefold() for c in out if c is not None}
    out += [C(name=s.name, line=s.text, arg="text", optional=True, own=True) for s in ck.assistant.shortcuts.all() if s.name.casefold() not in names]
    return [c for c in out if c is not None]


def taken(ck: Cockpit) -> set[str]:
    """The names a command somebody makes may not have."""
    return {c.name.casefold() for c in listing(ck) if not c.own} | set(BUILT_IN)


def run(ck: Cockpit, me: str, msg: P.AssistantCommandMsg) -> P.ResultMsg:
    """Do what a command says. What it answers is a line in the conversation."""
    a, by, words = ck.assistant, ck.names.get(me, ""), TEXT.get(msg.lang, TEXT["en"])
    name, arg = msg.name.casefold(), msg.arg.strip()
    c = next((c for c in listing(ck) if c.name.casefold() == name), None)
    if name in ("clear", "new") and c:
        return P.ResultMsg(what="assistant_command", ok=True, chat=a.clear())
    chat = a.chats.pick(msg.chat, msg.opened)
    ok = P.ResultMsg(what="assistant_command", ok=True, chat=chat)
    typed = f"/{msg.name} {arg}".strip()
    if c is None:
        a.note(by, typed, words["unknown"].format(name=msg.name), chat=chat)
        return ok
    if c.own:  # a sentence said often: planned like any other
        why = a.say(me, by, f"{c.line} {arg}".strip(), msg.lang, chat)
        return ck._fail("assistant_command", note=why) if why else ok
    if name == "stop":
        a.note(by, typed, words["stopped" if stop(ck, me) else "nothing"], chat=chat)
    elif name == "status":
        a.note(by, typed, status(ck, msg.lang), chat=chat)
    elif name == "model":
        jobs = {j: m.model if (m := ck.models.job(j)) else words["none"] for j in ("plan", "decide", "look")}
        if ck.models.settings().planner == "claude":
            jobs["plan"] = "claude"
        a.note(by, typed, words["models"].format(**jobs), opens="models", chat=chat)
    else:
        step = _step(c, arg, words)
        if isinstance(step, str):
            a.note(by, typed, step, chat=chat)
            return ok
        if c.arg == "choice":
            typed = f"/{c.name} {step.name}"
        if not ck.teleop.take(me):
            return ck._fail("assistant_command", note="not_owner")
        if not a.propose(by, typed, step, msg.lang, chat):
            a.note(by, typed, words["busy"], chat=chat)
            return ok
        res = ck.handle(me, P.AssistantStartMsg(t="assistant_start"))
        if res is not None and not res.ok:  # a patrol runs, the emergency stop is on...: the page says which
            a.stop()
            return res.model_copy(update={"what": "assistant_command"})
    return ok


def _step(c: P.SlashCommand, arg: str, words: dict) -> P.AssistantStep | str:
    """The one step a command is, or why it is none."""
    if c.arg == "text" and not arg and not c.optional:
        return words["needs"].format(name=c.name)
    chosen = None
    if c.arg == "choice":
        chosen = next((x for x in c.choices if x.id == arg), None)
        if chosen is None:  # typed: only one place of that very name, never one that is like it
            same = [x for x in c.choices if x.name.casefold() == arg.casefold()]
            chosen = same[0] if len(same) == 1 else None
        if chosen is None:
            return words["bad" if arg else "needs"].format(name=c.name, arg=arg)
    S = P.AssistantStep
    if c.name == "go":
        return S(do="goto", place=chosen.id, name=chosen.name)
    if c.name == "patrol":
        return S(do="patrol", route=chosen.id, name=chosen.name)
    if c.name == "look":
        return S(do="look", question=arg or words["what"])
    if c.name == "say":
        return S(do="speak", text=arg)
    if c.name in ("home", "sentry", "photo"):
        return S(do=c.name)
    return S(do="robot", action=c.name, name=c.name, args={"": arg} if arg else {})


def own_args(robot, name: str, args: dict) -> dict:
    """The value typed after an adapter's own action, under the name and in the type the action has for it."""
    if set(args) != {""}:
        return args
    spec = next((a.get("params") or {} for a in actions.robot_actions(robot) if a["name"] == name), {})
    if len(spec) != 1:
        return {}
    key, kind = next((k, v.get("type")) for k, v in spec.items())
    as_type = {"integer": int, "number": float, "boolean": lambda v: v.casefold() in ("true", "on", "yes", "1")}
    return {key: as_type.get(kind, str)(args[""])}


def stop(ck: Cockpit, me: str, pause: bool = False) -> bool:
    """End whatever has the robot: the assistant's task, a mode, a drive to somewhere. Anyone's, like the stop button.
    `pause`: a patrol and the sentry wait instead, as they do for the stop button. False when there was nothing."""
    a, stopped = ck.assistant, False
    patrol, sentry = (lambda: ck.patrol.pause("patrol_driver"), lambda: ck.sentry.pause("someone")) if pause else (ck.patrol.end, ck.sentry.stop)
    if a.live is not None and a.live.state in ("running", "proposed", "planning"):
        ck.handle(me, P.AssistantStopMsg(t="assistant_stop"))
        stopped = True
    for live, end in ((ck.guard.live, ck.guard.stop), (ck.finder.live, ck.finder.stop), (ck.delivery.live, ck.delivery.stop),
                      (ck.guide.live, lambda: ck.guide.stop("stopped")), (ck.follow.live, lambda: ck.follow.stop("stopped")),
                      (ck.reshoot.live, lambda: ck.reshoot.stop(home=False)),
                      (ck.capture.live, lambda: ck.capture.stop("cancelled", home=False)),
                      (ck.patrol.live, patrol), (ck.sentry.live, sentry)):
        if live is not None:
            end()
            stopped = True
    if ck.cute.playing:
        ck.cute.stop()
        stopped = True
    _, now = ck.robot.get("status")
    if ck.route.progress is not None or ck.shelf_mover.shelf is not None or (now and now["command"]):  # one of the robot's own too
        ck._halt()
        stopped = True
    return stopped


def stop_said(ck: Cockpit, me: str, lang: str, typed: str = "") -> bool:
    """A stop word a listening page heard (addressed.py), or one `typed`: as the stop button, a patrol and the sentry wait and the
    rest ends, and the robot's own command too, whoever gave it. With nothing to stop, nothing is kept of it, and False. No model is
    asked: one that was (2026-12-29) had the robot set off again 3 s later."""
    waits = ck.assistant.live is None or ck.assistant.live.state not in ("running", "proposed")
    waits = waits and (ck.patrol.live is not None or ck.sentry.live is not None)
    stopped = stop(ck, me, pause=True)
    ck._halt()
    if stopped:
        ck.assistant.note(ck.names.get(me, ""), typed or "/stop", TEXT.get(lang, TEXT["en"])["paused" if waits else "stopped"])
        ck.audit.message(me, "assistant_command", {"name": "stop"} | ({} if typed else {"spoken": True}))
    return stopped


def wait_said(ck: Cockpit, me: str, lang: str, text: str) -> bool:
    """"Wait", heard by a listening page. A task of the assistant's stops where it is and hears it, as when it is typed; anything else
    is stopped as by a stop word. False when nothing ran: people say it to each other all day."""
    live = ck.assistant.live
    if live is not None and live.state == "running":
        return ck.assistant.say(me, ck.names.get(me, ""), text, lang, chat=live.chat) is None
    modes = (ck.guard, ck.finder, ck.delivery, ck.guide, ck.follow, ck.reshoot, ck.capture, ck.patrol, ck.sentry)
    planning = live is not None and live.state == "planning"
    if not planning and all(m.live is None for m in modes) and ck.route.progress is None and ck.shelf_mover.shelf is None:
        return False
    stop_said(ck, me, lang)
    return True


def status(ck: Cockpit, lang: str) -> str:
    words = TEXT.get(lang, TEXT["en"])
    _, now = ck.robot.get("status")
    _, pose = ck.robot.get("pose")
    bits = []
    if now is not None:
        if now.get("battery") is not None:
            bits.append(words["battery"].format(n=now["battery"]))
        if "docking" in ck.robot.features:
            bits.append(words[now["power"] if now["power"] in ("charging", "full") else "off"])
    if pose is not None and ck.places and not ck._on_dock():
        best = min(ck.places, key=lambda p: math.hypot(p.x - pose[0], p.y - pose[1]))
        far, place = math.hypot(best.x - pose[0], best.y - pose[1]), actions.place_name(best, lang)
        bits.append(words["at"].format(place=place) if far < 1.5 else words["from"].format(place=place, n=round(far)))
    busy = (ck.busy_with() or "").removesuffix("_running")
    a = ck.assistant.live
    doing = ("own" if busy == "robot_on_its_own" else busy if busy in words["doing"]
             else "task" if a is not None and a.state == "running" else "sentry" if ck.sentry.live is not None
             else "route" if ck.route.progress is not None else "")
    bits.append(words["doing"][doing] if doing else words["idle"])
    return words["sep"].join(bits) + words["end"]
