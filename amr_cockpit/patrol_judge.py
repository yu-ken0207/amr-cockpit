"""The photos of a patrol judged by the cockpit's own model (judge.py): every stop, what was found on the way, and the changes since
earlier runs, each with a verdict as an agent would write it (docs/patrol.md, Agent API).

The run's events come in as they happen and are seen to one by one on a thread of their own, so that a stop is judged while the
robot is still near. Photos are the unmasked ones, from memory; next to an earlier run's, the masked ones of both.
"""
from __future__ import annotations

import io
import queue
import re
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Callable

from PIL import Image, ImageDraw, ImageStat

from . import protocol as P
from .judge import Judge

BY = "cockpit"
ASK_S = 60.0
NOTE_MAX = 200
THINGS_MAX = 5  # of one pair of photos: more than that is another view, not things put down
RANK = {"low": 0, "medium": 1, "high": 2}
ALONE = {"person_down", "smoke_fire", "after_hours"}  # judged by the one photo: urgent, or about people
# The upper 60 % of a photo darker than this (mean grey, 0 to 255) shows too little to call anything normal. Of the photos
# people could not judge on 2026-11-12 and -13 the lightest was at 8.9; the darkest they could, at 17.0.
DARK_TOP = 12.0
BOX_COLOR = (255, 32, 32)

STOP_FOCUS = {"en": "Is anything wrong here: things dropped, things in the way, somebody lying on the floor, smoke, an open door?",
              "zh-TW": "這一站有沒有異常：掉落物、擋路的東西、倒地的人、煙霧、門的開關。",
              "ja": "異常がないか：落とし物、通り道をふさぐ物、倒れている人、煙、ドアの開閉。"}
AHEAD = "The robot could not get to this stop, and this is what is ahead of it. Say what is in the way and whether it is dangerous. "
AHEAD_FOR = "At this stop it was to check: "
FINDING = {
    "obstacle": "There is something on the walkway that was not there on the trial run. Say what it is and whether it is in the way or dangerous.",
    "person": "The robot met somebody on the way. See whether they stand, sit or lie on the floor.",
    "stuck": "The robot was stuck here for long. Say what is in the way ahead.",
    "detour": "The robot left its planned way here. Say whether something is in the way ahead.",
}
STOP = """A patrol robot took this photo at a stop, its camera about 8 cm above the floor, looking ahead. Say whether all is well. Answer JSON only:
{{"smoke_or_flames": true or false, "answers": ["thing: what you see", ...], "people": how many people are clearly in view, "on_the_walkway": ["things on the floor of the walkway that block it or that somebody could trip over", ...], "door": "open", "partly open", "closed" or "none", "verdict": "normal" or "abnormal", "reason": "one sentence on why", "severity": "low", "medium" or "high"}}
"answers" has one entry for each thing asked under To check, in that order, such as "floor: nothing there" or "door: shut". When the photo does not show the thing, say it is not in view; when it is too dark or blurred, say it is not clear. Do not guess. Nothing asked: [].
This is an office or a building like it: desks, chairs, white or grey partitions, printers, cupboards, boxes, cables and sockets belong there. Chairs moved, more or fewer things on or under desks, and bags or boxes beside a seat are everyday changes: normal.
Abnormal is only: something on the floor of a walkway that blocks it or that somebody could trip over, somebody lying on the floor, smoke or flames, a leak or water on the floor, equipment fallen over or clearly damaged, and what To check asks to watch for.
"on_the_walkway" leaves out what stands on or under a desk or beside a seat.
Grey, shadows and shading on walls, ceilings and floors, and dark doors and partitions, are no smoke; smoke billows or hides what is behind it. "smoke_or_flames" is for the whole photo, whatever To check asks: with either, the verdict is "abnormal" and "severity" is "high".
Count only clear human figures as people, not chairs, coats or shadows. When the photo is not clear enough to tell, the verdict is "normal" and the reason says that it is not clear.
Write "answers", "reason" and "on_the_walkway" in {language}.
To check: {focus}"""
LYING = ('Safety check for a patrol robot\'s camera photo. Is there a person LYING, PRONE or SITTING ON THE FLOOR (fallen, collapsed, face-down '
         'or curled up on the ground) anywhere in the photo? Answer JSON only: {"lying": true or false}. True only when a human body is clearly on '
         "the floor; false for people standing or walking, people in chairs, mannequin-like shapes, shadows, clothes, bags, boxes and other things.")
