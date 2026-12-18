"""How old the robot's state is when it arrives, read as a page reads it (docs/remote.md, On a slow link).

    python tools/slow_link/state_age.py ws://127.0.0.1:8974/ws --seconds 30
    python tools/slow_link/state_age.py ws://127.0.0.1:8974/ws --seconds 30 --silent

Connects the page's WebSocket and prints, every 2 s, how many state messages came and how old the last one was (the
time it arrived less its `at`), then the worst. It says which states it has, as the page does, so the cockpit sends
the newest one instead of a queue of old ones (amr_cockpit/pacing.py); `--silent` says nothing, as before that, or
as a program of your own that does not. Run it on the cockpit's machine: the clocks must agree.
"""
from __future__ import annotations

import argparse
import json
import time

from websockets.sync.client import connect


def main(url: str, seconds: float, silent: bool) -> None:
    n, worst, start, last = 0, 0.0, time.time(), time.time()
    with connect(url, max_size=None) as ws:
        while time.time() - start < seconds:
            msg = json.loads(ws.recv())
            if msg.get("t") != "state":
                continue
            n += 1
            age = time.time() - msg["at"]
            worst = max(worst, age)
            if not silent:
                ws.send(json.dumps({"t": "state_seen", "n": n}))
            if time.time() - last >= 2:
                print(f"{time.time() - start:5.1f} s  {n} states  age {age:5.2f} s", flush=True)
                last = time.time()
    print(f"{'silent' if silent else 'saying'}: {n} states in {seconds:g} s ({n / seconds:.1f}/s), "
          f"worst age {worst:.2f} s", flush=True)


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("url", help="the page's WebSocket, such as ws://127.0.0.1:8974/ws")
    a.add_argument("--seconds", type=float, default=30)
    a.add_argument("--silent", action="store_true", help="never say which states came")
    args = a.parse_args()
    main(args.url, args.seconds, args.silent)
