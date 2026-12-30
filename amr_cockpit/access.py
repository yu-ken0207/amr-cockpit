"""What each role may do (docs/accounts.md): a viewer watches, an operator runs the robot, an admin also sets it up.

Everyone who can open the page may press the emergency stop: whoever sees something going wrong must be able to stop it.
"""
from __future__ import annotations

import re

from .protocol import Role

PUBLIC = {"/api/session", "/api/login", "/api/login/phone", "/api/logout",
          "/api/onboard/lease", "/api/onboard/records"}  # the robot's agent: its own token (docs/onboard.md)

# What is read with GET is for everyone, but for these.
ADMIN_READS = re.compile(r"/api/(setup|channels|accounts|audit|assistant/models)(/.*)?"
                         r"|/api/guard/sessions/[^/]+/originals/.+")  # people as they were, not masked

# Everything else changes something, and is for admins unless it is listed here: a new one is closed until it is.
VIEWER_WRITES = re.compile(r"/api/(account/password|phone"  # their own; a phone signed in as them
                           r"|fleet/estop"  # like each robot's own: anyone's
                           r"|route"  # only works one out, to show it
                           r"|webrtc/[^/]+"  # the cameras, another way
                           r"|patrol/runs/[^/]+/(annotations|looks)|asks/[^/]+/answer"  # agents': by network ([agent])
                           r"|incidents/[^/]+/(take|close))")  # whoever is on duty, not only who drives
OPERATOR_WRITES = re.compile(r"/api/(dry-run|sim2real|assistant/(hear|overhear|chats/.+|memory(/.+)?|ways/.+|shortcuts(/.+)?)|agent/(plan|step)|fleet/tasks(/[^/]+)?|twin/sync/[^/]+"
                             r"|patrol/routes/.+|patrol/runs/[^/]+/(changes|findings|seen)/.+|patrol/record-only|capture/.+"
                             r"|sentry/.+|orders/[^/]+|(follow|guide|cute)/settings|drives/[^/]+/keep|onboard/take-back)")
ADMIN_WRITES = re.compile(r"/api/(setup/.+|channels/.+|accounts(/.+)?|patrol/settings|zones|maps/(align|move)|fleet/align/[^/]+"
                          r"|assistant/models|places/notes|places/own(/.+)?"  # the assistant's models, a line on each place
                          r"|drives/[^/]+)")  # deleting a recorded drive

VIEWER_MESSAGES = {"ping", "tof", "estop", "delivery_received", "assistant_stop", "assistant_view"}  # over the WebSocket; the rest drives the robot


def needed(method: str, path: str) -> Role | None:
    """The role a request needs; None: none at all (the page itself, and signing in)."""
    if path in PUBLIC or not path.startswith(("/api/", "/stream/")):
        return None
    if method in ("GET", "HEAD", "OPTIONS"):
        return "admin" if ADMIN_READS.fullmatch(path) else "viewer"
    if VIEWER_WRITES.fullmatch(path):
        return "viewer"
    return "operator" if OPERATOR_WRITES.fullmatch(path) else "admin"


def message_needs(kind: str) -> Role:
    return "viewer" if kind in VIEWER_MESSAGES else "operator"
