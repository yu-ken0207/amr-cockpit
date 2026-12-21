"""Send a running cockpit one message from the command line, as its page would, and print its answer: send the robot
home when no page is at hand, or pause the sentry before working on the robot.

    python tools/send.py home --take               # take the controls, send it home, give them back
    python tools/send.py sentry_stop
    python tools/send.py sentry_start
    python tools/send.py goto --field name=Kitchen --take
    python tools/send.py home --take --wait-dock   # keep the controls until it charges

The message is {"t": KIND} with each --field added (a value that reads as JSON is taken as JSON). Commands that drive
the robot need the controls: without --take, and while someone holds them, the cockpit answers not_owner and this
says so; --take takes them for this message only and gives them back after. Exits 0 when the cockpit took the
message. It signs in as a page from this machine, so the cockpit must let this machine in without signing in
([auth] allow_networks, 127.0.0.0/8 by default).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import websockets


def message(kind: str, fields: list[str]) -> dict:
    """{"t": kind} with each name=value; a value that reads as JSON is taken as JSON, else as text."""
    msg: dict = {"t": kind}
    for f in fields:
        name, sep, value = f.partition("=")
        if not sep or not name:
            raise ValueError(f"--field {f!r}: give name=value")
        try:
            msg[name] = json.loads(value)
        except json.JSONDecodeError:
            msg[name] = value
    return msg


def charging(state: dict) -> bool:
    return (state.get("status") or {}).get("power") in ("charging", "full")


async def send(url: str, msg: dict, take: bool, answer_s: float, wait_dock_s: float | None) -> tuple[bool, str]:
    async with websockets.connect(url, open_timeout=answer_s) as ws:
        await asyncio.wait_for(ws.recv(), answer_s)  # hello
        if take:
            await ws.send(json.dumps({"t": "take"}))
        await ws.send(json.dumps(msg))
        ok, said = True, "sent (the cockpit did not answer it)"
        end = time.time() + answer_s
        dock_end = None
        try:
            while True:
                left = (dock_end or end) - time.time()
                if left <= 0:
                    break
                try:
                    raw = await asyncio.wait_for(ws.recv(), left)
                except asyncio.TimeoutError:
                    break
                if not isinstance(raw, str):
                    continue
                got = json.loads(raw)
                if got.get("t") == "result" and got.get("what") == msg["t"] and dock_end is None:
                    ok = bool(got.get("ok"))
                    note = ((got.get("error") or {}).get("note") or {}).get("code")
                    said = "done" if ok else f"refused: {note or got.get('error')}"
                    if not ok and note == "not_owner" and not take:
                        said += " (someone holds the controls, or nobody took them: add --take)"
                    if not ok or wait_dock_s is None:
                        break
                    dock_end = time.time() + wait_dock_s
                    print("sent; waiting for it to charge", flush=True)
                elif got.get("t") == "state" and dock_end is not None and charging(got):
                    said = "done: it charges"
                    break
            if dock_end is not None and not said.startswith("done: it"):
                ok, said = False, f"it did not charge within {wait_dock_s:.0f} s"
        finally:
            if take:
                await ws.send(json.dumps({"t": "drop"}))
                await asyncio.sleep(0.5)
        return ok, said


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", help="the message's t: home, sentry_stop, sentry_start, ...")
    ap.add_argument("--field", action="append", default=[], metavar="NAME=VALUE", help="a field of the message")
    ap.add_argument("--take", action="store_true", help="take the controls for this message, give them back after")
    ap.add_argument("--wait-dock", type=float, nargs="?", const=300.0, metavar="S",
                    help="after it is taken, wait up to S seconds (300) for the robot to charge")
    ap.add_argument("--url", default="ws://127.0.0.1:8960/ws", help="the cockpit's WebSocket")
    ap.add_argument("--timeout", type=float, default=10.0, help="seconds to wait for its answer")
    args = ap.parse_args()
    try:
        msg = message(args.kind, args.field)
    except ValueError as e:
        print(e)
        return 2
    try:
        ok, said = asyncio.run(send(args.url, msg, args.take, args.timeout, args.wait_dock))
    except (OSError, asyncio.TimeoutError, websockets.exceptions.WebSocketException) as e:
        print(f"no answer from {args.url}: {type(e).__name__}: {e}")
        return 1
    print(f"{args.kind}: {said}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
