"""Whether a running cockpit's robot can be left alone for a while: it rests on its dock and nothing runs (no
patrol, capture, sentry stretch, guard, following, finding, delivery, showing the way, route or plan). Use it before
restarting the cockpit or swapping its web page, so that nothing the robot is doing is cut off.

    python tools/idle_check.py                     # the cockpit on this machine, port 8960
    python tools/idle_check.py --url ws://127.0.0.1:8961/ws
    python tools/idle_check.py --sentry-rest 300   # the sentry resting on its dock, 5 minutes or more to its walk
    until python tools/idle_check.py; do sleep 60; done && systemctl --user restart amr-cockpit

Exits 0 and prints "idle" when it can; else exits 1 and prints what is going on. It signs in as a page from this
machine, so the cockpit must let this machine in without signing in ([auth] allow_networks, 127.0.0.0/8 by default).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import websockets

MODES = ("route", "patrol", "capture", "capture_series", "follow", "find", "delivery", "guide", "sentry", "guard")


def why_busy(state: dict, sentry_rest: float | None = None) -> list[str]:
    """What keeps the robot from being left alone, from one state message; empty: nothing. With `sentry_rest`, a
    sentry resting on its dock with at least that many seconds to its next walk does not count: a restart then
    starts it again by its hours (docs/sentry.md)."""
    why = []
    status = state.get("status") or {}
    if status.get("power") not in ("charging", "full"):
        why.append(f"off its dock ({status.get('power')})")
    if status.get("command"):
        why.append(f"a command of its own ({status.get('command')})")
    why += [k for k in MODES if state.get(k) and not (k == "sentry" and _resting(state, sentry_rest))]
    if (state.get("assistant") or {}).get("state") == "running":
        why.append("assistant")
    return why


def _resting(state: dict, enough: float | None) -> bool:
    sentry = state.get("sentry") or {}
    if enough is None or sentry.get("phase") != "resting":
        return False
    return (sentry.get("next_walk") or 0) - (state.get("at") or 0) >= enough


async def first_state(url: str, timeout: float) -> dict | None:
    async with websockets.connect(url, open_timeout=timeout) as ws:
        for _ in range(50):
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
            if msg.get("t") == "state":
                return msg
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="ws://127.0.0.1:8960/ws", help="the cockpit's WebSocket")
    ap.add_argument("--timeout", type=float, default=10.0, help="seconds to wait for it")
    ap.add_argument("--sentry-rest", type=float, metavar="S",
                    help="a sentry resting on its dock with at least S seconds to its next walk does not count")
    args = ap.parse_args()
    try:
        state = asyncio.run(first_state(args.url, args.timeout))
    except (OSError, asyncio.TimeoutError, websockets.exceptions.WebSocketException) as e:
        print(f"no answer from {args.url}: {type(e).__name__}: {e}")
        return 1
    if state is None:
        print("no state from the cockpit")
        return 1
    why = why_busy(state, args.sentry_rest)
    print("busy: " + ", ".join(why) if why else "idle: on its dock, nothing running")
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())
