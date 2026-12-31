"""Places the robot has often not got to lately, found from its own drives (docs/assistant.md, What it finds out by itself).

Each drive to a saved place (the assistant's, a patrol's, one sent from the page) leaves a line: when, whether it got
there and why not. What is told of a place is worked out from those lines each time and never kept, so it goes away by
itself once the robot gets there again. Counted here and not by a model, and only what the cockpit knows for certain:
a drive somebody stopped, a flat battery or a keep-out zone says nothing about the way.
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import protocol as P
from .files import write_text

MISSES, WITHIN_S = 3, 7 * 86400  # so many drives that did not get there, within this long, are "often"
CLEARED_BY = 2  # drives in a row that did
FORGET_S = 14 * 86400  # after the last one that did not
KEEP_S = 90 * 86400
ONE_TRY_S = 600  # tried again within this long: one and the same
PARTS = ((0, "night"), (6, "morning"), (12, "afternoon"), (18, "evening"))

SAID = {
    "en": {"line": "Lately I often did not get to {place}{part}: {missed} of {went} times.",
           "parts": {"night": " at night", "morning": " in the morning", "afternoon": " in the afternoon", "evening": " in the evening"}},
    "zh-TW": {"line": "「{place}」最近{part}常過不去，{went} 次有 {missed} 次沒到。",
              "parts": {"night": "凌晨", "morning": "上午", "afternoon": "下午", "evening": "晚上"}},
    "ja": {"line": "「{place}」には最近{part}たどり着けないことが多く、{went} 回中 {missed} 回行けませんでした。",
           "parts": {"night": "深夜に", "morning": "午前に", "afternoon": "午後に", "evening": "夜に"}},
}


def _part(at: float) -> str:
    hour = datetime.fromtimestamp(at).hour
    return next(name for start, name in reversed(PARTS) if hour >= start)


class Ways:
    def __init__(self, data_dir: Path):
        self.path, self.lock = Path(data_dir) / "assistant" / "ways.json", threading.Lock()

    def _read(self) -> P.WayLog:
        try:
            return P.WayLog.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return P.WayLog()

    def _save(self, log: P.WayLog) -> None:
        write_text(self.path, json.dumps(log.model_dump(exclude_defaults=True), ensure_ascii=False))

    def went(self, map_id: str, place: str, reason: str = "", now: float | None = None) -> None:
        """A drive to `place` is over; `reason`: why it did not get there."""
        now = time.time() if now is None else now
        with self.lock:
            log = self._read()
            drives = [d for d in log.drives if now - d.at < KEEP_S]
            last = next((d for d in reversed(drives) if d.map == map_id and d.place == place), None)
            if last is not None and last.reason and now - last.at < ONE_TRY_S:  # tried again: got there after all, or still not
                drives.remove(last)
            drives.append(P.WayDrive(at=now, map=map_id, place=place, reason=reason))
            self._save(log.model_copy(update={"drives": drives}))

    def forget(self, map_id: str, place: str, at: float | None) -> None:
        """What was found of `place` is dropped, and counting starts anew; `at` None takes that back."""
        with self.lock:
            log = self._read()
            gone = {k: v for k, v in log.forgotten.items() if k != f"{map_id}/{place}"} | ({f"{map_id}/{place}": at} if at else {})
            self._save(log.model_copy(update={"forgotten": gone}))

    def often(self, map_id: str, names: dict[str, str], now: float | None = None) -> list[P.WayOften]:
        """The places of this map (id: name) it has often not got to lately."""
        now = time.time() if now is None else now
        log, out = self._read(), []
        for place, name in names.items():
            since = log.forgotten.get(f"{map_id}/{place}", 0.0)
            if (found := _often([d for d in log.drives if d.map == map_id and d.place == place and d.at > since], now)) is not None:
                out.append(found.model_copy(update={"place": place, "name": name}))
        return out


def _often(drives: list[P.WayDrive], now: float) -> P.WayOften | None:
    missed: list[P.WayDrive] = []  # since it last got there twice in a row
    told, good = False, 0
    for d in drives:
        if d.reason:
            missed.append(d)
            good = 0
            told = told or sum(d.at - m.at < WITHIN_S for m in missed) >= MISSES
        elif (good := good + 1) >= CLEARED_BY:
            missed, told = [], False
    if not told or now - missed[-1].at > FORGET_S:
        return None
    parts = {_part(m.at) for m in missed}
    return P.WayOften(went=sum(d.at >= missed[0].at for d in drives), missed=[m.at for m in missed],
                      reason=Counter(m.reason for m in missed).most_common(1)[0][0], part=parts.pop() if len(parts) == 1 else "")


def said(often: list[P.WayOften], lang: str) -> str:
    """What the assistant adds to a plan that goes to one of them."""
    words = SAID.get(lang, SAID["en"])
    return "\n".join(words["line"].format(place=o.name, part=words["parts"].get(o.part, ""), missed=len(o.missed), went=o.went) for o in often)
