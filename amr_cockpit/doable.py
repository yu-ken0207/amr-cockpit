"""Whether the robot can do what the assistant is about to promise (docs/assistant.md, Checked before it promises).

A model makes the plan; whether each step can be done is for the cockpit to say, by the rules its own commands go by, and
before the person is told "I will" rather than halfway through.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from . import protocol as P
from .shelf_mover import place_of

if TYPE_CHECKING:
    from .server import Cockpit

DOCK = "home"
SHELF_VIEW_M = (0.9, 1.2)  # so far from the middle of a shelf the whole of it is in the picture
GOES = {"goto", "guide", "move_shelf", "deliver", "guard"}
SAYS = {
    "en": {"shelf_place": "A shelf cannot be set down at {place}.", "shelf_there": "The shelf is at {place} already.",
           "keep_out": "{place} is in a keep-out zone.", "unreachable": "There is no way to {place}.",
           "on_dock": "It cannot turn while it is on its dock.", "can": " It can go to: {can}. Which one?", "sep": ", "},
    "zh-TW": {"shelf_place": "「{place}」不能放架子。", "shelf_there": "架子已經在「{place}」。", "keep_out": "「{place}」在禁行區內，無法前往。",
              "unreachable": "沒有路可以到「{place}」。", "on_dock": "在充電座上無法轉向。", "can": "可以送到：{can}。要送去哪一個？", "sep": "、"},
    "ja": {"shelf_place": "「{place}」には棚を置けません。", "shelf_there": "棚はすでに「{place}」にあります。", "keep_out": "「{place}」は進入禁止エリア内のため行けません。",
           "unreachable": "「{place}」へ行ける道がありません。", "on_dock": "充電ドックの上では向きを変えられません。", "can": "運べる場所：{can}。どこへ運びますか？", "sep": "、"},
}


@dataclass
class Cannot:
    """The first step that cannot be done: why (a reason code), where, and what could be done instead."""
    step: P.AssistantStep
    why: str
    place: str = ""
    can: list[str] = field(default_factory=list)

    def said(self, lang: str) -> str:
        w = SAYS.get(lang, SAYS["en"])
        return w[self.why].format(place=self.place) + (w["can"].format(can=w["sep"].join(self.can)) if self.can else "")


def shelf_places(ck: Cockpit) -> list:
    """Where the robot can set a shelf down: the places it knows itself, where it has them (not the dock, not a shelf's own spot)."""
    homes = {s.home for s in ck.shelves.values()}
    return [p for p in ck.places if p.id != DOCK and p.id not in homes and not ck.own_places.by_point(ck.map_id, p.id)]


def facts(ck: Cockpit) -> dict[str, str]:
    """What the models are told of each saved place besides its name: what it is no good for."""
    homes, takes = {s.home: s.name for s in ck.shelves.values()}, {p.id for p in shelf_places(ck)}
    out = {}
    for p in ck.places:
        if "shelves" in ck.robot.features and (p.id in homes or p.id not in takes):
            out[p.id] = f"the own spot of the shelf {homes[p.id]}" if p.id in homes else "no shelf can be set down here"
    return out


def far(ck: Cockpit) -> dict[str, float]:
    """How far the robot is from each saved place, in a straight line."""
    _, pose = ck.robot.get("pose")
    return {p.id: math.hypot(p.x - pose[0], p.y - pose[1]) for p in ck.places} if pose is not None else {}


def cannot(ck: Cockpit, steps: list[P.AssistantStep], later: bool = False) -> Cannot | None:
    """The first of `steps` this robot cannot do as things are, or None. `later`: steps of a standing order, checked only
    for what does not change by then."""
    places, docked = {p.id: p for p in ck.places}, not later and ck._on_dock()
    for s in steps:
        if s.do == "order" and (got := cannot(ck, s.then, later=True)):
            return got
        p = places.get(s.place or "")
        if s.do in ("move_shelf", "deliver") and p is not None:
            can = [q for q in shelf_places(ck) if later or not _shut(ck, q)]
            if p.id == DOCK or ck.own_places.by_point(ck.map_id, p.id):
                return Cannot(s, "shelf_place", p.name, [q.name for q in can])
            shelf = ck.shelves.get(s.shelf or "")
            at = place_of(shelf, ck.robot_places) if shelf is not None else None
            _, status = ck.robot.get("status")
            if s.do == "move_shelf" and not later and at is not None and at.id == p.id and not (status and status.get("shelf")) and len(steps) == 1:
                return Cannot(s, "shelf_there", p.name)
        if s.do in GOES and p is not None and p.id != DOCK and not later and (why := _shut(ck, p)) \
                and not (s.do == "goto" and why == "unreachable" and before_shelf(ck, p) is not None):
            return Cannot(s, why, p.name)
        if s.do == "turn" and docked:
            return Cannot(s, "on_dock")
        docked = s.do == "home" or (docked and s.do not in GOES | {"patrol", "find", "return_shelf", "goto_thing", "explore", "face", "approach", "other_side"} and not (s.do == "move" and (s.meters or 0) > 0))
    return None


def before_shelf(ck: Cockpit, p) -> tuple[float, float, float] | None:
    """Where to stand to see the shelf at a place no way leads to: the nearest free spot about a metre off, facing it. None when no
    shelf stands there, or nothing round it can be reached."""
    if not any((q := place_of(s, ck.robot_places)) is not None and q.id == p.id for s in ck.shelves.values()):
        return None
    ways = []
    for r in SHELF_VIEW_M:
        for k in range(16):
            a = k * math.pi / 8
            x, y = p.x + r * math.cos(a), p.y + r * math.sin(a)
            if ck.clear_at(x, y) and not ck._goal_in_zone(x, y) and (way := ck.plan(x, y, reach=False)) is not None:
                ways.append((way.length, x, y, math.remainder(a + math.pi, 2 * math.pi)))
        if ways:
            return min(ways)[1:]
    return None


def _shut(ck: Cockpit, p) -> str:
    """Why the robot cannot get to a place: "" when it can, or when there is no map to tell by."""
    if ck.map is None:
        return ""
    if ck._goal_in_zone(p.x, p.y):
        return "keep_out"
    _, pose = ck.robot.get("pose")
    if pose is None or ck.plan(p.x, p.y, reach=not ck.own_places.by_point(ck.map_id, p.id)) is not None:
        return ""
    return "unreachable"
