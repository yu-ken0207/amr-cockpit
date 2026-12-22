"""Places the cockpit keeps itself, beside the ones saved on the robot (docs/assistant.md, Places of the cockpit's own).

A robot may let nobody but its own app save places (a Kachaka's API only reads them). A place kept here is one more
place to go to, by the page, the assistant or a patrol: the robot is sent to the point rather than to an id it does not
know. A shelf cannot be set down at one: the robot's own shelf moves take only its own places.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from pathlib import Path

from .adapters.base import Place

ID = "own-"


def is_own(place_id: str) -> bool:
    return place_id.startswith(ID)


class OwnPlaces:
    """One JSON file per map under data_dir/places/."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "places"
        self.lock = threading.Lock()

    def _path(self, map_id: str) -> Path:
        return self.dir / (re.sub(r"[^A-Za-z0-9_.-]", "_", map_id) + ".json")

    def get(self, map_id: str | None) -> list[Place]:
        if not map_id:
            return []
        try:
            return [Place(r["id"], r["name"], r["x"], r["y"], r["theta"])
                    for r in json.loads(self._path(map_id).read_text(encoding="utf-8"))]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def add(self, map_id: str, name: str, x: float, y: float, theta: float) -> Place:
        p = Place(ID + uuid.uuid4().hex[:6], name, x, y, theta)
        with self.lock:
            self._save(map_id, [*self.get(map_id), p])
        return p

    def remove(self, map_id: str, place_id: str) -> bool:
        with self.lock:
            now = self.get(map_id)
            left = [p for p in now if p.id != place_id]
            if len(left) < len(now):
                self._save(map_id, left)
        return len(left) < len(now)

    def _save(self, map_id: str, places: list[Place]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(map_id).with_suffix(".tmp")
        tmp.write_text(json.dumps([{"id": p.id, "name": p.name, "x": p.x, "y": p.y, "theta": p.theta} for p in places],
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._path(map_id))