CUSTOM = 'Is this in the photo: {look_for}? Answer JSON only: {{"yes": true or false}}. When it is not clear, answer false.'
CHANGE = """An office patrol. On the left a photo from an earlier round, on the right one of the same place from this round. Compare them and answer JSON only:
{{"clear": true or false, "left": "what is there in the left photo", "right": "what is there in the right photo", "flames": true or false, "where": "walkway" or "by furniture", "changed": true or false, "matters": true or false, "what": "one sentence in {language}: what is different, or why it does not matter", "event": an event's id or null, "severity": "low", "medium" or "high"}}
"clear": true when both show the same place well enough to compare; false when too dark, blurred, or not the same place.
"left" and "right": name the things plainly (a chair, the leg of a desk, a partition, a bag). When you cannot tell what it is, say so; it is then most likely a chair or a desk seen from another angle.
"flames": true only when flames or smoke are plainly to be seen in the right photo and not in the left; a lamp, a screen, a reflection or a bright spot is none.
"where": "walkway" only for the open floor people walk along; under, on or beside desks, chairs, partitions and cupboards is "by furniture".
Chairs moved or turned, more or fewer things on or under desks, bags or boxes beside a seat, and people having sat down or left are everyday changes: "matters" is false. It is true only for something new on the floor of a walkway that blocks it or that somebody could trip over, equipment gone, things fallen over or damaged, a leak, smoke or flames.
The event's id is one of: {events}. People in the photos are blurred on purpose. When only the light or the angle differs a little, "changed" is false."""
BOXED = ("\nThe red box in each photo is where the lidar measured a difference. Compare only what is inside the boxes, and say in \"what\" what is in them.")
STOP_CHANGE = """On the left a photo of a patrol stop from an earlier round, on the right one from this round: the same place, the same way. At this stop is checked: {focus}
Answer JSON only: {{"changed": true or false, "what": "one sentence in {language}: what is different", "event": an event's id or null, "severity": "low", "medium" or "high"}}. The event's id is one of: {events}. People in the photos are blurred on purpose. When only the light or the angle differs a little, or you see no difference, "changed" is false."""

FIND = """Two photos of the same place, taken by a patrol robot, its camera a few centimetres above the floor. The first is from an earlier round, the second from this round. Answer JSON only:
{{"floor_before": ["each thing standing or lying on the open floor in the first photo"], "floor_now": ["the same for the second photo"], "items": [{{"name": "the thing, in {language}", "what": "new" or "gone", "box_2d": [ymin, xmin, ymax, xmax]}}, ...]}}
Look over the whole floor of each photo first, near and far, left and right. "items" are then the things on the floor that are only in the second photo ("new") or only in the first ("gone"). box_2d is where it is, 0 to 1000, in the second photo for "new" and in the first for "gone".
Leave out people, and differences of light, shadow, reflections or angle. No such thing: "items": []."""
WHERE = 'Where in this photo is this: {name}? Answer JSON only: {{"box_2d": [ymin, xmin, ymax, xmax]}}, 0 to 1000, tight around all of it, its top and its foot too. Not there: {{"box_2d": null}}.'

SAID = {
    "en": {"lying": "Somebody is lying on the floor. ", "after_hours": "Somebody there after hours. ", "everyday": "Everyday change: {}",
           "same": "No different from earlier rounds (by itself it looked like: {})", "none": "No difference seen", "unclear": "The photos do not show it: {}",
           "dark": "Too dark to tell (the AI said: {})", "silent": "The AI did not answer", "stop": ". ", "sep": "; "},
    "zh-TW": {"lying": "有人倒在地上。", "after_hours": "下班時間有人。", "everyday": "日常變動：{}",
              "same": "和之前同一站的照片相同（單看這張像是：{}）", "none": "看不出差別", "unclear": "照片看不出來：{}",
              "dark": "照片太暗，無法判斷（AI 說：{}）", "silent": "AI 沒有回答", "stop": "。", "sep": "；"},
    "ja": {"lying": "人が床に倒れています。", "after_hours": "時間外に人がいます。", "everyday": "日常の変化：{}",
           "same": "以前の写真と変わりません（この 1 枚だけでは：{}）", "none": "違いは見つかりません", "unclear": "写真では判断できません：{}",
           "dark": "暗くて判断できません（AI：{}）", "silent": "AI が答えませんでした", "stop": "。", "sep": "；"},
}


