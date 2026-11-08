"""Robot adapters. `create()` builds one by name; heavy imports happen only for the chosen adapter."""
from __future__ import annotations

from .base import RobotAdapter

ADAPTERS = ("mock", "kachaka", "ros2")


def create(kind: str, options: dict) -> RobotAdapter:
    if kind == "mock":
        from .mock import MockAdapter
        return MockAdapter(**options)
    if kind == "kachaka":
        from .kachaka import KachakaAdapter
        return KachakaAdapter(**options)
    if kind == "ros2":
        from .ros2 import Ros2Adapter
        return Ros2Adapter(**options)
    raise ValueError(f"unknown adapter {kind!r}; choose one of {', '.join(ADAPTERS)}")
