"""The robot as the cockpit drives it when it has an onboard agent: while the robot is on its own (link.py), every
command is refused here, so the cockpit and the agent never drive it at once. Reading it goes on as before."""
from __future__ import annotations

from typing import Callable

from ..adapters.base import CommandResult, RobotAdapter

ON_OWN = "robot_on_its_own"
COMMANDS = frozenset({"move_to_pose", "move_to_location", "return_home", "depart_dock", "cancel", "move_shelf",
                      "return_shelf", "dock_shelf_at", "speak", "set_velocity", "release", "set_light", "set_volume"})
NO_ANSWER = frozenset({"set_velocity", "release", "set_light", "set_volume"})  # these return nothing


class Gated:
    """Stands in for `robot`: what is read and set passes through; a command while `on_own()` is refused."""

    def __init__(self, robot: RobotAdapter, on_own: Callable[[], bool]):
        object.__setattr__(self, "_robot", robot)
        object.__setattr__(self, "_on_own", on_own)

    def __getattr__(self, name: str):
        value = getattr(self._robot, name)
        if name in COMMANDS and callable(value):
            def gated(*args, **kwargs):
                if self._on_own():
                    return None if name in NO_ANSWER else CommandResult(ok=False, detail=ON_OWN)
                return value(*args, **kwargs)
            return gated
        return value

    def __setattr__(self, name: str, value) -> None:
        setattr(self._robot, name, value)

    @property
    def wrapped(self) -> RobotAdapter:
        return self._robot
