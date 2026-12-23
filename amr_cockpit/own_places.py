"""Places the cockpit keeps itself, beside the ones saved on the robot (docs/assistant.md, Places of the cockpit's own).

A robot may let nobody but its own app save places (a Kachaka's API only reads them). A place kept here is one more
place to go to, by the page, the assistant or a patrol: the robot is sent to the point rather than to an id it does not
know. A shelf cannot be set down at one: the robot's own shelf moves take only its own places.

The robot's own places are put right here too: another name, another spot, or taken off the list. The robot keeps what it
had; the cockpit lays its changes over that, so nobody has to open another app.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from .adapters.base import Place

ID = "own-"


def is_own(place_id: str) -> bool:
    return place_id.startswith(ID)


class OwnPlaces:
    """Under data_dir/places/, by map: <map>.json the cockpit's own, <map>.robot.json what is changed of the robot's."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "places"
        self.lock = threading.Lock()

    def _path(self, map_id: str, kind: str = "") -> Path:
        return self.dir / (re.sub(r"[^A-Za-z0-9_.-]", "_", map_id) + kind + ".json")

    def changes(self, map_id: str | None) -> dict[str, dict]:
        """What is changed of the robot's places, by id: name; x, y and theta; gone."""
        if not map_id:
            return {}
        try:
            d = json.loads(self._path(map_id, ".robot").read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            return {}

    def over(self, map_id: str | None, robots: list[Place]) -> list[Place]:
        """The places to go to on a map: the robot's with the changes made here, then the cockpit's own."""
        ch = self.changes(map_id)
        return [*(replace(p, **{k: v for k, v in ch.get(p.id, {}).items() if k in ("name", "x", "y", "theta")})
                  for p in robots if not ch.get(p.id, {}).get("gone")), *self.get(map_id)]

    def by_point(self, map_id: str | None, place_id: str) -> bool:
        """Whether the robot has to be sent to the point, not to the id: it does not know the place, or has it elsewhere."""
        return is_own(place_id) or "x" in self.changes(map_id).get(place_id, {})

    def change(self, map_id: str, place_id: str, **what) -> None:
        """Another name, or another x, y and theta, for a place of either kind; `gone` for one of the robot's. False: as the robot has it."""
        with self.lock:
            if is_own(place_id):
                self._save(map_id, [replace(p, **what) if p.id == place_id else p for p in self.get(map_id)])
                return
            ch = self.changes(map_id)
            now = {k: v for k, v in {**ch.get(place_id, {}), **what}.items() if v is not False}
            ch.pop(place_id, None)
            self._write(self._path(map_id, ".robot"), {**ch, **({place_id: now} if now else {})})

    def move(self, old: str, new: str, to: Callable[[Place], Place]) -> None:
        """Take a map's places over to another map, each to where `to` has it."""
        with self.lock:
            own, here = self.get(old), self.get(new)
            names = {p.name.casefold() for p in here}
            if own:
                self._save(new, [*here, *(to(p) for p in own if p.name.casefold() not in names)])
            ch = {}
            for i, c in self.changes(old).items():
                if "x" in c:
                    p = to(Place(i, "", c["x"], c["y"], c["theta"]))
                    c = {**c, "x": p.x, "y": p.y, "theta": p.theta}
                ch[i] = c
            if ch:
                self._write(self._path(new, ".robot"), {**ch, **self.changes(new)})
            for kind in ("", ".robot"):
                self._path(old, kind).unlink(missing_ok=True)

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
        self._write(self._path(map_id), [{"id": p.id, "name": p.name, "x": p.x, "y": p.y, "theta": p.theta} for p in places])

    def _write(self, path: Path, doc) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
