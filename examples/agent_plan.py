"""Send the robot steps to run through the cockpit (docs/patrol.md, Agent API, stage C) and follow them.

    python examples/agent_plan.py goto:printer photo "speak:Back soon" home
    python examples/agent_plan.py point:3.0,2.5 wait:10 home
    python examples/agent_plan.py --stop

A step is goto:<place id>, point:<x>,<y>[,<yaw>], home, photo, speak:<text>, wait:<seconds> or patrol:<route id>.
Run it on an agent host (the [agent] networks in the config). A person comes first: while someone drives, a patrol
runs or the emergency stop is on, the steps are refused, and a person taking the controls stops them. Ctrl+C stops
them too.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def step(text: str) -> dict:
    """One step from the command line: goto:desk, point:3,2.5[,1.57], home, photo, speak:hi, wait:5, patrol:night."""
    do, _, arg = text.partition(":")
    if do in ("home", "photo") and not arg:
        return {"do": do}
    if do == "goto" and arg:
        return {"do": "goto", "place": arg}
    if do == "patrol" and arg:
        return {"do": "patrol", "route": arg}
    if do == "speak" and arg:
        return {"do": "speak", "text": arg}
    if do == "wait" and arg:
        return {"do": "wait", "seconds": float(arg)}
    if do == "point" and arg:
        nums = [float(v) for v in arg.split(",")]
        if len(nums) in (2, 3):
            return {"do": "point", "x": nums[0], "y": nums[1], **({"yaw": nums[2]} if len(nums) == 3 else {})}
    raise ValueError(f"not a step: {text!r}")


def call(cockpit: str, method: str, body: dict | None = None) -> tuple[int, dict | None]:
    req = urllib.request.Request(f"{cockpit}/api/agent/plan", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("steps", nargs="*")
    a.add_argument("--cockpit", default="http://127.0.0.1:8960")
    a.add_argument("--by", default="cli", help="the agent's name, shown with the plan")
    a.add_argument("--stop", action="store_true", help="stop the plan running")
    args = a.parse_args()
    cockpit = args.cockpit.rstrip("/")
    if args.stop:
        print(call(cockpit, "DELETE")[1])
        return 0
    try:
        steps = [step(s) for s in args.steps]
    except ValueError as e:
        a.error(str(e))
    if not steps:
        a.error("no steps")
    code, live = call(cockpit, "POST", {"steps": steps, "by": args.by})
    if code != 200:
        print(f"refused ({code}): {(live or {}).get('detail')}", file=sys.stderr)
        return 1
    at = -1
    try:
        while live and live["state"] == "running":
            if live["at"] != at:
                at = live["at"]
                s = live["steps"][at]
                print(f"{time.strftime('%H:%M:%S')} {at + 1}/{len(live['steps'])} {s['do']} {s.get('name') or ''}".rstrip(),
                      flush=True)
            time.sleep(0.5)
            live = call(cockpit, "GET")[1]
    except KeyboardInterrupt:
        live = call(cockpit, "DELETE")[1]
    print(f"{time.strftime('%H:%M:%S')} {live['state']}{': ' + live['why'] if live and live['why'] else ''}")
    return 0 if live and live["state"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
