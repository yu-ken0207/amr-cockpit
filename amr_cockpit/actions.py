"""What the assistant may do, and doing it (docs/assistant.md, What it can do; What each step reports).

The list a model is given is made from the robot: the actions every robot with a map has, those its features allow
(docking, speech, a camera, lights, shelves; looking needs a vision model), and the adapter's own (`actions()`).
Each step runs through the cockpit as if a page had sent it, so keep-out zones, the safety stop and whoever drives
all hold, and comes back as one StepReport with a fixed reason code.
"""
from __future__ import annotations

import io
import json
import math
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import numpy as np
from PIL import Image

from . import doable, earlier, modes, privacy, records
from . import protocol as P
from .adapters.base import WAKE_S
from .alerts import TEXT as ALERT_TEXT
from .asked import only_while
from .chores import Chores
from .fine import Fine
from .geometry import to_world
from .route_runner import Finish, onward
from .things import Finding, Things
from .sentry import hours_end

if TYPE_CHECKING:
    from .adapters.base import RobotAdapter
    from .server import Cockpit

DOCK = "home"  # the place id of the dock
GO_S = 900.0  # a move that has not ended in this long has failed
PATROL_S = 4 * 3600.0
SHELF_S = 900.0
SHELF_THERE_M = 0.7  # a shelf moved to a place stands on it, or 0.4 m from it at its home
POLL_S = 0.5
SHUT_TURN = math.radians(20)  # farther off than this, it turns to the way that was shut before the photo of it
TURN_W = 0.6  # rad/s, as find turns
SAME_SPOT_M = 0.6  # looking all round from this near where it did shows nothing new
SETTLE_S = 0.8  # after a turn, before a picture: the camera catches up
FRAME_OLD_S = 1.5
# Dark: half of the picture is under [assistant] dark (0 to 255). The middle value and not the mean, which a lamp's glare
# on the floor in front of the robot lifts while everything further off stays black.
HIDES = 0.15  # a person filling more of the picture than this stands in the way of what is behind them
SEEN_SHARE = 0.15  # less of the picture than this at 3/4 of that or more: too dark to tell anything from
STEADY_S, STEADY, LIGHT_MAX_S = 1.5, 0.06, 8.0  # after a light: the brightness within this share for this long, at most so long
LIGHT_SHOWS_S = 3.0  # a light that has not changed the picture by now does not reach what is in it
LOOK_SYSTEM = """You look at a photo from a mobile robot's camera and answer a question about it.
The robot is indoors{where}. The camera is {height} cm above the floor and looks straight ahead, so tall things are
cut off and seen from below. Say only what the photo shows: do not guess what kind of place it is or who people are
(a customer, staff, a counter); say "a person", "a desk", "a partition".
Answer with JSON only: {{"seen": true or false, "answer": "<a short answer in {language}>", "sure": true or false,
"instead": "<only when seen is false: what the photo shows, and what stands near and hides the rest>"}}.
"seen" is whether the very thing asked about can be made out in this photo: asked whether a door is shut, the door
itself; asked what is there, or whether anybody is, the part of the room in question. "sure" is false when the photo does not show enough to tell (too dark, blocked, too far, the wrong side): say so
in "answer" and what would help. Never guess.{masked}"""
MASKED = """
For privacy, {n} area(s) of this photo with a person in them were turned into coarse blocks: each is a person who is
there. Say nothing of the blocks."""

# reason codes, and what the decision model is told about each group
# How each of look_around's four looks is labelled, in the language of the page.
AHEAD = {"en": "Ahead, from the dock: ", "zh-TW": "在充電座上只能看前方：", "ja": "充電ドックからは前方のみ："}
SIDES = {"zh-TW": ("前方：", "左邊：", "後方：", "右邊："), "ja": ("前：", "左：", "後ろ：", "右："),
         "en": ("Ahead: ", "To the left: ", "Behind: ", "To the right: ")}  # the same for people
AROUND = {"zh-TW": "左轉 {}°：", "ja": "左に {}°：", "en": "{}° to the left: "}

REASONS = {
    "blocked": "way", "unreachable": "way", "stuck": "way",
    "keep_out": "safety", "battery_low": "safety", "estop": "safety", "on_dock": "safety",
    "taken_over": "person", "cancelled": "person",
    "no_camera": "robot", "robot_error": "robot", "no_answer": "robot",
    "not_supported": "cannot", "no_channel": "cannot", "shelf_place": "cannot", "shelf_there": "cannot",
    "timeout": "time",
    "interrupted": "said",
    "shelf_not_docked": "robot", "shelf_not_set_down": "robot", "shelf_not_there": "robot", "shelf_under": "robot",
    "too_dark": "view", "not_in_view": "view", "too_far": "far", "name_taken": "cannot", "not_allowed": "cannot", "not_moved": "cannot", "not_on": "cannot",
    "busy": "busy", "lost": "guided", "nobody": "guided",
}
ADVICE = {
    "way": ("something may be in the way and may move: put a wait of 20 to 30 s before trying the same place again, never try "
            "again at once; the second time wait 60 s; after three failures at the same place, tell the person and go on with "
            "the rest or end"),
    "safety": "never try the same way again",
    "person": "a person took over: the plan has ended",
    "robot": "try once more, then report",
    "cannot": "tell the person it cannot be done; do not make up another way",
    "time": "report; decide whether going on is worth it",
    "busy": "another job has the robot: tell the person, and never stop that job yourself",
    "view": ("the photo does not show what was asked about, so there is no answer yet: choose what would show it (turn back to "
             "how it stood on arrival, turn towards it, go closer, a light), ask the person, or end saying it could not be "
             "seen. too_dark: the light was tried already where there is one, so the same photo again changes nothing"),
    "far": "it may go no further on its own: ask the person whether it may, and only then give the step again",
    "guided": "the person to be shown the way was not there or fell behind: tell whoever asked, or wait and try once more",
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
    "guard_unreachable": "unreachable", "find_nowhere": "unreachable", "no_agent": "not_supported",
    "guide_unavailable": "not_supported", "sentry_bad_until": "not_supported", "guard_bad_until": "not_supported",
    **dict.fromkeys(("patrol_running", "capture_running", "follow_me_running", "find_running", "delivery_running",
                     "guide_running", "guard_running", "sentry_running", "robot_on_its_own", "carrying_shelf"), "busy"),
}
RETRY = {"way", "robot", "time", "guided"}
READS = {"records", "see_photo", "status", "measure", "check_way", "check_self", "recall"}  # only read something: they run without Start and without the controls
AT_ONCE = READS | {"stop_mode"}  # and ending a mode is anyone's, like the stop button
MODES = {"find", "deliver", "guide", "sentry", "guard", "patrol"}  # whole jobs of the cockpit's: they keep their own time
HANDED_OVER = {"sentry", "guard"}  # set going, and the task is over: the assistant does not stay on all night
HANDS_OFF = AT_ONCE | {"volume", "incident", "ask", "notify", "wait", "order", "order_delete"}  # need no controls: the robot does not do anything


HOW_MANY = re.compile(r"幾|多少|數一?數|數量|how many|number of|count|何[台個人脚本枚つ]|いくつ", re.I)


def hands_off(step: P.AssistantStep) -> bool:
    """Needs no controls; a look that does not turn the light on is one more."""
    return step.do in HANDS_OFF or (step.do == "look" and step.lamp is False)


TOO_DARK = {"en": "Too dark to tell.", "zh-TW": "光線過暗，無法判斷。", "ja": "暗くて判断できません。"}
# Asked whether the lights are on, the robot looks without its own: with it on, no photo can tell (2026-12-29).
LIGHTS_ON = re.compile(r"關燈|開燈|沒關燈|燈.{0,6}(關|開|亮|著|暗)|(亮|開|關)著?.{0,2}燈|\b(lights?|lamps?)\b.{0,20}\b(on|off|out)\b|"
                       r"\b(on|off|out)\b.{0,12}\blights?\b|(電気|照明|灯り).{0,8}(消|付|つ|点)", re.I)
# ...but not of a machine's own lamp: "is the light on the printer on" is no question about the room (2026-12-29).
LAMP_OF = re.compile(r"(機|器|螢幕|電腦|主機|面板|按鈕|鍵|插座|電源|指示|警示|警報|狀態|訊號|號誌)(上|裡|內)?面?的?(指示|電源|警示|狀態|小)?燈|"
                     r"\b(printer|copier|machine|device|screen|monitor|computer|server|router|panel|button|indicator|status|power|warning|signal)\b.{0,20}\b(lights?|lamps?|leds?)\b|"
                     r"\b(lights?|lamps?|leds?)\b.{0,8}\b(on|of) (the|a|its) (\w+ )?(printer|copier|machine|device|screen|monitor|computer|server|router|panel|button)\b|"
                     r"(機|器|画面|パソコン|パネル|ボタン|電源|表示|警告)の?.{0,2}(ランプ|灯)", re.I)


