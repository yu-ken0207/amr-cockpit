"""When and where people are about (docs/people-log.md): what "usual" can be told from later, a Saturday afternoon with
somebody by the printer being news only where nobody is as a rule. Off unless [server] people_log is on.

Only while the robot's person detector looks anyway: nothing is switched on for it, and with its sensors resting on
the dock nothing is counted. It keeps, for each quarter of an hour, how long the robot looked from each square metre
of the map, and for how long, and how many at most, people were seen in each: the looking counts too, since "nobody
seen" and "nobody looked" are not the same. No pictures, nothing about who, no way anybody took. The detector is
taken at its word (a coat on a stand may count), so the numbers are for telling the usual from the unusual, not for
counting heads.

One JSON line a quarter of an hour, a file a month under data/people/, kept for a year. A restart within a quarter
makes two lines of it: a reader adds them up.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import sighting

SLOT_S = 900
TICK_S = 1.0
FRESH_S = 2.0  # a detection older than this is not looking
SCORE = 0.4
FAR_M = 8.0  # further off, the detector's distance is too coarse to say which square
KEEP_MONTHS = 12


def _log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), f"people log: {msg}", flush=True)


def _cell(x: float, y: float) -> str:
    return f"{math.floor(x)},{math.floor(y)}"


class PeopleLog:
    """`map_id()`: the map the robot is on, or None (nothing is counted then)."""

    def __init__(self, data_dir: Path, robot, map_id: Callable[[], str | None]):
        self.dir = Path(data_dir) / "people"
        self.robot, self.map_id = robot, map_id
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.slot: tuple[int, str] | None = None  # (its start, the map)
        self.looked: Counter = Counter()
        self.seen: dict[str, list] = {}  # square -> [seconds somebody was in it, the most at once]
        self.last_t = 0.0

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="people-log").start()

    def close(self) -> None:
        self.closed.set()
        self._write()

    def _loop(self) -> None:
        self.prune()
        while not self.closed.wait(TICK_S):
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001  the next round tries again
                _log(f"{type(e).__name__}: {e}")

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        where = self.map_id()
        slot = (int(now // SLOT_S) * SLOT_S, where) if where else None
        if slot != self.slot:
            self._write()
            self.slot = slot
        t, found = self.robot.get("detection")
        _, pose = self.robot.get("pose")
        if slot is None or pose is None or found is None or t == self.last_t or now - t > FRESH_S:
            return
        self.last_t = t
        people = Counter(_cell(*at) for d in found if (at := self._at(d, pose)) is not None)
        with self.lock:
            self.looked[_cell(pose[0], pose[1])] += 1
            for cell, n in people.items():
                was = self.seen.get(cell, [0, 0])
                self.seen[cell] = [was[0] + 1, max(was[1], n)]

    def _at(self, d: dict, pose) -> tuple[float, float] | None:
        """About where a person seen stands on the map; None: not a person, unsure or too far."""
        dist = d.get("dist")
        if d.get("label") != "person" or d.get("score", 0) < SCORE or not dist or dist > FAR_M:
            return None
        cam = d.get("camera", "front")
        _, jpg = self.robot.get(cam)
        if jpg is None:
            return None
        b = pose[2] + sighting.bearing(self.robot, jpg, (d["x"], d["y"], d["w"], d["h"]), cam)
        return pose[0] + dist * math.cos(b), pose[1] + dist * math.sin(b)

    def _write(self) -> None:
        with self.lock:
            slot, looked, seen = self.slot, self.looked, self.seen
            self.looked, self.seen = Counter(), {}
        if slot is None or not looked:
            return
        row = {"at": slot[0], "map": slot[1], "looked": dict(looked), "seen": seen}
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / f"{datetime.fromtimestamp(slot[0]):%Y-%m}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")

    def prune(self, now: float | None = None) -> None:
        d = datetime.fromtimestamp(time.time() if now is None else now)
        first = d.year * 12 + d.month - 1 - KEEP_MONTHS
        for p in self.dir.glob("*.jsonl") if self.dir.exists() else []:
            m = re.fullmatch(r"(\d{4})-(\d{2})", p.stem)
            if m and int(m[1]) * 12 + int(m[2]) - 1 < first:
                p.unlink()
