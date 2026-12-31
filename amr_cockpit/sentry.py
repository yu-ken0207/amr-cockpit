"""The sentry (docs/sentry.md): after hours the robot walks the place by itself and watches for three things,
somebody there, smoke or flames, and somebody lying on the floor, and tells at once.

When. By itself in its hours when `scheduled` is on: on work days from `start` until `end` (the next morning when
that is earlier), on days off all day; which days are work days, and the holidays, are the patrol settings' work
hours. Start runs it from now until Stop or the end of the hours it is in (or comes to); Stop ends it until its
hours come round again. One stretch of it is a session, kept with its walks, what it saw and its pauses, and told
of in the morning message (digest.py).

How it walks. In turns, `walk_min` walking and `rest_min` on the dock. Walking, it goes from point to point and
looks all round at each: from the fewest headings, equal turns apart, from which its cameras see all round between
them (`look_headings`: with a front and a back camera, two a quarter turn apart). The points are laid out over the
map as a capture plan lays out an area (along the middle of the free space, round walls and keep-out zones,
`spacing_m` apart); the next is the one unseen the longest, less FAR_S for each metre away. A point counts as seen
once the robot passes within SEEN_M of it. The points of a priority area come first once one is due (unseen
`every_min`, less EARLY_S); resting, an area falling due takes it out to that area and back to finish its rest.

What it watches for, walking and looking round: people, by the robot's detector and the cockpit's, in the front
and back cameras; smoke or flames, asking an agent about the front camera picture walking (in turn with somebody
down, a question every ASK_S) and about every camera's at each heading looking round (yes twice running); of a
person seen, whether they lie on the floor, asking again; and somebody lying on the floor the detectors miss (from a
low camera they are a thin strip), asking the agent about the left and right parts of the front picture's floor band
at twice the size (`floor_halves`; yes stops it to ask again on a still picture). Somebody the back camera sees, it turns round to look at with
the front camera first.
Somebody: it goes to LOOK_M from them, photographs them, speaks to them and walks on, telling once per PERSON_M and
PERSON_S (and not at all after "no more people"). Somebody lying down: it stays GUARD_M from them; smoke: where it
saw it from (the distance to smoke cannot be measured). Either way it faces it and stays until Continue (walking
on) or Home (back to rest). Smoke seen again after that from elsewhere or another way may be the same: it is told
briefly, at most every AGAIN_S, and the robot walks on.

Giving way. A patrol wants the robot: home, and paused until no patrol runs or waits; then resting. Anyone driving
or commanding it (here or round the cockpit) or an emergency stop: paused until it has been left alone IDLE_S; then
walking. Battery under HOME_BATTERY walking: home; resting, it sets off with WALK_BATTERY at least.
"""
from __future__ import annotations

import io
import json
import math
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageStat

from . import lights, modes, privacy, sighting
from . import protocol as P
from .adapters.base import CommandResult, RobotAdapter
from .asked import only_while
from .files import write_text
from .patrol_settings import work_day

TICK_S = 2.0
START_S = 60.0  # a stretch's first walk waits this long (a patrol due at the same time goes first)
LOOK_CAMERAS = ("front", "back")  # the cameras it looks with, those of them the robot has
LOOK_OVERLAP = math.radians(3)  # looking round, each view overlaps the next at least this much
MAX_HEADINGS = 12
TURN_W = 0.6  # rad/s
SETTLE_S = 0.8  # standing still before a picture
SEEN_M = 1.5
FAR_S = 30.0  # a point this much less stale for each metre away
EARLY_S = 60.0  # a priority area's point is due this long before its period is up
LATE_S = 60.0  # and late this long after
ASK_S = 1.0  # walking, a question beside the watch at most this often: smoke, somebody down left, right, in turn
WATCH_S = 0.5  # the watch looks for people this often
FRESH_S = 1.5  # a camera frame older than this is not looked at
ASK_TIMEOUT_S = 15.0
PERSON_M, PERSON_S = 3.0, 30 * 60.0  # somebody told about once per this distance and time
LYING_AGAIN_S = 60.0  # somebody known: asked again whether they lie down at most this often
SMOKE_KNOWN_M = 3.0  # smoke someone had it walk on from: not told again seen from within this of where it was
SMOKE_KNOWN_TURN = math.radians(45)  # seen from, looking within this of the way it was seen (else told again)...
KNOWN_S = 30 * 60.0  # ...nor somebody lying within PERSON_M of where they lay, for this long
AGAIN_S = 5 * 60.0  # smoke seen to, seen again from elsewhere: told briefly at most this often (it walks on)
DOWN_BAND = (0.2, 0.7)  # somebody lying on the floor shows in this band of the picture's height (the camera low)...
DOWN_PART = 0.56  # ...asked about in its left and right parts, this much of the width each, at twice the size
ASKED_S = 30.0  # whether somebody seen walking is a real person: asked at most this often per PERSON_M
# somebody told about again and again at one place is a thing standing there (on 2026-11-21 to -23 fifteen of eighteen
# tellings were of what stands on a cabinet by the printer, dark against a light, which the agent took for somebody
# twice over each time): told STANDS_TIMES times there and seen there STANDS_SPAN_S after the first time or later
# (nobody stays that long: somebody working late is told of all evening, and is no thing the night after), it is
# told no more while it goes on being seen, and for STANDS_KEEP_S after it was last. Where it was seen is worked out
# from a picture taken moving, and was up to a metre off from one time to the next.
STANDS_M, STANDS_TIMES, STANDS_SPAN_S, STANDS_KEEP_S = 1.2, 2, 20 * 3600.0, 7 * 86400.0
LOOK_M = 2.0  # it goes this close to somebody to photograph them
GUARD_M = 3.0  # and stays this far from somebody lying down
# ...for this long, told; then it goes home and tells that nobody answered. On 2026-11-28, a Saturday, it took a
# pair of shoes by a wall for somebody lying there and stood facing them for two hours, until its battery was low.
GUARD_S = 15 * 60.0
LAMP_KEEP_S = 60 * 86400.0  # what somebody said was no smoke is kept this long after it was last seen
# ...and is the same seen from this near, looking this near the same way: narrow, since a fire elsewhere in the room is none of it
# (the light on a printer told as flames four times in December 2026 was seen from within 0.13 m and one degree)
LAMP_M, LAMP_TURN = 1.0, math.radians(15)
BLIND_S = 120.0  # the model that looks out of reach this long: told
# A picture darker than this (mean of its grey levels, 0 to 255) shows nobody, whatever a detector boxes in it: on
# 2026-11-28 two all but black frames (8.6 and 15.6; the lit office is about 65) were told as somebody there.
DARK = 20.0
IDLE_S = 5 * 60.0  # left alone this long after somebody used the robot: it goes on
PATROL_QUIET_S = 60.0  # no patrol running or waiting this long: it goes on after one
NARROW = "22002"  # a Kachaka's "road too narrow": a point it says this of on the way is left out for the stretch
UNREACHABLE_S = (30 * 60.0, 2 * 3600.0)  # a point it could not get to is left out this long, the first time and
# the next running; a third time running, for the rest of the stretch (a door shut, a chair in the way)
FAILED_S = 10 * 60.0  # after a stretch failed, none starts by itself for this long
STUCK_LEGS, STUCK_M = 3, 0.3  # this many legs failed in a row with the robot within this of where it was: stuck
STUCK_FREE_M = 0.5  # moved this far from where it stuck (somebody freed it): it goes on, once left alone
STUCK_RETRY_S = 15 * 60.0  # or tries again by itself this often
LEG_TIMEOUT_S = 180.0
WALK_BATTERY = 40
HOME_BATTERY = 30
HOME_LEAD_S = 5 * 60.0  # a walk is to be over this long before the robot restarts itself: the way home, and to spare
HOME_RETRY_S = 5 * 60.0  # not on its dock after going home: it goes home again this often, and does not walk meanwhile
FLAT_BATTERY = 15  # still off its dock at this: told, with the mention
PATH_M = 0.3
KEEP_DAYS = 30
SPOT_M = 2.0  # round a place to be seen more often for one stretch
LIGHT_ON = 255
SAFE = re.compile(r"^\d{8}-\d{6}$")
SMOKE_Q = {"en": "Is there smoke or are there flames in this picture? Lamps and screens, haze, glare, reflections and "
                 "shadows are not.",
           "zh-TW": "這張照片裡有沒有煙霧或火焰？電燈、檯燈、螢幕的光，還有霧氣、反光、陰影都不算。",
           "ja": "この写真に煙や炎は写っていますか？照明や画面の光、もや、反射、影は含みません。"}
PERSON_Q = {"en": "Is there a real person in this picture? Posters, photos, cut-outs and clothes hanging up are not.",
            "zh-TW": "這張照片裡有沒有真人？海報、照片、人形立牌、掛著的衣服都不算。",
            "ja": "この写真に実際の人は写っていますか？ポスター、写真、等身大パネル、掛けてある服は含みません。"}
LYING_Q = {"en": "Is the person in this picture lying on the floor (not standing, not sitting)?",
           "zh-TW": "照片裡的人是不是倒在地上（躺著或趴著，不是站著或坐著）？",
           "ja": "この写真の人は床に倒れていますか（立っている・座っているのではなく）？"}
DOWN_Q = {"en": "Is anybody on the floor in this picture, fallen or slumped down? People standing or sitting are not.",
          "zh-TW": "這張照片裡有沒有人倒在地上（躺著或趴著）？站著或坐著的人不算。",
          "ja": "この写真に床に倒れている人はいますか？立っている人・座っている人は含みません。"}
SAY = {"en": "Hello. It is after hours, and the patrol robot is making its rounds.",
       "zh-TW": "您好，現在是下班時間，巡檢機器人巡邏中。",
       "ja": "こんにちは。時間外の見回り中です。"}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} sentry: {msg}", flush=True)


# ---------- its hours ----------
def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def in_hours(t: float, s: P.SentrySettings, h: P.WorkHours) -> bool:
    """Whether local time `t` is in the sentry's hours: days off all day; work days from `start` to `end` (past
    midnight into the next day when `end` is at or before `start`)."""
    if not work_day(h, t):
        return True
    lt = time.localtime(t)
    now, start, end = lt.tm_hour * 60 + lt.tm_min, _minutes(s.start), _minutes(s.end)
    return start <= now < end if start < end else (now >= start or now < end)


def hours_end(t: float, s: P.SentrySettings, h: P.WorkHours) -> float:
    """When the hours that `t` is in (or comes to next) end: the first minute after them, within 15 days."""
    m = datetime.fromtimestamp(t).replace(second=0, microsecond=0)
    started = in_hours(t, s, h)
    for _ in range(15 * 24 * 60):
        m += timedelta(minutes=1)
        now_in = in_hours(m.timestamp(), s, h)
        if started and not now_in:
            return m.timestamp()
        started = started or now_in
    return m.timestamp()


