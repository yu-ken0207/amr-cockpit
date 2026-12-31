"""Photos taken lately of a place, for a question that need not send the robot out (docs/assistant.md, A photo from
earlier first).

Any photo kept with where its camera stood and looked will do, whichever robot took it: those of patrols and those the
assistant looked at. One counts for a place when it shows about what the robot would see on arriving there.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .files import write_text
from .patrol import PatrolStore

# Further off, or turned further, a photo shows the door beside the one asked about, and is answered from all the same
# (2026-12-17: 1.3 m and 41 degrees off, "shut", of another door).
NEAR_M = 1.0  # the camera stood this near the place
FACING = math.radians(45)  # and looked within this of how the robot stands there
SAME_S = 600.0  # photos this close in time tell of the same moment: the best of them is as good as the latest
MAX_TRIES = 3  # photos shown to the vision model for one question
CLOSEST = 12  # of one moment, the views compared for light


@dataclass(frozen=True)
class Shot:
    path: Path
    at: float
    x: float
    y: float
    yaw: float  # which way the camera looked
    masked: int  # areas made unrecognisable for privacy: people


def keep(jpg: Path, at: float, x: float, y: float, yaw: float, map_id: str | None, masked: int) -> None:
    """Beside a photo the assistant took: where its camera stood and looked."""
    write_text(jpg.with_suffix(".json"), json.dumps({"t": at, "x": x, "y": y, "yaw": yaw, "map_id": map_id, "masked": masked}))


def _patrols(store: PatrolStore, map_id: str, since: float) -> list[Shot]:
    out = []
    for run in store.runs_since(since - 86400):  # one that set off before may have taken photos since
        track = store.track(run.id) if run.map_id == map_id else None
        for f in track.frames if track is not None else []:
            if f.photo and f.t >= since:
                out.append(Shot(store.runs_dir / run.id / "photos" / f.photo, f.t, f.x, f.y, f.yaw, len(f.masked)))
    return out


def _own(photos: Path, map_id: str, since: float) -> list[Shot]:
    out = []
    for f in photos.glob("*/*.json") if photos.exists() else []:
        try:
            d = json.loads(f.read_text())
            if d["map_id"] == map_id and d["t"] >= since:
                out.append(Shot(f.with_suffix(".jpg"), d["t"], d["x"], d["y"], d["yaw"], d["masked"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def of_place(store: PatrolStore, photos: Path, map_id: str | None, x: float, y: float, yaw: float,
             hours: float, light: Callable[[Path], float] = lambda path: 0.0) -> list[Shot]:
    """What to look at for a question about the place at (x, y), where the robot stands facing `yaw`: the latest
    first, of each visit the one nearest to that view. `light(path)`: how much of enough light a photo has, 1 at
    most; in a dark building the photos of one visit differ a lot, and the brightest tell the most."""
    if map_id is None or hours <= 0:
        return []
    since = time.time() - hours * 3600

    def off(s: Shot) -> float:
        """0: the very view; 1: as far off as still counts."""
        return max(math.hypot(s.x - x, s.y - y) / NEAR_M, abs(math.remainder(s.yaw - yaw, math.tau)) / FACING)

    left = sorted((s for s in [*_patrols(store, map_id, since), *_own(photos, map_id, since)] if off(s) <= 1),
                  key=lambda s: -s.at)
    out: list[Shot] = []
    while left and len(out) < MAX_TRIES:
        visit = [s for s in left if left[0].at - s.at <= SAME_S]
        left = left[len(visit):]
        best = sorted((s for s in visit if s.path.is_file()), key=off)[:CLOSEST]
        out += sorted(best, key=lambda s: -light(s.path))[:1]  # as bright: the nearest view
    return out