def room_lights(question: str) -> bool:
    """Whether it asks if the lights of the place are on."""
    return bool(LIGHTS_ON.search(question)) and not LAMP_OF.search(question)


# Whether a door is open: the room behind a closed glass one is seen as if it were open, and the vision model said "open", sure, of
# seven photos in nine of one (2026-12-29). The lidar measures the bottom rail of it.
DOOR = re.compile(r"門|\bdoors?\b|ドア|扉", re.I)
DOOR_OF = re.compile(r"(冰箱|櫃子?|烤箱|微波爐|洗衣機|車)的?門|\b(fridge|refrigerator|cabinet|cupboard|locker|oven|microwave|car)\b.{0,8}\bdoors?\b|(冷蔵庫|棚|車)の?(ドア|扉)", re.I)
OPEN = re.compile(r"開|开|\bopen\b", re.I)
SHUT = re.compile(r"關|关|閉|没有?開|沒有?(打)?開|[不未]是?(打)?開|\b(closed|shut|not open)\b", re.I)
GLASS = ("The photo alone cannot tell a closed glass door from an open one. To know, move forward a little, facing the doorway: what is "
         "in the way ends the move, and an open door lets the robot on.")
DOOR_NEAR_M = 1.5  # something this near straight ahead of the robot, and the door said to be open


def door_question(question: str) -> bool:
    """Whether it asks if a door one goes through is open or shut."""
    return bool(DOOR.search(question)) and not DOOR_OF.search(question) and bool(OPEN.search(question) or SHUT.search(question))


def says_open(answer: str) -> bool:
    return bool(OPEN.search(answer)) and not SHUT.search(answer)


MAYBE_GLASS = {"en": "It looks open, but something stands {m} straight ahead: it may be a closed glass door.",
               "zh-TW": "看起來是開著的，但正前方 {m}有東西，可能是關著的玻璃門。", "ja": "開いているように見えますが、正面 {m} に何かあります。閉まったガラスのドアかもしれません。"}
LIGHTS_OFF = {"en": "It is dark here: the lights are off.", "zh-TW": "這裡很暗，燈是關著的。", "ja": "ここは暗く、照明は消えています。"}
FIND_SAY = {  # what came of a search, for the person: not found, found
    "en": ("Did not find: {what}", "{what} (seen from {where})"),
    "zh-TW": ("未找到：{what}", "{what}（位於{where}）"),
    "ja": ("見つかりませんでした：{what}", "{what}（{where}から見えました）"),
}
ORDER_LINE = (
    '{"do": "order", "when": {...}, "then": [<steps>], "once": true if it holds for this time only}: keep an order for later, '
    'when they say "every day at", "tomorrow at", "whenever", "if you see", "when the battery"... Nothing in it is done now; '
    'give no other steps unless they also want something now. The sentry goes into one only when they say every night or name days: '
    '"tonight", "from 11 to 5" is no order but a "sentry" step with its "start". '
    '"when" is one of: '
    '{"kind": "time", "times": ["HH:MM"], "days": [0 Monday to 6 Sunday]} or with "date": "YYYY-MM-DD" instead of days: "then" is '
    'what it goes and does, ending with home; what it saw is sent to the notification channels by itself, so add no notify for it; '
    '{"kind": "person", "hours": "any" or "after_hours" (after work)}: on seeing somebody; "then" only notify (it carries the photo), '
    'speak, lights; it does not go looking: say in "reply" that it sees people only while it is out, and that the sentry or the '
    'guard is what watches all night; {"kind": "battery", "below": <percent>}: "then" is [{"do": "home"}]: what it does then is '
    'stopped and it goes home. Said during a job ("this time", "do not wait until the round is over"), it has "once": true, and the '
    "job goes on: give its step again after the order. An order is kept only once they press Start: say in \"reply\" what you "
    "would keep, never that it is set already")
MODE_LINES = {
    "find": '{"do": "find", "what": "<what to look for>", "person": true if it is somebody, "place": "<place id>" or "route": '
            '"<route id>" (where to look; neither: every saved place), "everywhere": true to list all of them}: drive round '
            "looking for something or somebody; it stays by the first it finds, and goes home when there is none. Use it "
            "to find things; do not build it from goto and look",
    "deliver": '{"do": "deliver", "shelf": "<shelf id>", "place": "<place id>", "change": {...}}: bring a shelf to a place, '
               "say so, wait there until somebody has taken it (they rock the shelf or press Received), then take the shelf back and go home. Use it when a "
               "person is to take something from the shelf; only to have the shelf put somewhere, it is move_shelf",
    "guide": '{"do": "guide", "place": "<place id>", "change": {...}}: show the person standing in front of the robot the '
             "way to a place, waiting when they fall behind (a visitor, say)",
    "sentry": '{"do": "sentry", "start": "HH:MM", "until": "HH:MM", "change": {...}}: walk about by itself after hours and tell '
              "when it sees somebody, smoke or somebody lying down; once, from `start` (left out: now) until `until`. Tonight's, "
              "also with a place to be looked at more often (`change`), is this step with its `start`, alone: it waits for its "
              "time and goes home by itself. It is no order, and `reply` calls it none. "
              "Already on, it goes on with the change. The last step of a plan when it starts now",
    "guard": '{"do": "guard", "place": "<place id>" (left out: on its dock), "until": "HH:MM" (left out: until somebody stops it), "change": {...}}: '
             "stand still at one place and tell when somebody comes. Never ask where or until when: what they do not say is left out, and "
             '"reply" says what that comes to (on its dock, until they stop it). The last step of a plan',
}
MODE_LINES = {k: v + (f'. "change" is for this time only, leave out what stays; all it may have: {modes.LINES[k]}'
                      if k in modes.LINES else "") for k, v in MODE_LINES.items()}


@dataclass
class Action:
    do: str
    line: str  # for the model: what it does, with its JSON
    layer: str  # common, feature, robot
    big: bool = False  # adding one is a big change (it waits for Start again)


# Without a looking model a photo is only kept. Not told so, the planning model asked "is anybody there?" took one and
# said that nobody was (2026-12-30).
NOT_SEEN = ('. You never learn what a photo shows: no looking model is set. Asked whether something is there or how it '
            'looks, say in the reply that you can take a photo for them to look at but cannot see it yourself, and that a '
            'looking model is chosen in Settings, Models; never say what is or is not in a photo')


def catalog(r: RobotAdapter, can_look: bool, can_notify: bool = True, can_run: set[str] = frozenset()) -> list[Action]:
    """The actions robot `r` is offered; looking needs a vision model (`can_look`), notifying a channel set up, and
    a mode what it needs (`can_run`, Cockpit.assistant_modes)."""
    f = r.features
    out: list[Action] = []
    nav = "navigation" in f
    if nav:
        out.append(Action("goto", '{"do": "goto", "place": "<place id>"}: drive to a saved place (it leaves its dock '
                          'by itself first); "via": ["<place id>", ...] when they say which places to pass on the way', "common", big=True))
    out += [
        Action("wait", '{"do": "wait", "seconds": <1 to 600>}: wait where it is', "common"),
        Action("turn", '{"do": "turn", "degrees": <-360 to 360, positive to the left>} or {"do": "turn", "place": '
               '"<place id>"} to face a place, with "as_saved": true the way that place is saved to face: turn on the spot', "common"),
        Action("status", '{"do": "status"}: read where it is, its battery and what it is doing', "common"),
        Action("ask", '{"do": "ask", "question": "<to the person>", "options": ["<answer>", ...], "default": "<what '
               'it does if nobody answers>"}: ask whoever watches and wait for the answer (2 minutes at most)'
               + ('; "aloud": true to say it out loud too, answered on the page' if "speech" in f else ""), "common"),
    ]
    if can_notify:
        out.append(Action("notify", '{"do": "notify", "text": "<message>"}: send a message to the notification channels, '
                          "with the latest photo", "common"))
    behind = '; "camera": "back" for what is behind it' if any(c.role == "back" for c in r.cameras) else ""
    out += small_steps(r, can_look, nav) + chores(r, nav, can_run)
    if r.cameras:
        out.append(Action("photo", '{"do": "photo"}: take a photo with the front camera and keep it' + behind
                          + ("" if can_look else NOT_SEEN), "feature"))
        if can_look:
            out += [
                Action("look", '{"do": "look", "question": "<about what the camera sees>"}: take a photo and answer '
                       "the question from it (open questions too), from where it stands, on its dock too: enough for \"what do you see?\"; "
                       "says when it cannot tell. Name the thing in full in the "
                       "question (\"the meeting room's door\", not \"the door\"). In the dark it turns the front light on by itself, "
                       "waits for the camera and puts it back: no lights step for it; add \"lamp\": false when they want no light" + behind, "feature"),
                Action("look_around", '{"do": "look_around", "question": "<optional>"}: turn round on the spot, a '
                       "photo every 90 degrees, answering the question for each: only when they ask for all round. On its dock it "
                       "cannot turn and sees ahead only", "feature"),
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
                Action("return_shelf", '{"do": "return_shelf", "shelf": "<shelf id>"}: take a shelf back to its own spot (not the dock)',
                       "feature")]
    if nav:
        out.append(Action("patrol", '{"do": "patrol", "route": "<route id>"}: run a saved patrol route from start to '
                          "end", "feature", big=True))
    out += [Action(do, line, "feature", big=True) for do, line in MODE_LINES.items() if do in can_run]
    if on := [do for do in (*MODE_LINES, "patrol", "follow") if do in can_run or do == "patrol" and nav]:
        out.append(Action("stop_mode", '{"do": "stop_mode"}: end the mode that is on now (a guard, the sentry, a patrol, a search...), when they '
                          "want it off, over or stopped (停止警戒, 關掉哨兵). It is done at once, and nothing else in this list does it: "
                          "without this step nothing is turned off", "common"))
    out.append(Action("records", '{"do": "records", "about": "sentry|patrols|health|incidents|finds|deliveries|tasks", "span": '
                      '"last_night|today|yesterday|this_week|last_week|last_7_days|last_30_days"} (or "date": "YYYY-MM-DD" '
                      "for one day): read what the cockpit has on record (what the sentry saw, patrols and the stops "
                      "they missed, errors and battery, incidents; tasks: what you were asked to do in the conversations and what came of it, for \"what did you do today\" one step for tasks and one for patrols); the robot does not move", "common"))
    out += [Action("order", ORDER_LINE, "common", big=True),
            Action("order_delete", '{"do": "order_delete", "order": "<standing order id>"}: end a standing order. To change '
                   "one, delete it and make another", "common", big=True)]
    for a in robot_actions(r):
        out.append(Action("robot", f'{{"do": "robot", "action": "{a["name"]}", "args": {json.dumps(a.get("params", {}))}}}: '
                          f'{a["line"]}', "robot"))
    return out


