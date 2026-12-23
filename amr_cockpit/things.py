"""Where things were seen, and looking for one where no place is saved (docs/assistant.md, Small steps).

Each time the assistant finds a thing and can tell how far off it is, it keeps the spot: "where is the bin" is then answered
without driving, and it can go back there. Kept in data_dir/assistant/things.json, by map, the latest of each name.
"""
from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import protocol as P
from .geometry import wrap

if TYPE_CHECKING:
    from .server import Cockpit

KEEP = 100  # things a map
STOPS, STEP_M = 20, 2.0  # explore: stops at most, and how far apart
SURE_M = 1.3  # further off than this it goes up to what it sees before it says so (2026-12-24: a red strip on a wall, 2 m off, was a fire extinguisher)
STAND_M = 0.9  # from a thing it goes back to

SAY = {
    "en": {"none": "nothing is kept yet of where things are", "gone": "it does not know where that is", "line": "{what}: near {place}, seen {when}",
           "there": "at the spot where {what} was seen", "found": "found it: ", "not": "looked at {n} spots and did not see {what}", "like": " ({n} times something looked like it from afar, and not from close by)"},
    "zh-TW": {"none": "還沒有記得任何東西的位置", "gone": "不知道它在哪裡", "line": "{what}：在{place}附近，{when}看到",
              "there": "已到上次看到{what}的位置", "found": "找到了，", "not": "看過 {n} 個位置，沒有看到{what}", "like": "（遠看有 {n} 次像，走近看都不是）"},
    "ja": {"none": "まだ物の場所の記録がありません", "gone": "場所が分かりません", "line": "{what}：{place}の近く、{when}に見ました",
           "there": "{what}を前に見た場所に着きました", "found": "見つけました。", "not": "{n} か所を見ましたが、{what}はありませんでした", "like": "（遠くからそれらしく見えたものが {n} 回ありましたが、近くで見ると違いました）"},
}


class Things:
    def __init__(self, data_dir: Path):
        self.path, self.lock = Path(data_dir) / "assistant" / "things.json", threading.Lock()

    def _read(self) -> dict[str, list[dict]]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def all(self, map_id: str | None) -> list[dict]:
        """name, x, y, at (unix s), newest first."""
        return sorted(self._read().get(map_id or "", []), key=lambda t: -t["at"])

    def saw(self, map_id: str | None, name: str, x: float, y: float) -> None:
        if not map_id or not name.strip():
            return
        with self.lock:
            doc, name = self._read(), name.strip()[:100]
            kept = [t for t in doc.get(map_id, []) if t["name"].casefold() != name.casefold()]
            doc[map_id] = [{"name": name, "x": round(x, 2), "y": round(y, 2), "at": time.time()}, *kept][:KEEP]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def forget(self, map_id: str | None, name: str, since: float) -> None:
        """It was not that after all: drop what was kept of it since then."""
        with self.lock:
            doc = self._read()
            doc[map_id or ""] = [t for t in doc.get(map_id or "", []) if t["name"].casefold() != name.strip().casefold() or t["at"] < since]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)

    def find(self, map_id: str | None, what: str) -> dict | None:
        """The one of that name; else the only one whose name holds it, or is held by it."""
        all_, w = self.all(map_id), what.strip().casefold()
        same = [t for t in all_ if t["name"].casefold() == w]
        near = [t for t in all_ if w and (w in t["name"].casefold() or t["name"].casefold() in w)]
        return same[0] if same else near[0] if len(near) == 1 else None


