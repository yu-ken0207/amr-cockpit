"""Noticing someone other than this cockpit at the robot's controls (docs/patrol-v2.md, Messages).

A Kachaka's API has no password: anybody on its network can start commands on it or drive it. The cockpit keeps
the ids of the commands it starts and notes when it takes manual control. A running command with an id of none of
ours, or manual control switched on with nothing of ours behind it, is somebody else: the Kachaka app, the button
on the robot, or another program on the robot's API. Each such command is told once, and each kind (a command,
manual control) at most once per COOLDOWN_S.
"""
from __future__ import annotations

import collections
import threading
import time
from typing import Callable

GRACE_S = 3.0  # a command of ours can show as running before its id comes back from the robot
# A start the robot did not answer in time may have been taken all the same: the next command seen running under an
# id not known, within this long, is that one. On 2026-11-26 at 23:00 a "go to pose" of the sentry's timed out,
# ran, and was told as somebody else's: the sentry made way for itself and its owner was called for nothing.
UNANSWERED_S = 15.0
COOLDOWN_S = 60.0
# A Kachaka whose charging contact drops drives itself back onto its dock, again and again until it charges. On
# 2026-12-31 it did so five times in seven minutes, 100 s apart, told as somebody else: the sentry stood aside for 12.
REDOCK_S = 150.0
KEEP = 200  # command ids remembered (ours, and others already told)


class ForeignWatch:
    """`notify(kind, command)` is called with kind "command" (and the command's name, e.g. "move_to_pose_command")
    or "manual" (and None). It is called outside the lock, from the thread that called `look`."""

    def __init__(self, notify: Callable[[str, str | None], None] | None = None, now: Callable[[], float] = time.monotonic,
                 grace_s: float = GRACE_S, cooldown_s: float = COOLDOWN_S):
        self.notify, self.now, self.grace_s, self.cooldown_s = notify, now, grace_s, cooldown_s
        self.lock = threading.Lock()
        self.ours: collections.deque[str] = collections.deque(maxlen=KEEP)
        self.told: collections.deque[str] = collections.deque(maxlen=KEEP)
        self.started = self.drove = self.unanswered_at = float("-inf")
        self.docked_at = float("-inf")  # when it last charged, or last began to put itself back
        self.last: dict[str, float] = {}  # kind -> when it was last told
        self.manual: bool | None = None  # as last seen; None before the first look

    def starting(self) -> None:
        """The cockpit is about to start a command."""
        with self.lock:
            self.started = self.now()

    def unanswered(self) -> None:
        """A start of ours went out and no answer came back: the robot may run it under an id never told."""
        with self.lock:
            self.unanswered_at = self.now()

    def issued(self, command_id: str) -> None:
        """The robot took a command of ours under this id."""
        if command_id:
            with self.lock:
                self.ours.append(command_id)

    def driving(self) -> None:
        """The cockpit takes or uses manual control."""
        with self.lock:
            self.drove = self.now()

    def _redocking(self, command: str, t: float) -> bool:
        """A return to the dock it was on just now, with nothing sent to drive it off since. Holds the lock."""
        return (command == "return_home_command" and t - self.docked_at <= REDOCK_S
                and max(self.started, self.drove) < self.docked_at)

    def look(self, command_id: str, command: str | None, manual: bool, charging: bool = False) -> None:
        """One look at the robot (about once a second): the command it runs (None when none, or when it only speaks),
        that command's id, whether manual control is on, and whether it charges."""
        out = []
        with self.lock:
            t = self.now()
            if charging:
                self.docked_at = t
            if self.manual is None:  # what runs as the cockpit starts was not seen starting: taken as ours
                if command and command_id:
                    self.ours.append(command_id)
                self.manual = manual
                return
            tell = []
            if command and command_id and command_id not in self.ours and command_id not in self.told \
                    and t - self.unanswered_at <= UNANSWERED_S:
                self.ours.append(command_id)  # the start that was not answered
                self.unanswered_at = float("-inf")
            if command and command_id and command_id not in self.ours and command_id not in self.told \
                    and self._redocking(command, t):
                self.ours.append(command_id)
                self.docked_at = t
                print(f"{time.strftime('%H:%M:%S')} the robot puts itself back on its dock", flush=True)
            if command and command_id and command_id not in self.ours and command_id not in self.told \
                    and t - self.started > self.grace_s:
                self.told.append(command_id)
                tell.append(("command", command))
            if manual and not self.manual and t - self.drove > self.grace_s:
                tell.append(("manual", None))
            self.manual = manual
            for kind, what in tell:
                if t - self.last.get(kind, float("-inf")) >= self.cooldown_s:
                    self.last[kind] = t
                    out.append((kind, what))
        for kind, what in out:
            if self.notify:
                self.notify(kind, what)