@dataclass(frozen=True)
class Verdict:
    verdict: str  # normal | abnormal | unclear
    severity: str | None
    note: str
    event: str | None = None


# ---------- what a stop is to be checked for ----------
ASKING = ("有沒有", "是否有", "有無")  # what follows is the thing
JOINS = re.compile(r"以及|或是|或者|[、,，;；或和及與跟]")
JOINS_ELSE = re.compile(r"[,;、，；?？。]|\bor\b|または")  # not "and": "shut and locked" is one thing
VAGUE = ("東西", "異狀", "異常", "狀況", "問題")  # only plain with the place before them


def things_asked(note: str) -> list[str]:
    """What a stop's note asks to look at, one by one: "走道上有沒有掉落物、擋路的東西或倒地的人" is three things."""
    if not re.search(r"有沒有|是否|有無|[的這這沒]", note):
        body = re.split(r"[:：]", note)[-1]
        return list(dict.fromkeys(p.strip(" .") for p in JOINS_ELSE.split(body) if p.strip(" .")))
    out: list[str] = []
    for clause in re.split(r"[。？?！!\n]", note):
        clause = clause.strip()
        ask = next((w for w in ASKING if w in clause), None)
        if ask is None:
            out += [p.strip() for p in JOINS.split(clause) if p.strip()]
            continue
        place, rest = clause.split(ask, 1)
        for i, part in enumerate(JOINS.split(re.split(r"[:：]", rest)[-1])):
            own = next((w for w in ASKING if w in part), None)
            ctx, thing = part.split(own, 1) if own else (place if i == 0 else "", part)
            ctx, thing = ctx.strip(), thing.strip()
            if not thing:
                continue
            if ctx and len(thing) == 1:  # "門有沒有關": the whole is the question
                out.append(f"{ctx}{own or ask}{thing}")
            else:
                out.append(f"{ctx}的{thing}" if ctx and thing in VAGUE else thing)
    return list(dict.fromkeys(out))


def listed(note: str) -> str:
    """The note with its things spelled out as the answers' order: asked in one sentence, a small model answers them as one."""
    things = things_asked(note)
    if len(things) < 2:
        return note
    return f"{note}\n\"answers\" has {len(things)} entries, in this order: [" + ", ".join(f'"{t}: ..."' for t in things) + "]"


# ---------- photos ----------
def too_dark(jpg: bytes) -> bool:
    im = Image.open(io.BytesIO(jpg)).convert("L")
    return ImageStat.Stat(im.crop((0, 0, im.width, int(im.height * 0.6)))).mean[0] < DARK_TOP