# What each action takes, for a caller that asks for a schema (GET /api/agent/actions): needed ones first, "?" may be left out.
TAKES = {
    "goto": "place via?", "wait": "seconds", "turn": "degrees? place? as_saved?", "status": "", "ask": "question options? default? aloud?", "notify": "text",
    "photo": "camera?", "see_photo": "photo question?", "look": "question camera? lamp?", "look_around": "question?", "home": "", "speak": "text", "lights": "light on",
    "move_shelf": "shelf place", "return_shelf": "shelf", "patrol": "route change?", "records": "about span? date?", "stop_mode": "", "robot": "action args?",
    "find": "what? person? change?", "deliver": "shelf place text? change?", "guide": "place change?", "sentry": "start? until? change?", "guard": "place? start? until? change?",
    "move": "meters slow?", "go_back": "", "measure": "", "check_way": "meters? place?", "locate": "what camera?", "face": "what? person?",
    "approach": "what? person? distance? slow?", "other_side": "what degrees?", "watch": "seconds?", "save_place": "text", "incident": "text", "check_self": "",
    "relocalize": "", "follow": "seconds?", "volume": "level", "put_down": "", "recall": "what?", "goto_thing": "what", "explore": "what seconds?",
}


def schema(do: str) -> dict:
    """An action's arguments as a JSON schema, from the step's own fields."""
    doc = P.AssistantStep.model_json_schema()  # the class holds itself (an order's steps), so it is among its own definitions
    fields = doc.get("properties") or doc["$defs"]["AssistantStep"]["properties"]
    takes = TAKES.get(do, "").split()
    def plain(name: str) -> dict:
        f = {k: v for k, v in fields[name].items() if k not in ("title", "default")}
        some = [x for x in f.pop("anyOf", []) if x.get("type") != "null"]
        return {**f, **some[0]} if some else f
    return {"type": "object", "properties": {t.rstrip("?"): plain(t.rstrip("?")) for t in takes}, "required": [t for t in takes if not t.endswith("?")]}


def small_steps(r: RobotAdapter, can_look: bool, nav: bool) -> list[Action]:
    """The short moves and measurements of fine.py: driving and the lidar are enough for most; finding a thing takes a camera
    and a vision model."""
    out = [
        Action("move", '{"do": "move", "meters": <0.05 to 1 forward, -0.05 to -0.5 back>}: drive that far straight on ("a little" is 0.3), '
               '"slow": true to creep; further than 1 m is several of them', "common"),
        Action("go_back", '{"do": "go_back"}: back to where it stood before its last move ("go back to where you were")', "common"),
        Action("measure", '{"do": "measure"}: how far the nearest things are ahead, left and right of it, now', "common"),
        Action("check_way", '{"do": "check_way", "meters": <forward, back when negative>} or {"do": "check_way", "place": "<place id>"}: whether '
               "it could drive that far or get to that place, how far the drive is and how long it takes; it does not move", "common"),
    ]
    if r.cameras and can_look:
        out += [
            Action("locate", '{"do": "locate", "what": "<a thing it can see, in full>"}: which way and how far off that thing is; it does not move', "feature"),
            Action("face", '{"do": "face", "what": "<thing>"} or {"do": "face", "person": true}: turn until that thing, or a person, is '
                   "straight ahead, looking round for it", "feature"),
            Action("approach", '{"do": "approach", "what": "<thing>", "distance": <how far from it to stop, 0.5 unless they say>} or with "person": true: '
                   "drive up to something it can see that is no saved place", "feature"),
        ]
        if nav:
            out.append(Action("other_side", '{"do": "other_side", "what": "<thing>", "degrees": <how far round it, 90 unless they say, 180 for behind it>}: '
                              "drive round something it can see and look at it from there", "feature"))
        if nav:
            out += [
                Action("recall", '{"do": "recall", "what": "<thing, or leave it out for all>"}: where it saw a thing before ("where was the bin?"); it does not move', "feature"),
                Action("goto_thing", '{"do": "goto_thing", "what": "<thing>"}: drive to where it saw that thing before', "feature", big=True),
                Action("explore", '{"do": "explore", "what": "<thing>"}: drive about the open floor, not only the saved places, until it sees that thing: '
                       "only when they ask it to look everywhere, or a find at the places did not have it", "feature", big=True),
            ]
    return out


def chores(r: RobotAdapter, nav: bool, can_run: set[str]) -> list[Action]:
    """What chores.py does, for a robot that can."""
    f = r.features
    out = [
        Action("watch", '{"do": "watch", "seconds": <3 to 120, 10 unless they say>}: stand still and look out for anything that moves', "common"),
        Action("incident", '{"do": "incident", "text": "<what is wrong, in full>"}: write something down for somebody to see to, with a photo, only when they ask for it', "common"),
        Action("check_self", '{"do": "check_self"}: whether its own sensors, cameras, battery and notifications are in order', "common"),
    ]
    if nav:
        out.append(Action("save_place", '{"do": "save_place", "text": "<name>"}: keep where it stands now as a new saved place of that name; a name they did not give is asked for first', "common"))
    if "relocalize" in f:
        out.append(Action("relocalize", '{"do": "relocalize"}: find itself on the map again, when it is not where the map shows it', "feature"))
    if "follow" in can_run:
        out.append(Action("follow", '{"do": "follow"}: follow the person in front of it until they say stop ("seconds" when they say how long)', "feature"))
    if "volume" in f:
        out.append(Action("volume", '{"do": "volume", "level": <0 to 10>}: how loud it speaks', "feature"))
    if "put_down" in f:
        out.append(Action("put_down", '{"do": "put_down"}: set the shelf it carries down right where it stands', "feature"))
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
            now: str, can_notify: bool = True, can_run: set[str] = frozenset(),
            orders: list = ()) -> dict:
    """What the assistant's models are told about robot `r` (assistant.py)."""
    acts = catalog(r, can_look, can_notify, can_run)
    return {"robot": describe(r, name), "now": now, "time": datetime.now().strftime("%Y-%m-%d (%A) %H:%M"),
            "actions": [a.line for a in acts], "dos": [a.do for a in acts],
            "robot_actions": [a["name"] for a in robot_actions(r)],
            "places": [(p.id, p.name, notes.get(p.id, "")) for p in places if p.id != DOCK],
            "routes": [(rt.id, rt.name) for rt in routes],
            "orders": list(orders),
            "shelves": [(sh.id, sh.name) for sh in shelves] if "shelves" in r.features else []}


def reason_of(code: str) -> str:
    return code if code in REASONS else NOTE_REASON.get(code, "robot_error" if code else "")


def is_way(code: str) -> bool:
    """It did not get there because of the way: blocked, stuck, none to be found."""
    return REASONS.get(reason_of(code)) == "way"


def _grey(jpg: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(jpg)).convert("L").resize((64, 36)), dtype=float)


def brightness(jpg: bytes) -> float:
    return float(_grey(jpg).mean())


def middle(jpg: bytes) -> float:
    return float(np.median(_grey(jpg)))


def is_dark(jpg: bytes, dark: float) -> bool:
    return middle(jpg) < dark