class Finding:
    """These steps of actions.Doer."""
    ck: Cockpit

    def _s(self, key: str, **kw) -> str:
        return SAY.get(self.lang(), SAY["en"])[key].format(**kw)

    def _saw(self, step: P.AssistantStep, bearing: float, dist: float | None) -> None:
        pose = self._pose()
        if pose is not None and dist is not None and step.what and not step.person:  # people do not stay
            a = pose[2] + bearing
            self.things.saw(self.ck.map_id, step.what, pose[0] + dist * math.cos(a), pose[1] + dist * math.sin(a))

    def _recall(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        kept = self.things.all(self.ck.map_id)
        if step.what and (one := self.things.find(self.ck.map_id, step.what)):
            kept = [one]
        line = lambda t: self._s("line", what=t["name"], place=self.nearest(t["x"], t["y"]) or "?", when=time.strftime("%m-%d %H:%M", time.localtime(t["at"])))  # noqa: E731
        said = "\n".join(line(t) for t in kept[:20]) if kept else self._s("none")
        return report("ok", note=said.split("\n")[0], found=said, new=True)

    def _goto_thing(self, page, step, stopped, task):
        from .actions import report  # noqa: PLC0415
        t = self.things.find(self.ck.map_id, step.what or "")
        if t is None:
            return report("failed", "not_in_view", self._s("gone"))
        if (r := self._leave_dock(stopped)) is not None:
            return r
        pose = self._pose()
        if pose is None or self.ck.map is None:
            return report("failed", "unreachable", "there is no map")
        here = math.atan2(pose[1] - t["y"], pose[0] - t["x"])
        for k in range(12):  # the side it is on first, then round it
            a = here + math.radians(30) * ((k + 1) // 2) * (1 if k % 2 else -1)
            x, y = t["x"] + STAND_M * math.cos(a), t["y"] + STAND_M * math.sin(a)
            if self.ck._goal_in_zone(x, y) or not self.ck.clear_at(x, y, 0.3) or self.ck.plan(x, y, reach=False) is None:
                continue
            said = self._s("there", what=t["name"])
            return self._drive_to(x, y, wrap(a + math.pi), t["name"], stopped) or report("ok", note=said, found=said, new=True)
        return report("failed", "unreachable", "there is no way to it")

    def _explore(self, page, step, stopped, task):
        """Drive from spot to spot of the open floor, the nearest not yet looked from first, and look round at each."""
        from .actions import SETTLE_S, report  # noqa: PLC0415
        if (r := self._leave_dock(stopped)) is not None:
            return r
        pose, been, tried, like = self._pose(), [], set(), 0
        if pose is None or self.ck.map is None:
            return report("failed", "unreachable", "there is no map")
        begun, end = time.time(), time.monotonic() + (step.seconds or 600.0)
        while True:
            for k in range(4):
                time.sleep(SETTLE_S)
                with self._lit(step, stopped):
                    got = self._seen(step)
                    if isinstance(got, tuple) and (got[1] is None or got[1] > SURE_M):  # from there it may be something like it
                        for _ in range(3):  # each may go only so far
                            self._arrived(self._pose())
                            near = self._approach(page, step, stopped, task)
                            if near.result == "stopped":
                                return near
                            got = self._seen(step) if near.result == "ok" else None
                            if not isinstance(got, tuple) or (got[1] is not None and got[1] <= SURE_M):
                                break
                        if got is None or (isinstance(got, tuple) and (got[1] is None or got[1] > SURE_M)):
                            like += 1
                            self.things.forget(self.ck.map_id, self._name(step), begun)  # kept on the way there
                            break
                    if isinstance(got, tuple):
                        self._saw(step, *got)
                        said = self._s("found") + self._where_is(self._name(step), *got)
                        name = self._keep(task, *f) if (f := self._frame()) else None
                        return report("ok", note=said, found=said, photo=name, new=True)
                if isinstance(got, P.StepReport):
                    return got
                if stopped():
                    return report("stopped", "interrupted")
                if k < 3 and (r := self._spin(math.pi / 2, stopped)) is not None:
                    if r.reason != "blocked":
                        return r
                    break  # too near something to turn there: what it saw will do
            pose = self._pose() or pose
            been.append(pose[:2])
            spot = self._next_spot(pose, been, tried) if len(been) < STOPS and time.monotonic() < end else None
            while spot is not None:
                tried.add(spot)
                r = self._drive_to(*spot, math.atan2(spot[1] - pose[1], spot[0] - pose[0]), self._name(step), stopped)
                if r is None or r.result == "ok":
                    break
                if r.result == "stopped":
                    return r
                spot = self._next_spot(self._pose() or pose, been, tried) if time.monotonic() < end else None
            if spot is None:
                said = self._s("not", n=len(been), what=self._name(step)) + (self._s("like", n=like) if like else "")
                return report("failed", "not_in_view", said, found=said, new=True)

    def _next_spot(self, pose, been: list, tried: set) -> tuple[float, float] | None:
        """The nearest open floor by the way there, STEP_M or more from every spot looked from."""
        ck, m = self.ck, self.ck.map
        h, w = m.occupancy.shape
        open_ = []
        for i in range(int(w * m.resolution / 1.0)):
            for j in range(int(h * m.resolution / 1.0)):
                x, y = m.origin_x + 0.5 + i, m.origin_y + 0.5 + j
                if (x, y) not in tried and all(math.dist((x, y), b) >= STEP_M for b in been) and ck.clear_at(x, y, 0.4) and not ck._goal_in_zone(x, y):
                    open_.append((x, y))
        ways = [(r.length, s) for s in sorted(open_, key=lambda s: math.dist(s, pose[:2]))[:6] if (r := ck.plan(*s, reach=False)) is not None]
        return min(ways)[1] if ways else None
