"""Whether the robot can do what the assistant is about to promise (docs/assistant.md, Checked before it promises).

A model makes the plan; whether each step can be done is for the cockpit to say, by the rules its own commands go by, and
before the person is told "I will" rather than halfway through.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from . import protocol as P
from .shelf_mover import standing_at

if TYPE_CHECKING:
    from .server import Cockpit

DOCK = "home"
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
    """What the models are told of each saved place besides its name: how far it is, and what it is no good for."""
    _, pose = ck.robot.get("pose")
    homes, takes = {s.home: s.name for s in ck.shelves.values()}, {p.id for p in shelf_places(ck)}
    out = {}
    for p in ck.places:
        says = [f"{math.hypot(p.x - pose[0], p.y - pose[1]):.1f} m from the robot"] if pose is not None else []
        if "shelves" in ck.robot.features:
            says += [f"the own spot of the shelf {homes[p.id]}"] if p.id in homes else [] if p.id in takes else ["no shelf can be set down here"]
        out[p.id] = ", ".join(says)
    return out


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
            at = standing_at(shelf, ck.robot_places) if shelf is not None else None
            _, status = ck.robot.get("status")
            if s.do == "move_shelf" and not later and at is not None and at[0].id == p.id and not (status and status.get("shelf")) and len(steps) == 1:
                return Cannot(s, "shelf_there", p.name)
        if s.do in GOES and p is not None and p.id != DOCK and not later and (why := _shut(ck, p)):
            return Cannot(s, why, p.name)
        if s.do == "turn" and docked:
            return Cannot(s, "on_dock")
        docked = s.do == "home" or (docked and s.do not in GOES | {"patrol", "find", "return_shelf"})
    return None


def _shut(ck: Cockpit, p) -> str:
    """Why the robot cannot get to a place: "" when it can, or when there is no map to tell by."""
    if ck.map is None:
        return ""
    if ck._goal_in_zone(p.x, p.y):
        return "keep_out"
    _, pose = ck.robot.get("pose")
    return "unreachable" if pose is not None and ck.plan(p.x, p.y, reach=not ck.own_places.by_point(ck.map_id, p.id)) is None else ""