def kept_in(t: float, window: tuple[str, str] | None, lead_s: float) -> float | None:
    """The robot restarts itself somewhere in `window` each day ("HH:MM" to "HH:MM", local time; past midnight when
    the end is before the start) and is to be on its dock for it: when that is over, for a `t` in it or within
    `lead_s` before it (a walk begun then would not be home in time); None any other time."""
    if window is None:
        return None
    first, last = _minutes(window[0]), _minutes(window[1])
    day = datetime.fromtimestamp(t).replace(hour=0, minute=0, second=0, microsecond=0)
    for back in (1, 0, -1):
        start = day + timedelta(days=-back, minutes=first)
        end = start + timedelta(minutes=(last - first) % (24 * 60))
        if start.timestamp() - lead_s <= t < end.timestamp():
            return end.timestamp()
    return None


# ---------- records ----------
class SentryStore:
    """data_dir/sentry/<session id>/: session.json and photos/ (the trail masked; what it saw as it was sent)."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "sentry"
        self.lock = threading.Lock()

    def save(self, s: P.SentrySession) -> None:
        """Written whole and then put in place: the walk, the watch and the server save it from their own threads."""
        d = self.dir / s.id
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            write_text(d / "session.json", s.model_dump_json())

    def session(self, sid: str) -> P.SentrySession | None:
        p = self.dir / sid / "session.json"
        if not SAFE.match(sid) or not p.exists():
            return None
        try:
            return P.SentrySession.model_validate_json(p.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def once(self) -> P.SentryOnce | None:
        try:
            return P.SentryOnce.model_validate_json((self.dir / "once.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def keep_once(self, once: P.SentryOnce | None) -> None:
        with self.lock:
            if once is None:
                (self.dir / "once.json").unlink(missing_ok=True)
                return
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text(self.dir / "once.json", once.model_dump_json())

    def sessions(self, limit: int = 30) -> list[P.SentrySession]:
        if not self.dir.exists():
            return []
        ids = sorted((p.name for p in self.dir.iterdir() if SAFE.match(p.name)), reverse=True)
        out = []
        for sid in ids:
            s = self.session(sid)
            if s is not None:
                out.append(s)
            if len(out) >= limit:
                break
        return out

    def sessions_since(self, since: float) -> list[P.SentrySession]:
        """Every stretch started at `since` or later (ids are the start time), oldest first."""
        if not self.dir.exists():
            return []
        first = time.strftime("%Y%m%d-%H%M%S", time.localtime(since))
        out = []
        for sid in sorted(p.name for p in self.dir.iterdir() if SAFE.match(p.name) and p.name >= first):
            s = self.session(sid)
            if s is not None:
                out.append(s)
        return out

    def _standing(self) -> list[dict]:
        try:
            return json.loads((self.dir / "standing.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def stands(self, map_id: str, xy, now: float) -> dict | None:
        """The thing taken to stand where somebody is seen (see STANDS_M), or None: somebody is told about."""
        for it in self._standing():
            if (it["map"] == map_id and math.hypot(it["x"] - xy[0], it["y"] - xy[1]) <= STANDS_M
                    and now - it["last"] <= STANDS_KEEP_S
                    and (it.get("marked") or (it["times"] >= STANDS_TIMES and it["last"] - it["first"] >= STANDS_SPAN_S))):
                return it
        return None

    def marked(self, map_id: str, xy, now: float) -> bool:
        """Somebody marked a thing standing within STANDS_M of `xy` (mark_standing): somebody lying down seen there is
        told without the mention and not guarded (2026-12-03)."""
        return any(it["map"] == map_id and it.get("marked") and now - it["last"] <= STANDS_KEEP_S
                   and math.hypot(it["x"] - xy[0], it["y"] - xy[1]) <= STANDS_M for it in self._standing())

    def seen_standing(self, map_id: str, xy, now: float, told: bool) -> None:
        """Somebody was seen at a place: told about (it counts toward a thing standing there), or not told because
        a thing is taken to stand there (which keeps it so). Places not seen for STANDS_KEEP_S are forgotten."""
        with self.lock:
            kept = [it for it in self._standing() if now - it["last"] <= STANDS_KEEP_S]
            at = next((it for it in kept if it["map"] == map_id
                       and math.hypot(it["x"] - xy[0], it["y"] - xy[1]) <= STANDS_M), None)
            if at is None:
                if not told:
                    return
                at = {"map": map_id, "x": round(xy[0], 2), "y": round(xy[1], 2), "first": now, "last": now, "times": 0}
                kept.append(at)
            at["last"] = now
            at["times"] += 1 if told else 0
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text(self.dir / "standing.json", json.dumps(kept))

    def mark_standing(self, map_id: str, xy, now: float, on: bool = True) -> None:
        """Somebody said what was told about at `xy` is a thing standing there (on), or took that back: marked, a
        place is a thing at once; the rule above (told twice, a day apart) still holds besides."""
        with self.lock:
            kept = [it for it in self._standing() if now - it["last"] <= STANDS_KEEP_S]
            at = next((it for it in kept if it["map"] == map_id
                       and math.hypot(it["x"] - xy[0], it["y"] - xy[1]) <= STANDS_M), None)
            if at is None:
                if not on:
                    return
                at = {"map": map_id, "x": round(xy[0], 2), "y": round(xy[1], 2), "first": now, "last": now, "times": 0}
                kept.append(at)
            at["marked"] = on
            at["last"] = max(at["last"], now)
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text(self.dir / "standing.json", json.dumps(kept))

    # what looked like smoke or flames from a place, looking one way, and was none, somebody said (closing its incident)
    def _lamps(self) -> list[dict]:
        try:
            return json.loads((self.dir / "lamps.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _keep_lamps(self, lamps: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_text(self.dir / "lamps.json", json.dumps(lamps))
        names = {it["photo"] for it in lamps}
        for p in (self.dir / "lamps").glob("*.jpg"):
            if p.name not in names:
                p.unlink(missing_ok=True)

    def lamp(self, map_id: str | None, pose, now: float, seen: bool = False) -> bytes | None:
        """The photo of what was no smoke from about `pose`, looking about that way; None: nothing known there. `seen`: it was
        seen again just now, and is kept on."""
        with self.lock:
            lamps = self._lamps()
            it = next((it for it in reversed(lamps) if _same_view(it, map_id, pose) and now - it["last"] <= LAMP_KEEP_S), None)
            if it is None:
                return None
            if seen:
                it["last"] = now
                self._keep_lamps(lamps)
        try:
            return (self.dir / "lamps" / it["photo"]).read_bytes()
        except OSError:
            return None

    def mark_lamp(self, map_id: str | None, pose, jpg: bytes | None, now: float) -> None:
        """Somebody said what was told of from `pose` was no smoke (`jpg` its photo), or, with None, that it was."""
        with self.lock:
            lamps = [it for it in self._lamps() if not _same_view(it, map_id, pose) and now - it["last"] <= LAMP_KEEP_S]
            if jpg is not None:
                (self.dir / "lamps").mkdir(parents=True, exist_ok=True)
                name = f"{round(now * 1000)}.jpg"
                (self.dir / "lamps" / name).write_bytes(jpg)
                lamps.append({"map": map_id, "x": round(pose[0], 2), "y": round(pose[1], 2), "yaw": round(pose[2], 3), "photo": name, "last": now})
            self._keep_lamps(lamps)

    def save_photo(self, sid: str, name: str, jpg: bytes) -> None:
        d = self.dir / sid / "photos"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(jpg)

    def photo(self, sid: str, name: str) -> Path | None:
        if not SAFE.match(sid) or not re.match(r"^[\w.-]+\.jpg$", name):
            return None
        p = self.dir / sid / "photos" / name
        return p if p.exists() else None

    def prune(self, now: float) -> None:
        """Stretches that started more than KEEP_DAYS ago go, photos and all."""
        if not self.dir.exists():
            return
        cut = time.strftime("%Y%m%d-%H%M%S", time.localtime(now - KEEP_DAYS * 86400))
        for p in self.dir.iterdir():
            if SAFE.match(p.name) and p.name < cut:
                shutil.rmtree(p, ignore_errors=True)


def _same_view(it: dict, map_id: str | None, pose) -> bool:
    return (it["map"] == map_id and math.hypot(it["x"] - pose[0], it["y"] - pose[1]) <= LAMP_M
            and abs(math.remainder(it["yaw"] - pose[2], math.tau)) <= LAMP_TURN)


def look_headings(cams: list[tuple[float, float]]) -> list[float]:
    """Where to look from at a point, as turns left from the heading it got there with: the fewest headings, equal
    turns apart, from which cameras at (yaw, field of view; rad) see all round between them, each view overlapping
    the next by LOOK_OVERLAP. A front and a back camera of about 100° each: two, a quarter turn apart; a front
    camera alone: four."""
    if not cams:
        return [0.0]
    around = np.linspace(0.0, math.tau, 360, endpoint=False)
    for n in range(1, MAX_HEADINGS + 1):
        step = math.tau / (n * len(cams))
        views = [(yaw + k * step, fov / 2 - LOOK_OVERLAP / 2) for k in range(n) for yaw, fov in cams]
        if all(any(abs(math.remainder(a - d, math.tau)) <= half for d, half in views) for a in around):
            return [k * step for k in range(n)]
    return [k * math.tau / MAX_HEADINGS for k in range(MAX_HEADINGS)]


def too_dark(jpg: bytes) -> bool:
    """Too dark a picture to make anybody out in (DARK)."""
    return ImageStat.Stat(Image.open(io.BytesIO(jpg)).convert("L")).mean[0] < DARK


def floor_halves(jpg: bytes) -> list[tuple[bytes, tuple[int, int, int, int]]]:
    """The band of a picture where somebody lying on the floor shows to a low camera (a thin strip that neither the
    detector nor an agent makes out at full size), its left and right parts at twice the size: each (the part as a
    JPEG, where it is in the picture as x, y, w, h)."""
    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    w, h = im.size
    y0, y1 = round(h * DOWN_BAND[0]), round(h * DOWN_BAND[1])
    part = round(w * DOWN_PART)
    out = []
    for x0 in (0, w - part):
        buf = io.BytesIO()
        im.crop((x0, y0, x0 + part, y1)).resize((part * 2, (y1 - y0) * 2), Image.LANCZOS).save(buf, "JPEG", quality=90)
        out.append((buf.getvalue(), (x0, y0, part, y1 - y0)))
    return out


@dataclass
class Sighting:
    kind: str  # person, person_down, smoke; down_maybe (the agent said so of a floor band part on the move)
    jpg: bytes
    pose: tuple[float, float, float]
    box: tuple | None = None
    note: str = ""
    camera: str = "front"  # the camera that saw it


class Sentry:
    """`settings()`: (SentrySettings, WorkHours); `points(spacing, wall_m)`: (revision, the turning points) on the current
    map, or a note code; `areas()`: the priority areas there; `go(x, y, yaw)` drives the cockpit's own route
    there and `wait(timeout)` waits for it: ("arrived" or how it failed, the note why); `idle()`: nobody else drives or commands
    the robot; `patrol_wanted()`: a patrol runs or waits to set off; `recorder(save_photo)`: a trail recorder (as a
    patrol's); `light(which, intensity)` sets a lamp and says what it was; `alerts`: the messages sent out;
    `restarts`: when the robot restarts itself each day ("HH:MM", "HH:MM"), which it is on its dock for (on
    2026-12-02 a Kachaka restarted 11 m out on a walk, came back not knowing where it stood, and ran flat there)."""

    def __init__(self, robot: RobotAdapter, teleop, store: SentryStore,
                 settings: Callable[[], tuple[P.SentrySettings, P.WorkHours]],
                 points: Callable[[float, float], tuple[int, list[tuple[float, float]]] | str],
                 areas: Callable[[], list[P.SentryArea]], go: Callable[[float, float, float | None], CommandResult],
                 wait: Callable[[float], tuple[str, P.Note | None]], go_home: Callable[[], CommandResult], halt: Callable[[], None],
                 on_dock: Callable[[], bool], idle: Callable[[], bool], patrol_wanted: Callable[[], bool],
                 asks, map_id: Callable[[], str | None], people=None, say: Callable[[str], object] | None = None,
                 alerts=None, recorder: Callable[[Callable], object] | None = None,
                 light: Callable[[str, int], int] | None = None, lang: Callable[[], str] = lambda: "en",
                 minute_s: float = 60.0, restarts: tuple[str, str] | None = None,
                 guard_on: Callable[[], bool] = lambda: False, held: Callable[[], bool] = lambda: False,
                 place: Callable[[str], object | None] = lambda pid: None):
        self.robot, self.teleop, self.store, self.kept_settings = robot, teleop, store, settings
        self.place = place
        self.restarts = restarts
        self.points_of, self.kept_areas, self.go, self.wait, self.go_home, self.halt = points, areas, go, wait, go_home, halt
        self.on_dock, self.idle, self.patrol_wanted, self.asks, self.map_id = on_dock, idle, patrol_wanted, asks, map_id
        self.people = people.twin() if people is not None and hasattr(people, "twin") else people
        self.say, self.alerts, self.recorder, self.light, self.lang = say, alerts, recorder, light, lang
        self.minute_s = minute_s
        self.guard_on = guard_on  # the guard stands (guard.py): it has the robot, the sentry stands down
        self.held = held  # the robot is on its own (docs/onboard.md): the stretch ends, handed over, none starts
        self.onboard = False  # this is the robot's own agent: its sessions say so
        # The state: held only briefly (never over a drive, a file or a question), and not at all to read `live`,
        # which the server's event loop reads ten times a second.
        self.lock = threading.RLock()
        # Its drives are sent under this one, and a pause (Giving way) is set under it, so none goes out after a
        # pause. Taken before `lock`; nothing that waits on the scheduler is called under it (the scheduler asks
        # it to make way holding its own lock).
        self.drive_lock = threading.Lock()
        self.wake = threading.Event()
        self.closed = False
        self.session: P.SentrySession | None = None
        self.live: P.SentryLive | None = None
        self.wanted_manual: float | None = None  # Start pressed: a stretch until then
        self.off_until = 0.0  # Stop pressed: no stretch of its own before then
        self.once = store.once()  # a stretch planned once, kept over a restart until it is over
        self.change: P.SentryChange | None = None  # different for this stretch only (modes.py)
        self.flags: set[str] = set()  # stop, continue, home
        self.paused: str | None = None
        self.pending: Sighting | None = None
        self.turning = False
        self.cams: list[str] = ["front"]  # the cameras it looks with (those of LOOK_CAMERAS the robot has)
        self.headings: list[float] = look_headings([(0.0, sighting.FOV_DEFAULT)])  # where it looks from at a point
        self.walking = False
        self.asking = False  # a question of the watch's is out (they go one at a time, beside the watch)
        self.rev = None
        self.pts = np.empty((0, 2))
        self.seen = np.empty(0)
        self.away: dict[int, float] = {}  # point -> left out until
        self.areas: list[tuple[P.SentryArea, list[int]]] = []
        self.overdue: set[int] = set()
        self.late: dict[str, int] = {}  # priority area -> times one of its points went late
        self.worst: dict[str, float] = {}  # priority area -> the longest a point of it went unseen (s)
        self.told_people: list[tuple[float, float, float]] = []  # x, y, when
        self.asked_lying: list[tuple[float, float, float]] = []
        self.asked_people: list[tuple[float, float, float]] = []  # where the agent was asked of somebody: x, y, when
        self.failed: dict[int, int] = {}  # point -> times running it could not get there
        self.no_smoke: list[tuple[float, float, float, float]] = []  # looking where it saw no smoke standing still
        # what it guarded and was told to leave: kind, x, y, the way it was seen (smoke), when
        self.known: list[tuple[str, float, float, float | None, float]] = []
        self.again_at = 0.0  # when smoke seen again after it was seen to was last told
        self.quiet = False
        self.no_agent_told = False
        self.walk: P.SentryWalk | None = None
        self.rest_until = 0.0
        self.stuck_at: tuple[float, float] | None = None
        self.stuck_told: list[tuple[float, float]] = []  # where being stuck was told this stretch
        self.home_tried, self.flat_told = 0.0, False  # when it last went home; told of its battery off the dock

    # ---------- from the page and the server ----------
    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="sentry").start()

    def close(self) -> None:
        self.closed = True
        self.wake.set()

    def state(self) -> P.SentryLive | None:
        return self.live  # replaced whole, never changed in place

    def settings(self) -> tuple[P.SentrySettings, P.WorkHours]:
        s, h = self.kept_settings()
        return modes.apply(s, self.change), h

    def areas_of(self) -> list[P.SentryArea]:
        """The priority areas, and round each place to be seen more often this stretch another."""
        out = list(self.kept_areas())
        for a in self.change.areas if self.change is not None else []:
            if (p := self.place(a.place)) is not None:
                out.append(P.SentryArea(id=f"once-{a.place}"[:64], x1=p.x - SPOT_M, y1=p.y - SPOT_M, x2=p.x + SPOT_M,
                                        y2=p.y + SPOT_M, every_min=a.every_min, name=(a.name or p.name)[:40]))
        return out

    def plan_once(self, once: P.SentryOnce, now: float | None = None) -> CommandResult:
        """A stretch from a time to a time, with what is different for it. While a stretch is on and this one is due,
        it goes on with the change, until the later of the two ends."""
        now = time.time() if now is None else now
        if once.until <= max(now, once.at):
            return CommandResult(ok=False, detail="sentry_bad_until")
        with self.lock:
            self.once, self.change = once, None
            self.store.keep_once(once)
            if once.at <= now:
                self.off_until = 0.0
        self._take_once(now)
        self.wake.set()
        _log(f"planned once from {time.strftime('%m-%d %H:%M', time.localtime(once.at))} until "
             f"{time.strftime('%m-%d %H:%M', time.localtime(once.until))}")
        return CommandResult(ok=True)

    def cancel_once(self) -> bool:
        """Drops the stretch planned (one that has begun is ended with Stop)."""
        with self.lock:
            if self.once is None or self.change is not None:
                return False
            self._drop_once()
        return True

    def planned(self) -> P.SentryOnce | None:
        """The stretch planned, until it begins."""
        return self.once if self.change is None else None

    def planned_view(self) -> P.SentryPlanned | None:
        o = self.planned()
        return None if o is None else P.SentryPlanned(at=o.at, until=o.until, by=o.by, areas=o.change.areas,
                                                      changed=modes.changed(self.kept_settings()[0], o.change))

    def _drop_once(self) -> None:
        self.once, self.change = None, None
        self.store.keep_once(None)

    def _take_once(self, now: float) -> None:
        """The stretch on now is the one planned: with its change from here on."""
        with self.lock:
            once = self.once
            if once is None or self.session is None or self.change is not None or now < once.at:
                return
            s, _ = self.kept_settings()
            self.change = once.change
            self.session.until = max(self.session.until, once.until)
            if self.wanted_manual is not None:
                self.wanted_manual = self.session.until
            self._update(until=self.session.until, changed=modes.changed(s, once.change), areas=once.change.areas)
        self._lay_out(now)

    def begin(self, now: float | None = None) -> CommandResult:
        """Start: a stretch from now until Stop or the end of the hours it is in or comes to."""
        now = time.time() if now is None else now
        s, h = self.settings()
        with self.lock:
            if self.session is not None or self.wanted_manual is not None:
                return CommandResult(ok=False, detail="sentry_running")
            self.wanted_manual = hours_end(now, s, h)
            self.off_until = 0.0
        self.wake.set()
        return CommandResult(ok=True)

    def stop(self) -> None:
        """Stop: the stretch ends (home), and none starts by itself before its hours come round again."""
        s, h = self.settings()
        # Under the lock its drives go out under: once it sees the stop it sets off home, and the halt here must
        # not catch that drive (in a test on 2026-11-18 it did, and the robot stayed out).
        with self.drive_lock:
            with self.lock:
                now = time.time()
                self.wanted_manual = None
                if self.once is not None and now >= self.once.at:
                    self._drop_once()
                self.off_until = hours_end(now, s, h) if in_hours(now, s, h) else 0.0
                if self.session is not None:
                    self.flags.add("stop")
                ours = self.live is not None and self.live.phase in ("walking", "looking", "returning", "guarding")
            self._interrupt(ours)  # the robot driven by somebody else (paused) is left to them

    def go_on(self, how: str) -> bool:
        """From guarding something: "continue" walks on, "home" goes back to rest."""
        with self.lock:
            if self.live is None or self.live.phase != "guarding":
                return False
            self.flags.add(how)
        self.wake.set()
        return True

    def quiet_people(self) -> bool:
        with self.lock:
            if self.session is None:
                return False
            self.quiet = True
            self._update(quiet_people=True)
        return True

    def out(self) -> bool:
        """Whether it has the robot away from the dock now (walking, looking or on its way home)."""
        live = self.live
        return live is not None and live.phase in ("walking", "looking", "returning")

    def guarding(self) -> bool:
        live = self.live
        return live is not None and live.phase == "guarding"

    def pause(self, why: str, halt: bool = True) -> None:
        """Somebody else wants the robot: someone here (before their command goes out: `halt` stops the sentry's own
        drive), someone not through the cockpit (their command already runs: not halted), an emergency stop. It
        waits until the robot has been left alone (sentry.py, Giving way)."""
        with self.drive_lock, self.lock:
            if self.session is None or self.paused is not None:
                return
            out = self.live is not None and self.live.phase != "resting"
            self._paused_now(why)
            session = self.session
        _log(f"paused: {why}")
        if out or self.walking:
            self._interrupt(halt)
        if self.alerts is not None:
            self.alerts.sentry_paused(session, why)
        self.store.save(session)

    def make_way(self) -> bool:
        """A patrol or a capture plan wants to set off: the stretch waits until none runs or waits (paused under
        the lock its own drives are sent under, so none goes out after this). True when it had the robot out: it
        is sent home, and the patrol waits for it."""
        with self.drive_lock, self.lock:
            if self.session is None or self.paused == "patrol":
                return False
            out = self.live is not None and self.live.phase in ("walking", "looking", "returning")
            self._paused_now("patrol")
            session = self.session
        _log("making way for a patrol")
        self.store.save(session)
        if out:
            self._interrupt(True)
            self.go_home()
        return out

    def _paused_now(self, why: str) -> None:
        """(the lock held) A pause starts, ending one already on."""
        now = time.time()
        for p in self.session.pauses:
            if p.until is None:
                p.until = now
        self.paused = why
        self.session.pauses.append(P.SentryPause(at=now, why=why))
        self._update(phase="paused", why=why, target=None)

    # ---------- the loop ----------
    def _loop(self) -> None:
        while not self.closed:
            try:
                self._tick()
            except Exception:  # noqa: BLE001  the loop must go on
                _log("failed:\n" + traceback.format_exc())
                with self.lock:
                    if self.session is not None:
                        self._close("failed")
            self.wake.wait(TICK_S)
            self.wake.clear()

    def _wanted(self, now: float) -> tuple[str, float] | None:
        if self.held() or self.map_id() is None:  # no stretch before the map: it lays its points on it
            return None
        s, h = self.settings()
        with self.lock:
            if self.once is not None and now >= self.once.at:
                if now < self.once.until:
                    self.wanted_manual = max(self.wanted_manual or 0.0, self.once.until)
                else:  # its time went by with no map, or the robot on its own
                    self._drop_once()
            if self.wanted_manual is not None:
                if now < self.wanted_manual:
                    return "manual", self.wanted_manual
                self.wanted_manual = None
            if s.scheduled and now >= self.off_until and in_hours(now, s, h):
                return "schedule", hours_end(now, s, h)
        return None

    def _tick(self) -> None:
        now = time.time()
        want = self._wanted(now)
        if want is None:
            return
        self.store.prune(now)
        self._open(*want, now)
        try:
            self._stretch()
            outcome = "stopped" if "stop" in self.flags else "handed_over" if self.held() else "done"
        except Exception:  # noqa: BLE001  recorded as failed; no new stretch for FAILED_S (no message every tick)
            _log("failed:\n" + traceback.format_exc())
            outcome = "failed"
            with self.lock:
                self.wanted_manual, self.off_until = None, time.time() + FAILED_S
                if self.once is not None and self.change is not None:
                    self.once = self.once.model_copy(update={"at": self.off_until})
        with self.lock:
            if self.session is not None:
                self._close(outcome)

    def _ending(self, guarding: bool = False) -> bool:
        """Whether the stretch ends: Stop, or its hours over (not while `guarding`: what it guards keeps it there
        until Continue or Home)."""
        with self.lock:
            if self.closed or "stop" in self.flags or self.session is None or self.held():
                return True
            if guarding:
                return False
            now = time.time()
            if now >= self.session.until:
                return True
            if self.session.trigger == "schedule":
                s, _ = self.settings()
                return not s.scheduled
            return self.wanted_manual is None

    def _open(self, trigger: str, until: float, now: float) -> None:
        sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        with self.lock:
            self.session = P.SentrySession(id=sid, trigger=trigger, started=now, until=until, map_id=self.map_id(),
                                           onboard=self.onboard)
            self.flags.clear()
            self.paused, self.pending, self.quiet, self.no_agent_told = None, None, False, False
            self.told_people, self.asked_lying, self.away, self.overdue = [], [], {}, set()
            self.known, self.asked_people, self.no_smoke, self.again_at = [], [], [], 0.0
            self.failed = {}
            self.late, self.worst = {}, {}
            self.stuck_at, self.stuck_told = None, []
            self.home_tried, self.flat_told = 0.0, False
            self.rev = None
            self.live = P.SentryLive(session=sid, trigger=trigger, phase="resting", until=until,
                                     next_walk=now + START_S, points=0, seen=0, agent=self.asks.answerable)
            self.rest_until = now + START_S
        self._take_once(now)
        self._lay_out(now)
        with self.lock:
            session = self.session
        self.store.save(session)
        _log(f"started ({trigger}) until {time.strftime('%m-%d %H:%M', time.localtime(until))}, {len(self.pts)} points")
        if self.alerts is not None:
            self.alerts.sentry_started(session)

    def _close(self, outcome: str) -> None:
        """Ends the stretch (the lock held): the record."""
        s = self.session
        if s is None:
            return
        now = time.time()
        for p in s.pauses:
            if p.until is None:
                p.until = now
        self.session = s.model_copy(update={"ended": now, "outcome": outcome, "seen": self._seen_count(),
                                            "areas": self._area_reports(s)})
        done = self.session
        try:
            self.store.save(done)  # first: whoever sees it over reads the record at once
        finally:
            self.session, self.live, self.paused, self.walk = None, None, None, None
        if self.once is not None and self.change is not None and outcome in ("done", "stopped") and not self.closed:
            self._drop_once()  # over; a restart, a failure or the robot on its own is not its end
        self.change = None
        self.flags.discard("stop")
        _log(f"ended: {outcome}")

    # ---------- a stretch: resting and walking in turn ----------
    def _stretch(self) -> None:
        if not self.on_dock() and not self._ending():
            self._home()
        while not self._ending():
            self._take_once(time.time())
            if self.paused is not None:
                self._paused()
                continue
            if self.patrol_wanted() or self.guard_on():
                self._wait_patrol("guard" if self.guard_on() else "patrol")
                continue
            now = time.time()
            b = self._battery()
            if self._missed_dock():  # again and again, and no walk from where it stands
                _, status = self.robot.get("status")
                putting_back = bool(status and status["command"])  # itself, its charging contact having dropped (foreign.py)
                if now - self.home_tried >= HOME_RETRY_S and not putting_back:
                    self._home()
                    if not self._missed_dock():  # the rest starts on the dock, not where the first try ended
                        self.rest_until = time.time() + self._minutes(self.settings()[0].rest_min)
                    continue
                if b is not None and b <= FLAT_BATTERY and not self.flat_told and self.alerts is not None:
                    self.flat_told = True
                    self.alerts.sentry_low(self.session, b)
                self._update(phase="resting", next_walk=None, walk_until=None, target=None)
                self._sleep(TICK_S * 5)
                continue
            self.flat_told = False
            # a priority area's outing only once the stretch has walked: its first walk sees to the due points first
            due = bool(self.session and self.session.walks) and bool(self._due(now))
            kept = self._kept_in(now)
            if kept is not None:  # not even a priority area's outing: the robot restarts itself
                self.rest_until = max(self.rest_until, kept)
            if kept is not None or (now < self.rest_until and not due) or (b is not None and b < WALK_BATTERY):
                if b is not None and b < WALK_BATTERY:
                    self.rest_until = max(self.rest_until, now + 60.0)
                self._update(phase="resting", next_walk=self.rest_until, walk_until=None, target=None)
                nxt = min([self.rest_until] + [t for t in [self._next_due(now)] if t is not None])
                self._sleep(max(0.5, min(TICK_S * 5, nxt - now)))
                continue
            self._walks("turn" if now >= self.rest_until else "priority")
        if not self.on_dock() and not self.closed:
            self._home()

    def _walks(self, why: str) -> None:
        """A walk, and the ones Continue starts after it; then home to rest, a fresh rest unless it was a priority
        area's outing that saw its points (that one goes back to the rest it left)."""
        first = why
        while True:
            how = self._walk(why, only_due=why == "priority")
            if how != "continue":
                break
            why = "resume"
        if how in ("ending", "paused"):
            return
        if how == "stuck":  # home, if it can: the points round it may only be out of reach (a door shut)
            _, before = self.robot.get("pose")
            self._home()
            _, after = self.robot.get("pose")
            moved = before is not None and after is not None and \
                math.hypot(after[0] - before[0], after[1] - before[1]) >= STUCK_FREE_M
            if not (self.on_dock() or moved):
                self._stuck()
                return
        else:
            self._home()
        if not (first == "priority" and how == "nowhere"):  # the rest starts on the dock
            self.rest_until = time.time() + self._minutes(self.settings()[0].rest_min)
        self._update(phase="resting", next_walk=self.rest_until, walk_until=None, target=None)

    def _stuck(self) -> None:
        """Legs fail one after another, the robot not moving, and it cannot get home either: paused, told once a
        place a stretch, until somebody moves it (STUCK_FREE_M) or STUCK_RETRY_S has passed."""
        _, pose = self.robot.get("pose")
        at = (float(pose[0]), float(pose[1])) if pose is not None else (0.0, 0.0)
        with self.drive_lock, self.lock:
            if self.session is None or self.paused is not None:
                return
            self.stuck_at = at
            self._paused_now("stuck")
            session = self.session
            told = any(math.hypot(x - at[0], y - at[1]) < 1.0 for x, y in self.stuck_told)
            self.stuck_told.append(at)
        _log(f"stuck at ({at[0]:.2f}, {at[1]:.2f})")
        self.store.save(session)
        if self.alerts is not None and not told:
            self.alerts.sentry_paused(session, "stuck")

    def _wait_patrol(self, why: str = "patrol") -> None:
        """A patrol or the guard has the robot (started while it rested): waited for, without touching its drive."""
        with self.lock:
            if self.session is None or self.paused is not None:
                return
            self._paused_now(why)

    def _minutes(self, m: float) -> float:
        return m * self.minute_s

    def _sleep(self, secs: float) -> None:
        self.wake.wait(secs)
        self.wake.clear()

    def _paused(self) -> None:
        """Waits for the robot to be left alone (or the patrol to be over), then goes on."""
        why = self.paused
        alone_since, since = None, time.time()
        while not self._ending():
            quiet = self.idle() and not self.patrol_wanted() and not self.guard_on()
            now = time.time()
            alone_since = (alone_since or now) if quiet else None
            if why == "stuck":
                _, pose = self.robot.get("pose")
                freed = (pose is not None and self.stuck_at is not None
                         and math.hypot(pose[0] - self.stuck_at[0], pose[1] - self.stuck_at[1]) >= STUCK_FREE_M)
                if alone_since is not None and ((freed and now - alone_since >= PATROL_QUIET_S)
                                                or now - since >= STUCK_RETRY_S):
                    break
            elif alone_since is not None and now - alone_since >= (PATROL_QUIET_S if why in ("patrol", "guard") else IDLE_S):
                break
            self._sleep(TICK_S)
        if self._ending():
            return  # still paused: the robot is left where it is, to whoever has it
        with self.lock:
            if self.session is None:
                return
            for p in self.session.pauses:
                if p.until is None:
                    p.until = time.time()
            self.paused = None
            self.flags.discard("continue")
            self.flags.discard("home")
            session = self.session
        self.store.save(session)
        _log(f"going on after: {why}")
        if why in ("patrol", "guard"):
            self.rest_until = time.time() + self._minutes(self.settings()[0].rest_min)
            self._update(phase="resting", why=None, next_walk=self.rest_until)
            return
        if self.alerts is not None and why != "stuck":  # trying again after being stuck is no news
            self.alerts.sentry_resumed(session)
        self._update(phase="resting", why=None, next_walk=time.time())
        if self._kept_in(time.time()) is None:  # else home and no walk, from the stretch
            self._walks("resume")

    def _kept_in(self, now: float) -> float | None:
        """Until when it stays on its dock for the robot's own restart (kept_in), or None."""
        return kept_in(now, self.restarts, self._minutes(self.settings()[0].walk_min) + HOME_LEAD_S)

    def _missed_dock(self) -> bool:
        """Off its dock, for a robot that has one to charge on (one without, home is where it was sent)."""
        return "docking" in self.robot.features and not self.on_dock()

    def _home(self) -> None:
        with self.drive_lock:
            if self.paused is not None:
                return
            self._update(phase="returning", target=None)
            r = self.go_home()
        self.home_tried = time.time()
        if not r.ok:
            _log(f"the way home was not taken: {r.detail or r.code}")
        else:
            outcome, why = self.wait(LEG_TIMEOUT_S)
            if outcome != "arrived" and not self.on_dock():
                _log(f"the way home ended {outcome}{f' ({why.code})' if why else ''}")
        if self.paused is None and not self._ending() and self._missed_dock():
            _log("did not get onto the dock")
            with self.lock:
                session = self.session
                if session is not None:
                    session.home_failed.append(time.time())
            if session is not None:
                self.store.save(session)

    def _tell_blind(self) -> None:
        """Nobody looks at the pictures (no model and no agent, or the model out of reach for BLIND_S): told once, and again when
        somebody does. It goes on watching for people meanwhile."""
        if self.alerts is None or self.session is None:
            return
        if self.asks.answerable:
            if self.no_agent_told:
                self.no_agent_told = False
                self.alerts.sentry_sees_again(self.session)
            return
        since = self.asks.judge.down_since if self.asks.own else None
        if not self.no_agent_told and (not self.asks.own or (since is not None and time.time() - since >= self._minutes(BLIND_S / 60))):
            self.no_agent_told = True
            self.alerts.sentry_no_agent(self.session, self.asks.own)

    # ---------- walking ----------
    def _walk(self, why: str, only_due: bool) -> str:
        """One walk: point to point until its time is up ("time"), the due points are seen ("nowhere"), the battery
        runs low, something is guarded and left ("continue": walk again; "home"), a pause or the stretch's end."""
        s, _ = self.settings()
        now = time.time()
        self._lay_out(now)
        if not len(self.pts):
            return "nowhere"
        until = now + self._minutes(s.walk_min)
        with self.drive_lock, self.lock:
            if self.session is None:
                return "ending"
            if self.paused is not None:
                return "paused"
            n = len(self.session.walks) + 1
            self.walk = P.SentryWalk(started=now, why=why)
            self.session.walks.append(self.walk)
            self.walking = True
            self.pending = None
            self._update(phase="walking", walk_until=None if only_due else until, next_walk=None)
        self._tell_blind()
        mounts = {c.id: c for c in self.robot.cameras if c.id in LOOK_CAMERAS}
        self.cams = [c for c in LOOK_CAMERAS if c in mounts] or ["front"]
        self.headings = look_headings([(mounts[c].yaw if c in mounts else 0.0, sighting.fov(self.robot, c))
                                       for c in self.cams])
        watching = ["page"] + [c for c in self.cams if c != "front"]
        lamps = {}
        rec = self.recorder(lambda name, jpg, boxes, raw: self._trail_photo(n, name, jpg, boxes)) \
            if self.recorder is not None else None
        stop = threading.Event()
        watch = threading.Thread(target=self._watch, args=(stop, rec), daemon=True, name="sentry-watch")
        watch.start()
        how = "time"
        fails: list[tuple[float, float]] = []  # where the robot stood at each of the legs failed in a row
        for name in watching:  # held from here to the first thing done below when the walk is over, whatever the
            self.robot.store.watch(name, +1)  # robot does meanwhile: a stream left watched keeps its lidar turning
        try:
            if self.light is not None:
                for which in ("front", "back"):
                    if f"lights_{which}" in self.robot.features:
                        before = self._lamp(which, LIGHT_ON)
                        if before is not None:
                            lamps[which] = before
            while True:
                self._tell_blind()
                if self._ending():
                    how = "ending"
                    break
                if self.paused is not None:
                    how = "paused"
                    break
                if self.pending is not None:
                    how = self._sighted()
                    if how != "walk":
                        break
                    continue
                if not only_due and time.time() >= until:
                    break
                b = self._battery()
                if b is not None and b < HOME_BATTERY:
                    how = "battery"
                    break
                _, pose = self.robot.get("pose")
                if pose is None:
                    self._sleep(1.0)
                    continue
                i = self._next(pose, time.time(), only_due)
                if i is None:
                    how = "nowhere"
                    break
                x, y = (float(v) for v in self.pts[i])
                self._update(target=(round(x, 2), round(y, 2)))
                wanted = self.patrol_wanted()  # not under drive_lock: it waits on the scheduler
                with self.drive_lock:
                    if self.paused is not None or self.pending is not None or self._ending():
                        continue
                    if wanted:
                        with self.lock:
                            self._paused_now("patrol")
                        continue
                    r = self.go(x, y, None)
                outcome, why = self.wait(LEG_TIMEOUT_S) if r.ok else ("failed", None)
                if self.pending is not None or self.paused is not None or self._ending():
                    continue
                if outcome != "arrived":
                    self.failed[i] = n_failed = self.failed.get(i, 0) + 1
                    narrow = why is not None and NARROW in str(why.params.get("codes", "")).split(", ")
                    self.away[i] = (math.inf if narrow or n_failed > len(UNREACHABLE_S)
                                    else time.time() + UNREACHABLE_S[n_failed - 1])
                    if narrow:
                        _log(f"({x:.2f}, {y:.2f}) is too narrow, says the robot: left out for the stretch")
                    with self.lock:
                        if self.session is not None and not any(abs(u[0] - x) < 0.01 and abs(u[1] - y) < 0.01
                                                                for u in self.session.unreachable):
                            self.session.unreachable.append((round(x, 2), round(y, 2)))
                    _log(f"could not get to ({x:.2f}, {y:.2f}): {r.detail or (why.code if why else outcome)}")
                    _, now_pose = self.robot.get("pose")
                    if now_pose is not None:
                        fails.append((float(now_pose[0]), float(now_pose[1])))
                        last = fails[-STUCK_LEGS:]
                        if len(last) == STUCK_LEGS and max(math.hypot(fx - last[-1][0], fy - last[-1][1])
                                                           for fx, fy in last) < STUCK_M:
                            how = "stuck"
                            break
                    continue
                fails.clear()
                self.failed.pop(i, None)
                if self._look_round():
                    self.seen[i] = time.time()
                    with self.lock:
                        if self.walk is not None:
                            self.walk.points += 1
        finally:
            stop.set()
            watch.join(timeout=5)
            for name in watching:  # before anything is asked of the robot: with its link down that fails, and on
                self.robot.store.watch(name, -1)  # 2026-11-22 the lidar then turned for 29 hours on its charger
            try:
                self.teleop.stop_spin()
            finally:
                try:
                    for which, before in lamps.items():
                        self._lamp(which, before)
                finally:
                    with self.lock:
                        self.walking = False
                        left, self.pending = self.pending, None
                        if self.walk is not None:
                            self.walk.ended = time.time()
                        self.walk = None
                        session = self.session
                        if session is not None:
                            session.seen = self._seen_count()
                    if session is not None:
                        self.store.save(session)
                    if left is not None:  # it came as the walk was ending anyway
                        self._aside(self._late, left)
        return how

    def _lamp(self, which: str, level: int) -> int | None:
        return lights.set_lamp(self.light, which, level, _log, closed=lambda: bool(self.closed))

    def _next(self, pose, now: float, only_due: bool) -> int | None:
        """The point to go to next: a due priority point (the longest overdue first, less FAR_S a metre), or else
        the point unseen the longest, less FAR_S a metre; None when there is none (or, `only_due`, none due)."""
        d = np.hypot(self.pts[:, 0] - pose[0], self.pts[:, 1] - pose[1])
        ok = np.array([self.away.get(i, 0.0) <= now for i in range(len(self.pts))])
        due = [i for i in self._due(now) if ok[i]]
        if due:
            score = {i: (now - self.seen[i] - self._period(i)) - FAR_S * d[i] for i in due}
            return max(score, key=score.get)
        if only_due or not ok.any():
            return None
        score = np.where(ok, (now - self.seen) - FAR_S * d, -np.inf)
        return int(np.argmax(score))

    def _period(self, i: int) -> float:
        return min((self._minutes(a.every_min) for a, idx in self.areas if i in idx), default=math.inf)

    def _due(self, now: float) -> list[int]:
        return [i for a, idx in self.areas for i in idx
                if now - self.seen[i] >= self._minutes(a.every_min) - EARLY_S and self.away.get(i, 0.0) <= now]

    def _next_due(self, now: float) -> float | None:
        times = [self.seen[i] + self._minutes(a.every_min) - EARLY_S for a, idx in self.areas for i in idx]
        return min(times) if times else None

    def _look_round(self) -> bool:
        """From each of its headings in turn, asking about smoke in every camera's picture (the watch looks for
        people meanwhile). False when something stopped it."""
        try:
            self.turning = True
            at = 0.0
            for h in self.headings:
                if self.pending is not None or self.paused is not None or self._ending():
                    return False
                if h > at:
                    if not self._turn(TURN_W, h - at):
                        return False
                    while self.teleop.spin_status()[0]:
                        time.sleep(0.05)
                    if self.teleop.spin_status()[2] in ("spin_cancelled", "spin_estop"):
                        return False
                    at = h
                time.sleep(SETTLE_S)
                _, pose = self.robot.get("pose")
                for cam in self.cams:
                    if self.pending is not None or pose is None:
                        break
                    t, jpg = self.robot.get(cam)
                    if jpg is not None and time.time() - t <= FRESH_S:
                        self._smoke(jpg, tuple(pose), cam)
            return self.pending is None
        finally:
            self.turning = False

    # ---------- watching ----------
    def _watch(self, stop: threading.Event, rec) -> None:
        """While it walks: the trail, the points seen, people, and in turn smoke and somebody down (left, right)."""
        last_ask, turn = 0.0, 0
        while not stop.is_set():
            try:
                now = time.time()
                _, pose = self.robot.get("pose")
                if pose is not None:
                    self._passing(pose, now)
                    if rec is not None:
                        rec.observe()
                walking = self.live is not None and self.live.phase == "walking"
                if walking and pose is not None and self.pending is None:
                    for cam in self.cams:
                        t, jpg = self.robot.get(cam)
                        if jpg is None or now - t > FRESH_S:
                            continue
                        boxes = self._people_in(jpg, cam)
                        if boxes:
                            self._someone(jpg, tuple(pose), boxes, cam)
                            break
                    else:
                        t, jpg = self.robot.get("front")
                        if (jpg is not None and now - t <= FRESH_S and not self.turning and now - last_ask >= ASK_S
                                and not self.asking):
                            last_ask, turn = now, (turn + 1) % 3
                            if turn == 1:
                                self._aside(self._smoke, jpg, tuple(pose), "front")
                            else:
                                self._aside(self._down, jpg, tuple(pose), turn - 2, "front")
            except Exception:  # noqa: BLE001  the watch must go on
                _log("watch failed:\n" + traceback.format_exc())
            stop.wait(WATCH_S)

    def _passing(self, pose, now: float) -> None:
        if len(self.pts):
            near = np.hypot(self.pts[:, 0] - pose[0], self.pts[:, 1] - pose[1]) <= SEEN_M
            start = self.session.started if self.session is not None else now
            for a, idx in self.areas:
                for i in idx:
                    if near[i]:
                        self.worst[a.id] = max(self.worst.get(a.id, 0.0), now - max(self.seen[i], start))
            before = np.where(near & (self.seen >= start), now - self.seen, 0.0)
            if before.size and before.max() > 0:
                i = int(np.argmax(before))
                with self.lock:
                    s = self.session
                    if s is not None and (s.unseen_s or 0.0) < before[i]:
                        s.unseen_s = round(float(before[i]), 1)
                        s.unseen_at = (round(float(self.pts[i, 0]), 2), round(float(self.pts[i, 1]), 2))
            self.seen[near] = now
        self._check_areas(now)
        with self.lock:
            w = self.walk
            if w is not None and (not w.path or math.hypot(pose[0] - w.path[-1][0], pose[1] - w.path[-1][1]) >= PATH_M):
                if w.path:
                    w.distance = round(w.distance + math.hypot(pose[0] - w.path[-1][0], pose[1] - w.path[-1][1]), 2)
                w.path.append((round(pose[0], 2), round(pose[1], 2)))
            if self.live is not None:
                self.live = self.live.model_copy(update={"seen": self._seen_count()})

    def _people_in(self, jpg: bytes, camera: str = "front") -> list:
        _, det = self.robot.get("detection")
        boxes = [(d["x"], d["y"], d["w"], d["h"]) for d in det or [] if d["label"] == "person" and d["camera"] == camera]
        if not boxes and self.people is not None:
            try:
                boxes = list(self.people(jpg))
            except Exception:  # noqa: BLE001
                boxes = []
        return boxes

    def _someone(self, jpg: bytes, pose, boxes: list, camera: str = "front") -> None:
        """A person in view of `camera`. Somebody told about lately there (or no more people): asked whether they lie
        down, at most every LYING_AGAIN_S per place. Somebody new: with an agent, it walks on while the agent is asked
        whether the picture has a real person in it (the detector's score is low, to mask people: on 2026-11-21 it
        stopped the walk 17 times in 15 minutes in an empty office), at most every ASKED_S per place, and stops only
        on a yes or no answer at all; without an agent it stops."""
        box = max(boxes, key=lambda b: b[2] * b[3])
        xy = sighting.seen_at(self.robot, pose, jpg, box, camera) or self._ahead(pose, jpg, box, LOOK_M, camera)
        now = time.time()
        known = any(math.hypot(x - xy[0], y - xy[1]) <= PERSON_M and now - t <= PERSON_S for x, y, t in self.told_people)
        if known or self.quiet:
            if any(math.hypot(x - xy[0], y - xy[1]) <= PERSON_M and now - t <= LYING_AGAIN_S
                   for x, y, t in self.asked_lying) or self._is_known("person_down", *xy):
                return
            if self.asking:
                return
            self.asked_lying.append((xy[0], xy[1], now))

            def lying_down():
                lying, note = self._ask(LYING_Q, jpg, pose, camera)
                if lying:
                    self._spotted(Sighting("person_down", jpg, pose, box, note, camera))
            self._aside(lying_down)
            return
        if too_dark(jpg):
            return
        s = Sighting("person", jpg, pose, box, camera=camera)

        def somebody():
            """Told about, unless a thing is taken to stand there: seen again, it stays so, and the walk goes on."""
            thing = self.store.stands(self.map_id(), xy, time.time())
            if thing is None:
                self._spotted(s)
                return
            self.store.seen_standing(self.map_id(), xy, time.time(), told=False)
            _log(f"what is seen at ({xy[0]:.2f}, {xy[1]:.2f}) stands there (told {thing['times']} times since "
                 f"{time.strftime('%m-%d %H:%M', time.localtime(thing['first']))}): not told again")
        if not self.asks.answerable:
            somebody()
            return
        if self.asking or any(math.hypot(x - xy[0], y - xy[1]) <= PERSON_M and now - t <= ASKED_S
                              for x, y, t in self.asked_people):
            return
        self.asked_people = [a for a in self.asked_people if now - a[2] <= ASKED_S] + [(xy[0], xy[1], now)]

        def real_person():
            if self._sure(PERSON_Q, jpg, pose, camera) is False:
                _log(f"nobody at ({xy[0]:.2f}, {xy[1]:.2f}), says the agent")
            else:
                somebody()
        self._aside(real_person)

    def _aside(self, fn, *args) -> None:
        """A question beside the watch, which goes on looking for people meanwhile (an agent may take seconds)."""
        self.asking = True

        def run():
            try:
                fn(*args)
            except Exception:  # noqa: BLE001
                _log("question failed:\n" + traceback.format_exc())
            finally:
                self.asking = False
        threading.Thread(target=run, daemon=True, name="sentry-ask").start()

    def _smoke(self, jpg: bytes, pose, camera: str = "front") -> None:
        """Smoke or flames: yes twice running, on this picture of `camera` and its next (not smoke seen to, seen
        from about there that way). After smoke was seen to, seen from elsewhere: told briefly (_smoke_again)."""
        seen_to = self._seen_to("smoke")
        way, now = self._looking(pose, camera), time.time()
        if (self._is_known("smoke", pose[0], pose[1], way)
                or (seen_to and now - self.again_at < AGAIN_S)
                or any(math.hypot(x - pose[0], y - pose[1]) <= SMOKE_KNOWN_M and now - t <= KNOWN_S
                       and abs(math.remainder(way - w, math.tau)) <= SMOKE_KNOWN_TURN for x, y, w, t in self.no_smoke)):
            return
        yes, note = self._ask(SMOKE_Q, jpg, pose, camera)
        if not yes:
            return
        again, now_pose = self._next_picture(camera, jpg, pose)
        yes2, note2 = self._ask(SMOKE_Q, again, now_pose, camera)
        if not yes2:
            return
        s = Sighting("smoke", again, now_pose, None, note2 or note, camera)
        if seen_to:
            self._smoke_again(s)
        else:
            self._spotted(s)

    def _smoke_again(self, s: Sighting) -> None:
        """Smoke seen from elsewhere or another way after somebody saw to smoke: maybe the same (the distance to smoke
        cannot be measured). Told briefly, not guarded (it walks on); not asked about again from about there that
        way, nor anywhere for AGAIN_S."""
        self.again_at = time.time()
        with self.lock:
            self.known.append(("smoke", float(s.pose[0]), float(s.pose[1]), self._looking(s.pose, s.camera), time.time()))
        self._record("smoke", None, s.jpg, s.pose, [], s.note, s.camera, again=True)

    def _down(self, jpg: bytes, pose, side: int, camera: str = "front") -> None:
        """Somebody lying on the floor by the agent alone (the detectors miss them: from a low camera a thin strip),
        asked about part `side` (0 left, 1 right) of the floor band of this picture at twice the size (floor_halves).
        Yes stops the walk to ask again on a still picture (_down_still)."""
        part, box = floor_halves(jpg)[side]
        yes, note = self._ask(DOWN_Q, part, pose, camera)
        if yes:
            self._spotted(Sighting("down_maybe", jpg, pose, box, note, camera))

    def _down_still(self, s: Sighting) -> str:
        """Somebody down, the agent said of a part of the floor band seen on the move: stopped, the same part of a
        still picture asked about again (pictures on the move are blurred: in a simulated office the next one moving
        was too blurred to tell, twice). Yes: somebody lying there, unless seen to."""
        jpg, pose, _ = self._picture()
        yes, note, xy = False, "", None
        if jpg is not None:
            part, box = floor_halves(jpg)[0 if s.box[0] == 0 else 1]
            yes, note = self._ask(DOWN_Q, part, pose, "front")
            if yes:
                xy = (sighting.seen_at(self.robot, pose, jpg, box, "front")
                      or self._ahead(pose, jpg, box, GUARD_M, "front"))
        if xy is None or self._is_known("person_down", *xy):
            if not yes:
                _log("nobody down there on a still picture, says the agent")
            self._update(phase="walking", target=None)
            return "walk"
        return self._down_near(xy, note or s.note)

    def _down_near(self, xy, note: str) -> str:
        """Somebody lying at `xy`, the agent said of part of a picture: it goes to GUARD_M from there and asks of the
        whole picture. No: it walks on. On 2026-11-28 the agent said yes twice of the floor band's right part, shoes
        and bags by a wall; asked afterwards about the whole picture taken from 3 m, it said nobody was there."""
        self._update(phase="looking", target=xy)
        self._approach(xy, GUARD_M)
        jpg, pose, _ = self._picture()
        said = None if jpg is None or too_dark(jpg) else self._said(DOWN_Q, jpg, pose, "front")
        if said == "no":
            _log(f"nobody down at ({xy[0]:.2f}, {xy[1]:.2f}) from nearer, says the agent")
            self._update(phase="walking", target=None)
            return "walk"
        marked = said == "yes" and self.store.marked(self.map_id(), xy, time.time())
        if said == "yes" and not marked:
            return self._guard("person_down", xy, note)
        # The agent cannot tell from nearer, does not answer, or the picture is too dark; or it says yes where
        # somebody marked a thing standing: somebody lying down perhaps, told without the mention and not guarded
        # (2026-12-03: shoes and bags by a wall were somebody lying there on 2026-11-28 and -29, the agent
        # saying yes from 3 m on the 29th; the mention woke them and the robot stood there); the place is left alone
        # for KNOWN_S.
        if pose is None:
            _, pose = self.robot.get("pose")
        pose = tuple(pose) if pose is not None else (xy[0], xy[1], 0.0)
        _log(f"somebody down perhaps at ({xy[0]:.2f}, {xy[1]:.2f}): "
             + ("a thing is marked to stand there" if marked else "the agent cannot tell from nearer"))
        if marked:
            self.store.seen_standing(self.map_id(), xy, time.time(), told=False)  # seen again, it stays marked
        with self.lock:
            self.known.append(("person_down", xy[0], xy[1], None, time.time()))
        self._record("person_down", xy, jpg, pose, [], note, unsure=True, standing=marked)
        self._update(phase="walking", target=None)
        return "walk"

    def _next_picture(self, camera: str, jpg: bytes, pose) -> tuple[bytes, tuple]:
        """The next picture of `camera` after `jpg` (within 3 s; else `jpg` again) and the pose then."""
        t0 = time.time()
        while time.time() - t0 < 3.0:
            t, again = self.robot.get(camera)
            if again is not None and t > t0 - 0.2 and again != jpg:
                break
            time.sleep(0.1)
        else:
            again = jpg
        _, now_pose = self.robot.get("pose")
        return again, tuple(now_pose) if now_pose is not None else tuple(pose)

    def _said(self, question: dict, jpg: bytes, pose, camera: str) -> str | None:
        """The agent's "yes", "no" or "unsure"; None without an agent or with no answer in time."""
        if not self.asks.answerable:
            return None
        q = question.get(self.lang(), question["en"])
        ans = self.asks.ask("sentry", q, jpg, camera, pose, {"sentry": self.session.id if self.session else ""},
                            ASK_TIMEOUT_S)
        return ans.answer if ans is not None and ans.answer in ("yes", "no", "unsure") else None

    def _sure(self, question: dict, jpg: bytes, pose, camera: str) -> bool | None:
        """The agent's yes or no; None without an agent, no answer in time, or unsure."""
        said = self._said(question, jpg, pose, camera)
        return said == "yes" if said in ("yes", "no") else None

    def _ask(self, question: dict, jpg: bytes, pose, camera: str = "front") -> tuple[bool, str]:
        if not self.asks.answerable:
            return False, ""
        q = question.get(self.lang(), question["en"])
        ans = self.asks.ask("sentry", q, jpg, camera, pose, {"sentry": self.session.id if self.session else ""},
                            ASK_TIMEOUT_S)
        return (ans is not None and ans.answer == "yes"), (ans.note if ans is not None else "")

    def _spotted(self, s: Sighting) -> None:
        """The walk sees to it (_sighted), its drive stopped. An answer may come after the walk: somebody else, or a
        patrol, has the robot then, or it is on its way home, and nothing of theirs is stopped (_late)."""
        with self.drive_lock:  # as a pause: it comes before this one's halt, or finds it done
            with self.lock:
                if self.pending is not None or self.session is None:
                    return
                walking = self.walking and self.paused is None and "stop" not in self.flags and not self.closed
                if walking:
                    self.pending = s
            if walking:
                self._interrupt()
        if not walking:
            self._late(s)

    def _late(self, s: Sighting) -> None:
        """Seen, but nobody can go nearer or look again: recorded and told as far as the pictures said so. Smoke was in
        two of them; somebody lying down in one, told as perhaps."""
        _log(f"{s.kind} seen by the {s.camera} camera, the walk being over")
        if s.kind == "smoke":
            if not self._same_lamp(s.jpg, s.pose, s.note):
                self._record("smoke", None, s.jpg, s.pose, [], s.note, s.camera)
            return
        down = s.kind != "person"
        xy = self._ahead(s.pose, s.jpg, s.box, GUARD_M if down else LOOK_M, s.camera)  # the lidar is elsewhere by now
        if down:
            if not self._is_known("person_down", *xy):
                self._record("person_down", xy, s.jpg, s.pose, [s.box], s.note, s.camera, unsure=True,
                             standing=self.store.marked(self.map_id(), xy, time.time()))
            return
        if self.paused not in (None, "patrol"):  # whoever took the robot sees them, and the pause was told
            return
        self.told_people.append((xy[0], xy[1], time.time()))
        self.store.seen_standing(self.map_id(), xy, time.time(), told=True)
        self._record("person", xy, s.jpg, s.pose, [s.box], "", s.camera)

    def _interrupt(self, halt: bool = True) -> None:
        """Stops its turn, and its drive with `halt`, for the walk to see to what came up."""
        self.teleop.stop_spin()
        if halt:
            self.halt()
        self.wake.set()

    def _ahead(self, pose, jpg: bytes, box, dist: float, camera: str = "front") -> tuple[float, float]:
        b = sighting.bearing(self.robot, jpg, box, camera)
        return round(pose[0] + dist * math.cos(pose[2] + b), 2), round(pose[1] + dist * math.sin(pose[2] + b), 2)

    # ---------- what it saw ----------
    def _sighted(self) -> str:
        """Sees to what the watch spotted: "walk" on, or how the walk ends (guarded and left, paused, ending)."""
        with self.lock:
            s, self.pending = self.pending, None
        if s is None:
            return "walk"
        self._update(phase="looking", target=None)  # the watch stops looking meanwhile
        _log(f"{s.kind} seen by the {s.camera} camera")
        if s.kind == "down_maybe":
            return self._down_still(s)
        if s.camera != "front" and s.kind != "smoke":
            s = self._front_on(s)
        if s.kind == "person":
            return self._person(s)
        if s.kind == "person_down":
            xy = (sighting.seen_at(self.robot, s.pose, s.jpg, s.box, s.camera)
                  or self._ahead(s.pose, s.jpg, s.box, GUARD_M, s.camera))
            return self._down_near(xy, s.note)
        b = sighting.bearing(self.robot, s.jpg, s.box, s.camera)
        self._face(s.pose[2] + b)
        jpg, pose, _ = self._picture()  # standing still: on 2026-11-19 a lamp was flames in two frames taken moving
        if jpg is not None and self._sure(SMOKE_Q, jpg, pose, "front") is False:
            with self.lock:
                self.no_smoke.append((pose[0], pose[1], pose[2], time.time()))
            _log("no smoke on a still picture, says the agent")
            self._update(phase="walking", target=None)
            return "walk"
        if jpg is not None and self._same_lamp(jpg, pose, s.note):
            self._update(phase="walking", target=None)
            return "walk"
        return self._guard("smoke", None, s.note)

    def _same_lamp(self, jpg: bytes, pose, note: str) -> bool:
        """Told of from here before, and somebody closed it as a false alarm or a fixed thing: this picture is looked at beside the
        photo of then. Nothing more in it than in that: recorded and told quietly, once a stretch, and the walk goes on. Anything
        more, or no clear no: told as ever."""
        now = time.time()
        before = self.store.lamp(self.map_id(), pose, now)
        if before is None or not self.asks.own:
            return False
        got = self.asks.judge.more_smoke(before, jpg, ASK_TIMEOUT_S)
        if got is None or got.answer != "no":
            _log("smoke where a false alarm was" + (f": {got.note}" if got is not None else ", and no answer to whether it is the same"))
            return False
        self.store.lamp(self.map_id(), pose, now, seen=True)
        with self.lock:
            self.no_smoke.append((pose[0], pose[1], pose[2], now))
            told = self.session is None or any(e.kind == "smoke" and e.standing and math.hypot(e.from_x - pose[0], e.from_y - pose[1]) <= LAMP_M
                                               for e in self.session.events)
        _log(f"the same as the false alarm from here before: {got.note}")
        if not told:
            self._record("smoke", None, jpg, pose, [], note, standing=True)
        return True

    def _front_on(self, s: Sighting) -> Sighting:
        """Somebody seen by another camera: it turns to look that way with the front camera, which the rest goes by
        (where they stand, the photo sent); as the other camera saw them when the front one does not find them."""
        self._face(s.pose[2] + sighting.bearing(self.robot, s.jpg, None, s.camera))  # where that camera looks
        jpg, pose, boxes = self._picture()
        if jpg is None or not boxes:
            return s
        return Sighting(s.kind, jpg, pose, max(boxes, key=lambda b: b[2] * b[3]), s.note)

    def _person(self, s: Sighting) -> str:
        """Somebody new (the agent, if there is one, saw a person in the picture taken walking: _someone): it goes
        nearer and asks again on the still picture from there. On 2026-11-19 the agent took an office chair for
        somebody in the frame the robot was moving in, twice, and saw nobody in the photos taken once it stood there."""
        xy = (sighting.seen_at(self.robot, s.pose, s.jpg, s.box, s.camera)
              or self._ahead(s.pose, s.jpg, s.box, LOOK_M, s.camera))
        self.told_people.append((xy[0], xy[1], time.time()))  # the watch takes them for known from now
        self._update(phase="looking", target=xy)
        self._approach(xy, LOOK_M)
        jpg, pose, boxes = self._picture()
        camera = "front"
        if jpg is None:
            jpg, pose, boxes, camera = s.jpg, s.pose, [s.box], s.camera
        else:
            # Told on the agent's yes, or with nobody answering (no agent, or it is not answering now: the detector
            # is all there is). Not on its no, nor when it cannot tell, nor of a picture too dark to show anybody.
            said = "dark" if too_dark(jpg) else self._said(PERSON_Q, jpg, pose, camera)
            if said in ("dark", "no", "unsure"):
                _log(f"nobody at ({xy[0]:.2f}, {xy[1]:.2f}) from nearer, " +
                     {"dark": "the picture is too dark to tell", "no": "says the agent",
                      "unsure": "the agent cannot tell"}[said])
                self._update(phase="walking", target=None)
                return "walk"
        lying, note = self._ask(LYING_Q, jpg, pose, camera) if boxes else (False, "")
        if lying:
            return self._guard("person_down", xy, note, jpg, pose, camera)
        sv, _ = self.settings()
        if self.say is not None and sv.speak:
            text = sv.say.strip() or SAY.get(self.lang(), SAY["en"])
            threading.Thread(target=lambda: self.say(text), daemon=True).start()
        self.store.seen_standing(self.map_id(), xy, time.time(), told=True)
        self._record("person", xy, jpg, pose, boxes, "", camera)  # the note said they are not lying: not what is told
        self._update(phase="walking", target=None)
        return "walk"

    def _guard(self, kind: str, xy, note: str, jpg: bytes | None = None, pose=None, camera: str = "front") -> str:
        """Somebody lying down (from GUARD_M) or smoke (from where it is): photographed, told, faced until
        Continue, Home, a pause, the stretch's end, or GUARD_S with nobody answering (then home, and told so)."""
        self._update(phase="looking", target=xy)
        if xy is not None:
            self._approach(xy, GUARD_M)
        if jpg is None or kind == "person_down":
            got, at, _ = self._picture()
            if got is not None:
                jpg, pose, camera = got, at, "front"
        if jpg is None:
            _, p = self.robot.get("pose")
            pose = tuple(p) if p is not None else (0.0, 0.0, 0.0)
        ev = self._record(kind, xy, jpg, pose, [], note, camera)
        self._update(phase="guarding", event=ev, target=None)
        _log(f"guarding: {kind}")
        how = "ending"
        since = time.time()
        while not self._ending(guarding=True):
            with self.lock:
                if "continue" in self.flags or "home" in self.flags:
                    how = "continue" if "continue" in self.flags else "home"
                    self.flags.discard("continue")
                    self.flags.discard("home")
                    break
                if self.paused is not None:
                    how = "paused"
                    break
            b = self._battery()
            if b is not None and b < HOME_BATTERY:
                how = "battery"
                break
            if time.time() - since >= GUARD_S:
                how = "unanswered"
                break
            self._sleep(TICK_S)
        with self.lock:
            if self.session is not None:
                for e in self.session.events:
                    if e.id == ev.id:
                        e.guarded_until = time.time()
                session = self.session
            else:
                session = None
        if session is not None:
            self.store.save(session)
        if how == "unanswered" and self.alerts is not None and session is not None:
            self.alerts.sentry_unanswered(session, ev, round(GUARD_S / 60))
        # somebody has seen to it, or nobody answered: not told again for a while (KNOWN_S)
        if how in ("continue", "home", "unanswered"):
            at = xy if xy is not None else pose[:2]
            way = None if xy is not None else self._looking(pose, camera)
            with self.lock:
                self.known.append((kind, float(at[0]), float(at[1]), way, time.time()))
        self._update(event=None)
        _log(f"guarding ended: {how}")
        return how

    def _is_known(self, kind: str, x: float, y: float, way: float | None = None) -> bool:
        """Something like it was guarded here lately and somebody had it walk on (somebody lying: within PERSON_M of
        where they lay; smoke: seen from within SMOKE_KNOWN_M of where it was seen from, looking `way` within
        SMOKE_KNOWN_TURN of the way it was seen), within KNOWN_S."""
        reach = PERSON_M if kind == "person_down" else SMOKE_KNOWN_M
        now = time.time()
        with self.lock:
            return any(k == kind and math.hypot(kx - x, ky - y) <= reach and now - t <= KNOWN_S
                       and (kw is None or way is None or abs(math.remainder(way - kw, math.tau)) <= SMOKE_KNOWN_TURN)
                       for k, kx, ky, kw, t in self.known)

    def _seen_to(self, kind: str) -> bool:
        """Somebody had it walk on from something of this kind within KNOWN_S."""
        now = time.time()
        with self.lock:
            return any(k == kind and now - t <= KNOWN_S for k, _, _, _, t in self.known)

    def _looking(self, pose, camera: str) -> float:
        """The way `camera` looks (map frame) with the robot at `pose`."""
        return float(pose[2]) + next((c.yaw for c in self.robot.cameras if c.id == camera), 0.0)

    def _approach(self, xy, dist: float) -> None:
        """To `dist` from (x, y) on the line from it to the robot, facing it; nothing when already that close."""
        _, pose = self.robot.get("pose")
        if pose is None:
            return
        dx, dy = pose[0] - xy[0], pose[1] - xy[1]
        d = math.hypot(dx, dy)
        facing = math.atan2(-dy, -dx)
        if d > dist + 0.3:
            gx, gy = xy[0] + dx / d * dist, xy[1] + dy / d * dist
            with self.drive_lock:
                if self.paused is not None or self._ending(guarding=True):
                    return
                r = self.go(gx, gy, facing)
            if r.ok:
                self.wait(LEG_TIMEOUT_S)
        else:
            self._face(facing)

    def _turn(self, w: float, angle: float) -> bool:
        """A turn of the walk's; none once the walk was stopped or gave way (asked.py)."""
        with only_while(lambda: self.paused is None and "stop" not in self.flags and not self.closed):
            return self.teleop.start_spin(w, angle)

    def _face(self, yaw: float) -> None:
        _, pose = self.robot.get("pose")
        if pose is None:
            return
        turn = math.remainder(yaw - pose[2], math.tau)
        if abs(turn) < math.radians(10) or not self._turn(math.copysign(TURN_W, turn), abs(turn)):
            return
        while self.teleop.spin_status()[0]:
            time.sleep(0.05)

    def _picture(self) -> tuple[bytes | None, tuple | None, list]:
        time.sleep(SETTLE_S)
        t, jpg = self.robot.get("front")
        _, pose = self.robot.get("pose")
        if jpg is None or pose is None or time.time() - t > FRESH_S:
            return None, None, []
        return jpg, tuple(pose), self._people_in(jpg)

    def _record(self, kind: str, xy, jpg: bytes | None, pose, boxes: list, note: str,
                camera: str = "front", again: bool = False, unsure: bool = False, standing: bool = False) -> P.SentryEvent:
        """Keeps what it saw, its photo (from `camera`) as it is sent (people masked unless the settings say not),
        and tells."""
        s, _ = self.settings()
        with self.lock:
            session = self.session
            n = len(session.events) + 1 if session is not None else 1
        name = None
        sent = None
        if jpg is not None and session is not None:
            name = f"e{n:02d}-{camera}.jpg"
            people = list(boxes) + (self._detected(jpg) if s.mask_sent else [])
            sent = privacy.mask(jpg, people) if s.mask_sent and people else jpg
            self.store.save_photo(session.id, name, sent)
        ev = P.SentryEvent(id=f"e{n}", kind=kind, at=time.time(), x=xy[0] if xy else None, y=xy[1] if xy else None,
                           from_x=round(pose[0], 2), from_y=round(pose[1], 2), heading=round(pose[2], 3), photo=name,
                           note=note[:200], again=again, unsure=unsure, standing=standing)
        with self.lock:
            if self.session is not None:
                self.session.events.append(ev)
                self._update(events=len(self.session.events))
                session = self.session
        if session is not None:
            self.store.save(session)
        _log(f"saw {kind}{' again' if again else ''} at {xy}")
        if self.alerts is not None and session is not None and self.alerts.sentry_event(session, ev, sent):
            with self.lock:
                ev.told = True
                session = self.session
            if session is not None:
                self.store.save(session)
        return ev

    def _detected(self, jpg: bytes) -> list:
        if self.people is None:
            return []
        try:
            return list(self.people(jpg))
        except Exception:  # noqa: BLE001
            return []

    def _trail_photo(self, walk: int, name: str, jpg: bytes, boxes: list) -> list:
        """A trail photo (the recorder's): people masked, those the robot saw and the cockpit's detector finds."""
        people = list(boxes) + self._detected(jpg)
        with self.lock:
            session = self.session
            if self.walk is not None:
                self.walk.photos += 1
        if session is not None:
            self.store.save_photo(session.id, f"w{walk:02d}-{name}", privacy.mask(jpg, people) if people else jpg)
        return privacy.regions(people, *privacy.size(jpg)) if people else []

    # ---------- points, priority areas ----------
    def _lay_out(self, now: float) -> None:
        """The turning points (again when the map, zones or areas changed), keeping what was seen of those still there."""
        s, _ = self.settings()
        got = self.points_of(s.spacing_m, s.wall_m)
        if isinstance(got, str):
            self.pts, self.seen, self.areas = np.empty((0, 2)), np.empty(0), []
            return
        rev, pts = got
        areas = self.areas_of()
        key = (rev, tuple((a.id, a.x1, a.y1, a.x2, a.y2, a.every_min) for a in areas))
        if key == self.rev:
            return
        pts = list(pts)
        for a in areas:  # an area with no point inside gets its middle
            if not any(a.x1 <= x <= a.x2 and a.y1 <= y <= a.y2 for x, y in pts):
                pts.append(((a.x1 + a.x2) / 2, (a.y1 + a.y2) / 2))
        new = np.array(pts, dtype=float).reshape(-1, 2)
        old_pts, old_seen = self.pts, self.seen
        seen = np.full(len(new), (self.session.started if self.session else now) - 86400.0)
        for k, (x, y) in enumerate(new):
            if len(old_pts):
                d = np.hypot(old_pts[:, 0] - x, old_pts[:, 1] - y)
                j = int(np.argmin(d))
                if d[j] < 0.5:
                    seen[k] = old_seen[j]
        self.pts, self.seen, self.rev = new, seen, key
        self.away, self.failed = {}, {}
        self.areas = [(a, [i for i, (x, y) in enumerate(new) if a.x1 <= x <= a.x2 and a.y1 <= y <= a.y2]) for a in areas]
        if self.session is not None:
            self.session.points = len(new)
        self._update(points=len(new))

    def _seen_count(self) -> int:
        if self.session is None or not len(self.seen):
            return 0
        return int(np.sum(self.seen >= self.session.started))

    def _check_areas(self, now: float) -> None:
        """Counts a priority point going late (unseen its period and LATE_S more)."""
        for a, idx in self.areas:
            for i in idx:
                late = now - self.seen[i] >= self._minutes(a.every_min) + LATE_S
                if late and i not in self.overdue:
                    self.overdue.add(i)
                    self.late[a.id] = self.late.get(a.id, 0) + 1
                elif not late:
                    self.overdue.discard(i)

    def _area_reports(self, s: P.SentrySession) -> list[P.SentryAreaReport]:
        out, now = [], time.time()
        for a, idx in self.areas:
            open_gaps = [now - max(self.seen[i], s.started) for i in idx]
            worst = max([self.worst.get(a.id, 0.0)] + open_gaps) / self.minute_s
            out.append(P.SentryAreaReport(id=a.id, name=a.name, every_min=a.every_min, late=self.late.get(a.id, 0),
                                          worst_min=round(worst, 1)))
        return out

    # ---------- the rest ----------
    def _battery(self) -> int | None:
        _, status = self.robot.get("status")
        return status.get("battery") if status else None

    def _update(self, **changes) -> None:
        with self.lock:
            if self.live is not None:
                self.live = self.live.model_copy(update={**changes, "agent": self.asks.answerable})