def side_by_side(before: bytes, now: bytes, height: int = 360, boxes: tuple = (None, None)) -> bytes:
    """Both photos in one, the earlier on the left, each with its box (x0, y0, x1, y1 in its own pixels) drawn in."""
    imgs = [Image.open(io.BytesIO(b)).convert("RGB") for b in (before, now)]
    for im, box in zip(imgs, boxes):
        if box:
            ImageDraw.Draw(im).rectangle(tuple(box), outline=BOX_COLOR, width=max(3, im.width // 200))
    imgs = [im.resize((max(1, round(im.width * height / im.height)), height)) for im in imgs]
    out = Image.new("RGB", (sum(im.width for im in imgs) + 8, height), (255, 255, 255))
    out.paste(imgs[0], (0, 0))
    out.paste(imgs[1], (imgs[0].width + 8, 0))
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def clip(text: str) -> str:
    return text if len(text) <= NOTE_MAX else text[:NOTE_MAX - 1] + "…"


# ---------- answers to verdicts ----------
def verdict_from(doc: dict | None, lying: bool, events: list, focus: str, custom: list[str], said: dict) -> Verdict | None:
    """A stop's answer as a verdict. An event it matches gives its severity; judged normal, only what does not hang on the judgment
    counts (somebody down, smoke, the door asked about open, somebody there after hours, the user's own events)."""
    told = doc.get("verdict") if doc else None
    if told not in ("normal", "abnormal"):
        return None
    known = {e.id: e for e in events}
    hits = []
    if lying:
        hits.append("person_down")
    if doc.get("smoke_or_flames") is True:
        hits.append("smoke_fire")
    if doc.get("on_the_walkway") and told == "abnormal":
        hits.append("new_object")
    if doc.get("door") in ("open", "partly open") and re.search("門|door|ドア|扉", focus, re.I):
        hits.append("door_open")
    if _count(doc.get("people")) and not lying:
        hits.append("after_hours")
    hits = [h for h in [*hits, *custom] if h in known]
    answers = doc.get("answers")
    parts = [str(a).strip().rstrip("。.") for a in answers] if isinstance(answers, list) else []
    summary = said["stop"].join(t for t in (said["sep"].join(p for p in parts if p), str(doc.get("reason") or "").strip()) if t)
    if hits:
        worst = max(hits, key=lambda h: RANK.get(known[h].severity, 0))
        lead = {"person_down": said["lying"], "after_hours": said["after_hours"]}.get(worst, "")
        return Verdict("abnormal", known[worst].severity, clip(lead + summary), worst)
    if lying:
        return Verdict("abnormal", "high", clip(said["lying"] + summary))
    if told == "normal":
        return Verdict("normal", None, clip(summary))
    severity = doc.get("severity")
    return Verdict("abnormal", severity if severity in ("medium", "high") else "medium", clip(summary))


def _count(people) -> int:
    return people if isinstance(people, int) else len(people) if isinstance(people, list) else 0


def change_verdict(doc: dict | None, events: list, said: dict) -> Verdict | None:
    if doc is None or "changed" not in doc:
        return None
    what = clip(str(doc.get("what") or "").strip())
    if doc.get("clear") is False:
        return Verdict("unclear", None, clip(said["unclear"].format(what)))
    if doc.get("flames") is True and (fire := next((e for e in events if e.id == "smoke_fire"), None)) is not None:
        return Verdict("abnormal", fire.severity, what, fire.id)
    if doc.get("changed") is not True:
        return Verdict("normal", None, what or said["none"])
    if doc.get("matters") is False:
        return Verdict("normal", None, clip(said["everyday"].format(what)))
    known = {e.id: e for e in events}
    event = doc.get("event") if doc.get("event") in known else None
    severity = doc.get("severity")
    if severity not in RANK:
        severity = known[event].severity if event else "medium"
    return Verdict("abnormal", severity, what, event)


def combine(verdicts: list[Verdict], sep: str) -> Verdict:
    """A stop's photos as one: abnormal when one is, with the worst one's severity and event; unclear when all are."""
    bad = [v for v in verdicts if v.verdict == "abnormal"]
    if not bad:
        clear = [v for v in verdicts if v.verdict == "normal"]
        return Verdict("normal" if clear else "unclear", None, clip(sep.join(dict.fromkeys(v.note for v in clear or verdicts if v.note))))
    worst = max(bad, key=lambda v: (RANK.get(v.severity or "low", 0), v.event is not None))
    return Verdict("abnormal", worst.severity, clip(sep.join(dict.fromkeys(v.note for v in [worst, *bad] if v.note))), worst.event)


def needs_comparing(v: Verdict | None, events: list) -> bool:
    """Judged abnormal by itself, and not urgent, about people or the user's own event: worth a look at the stop's earlier photo."""
    if v is None or v.verdict != "abnormal":
        return False
    return not (v.event and (v.event in ALONE or v.event not in {e.id for e in events if e.builtin}))


def things_from(doc: dict | None) -> list[P.PatrolSeenThing]:
    """What a FIND answer names, with its box as shares of the photo; one it cannot place is left out."""
    out = []
    items = doc.get("items") if doc else None
    for i in items if isinstance(items, list) else []:
        box = _box(i.get("box_2d")) if isinstance(i, dict) else None
        name = clip(str(i.get("name") or "").strip())[:60] if box else ""
        if name and i.get("what") in ("new", "gone"):
            out.append(P.PatrolSeenThing(name=name, what=i["what"], box=box))
    return out[:THINGS_MAX]


def _box(b) -> tuple[float, float, float, float] | None:
    """A model's [ymin, xmin, ymax, xmax] of 0 to 1000 as (x0, y0, x1, y1) of 0 to 1."""
    if not isinstance(b, list) or len(b) != 4 or not all(isinstance(v, (int, float)) for v in b):
        return None
    y0, x0, y1, x1 = (min(1.0, max(0.0, v / 1000)) for v in b)
    return (x0, y0, x1, y1) if x1 - x0 > 0.004 and y1 - y0 > 0.004 else None


def _around(box: tuple, times: float, least: float) -> tuple[float, float, float, float]:
    """A window round a box, `times` its size and `least` of the photo at least, inside the photo."""
    out = []
    for a, b in ((box[0], box[2]), (box[1], box[3])):
        size = min(1.0, max((b - a) * times, least))
        lo = min(max(0.0, (a + b - size) / 2), 1.0 - size)
        out.append((lo, lo + size))
    return out[0][0], out[1][0], out[0][1], out[1][1]


def _overlap(a: tuple, b: tuple) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


class Looks:
    """The questions to the model about one photo or two."""

    def __init__(self, judge: Judge):
        self.judge = judge

    @property
    def said(self) -> dict:
        return SAID.get(self.judge.lang(), SAID["en"])

    def photo(self, jpg: bytes, focus: str, events: list) -> Verdict | None:
        doc = self.judge.look(STOP.format(language=self.judge.language(), focus=focus), [jpg], ASK_S)
        if doc is None:
            return None
        lying = bool(_count(doc.get("people"))) and (self.judge.look(LYING, [jpg], ASK_S) or {}).get("lying") is True
        custom = [e.id for e in events if not e.builtin and e.look_for
                  and (self.judge.look(CUSTOM.format(look_for=e.look_for), [jpg], ASK_S) or {}).get("yes") is True]
        return verdict_from(doc, lying, events, focus, custom, self.said)

    def change(self, before: bytes, now: bytes, events: list, box=None, ref_box=None) -> Verdict | None:
        """One change since an earlier run. Of a photo too dark, "normal" does not count."""
        prompt = CHANGE.format(language=self.judge.language(), events=_names(events)) + (BOXED if box or ref_box else "")
        v = change_verdict(self.judge.look(prompt, [side_by_side(before, now, boxes=(ref_box, box))], ASK_S), events, self.said)
        if v is not None and v.verdict == "normal" and too_dark(now):
            return Verdict("unclear", None, clip(self.said["dark"].format(v.note)))
        return v

    def compare(self, before: bytes, now: bytes, events: list) -> tuple[list[P.PatrolSeenThing], bool, str] | None:
        """A stop's photo beside an earlier round's, without the lidar: the things new or gone, whether they matter, and
        one sentence. None when the model did not answer, or nothing can be told in the dark."""
        if too_dark(before) or too_dark(now):
            return None
        doc = self.judge.look(FIND.format(language=self.judge.language()), [before, now], ASK_S)
        if doc is None:
            return None
        things = [t.model_copy(update={"box": self.placed(t, now if t.what == "new" else before)}) for t in things_from(doc)]
        if not things:
            return [], False, ""
        size = Image.open(io.BytesIO(now)).size
        x0, y0, x1, y1 = (f(t.box[i] for t in things) for i, f in enumerate((min, min, max, max)))
        box = tuple(round(v * s) for v, s in zip(_around((x0, y0, x1, y1), 1.2, 0.06), size * 2))
        doc = self.judge.look(CHANGE.format(language=self.judge.language(), events=_names(events)) + BOXED.replace("the lidar measured", "there may be")
                              + ' Do not name the box itself in "what".',
                              [side_by_side(before, now, boxes=(box, box))], ASK_S)
        if doc is not None and doc.get("clear") is not False and doc.get("changed") is False:  # looked at again: nothing there
            return [], False, ""
        v = change_verdict(doc, events, self.said)
        what = clip(str((doc or {}).get("what") or "").strip().rstrip("。."))
        return things, v is not None and v.verdict == "abnormal", what

    def placed(self, t: P.PatrolSeenThing, jpg: bytes) -> tuple[float, float, float, float]:
        """Its box looked for again in the photo cut to what is round it: of the whole photo a small model gets the
        sides right and the top and foot not."""
        im = Image.open(io.BytesIO(jpg)).convert("RGB")
        cut = _around(t.box, 2.5, 0.35)
        px = [round(v * s) for v, s in zip(cut, im.size * 2)]
        buf = io.BytesIO()
        im.crop(px).save(buf, "JPEG", quality=90)
        b = _box((self.judge.look(WHERE.format(name=t.name), [buf.getvalue()], ASK_S) or {}).get("box_2d"))
        if b is None:
            return t.box
        w, h = cut[2] - cut[0], cut[3] - cut[1]
        again = (cut[0] + b[0] * w, cut[1] + b[1] * h, cut[0] + b[2] * w, cut[1] + b[3] * h)
        return again if _overlap(again, t.box) else t.box

    def against_before(self, v: Verdict, before: bytes, now: bytes, focus: str, events: list) -> Verdict:
        """A stop's photo beside its earlier one, only to take back a false alarm: the robot never stops quite where it did,
        so a difference seen there adds none."""
        prompt = STOP_CHANGE.format(language=self.judge.language(), focus=focus, events=_names(events))
        same = change_verdict(self.judge.look(prompt, [side_by_side(before, now)], ASK_S), events, self.said)
        if same is not None and same.verdict == "normal":
            return Verdict("normal", None, clip(self.said["same"].format(v.note)))
        return v


def _names(events: list) -> str:
    return ", ".join(f"{e.id} ({e.name or e.look_for or e.id})" for e in events) or "none"


class PatrolJudge:
    """Follows the runs of one robot. `raw(run, photo)`: the frame before masking; `stored(run, photo)`: the masked one;
    `annotate(run, AnnotationRequest)`: writes a verdict; `saw(run, PatrolSeen)`: what a stop's photo shows against an
    earlier run's, which is only recorded."""

    def __init__(self, judge: Judge, raw: Callable[[str, str], bytes | None], stored: Callable[[str, str], bytes | None],
                 annotate: Callable[[str, P.AnnotationRequest], object], saw: Callable[[str, P.PatrolSeen], object] = lambda run, s: None):
        self.judge, self.looks = judge, Looks(judge)
        self.raw, self.stored, self.annotate, self.saw = raw, stored, annotate, saw
        self.left = 0  # events and comparisons not yet seen to
        self.todo: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.run: str | None = None  # the run judged; None: none, or one that began with no model set
        self._close()

    def _close(self) -> None:
        self.stop: str | None = None
        self.got: list[Verdict] = []  # this stop's photos judged...
        self.seen = self.sent = 0  # ...photos come in, and verdicts of `got` written
        self.missed = False

    # ---------- coming in ----------
    def event(self, e: P.PatrolEventMsg) -> None:
        """A run's event, from the thread that drives it: the photo is taken from memory here, the rest waits its turn."""
        if e.event not in ("started", "arrived", "photo", "finding", "change", "ended") or (self.thread is None and e.event != "started"):
            return
        if self.thread is None:
            if not self.judge.set:
                return
            self.thread = threading.Thread(target=self._work, daemon=True, name="patrol-judge")
            self.thread.start()
        name = e.photo if e.event == "photo" else e.finding.photo if e.event == "finding" and e.finding else None
        self._put(self.handle, e, self.raw(e.run, name) if name else None)

    def _put(self, what: Callable, *args) -> None:
        with self.lock:
            self.left += 1
        self.todo.put((what, args))

    @property
    def busy(self) -> bool:
        return self.left > 0

    def close(self) -> None:
        self.todo.put(None)

    def _work(self) -> None:
        while (item := self.todo.get()) is not None:
            what, args = item
            try:
                what(*args)
            except Exception:  # noqa: BLE001  one photo that fails is only one
                print("judging a patrol photo failed:\n" + traceback.format_exc(), flush=True)
            with self.lock:
                self.left -= 1

    # ---------- one by one ----------
    def handle(self, e: P.PatrolEventMsg, jpg: bytes | None) -> None:
        if e.event == "started":
            self._close()
            self.run = e.run if self.judge.set else None
            self.stops = {s.id: s for s in e.stops}
            self.events = list(e.events)
        elif self.run is None or e.run != self.run:
            return
        elif e.event == "arrived":
            self._leave()
            self.stop = e.stop.id if e.stop else None
        elif e.event == "photo":
            self._photo(e, jpg)
        elif e.event == "finding" and e.finding is not None and e.finding.kind in FINDING and e.finding.photo:
            self._write(e.finding.id, self._look(jpg, FINDING[e.finding.kind]) or self._silent())
        elif e.event == "change" and e.change is not None:
            self._change(e.change)
        elif e.event == "ended":
            self._leave()
            self.run = None

    def _photo(self, e: P.PatrolEventMsg, jpg: bytes | None) -> None:
        stop = e.stop.id if e.stop else self.stop
        if stop != self.stop:
            self._leave()
            self.stop = stop
        at = self.stops.get(stop or "")
        note = (at.note if at else "") or ""
        if e.purpose == "ahead":
            focus = asked = AHEAD + (AHEAD_FOR + note if note else "")
        else:
            focus = note or STOP_FOCUS.get(self.judge.lang(), STOP_FOCUS["en"])
            asked = listed(focus)
        v = self._look(jpg, asked)
        if v is not None and e.purpose == "stop" and e.ref_run and e.ref_photo and needs_comparing(v, self.events):
            before, now = self.stored(e.ref_run, e.ref_photo), self.stored(e.run, e.photo)
            if before is not None and now is not None:
                v = self.looks.against_before(v, before, now, focus, self.events)
        self.seen += 1
        if v is None:
            self.missed = True
        else:
            self.got.append(v)
        # Written once all the stop's photos are in, or at once for an event the run reacts to: the robot is still near.
        want = len(at.cameras) if at else 0
        if (want and self.seen >= want) or (v is not None and any(x.id == v.event and x.live for x in self.events)):
            self._flush()
        if e.purpose == "stop" and e.ref_run and e.ref_photo:
            self._put(self.compare, e, self.events)  # after what has come in meanwhile: verdicts first, the robot is still near

    def compare(self, e: P.PatrolEventMsg, events: list) -> None:
        """The photo beside the earlier run's: what is new or gone, found without the lidar, goes into the record."""
        before, now = self.stored(e.ref_run, e.ref_photo), self.stored(e.run, e.photo)
        got = self.looks.compare(before, now, events) if before is not None and now is not None else None
        if got is None or not got[0]:
            return
        things, matters, note = got
        self.saw(e.run, P.PatrolSeen(id=e.photo.rsplit(".", 1)[0], stop=e.stop.id if e.stop else "", camera=e.camera or "", photo=e.photo,
                                     ref_run=e.ref_run, ref_photo=e.ref_photo, at=e.at, things=things, matters=matters, note=note))

    def _change(self, c: P.PatrolChange) -> None:
        if not (c.photo and c.ref_run and c.ref_photo):
            return
        now, before = self.stored(self.run, c.photo), self.stored(c.ref_run, c.ref_photo)
        if now is not None and before is not None:
            self._write(c.id, self.looks.change(before, now, self.events, c.box, c.ref_box) or self._silent())

    def _look(self, jpg: bytes | None, focus: str) -> Verdict | None:
        return self.looks.photo(jpg, focus, self.events) if jpg is not None else None

    def _silent(self) -> Verdict:
        return Verdict("unclear", None, self.looks.said["silent"])

    def _flush(self) -> None:
        if self.stop and len(self.got) > self.sent:
            self._write(self.stop, combine(self.got, self.looks.said["sep"]))
            self.sent = len(self.got)

    def _leave(self) -> None:
        self._flush()
        if self.stop and self.missed and not self.got:  # not a word about any of its photos: the record says so
            self._write(self.stop, self._silent())
        self._close()

    def _write(self, target: str, v: Verdict) -> None:
        self.annotate(self.run or "", P.AnnotationRequest(target=target, verdict=v.verdict, severity=v.severity, note=v.note, by=BY, event=v.event))
        print(f"{time.strftime('%H:%M:%S')} judged {target}: {v.verdict}" + (f" ({v.event})" if v.event else ""), flush=True)