def too_dark(jpg: bytes, dark: float) -> bool:
    return float((_grey(jpg) >= 0.75 * dark).mean()) < SEEN_SHARE


@dataclass(frozen=True)
class Earlier:
    """What photos taken earlier say to a question."""
    at: float | None  # when the photo was taken; None: there is none
    answer: str = ""  # "": they do not show it
    photo: str | None = None


def place_name(place, lang: str) -> str:
    """A place's name as people read it. The dock's is the page's word for it: the robot's own name for it is in the
    language its maker set."""
    return ALERT_TEXT.get(lang, ALERT_TEXT["en"])["dock"] if place.id == DOCK else place.name


def report(result: str, reason: str = "", note: str = "", found: str = "", photo: str | None = None,
           new: bool = False, started: float = 0.0, robot: str = "", photos: list[str] | None = None) -> P.StepReport:
    reason = reason_of(reason) if result in ("failed", "stopped") else reason
    return P.StepReport(result=result, reason=reason, retry=REASONS.get(reason, "") in RETRY, note=note[:1200 if photos else 300],
                        found=found[:records.MAX_CHARS], photo=photo, photos=photos or [], new=new, robot=robot,
                        seconds=round(time.monotonic() - started, 1) if started else 0.0)


class Doer(Fine, Chores, Finding):
    """Does one step at a time as page `page`, for the assistant (assistant.py)."""

    def __init__(self, ck: Cockpit, photos: Path, lang: Callable[[], str]):
        self.ck, self.photos, self.lang = ck, photos, lang
        self.stood: tuple | None = None  # (x, y, yaw) where it last arrived
        self.paused: str | None = None  # the route of a patrol paused because the person said something
        self._fine_start()
        self.things = Things(Path(photos).parent.parent)

    def __call__(self, page: str, step: P.AssistantStep, stopped: Callable[[], bool], task: str) -> P.StepReport:
        t0 = time.monotonic()
        ck = self.ck
        if step.do not in {a.do for a in catalog(ck.robot, ck.models.can_look(), ck.alerts.channels.ready(),
                                                  ck.assistant_modes())} | {"point", "see_photo"}:
            return report("failed", "not_supported", f"this robot cannot {step.do}", started=t0, robot=self.robot_now())
        if not hands_off(step) and not ck.teleop.take(page):
            return report("stopped", "taken_over", "somebody else has the controls", started=t0)
        if self.paused and not hands_off(step) and not (step.do == "patrol" and step.route == self.paused):
            self.let_go("patrol_ended")  # something else instead of the patrol: it ends where the robot is
        self._fine_task(page if page.startswith("agent:") else task)
        before, docked = self._pose(), ck._on_dock()
        if not docked and ck.robot.lidar is not None and ck.robot.waking():  # it stood with its sensors resting
            wait_while(lambda: time.time() - ck.robot.get("scan")[0] > 1.0 and ck.robot.waking(), stopped, WAKE_S)
        try:
            with only_while(lambda: not stopped()):  # stopped while it plans the way: it does not set off after that
                rep = getattr(self, f"_{step.do}")(page, step, stopped, task)
            if step.do not in ("go_back", "look_around", "see_photo"):
                self._was(before, docked)
            if step.do in ("goto", "point", "home"):
                self.stood = ck.robot.get("pose")[1]
                self._arrived(self.stood)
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
        if left := self._way_left(pose):
            bits.append(left)
        if (busy := ck.busy_with()) is not None:
            bits.append(self._mode_now() or busy.replace("_", " "))
        if (s := ck.sentry.state()) is not None:
            bits.append(f"the sentry (a mode) is on, until {time.strftime('%m-%d %H:%M', time.localtime(s.until))}, now {s.phase}, "
                        + (f"something seen {s.events} times so far" if s.events else "nothing seen so far"))
        if (o := ck.sentry.planned()) is not None:
            bits.append(f"the sentry is set to start at {time.strftime('%m-%d %H:%M', time.localtime(o.at))}")
        return ", ".join(bits)

    def _way_left(self, pose) -> str:
        """The rest of the drive under way, as the page counts it: how far, and about how long."""
        ck = self.ck
        p = ck.route.progress
        if p is None or pose is None:
            return ""
        way = [tuple(pose[:2]), *p.corners[p.leg - 1:]]
        m = sum(math.dist(a, b) for a, b in zip(way, way[1:], strict=False))
        s = max(5, round(m / max(ck.robot.nav_speed, 0.05) / 5) * 5)
        return f"driving to {p.name or ('its dock' if p.kind == 'home' else 'a point')}, {m:.1f} m to go, about {s} s"

    def _mode_now(self) -> str:
        """The mode that has the robot as a person would ask about it: where, since when, until when, what came of it. "" for
        one without more to say than its name."""
        ck, clock = self.ck, lambda at: time.strftime("%H:%M", time.localtime(at))
        if (g := ck.guard.state()) is not None and (kept := ck.guard.session) is not None:
            where = "on its dock" if g.spot is None else f"at {self.nearest(g.spot[0], g.spot[1]) or 'a point on the map'}"
            seen = [x for x in kept.sightings if x.verdict != "not_person"]
            return (f"standing guard {where} since {clock(kept.started)}, {f'until {clock(g.until)}' if g.until else 'until somebody stops it'}"
                    + {"going": " (on its way there)", "charging": " (charging for a while)", "returning": " (on its way back there)", "going_home": " (over now: only driving back to its dock)"}.get(g.phase, "")
                    + (f", somebody seen {len(seen)} times so far, last at {clock(seen[-1].at)}" if seen else ", nobody seen so far"))
        if (p := ck.patrol.live) is not None:
            at = "going home" if p.phase == "going_home" else f"at stop {min(p.index + 1, len(p.stops))} of {len(p.stops)}"
            return (f"on the patrol {p.name} since {clock(p.started)}, {at}{', paused' if p.phase == 'paused' else ''}, "
                    + (f"{p.findings} things noticed so far" if p.findings else "nothing noticed so far"))
        if (f := ck.follow.live) is not None:
            return "following somebody" + (", who is out of sight" if f.phase in ("lost", "searching") else "")
        if (d := ck.delivery.live) is not None:
            return f"delivering {d.shelf_name} to {d.to_name}, now " + {
                "fetching": "fetching it", "carrying": "carrying it there", "waiting": f"waiting there since {clock(d.since)} for somebody to take things",
                "returning": "taking it back"}[d.phase]
        if (w := ck.guide.live) is not None:
            return f"showing somebody the way to {w.to_name}"
        if (s := ck.finder.live) is not None:
            return f"looking for {s.what}, " + ("on its way back" if s.phase == "returning" else f"at place {min(s.place + 1, s.places)} of {s.places}") + (
                f", found {len(s.found)} so far" if s.found else ", not found so far")
        return ""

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
        dist, name = math.hypot(best.x - x, best.y - y), place_name(best, self.lang())
        return name if dist < 1.5 else f"{name} ({dist:.0f} m away)"

    def _failed(self, res: P.ResultMsg | None) -> str:
        if res is None or res.ok:
            return ""
        e = res.error
        return (e.note.code if e and e.note else "") or (e.detail if e else "") or "robot_error"

    def _wait_route(self, stopped, note: str) -> P.StepReport:
        ck = self.ck
        if ck.own_home == ck.route.run_id:  # the robot's own way home: no route to watch
            ok = ck._route_end(GO_S, stopped)[0] == "arrived"
            if stopped() and not ok:
                self._halt(ck.route.run_id)
                return report("stopped", "interrupted", "stopped on the way")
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
                self._halt(run)
                return report("stopped", "interrupted", "stopped on the way")
            if time.monotonic() > end:
                self._halt(run)
                return report("failed", "timeout", f"{note}: took too long")

    def _halt(self, run: int) -> None:
        """Stand still: the cockpit's route `run` and the command the robot is at. Ending the route alone leaves the robot driving
        to where it was last sent (2026-12-29: told to wait, it said it had stopped and drove 4.6 m on). Not when the plan itself
        was stopped: whoever did that has stopped the robot, and may have sent it somewhere else since."""
        ck = self.ck
        if ck.route.run_id != run:
            return
        if ck.assistant.stopping:
            ck.route.cancel()
        else:
            ck._halt()

    def _leave_dock(self, stopped) -> P.StepReport | None:
        ck = self.ck
        if not ck._on_dock():
            return None
        ck.teleop.depart(None)
        if not wait_while(ck._on_dock, stopped, 30.0) and not stopped():
            return report("failed", "robot_error", "could not leave the dock")
        wait_while(lambda: True, stopped, 2.0)  # it has left the dock: let it settle before it is sent on
        if stopped():
            self._halt(ck.route.run_id)
            return report("stopped", "interrupted")
        return None

    def picture(self) -> bytes | None:
        """What the front camera sees now, people masked, to send with an alert."""
        got = self._frame()
        if got is None:
            return None
        boxes = self._people(got[0])
        return privacy.mask(got[0], boxes) if boxes else got[0]

    def _frame(self, camera: str = "front") -> tuple[bytes, tuple] | None:
        """The camera's picture now and where the robot is; a camera that rests or only sends while watched is watched for it."""
        _, jpg = self.ck.robot.fresh(camera, FRAME_OLD_S)
        _, pose = self.ck.robot.get("pose")
        if jpg is None:
            return None
        return jpg, tuple(pose) if pose is not None else ()

    def _steady(self, stopped, before: float | None = None, camera: str = "front") -> None:
        """Wait until the camera has settled: its brightness stays the same for STEADY_S. `before`: how bright it was
        before a light went on, which takes a moment to be seen (cameras and lights differ, so it is measured)."""
        t0, seen = time.monotonic(), []
        while (now := time.monotonic()) - t0 < LIGHT_MAX_S and not stopped():
            got = self._frame(camera)
            if got is not None:
                seen.append((now, brightness(got[0])))
                last = [b for t, b in seen if t >= now - STEADY_S]
                changed = before is None or abs(last[-1] - before) > 0.25 * max(before, 8.0) or now - t0 > LIGHT_SHOWS_S
                if changed and seen[0][0] <= now - STEADY_S and max(last) - min(last) <= max(STEADY * max(last), 2.0):
                    return
            time.sleep(0.15)

    @contextmanager
    def _lit(self, step: P.AssistantStep, stopped):
        """With the front light on while the picture is dark, where the robot has one and nobody said not to; put back
        after. Set also when it is said to be on already: some robots turn it off by themselves."""
        side = step.camera or "front"
        got, before = self._frame(side), None
        if (got is not None and step.lamp is not False and not room_lights(step.question or "") and f"lights_{side}" in self.ck.robot.features
                and is_dark(got[0], self.ck.cfg.assistant_dark)):
            try:
                before = self.ck._light(side, 255)
            except Exception as e:  # noqa: BLE001  without its light it looks as it is
                print(f"{time.strftime('%H:%M:%S')} assistant: the light did not go on: {type(e).__name__}", flush=True)
            else:
                self._steady(stopped, brightness(got[0]), side)
        try:
            yield before is not None
        finally:
            if before is not None:
                try:
                    self.ck._light(side, before)
                except Exception as e:  # noqa: BLE001
                    print(f"{time.strftime('%H:%M:%S')} assistant: the light was not put back: {type(e).__name__}", flush=True)

    def _turned(self) -> str:
        """How the robot stands against how it stood when it got here: a model that turned it may forget."""
        _, pose = self.ck.robot.get("pose")
        if pose is None or self.stood is None or math.hypot(pose[0] - self.stood[0], pose[1] - self.stood[1]) > 0.7:
            return ""
        off = round(math.degrees(math.atan2(math.sin(pose[2] - self.stood[2]), math.cos(pose[2] - self.stood[2]))))
        return (f"It now faces {abs(off)} degrees to the {'left' if off > 0 else 'right'} of how it stood when it arrived."
                if abs(off) >= 20 else "")

    def _keep(self, task: str, jpg: bytes, pose: tuple = (), camera: str = "front") -> str:
        """Keep a photo for the drawer, people masked as patrol photos are."""
        boxes = self._people(jpg, camera)
        name = self._save(task, privacy.mask(jpg, boxes) if boxes else jpg)
        cam = next((c for c in self.ck.robot.cameras if c.role == camera), None)
        if pose and cam is not None:  # it may answer a question later (earlier.py)
            (x, y), = to_world(np.array([[cam.x, cam.y]]), *pose)
            earlier.keep(self.photos / task / name, time.time(), float(x), float(y), pose[2] + cam.yaw, self.ck.map_id, len(boxes))
        return name

    def _save(self, task: str, jpg: bytes) -> str:
        d = self.photos / task
        d.mkdir(parents=True, exist_ok=True)
        name = f"{len(list(d.glob('*.jpg'))) + 1:02d}.jpg"
        (d / name).write_bytes(jpg)
        return name

    def _people(self, jpg: bytes, camera: str = "front") -> list:
        """People to mask, as in patrol photos: those the robot saw, and always those the cockpit's own detector finds
        in this frame and in each tile of it. On 2026-12-22 the robot saw only the person near it, and one seated in
        a cubicle further off was kept unmasked; the tiles find people a few dozen pixels tall (50 ms a photo)."""
        _, det = self.ck.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == camera]
        if self.ck.people is not None:
            try:
                boxes += list(self.ck.people(jpg, True))
            except Exception:  # noqa: BLE001  the robot's own boxes still apply
                pass
        return boxes

    def _hidden_by_people(self, jpg: bytes, camera: str) -> str:
        """Said with a photo in which somebody stands so near that a good part of it is them."""
        boxes = self._people(jpg, camera)
        if not boxes:
            return ""
        w, h = Image.open(io.BytesIO(jpg)).size
        near = max(boxes, key=lambda b: b[2] * b[3])
        return "Somebody stands close in front of the camera and hides part of the view: they may move on." if near[2] * near[3] > HIDES * w * h else ""

    def _spin(self, angle: float, stopped) -> P.StepReport | None:
        """Turn by `angle` (rad, positive left); None when it went."""
        ck = self.ck
        if abs(angle) < math.radians(3):
            return None
        if ck._on_dock():
            return report("failed", "on_dock", "it cannot turn on its dock. \"home\" is that dock; only going to a place leaves it")
        _, status = ck.robot.get("status")
        if status and status["shelf"]:
            return report("failed", "not_allowed", "it carries a shelf, and with one on board it only drives to places: no turning, no small steps. Set it down first")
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
        self._relight(stopped)
        return None

    def _relight(self, stopped) -> None:
        """The front light on again where turning put it out: some robots do that by themselves (kachaka.py, TOF_LIGHT_S)."""
        on = getattr(getattr(self.ck, "lights", None), "front", None)
        if not on:
            return
        time.sleep(SETTLE_S)
        got = self._frame()
        if got is None or not is_dark(got[0], self.ck.cfg.assistant_dark):
            return
        try:
            self.ck._light("front", on)
        except Exception as e:  # noqa: BLE001  without its light it looks as it is
            print(f"{time.strftime('%H:%M:%S')} assistant: the light did not go on again: {type(e).__name__}", flush=True)
        else:
            self._steady(stopped, brightness(got[0]))

    def _asked(self, question: str, jpg: bytes, where: str, masked: int = 0) -> tuple[str, bool, bool, str]:
        """What the vision model says of a photo: the answer, whether it is sure, whether what was asked about is in it, and
        what is there instead."""
        from .assistant import LANGUAGES  # noqa: PLC0415
        cam = next((c for c in self.ck.robot.cameras if c.role == "front"), None)
        system = LOOK_SYSTEM.format(height=round((cam.z if cam else 0.1) * 100), language=LANGUAGES.get(self.lang(), "English"),
                                    where=where, masked=MASKED.format(n=masked) if masked else "")
        doc = json.loads(self.ck.assistant.models.ask("look", system, question, [jpg]))
        return str(doc.get("answer", "")).strip(), doc.get("sure", True) is not False, doc.get("seen", True) is not False, str(doc.get("instead") or "").strip()[:300]

    def from_earlier(self, place_id: str, question: str, task: str, hours: float) -> Earlier:
        """Answer a question about a place from the photos taken there in the last `hours`: the latest that shows it.
        Raises when the vision model fails."""
        ck = self.ck
        place = next(p for p in ck.places if p.id == place_id)
        note = ck.place_notes.all().get(place.id, "")
        where = f", near the place called {place_name(place, self.lang())}" + (f" ({note})" if note else "")
        shots = earlier.of_place(ck.patrol_store, self.photos, ck.map_id, place.x, place.y, place.theta, hours,
                                 lambda path: min(1.0, middle(path.read_bytes()) / max(ck.cfg.assistant_dark, 1.0)))
        for shot in shots:
            jpg = shot.path.read_bytes()
            if is_dark(jpg, ck.cfg.assistant_dark):  # there may be a lit one from before; else better go than guess
                continue
            answer, sure, seen, _ = self._asked(question, jpg, where, shot.masked)
            if door_question(question) and says_open(answer):  # perhaps through the glass: better go and measure
                continue
            if answer and sure and seen:
                return Earlier(shot.at, answer, self._save(task, jpg))
        return Earlier(max((s.at for s in shots), default=None))

    def _look_at(self, task: str, question: str, lit: bool = False, camera: str = "front") -> P.StepReport:
        got = self._frame(camera)
        if got is None:
            return report("failed", "no_camera", "the camera gave no picture")
        jpg, pose = got
        name = self._keep(task, jpg, pose, camera)
        facts = " ".join(x for x in (self._hidden_by_people(jpg, camera), f"The {camera} light was on for this photo." if lit else "", "It was taken behind the robot." if camera == "back" else self._turned()) if x)
        about_lights = room_lights(question) and not lit and not getattr(getattr(self.ck, "lights", None), camera, 0)
        if about_lights and too_dark(jpg, self.ck.cfg.assistant_dark):
            said = LIGHTS_OFF.get(self.lang(), LIGHTS_OFF["en"])
            return report("ok", note=said, found=f"{question} {said}\n{facts}".strip(), photo=name, new=True)
        if too_dark(jpg, self.ck.cfg.assistant_dark):  # a model finds something to say about black
            said = TOO_DARK.get(self.lang(), TOO_DARK["en"])
            return report("unsure", "too_dark", said, found=f"{question} {said}\n{facts}".strip(), photo=name, new=True)
        try:
            answer, sure, seen, instead = self._asked(question + (self._lights_seen(jpg) if about_lights else ""), jpg, self._where())
        except Exception as e:  # noqa: BLE001
            return report("failed", "no_answer", f"the vision model gave no answer ({type(e).__name__})", photo=name)
        if not answer:
            return report("failed", "no_answer", "the vision model gave no answer", photo=name)
        if seen and camera == "front" and door_question(question) and says_open(answer):
            near = (self._gaps() or {}).get("ahead")
            if near is not None and near < DOOR_NEAR_M:
                answer, sure = MAYBE_GLASS.get(self.lang(), MAYBE_GLASS["en"]).format(m=self._m(near)), False
                facts = f"{GLASS}\n{facts}"
        if not seen:  # whatever it answered: what it was asked about is not in the picture
            facts = f"What was asked about is not in this photo.{f' It shows: {instead}' if instead else ''}\n{facts}"
            if not is_dark(jpg, self.ck.cfg.assistant_dark):
                facts += "\nThe photo is bright enough: the dark is not why."
        return report("ok" if sure and seen else "unsure", "" if seen else "not_in_view", answer,
                      found=f"{question} {answer}\n{facts}".strip(), photo=name, new=True)

    def _lights_seen(self, jpg: bytes) -> str:
        """What a photo taken without the robot's own light tells of the room's: its lamps are seldom in the picture itself."""
        dark = is_dark(jpg, self.ck.cfg.assistant_dark)
        return (" (Taken without the robot's own light, and the picture is " + ("dark: the lights here are off, though one further away may be on"
                if dark else "light: by day it may be daylight, otherwise lights are on") + ". Tell by how light the place is; the lamps themselves need not be in the picture.)")

    # ---------- the actions ----------
    def _goto(self, page, step, stopped, task):
        if (r := self._leave_dock(stopped)) is not None:
            return r
        if step.via:
            spot = {p.id: p for p in self.ck.places}
            p, via = spot.get(step.place or ""), [spot[v] for v in step.via if v in spot]
            if p is None or len(via) < len(step.via):
                return report("failed", "unreachable", "one of the places is gone")
            res = self.ck.go(p.x, p.y, Finish(kind="place", place=p.id), p.name, via=[(q.x, q.y) for q in via])
            if not res.ok:
                return report("failed", res.detail or "route_failed", f"no way there past {', '.join(q.name for q in via)}")
            return self._way(task, stopped, f"went to {p.name} past {', '.join(q.name for q in via)}")
        if why := self._failed(self.ck.handle(page, P.GotoMsg(t="goto", id=step.place or ""))):
            at = next((p for p in self.ck.places if p.id == step.place), None)
            if at is not None and REASONS.get(NOTE_REASON.get(why, why)) == "way" and (spot := doable.before_shelf(self.ck, at)) is not None:  # under the shelf there
                return self._drive_to(*spot, at.name, stopped) or report("ok", note=f"went up to the shelf at {at.name}, and faces it")
            return report("failed", why, f"could not set off for {step.name or step.place}: {why.replace('_', ' ')}")
        said = f"went to {step.name or step.place}"
        began = time.time()  # the clock of the alert
        r = self._way(task, stopped, said)
        # Held back at the corner of a keep-out zone the robot cut on its own way: from where it stands now the way is another.
        if r.result == "failed" and getattr(self.ck.teleop, "zone_alert_at", 0.0) > began and not stopped() \
                and not self._failed(self.ck.handle(page, P.GotoMsg(t="goto", id=step.place or ""))):
            r = self._way(task, stopped, said)
        return r

    def _way(self, task: str, stopped, note: str) -> P.StepReport:
        """The drive's end; one that did not get there comes with a photo of what is ahead on the way it was to go: having
        tried again and again it looks anywhere."""
        r = self._wait_route(stopped, note)
        if r.result == "failed" and REASONS.get(r.reason) == "way" and any(c.id == "front" for c in self.ck.robot.cameras):
            try:
                _, pose = self.ck.robot.get("pose")
                yaw = onward(self.ck.route.planned, pose)
                if yaw is not None and abs(turn := wrap(yaw - pose[2])) > SHUT_TURN and not stopped() \
                        and not (self.ck.robot.get("status")[1] or {}).get("shelf"):
                    self._spin(turn, stopped)
                r = self._told_door(r, stopped, task)
            except Exception as e:  # noqa: BLE001  the drive's end is what counts
                print(f"{time.strftime('%H:%M:%S')} assistant: no photo of the way: {type(e).__name__}", flush=True)
        return r

    def _point(self, page, step, stopped, task):
        if (r := self._leave_dock(stopped)) is not None:
            return r
        msg = P.GotoPoseMsg(t="goto_pose", x=step.x or 0.0, y=step.y or 0.0, yaw=step.yaw, name=step.name)
        if why := self._failed(self.ck.handle(page, msg)):
            return report("failed", why, f"could not set off: {why.replace('_', ' ')}")
        return self._wait_route(stopped, f"went to {step.name or 'the point'}")

    def _home(self, page, step, stopped, task):
        if self.ck._on_dock():
            return report("ok", note=self._c("docked"))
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
            angle = wrap((p.theta if step.as_saved else math.atan2(p.y - pose[1], p.x - pose[0])) - pose[2])
            what = f"turned the way {p.name} is saved to face" if step.as_saved else f"turned to face {p.name}"
        else:
            angle = math.radians(step.degrees or 0.0)
            what = f"turned {abs(round(step.degrees or 0))}° {'left' if angle > 0 else 'right'}"
        return self._spin(angle, stopped) or report("ok", note=what)

    def _status(self, page, step, stopped, task):
        now = self.robot_now()
        return report("ok", note=now, found=now, new=True)

    def _records(self, page, step, stopped, task):
        return report("ok", note="read the records", found=records.read(self.ck, step, self.lang()), new=True)

    def _order(self, page, step, stopped, task):
        ck = self.ck
        if step.when is None or ck.orders.add(ck.assistant.sentence(), step.when, step.then, bool(step.once),
                                              ck.names.get(page) or "", self.lang()) is None:
            return report("failed", "not_supported", "there are too many standing orders: delete one first")
        return report("ok", note="the order is kept")

    def _order_delete(self, page, step, stopped, task):
        return report("ok", note="the order is deleted") if self.ck.orders.store.remove(step.order or "") else report(
            "failed", "not_supported", "that order is gone already")

    def _ask(self, page, step, stopped, task):
        if step.aloud and "speech" in self.ck.robot.features:
            self.ck.robot.speak(step.question or "")
        answer = self.ck.assistant.ask_person(step, stopped)  # waits, with the drawer showing the question
        if answer is None:
            return report("stopped", "interrupted")
        choice, by, timed_out = answer
        if timed_out:
            return report("ok", note=f"nobody answered: {step.default}", found=f"Nobody answered in time; do what you "
                          f"said you would: {step.default}", new=True)
        self._arrived(self.ck.robot.get("pose")[1])  # they were asked: from here on it may move about here
        return report("ok", note=f"{by or 'somebody'} answered: {choice}", found=f"The person answered: {choice}", new=True)

    def _notify(self, page, step, stopped, task):
        ck = self.ck
        if not ck.alerts.channels.ready():
            return report("failed", "no_channel", "no notification channel is set up")
        d = self.photos / task
        last = sorted(d.glob("*.jpg"))[-1] if task and d.exists() and any(d.glob("*.jpg")) else None
        ck.alerts.channels.post(False, {"title": (step.text or "")[:250]}, last.read_bytes() if last else None)
        return report("ok", note=self._c("sent"))

    def _photo(self, page, step, stopped, task):
        with self._lit(step, stopped):
            camera = step.camera or "front"
            if camera == "front" and self._failed(self.ck.handle(page, P.PhotoMsg(t="photo"))):
                return report("failed", "no_camera", "the camera gave no photo")
            got = self._frame(camera)
        if got is None:
            return report("failed", "no_camera", "the camera gave no photo")
        name = self._keep(task, *got, camera=camera)
        return report("ok", note=self._c("photo"), photo=name,
                      found="" if self.ck.models.can_look() else "Nobody has looked at this photo: what it shows is not known.")

    def still(self, step: P.AssistantStep) -> bool:
        """A look from where the robot stands that does nothing to it: the picture is light enough without its light."""
        if step.do != "look":
            return False
        side = step.camera or "front"
        if step.lamp is False or f"lights_{side}" not in self.ck.robot.features:
            return True
        got = self._frame(side)
        return got is None or not is_dark(got[0], self.ck.cfg.assistant_dark)

    def _look(self, page, step, stopped, task):
        with self._lit(step, stopped) as lit:
            return self._look_at(task, step.question or "What do you see?", lit, step.camera or "front")

    def _see_photo(self, page, step, stopped, task):
        """A photo of the conversation once more (masked as it was kept)."""
        f = self.photos / step.shot
        if not step.shot or not f.is_file():
            return report("failed", "no_camera", "that photo is no longer kept", found="That photo is no longer kept.", new=True)
        if not step.question:  # they only want to see it: the page shows it (assistant.py)
            return report("ok", note="showed the photo")
        question = step.question
        try:
            answer, sure, seen, instead = self._asked(question, f.read_bytes(), "; it is not where this photo was taken: the photo is an earlier one, or one a person sent")
        except Exception as e:  # noqa: BLE001
            return report("failed", "no_answer", f"the vision model gave no answer ({type(e).__name__})")
        if not answer:
            return report("failed", "no_answer", "the vision model gave no answer")
        extra = "" if seen else f"\nWhat was asked about is not in this photo.{f' It shows: {instead}' if instead else ''}"
        return report("ok" if sure and seen else "unsure", "" if seen else "not_in_view", answer, found=f"{question} {answer}{extra}", new=True)

    _looked: tuple | None = None  # (task, thing on its list, (x, y)) of the last look all round that showed no answer

    def _look_around(self, page, step, stopped, task):
        _, pose = self.ck.robot.get("pose")
        at = (task, step.item, tuple(pose[:2])) if pose is not None else None
        was = self._looked
        if at and was and was[:2] == at[:2] and math.dist(was[2], at[2]) < SAME_SPOT_M:  # four times at the printer, 40 s each (2026-12-29)
            return report("failed", "not_in_view", "it has just looked all round from here", new=True, found="It has looked all round from "
                          "here in this task already, with its light where it was dark: once more shows the same. Go and look from "
                          "somewhere else, or tell them what was seen and what was not.")
        rep = self._all_round(step, stopped, task)
        self._looked = at if rep.result == "unsure" and not rep.reason else None
        return rep

    def _all_round(self, step, stopped, task) -> P.StepReport:
        lines, said, shots, photo, sure, best = [], [], [], None, False, 0
        turned, sides = (d.get(self.lang(), d["en"]) for d in (AROUND, SIDES))
        for k in range(4):
            if k and (r := self._spin(math.pi / 2, stopped)) is not None:
                if r.reason != "blocked":
                    return r
                facing = "It could not turn any further: something is too near." + (f" It now faces the {(k - 1) * 90} degree look." if k > 1 else "")
                return report("ok" if sure else "unsure", "" if sure else "blocked", note="\n".join(said),
                              found="\n".join([*lines, facing]), photo=photo, photos=shots, new=True)
            time.sleep(SETTLE_S)
            # The light for each direction by itself: a robot may put it out while it turns (2026-12-29: ahead was lit, the
            # other three were black, and the printer was behind).
            with self._lit(step, stopped) as lit:
                r = self._look_at(task, step.question or "What do you see?", lit)
            if r.result == "failed":
                return r
            if r.result == "ok" and not sure:  # the photo that answers it is the one shown
                sure, photo, best = True, r.photo, k
            photo = photo or r.photo
            shots += [r.photo] if r.photo else []
            if self.ck._on_dock():  # it cannot turn there: what is ahead is the answer
                r.found, r.new = f"{AHEAD.get(self.lang(), AHEAD['en'])}{r.note}", True
                return r
            shows = re.search(r"It shows: (.+)", r.found or "")  # what was asked about may be there in part
            lines.append(turned.format(k * 90) + r.note + (f" ({shows[1]})" if shows else ""))
            said.append(sides[k] + r.note)
        if (r := self._spin(wrap(best * math.pi / 2 - 3 * math.pi / 2), stopped)) is not None and r.result == "stopped":
            return r
        faces = f"It now faces the {best * 90} degree look again." if best else "It now faces the way it did before."
        if HOW_MANY.search(step.question or ""):  # 2, 2, 3 and 0 were told as "4 altogether" (2026-12-29)
            lines.append("How many: give each direction's number as it is above, all four, and as the total only their sum (the same one may be in two photos: about).")
        return report("ok" if sure else "unsure", note="\n".join(said), found="\n".join([*lines, faces]), photo=photo, photos=shots, new=True)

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
                           stopped, f"carried {step.shelf_name or step.shelf} to {step.name or step.place}")

    def _return_shelf(self, page, step, stopped, task):
        return self._shelf(page, P.ReturnShelfMsg(t="return_shelf", shelf=step.shelf or ""), stopped,
                           f"took {step.shelf_name or step.shelf} back home")

    def _shelf(self, page, msg, stopped, note):
        ck = self.ck
        if why := self._failed(ck.handle(page, msg)):
            return report("failed", why, f"{note.split(' ')[0]} failed: {why.replace('_', ' ')}")
        mover = ck.shelf_mover  # its number also goes up when a move of its own is let go of: then the robot's command does it
        job = mover.job if mover.shelf is not None or mover.job in mover.outcomes else None

        def moving() -> bool:
            _, status = ck.robot.get("status")
            return ck.shelf_mover.shelf is not None or bool(status and status["command"])
        time.sleep(1.0)
        if not wait_while(moving, stopped, SHELF_S):
            interrupted = stopped()
            self._halt(ck.route.run_id)
            return report("stopped", "interrupted") if interrupted else report("failed", "timeout", f"{note}: took too long")
        if stopped():
            return report("stopped", "interrupted")
        verb = note.split(" ")[0]
        if job is not None:  # the cockpit's own move knows how it ended
            done, why = mover.wait(job, 5.0) or (False, None)
            if not done:
                code = why.code if why else "cancelled"
                if code == "shelf_under":
                    return report("failed", code, "the shelf is set down, but the robot cannot get out from under it")
                return report("stopped" if code == "cancelled" else "failed", code,
                              f"the shelf was not {verb} there: {code.replace('_', ' ')}")
        time.sleep(1.0)  # the robot's status and shelves catch up
        _, status = ck.robot.get("status")
        ck.shelves = {s.id: s for s in ck.robot.shelves()}
        shelf = ck.shelves.get(msg.shelf)
        to = next((p for p in ck.robot_places if p.id == (getattr(msg, "location", None) or (shelf.home if shelf else ""))), None)
        if (status and status.get("shelf")) or shelf is None or to is None or math.hypot(shelf.x - to.x, shelf.y - to.y) > SHELF_THERE_M:
            return report("failed", "shelf_not_there", f"the shelf was not {verb} there: it stands somewhere else, or is still on board")
        return report("ok", note=note)

    # ---------- the cockpit's modes, a step each ----------
    def let_go(self, why: str | None = None) -> None:
        """End a patrol left paused: `why`, where the robot is; without one (the task is over) it goes home."""
        if self.paused is None:
            return
        self.paused = None
        ck = self.ck
        if why is None:
            ck.patrol.end()
            return
        ck.patrol.abort(why)
        wait_while(lambda: ck.patrol.live is not None, lambda: False, 10.0)

    def _run_mode(self, mode, stopped, limit_s: float) -> str | None:
        """Wait until `mode` (its `live`, its `stop()`) is over; "interrupted" when the plan stopped it, "timeout"."""
        if wait_while(lambda: mode.live is not None, stopped, limit_s):
            return None
        why = "interrupted" if stopped() else "timeout"
        mode.stop()
        wait_while(lambda: mode.live is not None, lambda: False, 10.0)
        return why

    def _cut_off(self) -> P.StepReport:
        """A mode was ended by somebody else: a person, or the battery (then the robot is on its way home)."""
        _, status = self.ck.robot.get("status")
        battery = (status or {}).get("battery")
        if battery is not None and battery <= self.ck.cfg.autohome_battery:
            return report("failed", "battery_low", "its battery is low: it goes home")
        return report("stopped", "cancelled", "somebody stopped it")

    def _patrol(self, page, step, stopped, task):
        ck = self.ck
        if self.paused == step.route and ck.patrol.live is not None:
            ck.teleop.hand_over(page)
            ck.patrol.resume()
        elif why := self._failed(ck.handle(page, P.PatrolStartMsg(t="patrol_start", route=step.route or ""))):
            return report("failed", why, f"the route did not start: {why.replace('_', ' ')}")
        self.paused = None
        if not wait_while(lambda: ck.patrol.live is not None, stopped, PATROL_S):
            live = ck.patrol.live
            if not stopped():
                ck.patrol.end()
                return report("failed", "timeout", "the patrol took too long")
            if ck.assistant.stopping:
                return report("stopped", "interrupted")
            ck.patrol.pause("patrol_driver")
            self.paused = step.route
            # until it has stopped: resumed before that, its cut-off leg looks to it like somebody taking over
            wait_while(lambda: ck.patrol.live is not None and ck.patrol.live.phase != "paused", lambda: False, 10.0)
            return report("stopped", "interrupted", f"the patrol is paused at stop {live.index + 1 if live else '?'}: give the "
                          "same patrol step again to go on with it from there, or something else to end it")
        run = ck.patrol.run
        name = step.name or step.route
        if run is None or run.route != step.route:
            return report("ok", note=f"ran {name}")
        if run.outcome == "aborted":
            return report("failed", run.reason.code, f"the patrol {name} was broken off") if run.reason else self._cut_off()
        missed = [s.name for s in run.stops if s.state != "reached"]
        said = f"The patrol {name} ended: {len(run.stops) - len(missed)} of {len(run.stops)} stops reached" + (
            f"; not reached: {', '.join(missed)}" if missed else "") + ". Its records are in Patrol history."
        return report("ok", note=f"ran {name}", found=said, new=bool(missed))

    def _find(self, page, step, stopped, task):
        ck = self.ck
        lang = self.lang()
        req = P.FindRequest(what=(step.what or "")[:100], kind="person" if step.person else "thing",
                            source="route" if step.route else "places", route=step.route,
                            places=[step.place] if step.place else [], first_only=not step.everywhere,
                            lang=lang if lang in ("en", "zh-TW", "ja") else "en")
        if why := self._failed(ck.handle(page, P.FindStartMsg(t="find_start", request=req))):
            return report("failed", why, f"could not look for {req.what}: {why.replace('_', ' ')}")
        if why := self._run_mode(ck.finder, stopped, PATROL_S):
            return report("stopped" if why == "interrupted" else "failed", why)
        run = ck.finder.run
        if run.outcome == "stopped":
            return self._cut_off()
        if run.outcome == "failed":
            return report("failed", "robot_error", "the search failed")
        if not run.found:
            return report("ok", note=FIND_SAY[req.lang][0].format(what=req.what), new=True,
                          found=f"Looked at {run.places} places and did not find {req.what}. The robot went home.")
        lines, photo = [], None
        for h in run.found[:5]:
            # from where it was seen: how far off it is comes from the lidar straight ahead, which a thing on the
            # floor or a desk is not in, so a place named from that may be the wrong one
            lines.append(f"{h.note or req.what}, seen from {self.nearest(h.from_x, h.from_y)}")
            if photo is None and (path := ck.find_store.photo(run.id, h.photo)) is not None:
                photo = self._save(task, path.read_bytes())
        first = run.found[0]
        return report("ok", note=FIND_SAY[req.lang][1].format(
            what=first.note or req.what, where=self.nearest(first.from_x, first.from_y) or "-"), found=f"Found {req.what}: " + "; ".join(lines) + (
            "" if step.everywhere else ". The robot stands there now, facing it: do not send it there again"), photo=photo, new=True)

    def _deliver(self, page, step, stopped, task):
        ck = self.ck
        req = P.DeliveryRequest(shelf=step.shelf or "", to=step.place or "", lang=self.lang(), **step.change)
        if why := self._failed(ck.handle(page, P.DeliveryStartMsg(t="delivery_start", request=req))):
            return report("failed", why, f"could not bring {step.shelf}: {why.replace('_', ' ')}")
        if why := self._run_mode(ck.delivery, stopped, PATROL_S):
            return report("stopped" if why == "interrupted" else "failed", why)
        run = ck.delivery.run
        if run.outcome == "stopped":
            return self._cut_off()
        if run.outcome == "failed":
            return report("failed", run.why.code if run.why else "robot_error", "the delivery failed")
        at = time.strftime("%H:%M", time.localtime(run.received or run.ended or time.time()))
        said = (f"{run.shelf_name} was received at {run.to_name} at {at}; the shelf is back." if run.outcome == "received" else
                f"Nobody took it at {run.to_name} within {round(req.wait_s / 60, 1)} minutes; the shelf is back.")
        return report("ok", note=said, found=said, new=run.outcome != "received")  # received: as asked, nothing to decide

    def _guide(self, page, step, stopped, task):
        ck = self.ck
        msg = P.GuideStartMsg(t="guide_start", place=step.place, lang=self.lang(), change=P.GuideChange(**step.change))
        if why := self._failed(ck.handle(page, msg)):
            return report("failed", why, f"could not show the way: {why.replace('_', ' ')}")
        if why := self._run_mode(ck.guide, stopped, PATROL_S):
            return report("stopped" if why == "interrupted" else "failed", why)
        reason = ck.guide.end.reason
        name = step.name or step.place
        if reason == "arrived":
            time.sleep(1.0)  # it sets off back, when it is to
            wait_while(lambda: ck.route.progress is not None, stopped, GO_S)
            return report("ok", note=f"showed them the way to {name}", found=f"They arrived at {name}.")
        if reason == "stopped":
            return self._cut_off()
        said = {"lost": "lost them on the way", "nobody": "nobody stood in front of the robot"}.get(reason, reason.replace("_", " "))
        return report("stopped" if reason in ("taken_over", "estop") else "failed", reason, said)

    def _sentry(self, page, step, stopped, task):
        ck, now = self.ck, time.time()
        s, h = ck.sentry.kept_settings()
        at = modes.next_time(step.start, now) if step.start else now
        until = modes.next_time(step.until, at) if step.until else hours_end(at, s, h)
        change = P.SentryChange(**step.change)
        once = P.SentryOnce(at=at, until=until, change=change, by=(ck.names.get(page) or "")[:100])
        if why := self._failed(ck.handle(page, P.SentryOnceMsg(t="sentry_once", once=once))):
            return report("failed", why, why.replace("_", " "))
        when = "%m-%d %H:%M"
        return report("ok", note=f"sentry from {time.strftime(when, time.localtime(at))} until "
                      f"{time.strftime(when, time.localtime(until))}")

    def _stop_mode(self, page, step, stopped, task):
        """End what is on, a mode each: as its own button does, and told only once it is over."""
        ck, ended = self.ck, []
        for name, mode, end in (("the guard", ck.guard, ck.guard.stop), ("the search", ck.finder, ck.finder.stop), ("the delivery", ck.delivery, ck.delivery.stop),
                                ("showing the way", ck.guide, lambda: ck.guide.stop("stopped")), ("following", ck.follow, lambda: ck.follow.stop("stopped")),
                                ("the patrol", ck.patrol, ck.patrol.end)):
            if mode.live is not None:
                end()
                ended.append((name, mode))
        if not ended and ck.sentry.live is not None:  # one that only waits for a guard to end is not what they mean
            ck.sentry.stop()
            ended.append(("the sentry", ck.sentry))
        if not ended:
            return report("failed", "not_on", "nothing to end", found="No mode is on: there was nothing to end.", new=True)
        def on(m) -> bool:  # over once it only drives home; a guard is while it goes to its place, or back there from charging
            if m is ck.guard:
                return m.session is not None and m.session.ended is None
            return m.live is not None and getattr(m.live, "phase", "") not in ("going_home", "returning")
        if not wait_while(lambda: any(on(m) for _, m in ended), stopped, 20.0) and any(on(m) for _, m in ended):
            still = ", ".join(n for n, m in ended if on(m))
            return report("failed", "timeout", f"{still}: still on", found=f"{still} was told to end and is still on.", new=True)
        home = "" if ck._on_dock() or not any(m.live is not None for _, m in ended) else ", and drives back to its dock now"
        return report("ok", note=f"ended {', '.join(n for n, _ in ended)}{home}")

    def _guard(self, page, step, stopped, task):
        ck = self.ck
        p = ck._place(step.place) if step.place else None
        until = modes.next_time(step.until, time.time()) if step.until else None
        x, y, yaw = (p.x, p.y, p.theta) if p else (step.x, step.y, step.yaw)  # those of where it stands, "guard here"
        msg = P.GuardStartMsg(t="guard_start", where="dock" if x is None else "spot", x=x, y=y, yaw=yaw, until=until,
                              change=P.GuardChange(**step.change))
        if why := self._failed(ck.handle(page, msg)):
            return report("failed", why, f"could not stand guard: {why.replace('_', ' ')}")
        return report("ok", note=f"standing guard at {p.name if p else 'its dock' if x is None else 'where it stands'}")

    def _robot(self, page, step, stopped, task):
        names = {a["name"] for a in robot_actions(self.ck.robot)}
        if step.action not in names:
            return report("failed", "not_supported", f"this robot has no action {step.action}")
        from .commands import own_args  # noqa: PLC0415  commands imports this module
        try:
            args = own_args(self.ck.robot, step.action, step.args)
        except ValueError:
            return report("failed", "not_supported", f"{step.action} cannot take {step.args.get('')!r}")
        res = self.ck.robot.do_action(step.action, args)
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
