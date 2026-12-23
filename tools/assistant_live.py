"""Give the assistant of a running cockpit a sentence, as its page would, and print what it does step by step: for trying
it on a real robot (docs/assistant.md, Trying it on the robot).

    python tools/assistant_live.py "Go to the printer"             # the plan only: nothing runs
    python tools/assistant_live.py --go "Go to the printer"        # press Start and follow it: the robot drives
    python tools/assistant_live.py --go --times 3 "Take the shelf to the desk" "Take the shelf back"
    python tools/assistant_live.py --go "Go to the printer" --then "Wait, go to the desk instead" --after 5

With --go the sentences are done one after another, and it ends at the first that does not end well. --then says something
more while the first plan runs, --after seconds after it began. Ctrl+C, or --max seconds gone by, stops the robot. A change
of the plan or a question that waits for a person is printed, and is for somebody at the page. It signs in as tools/send.py
does. Exits 0 when all went well.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import websockets

ENDED = ("done", "stopped", "failed")
PLAN_S = 120.0  # for a plan


def say(line: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {line}", flush=True)


def line_of(step: dict) -> str:
    what = next((str(step[k]) for k in ("name", "place", "shelf", "route", "question", "text", "what") if step.get(k)), "")
    return f"{step['do']} {what}".strip()


def news(live: dict, seen: dict, since: float) -> list[str]:
    """What is new in the assistant's state since the last call: steps, words, and what waits for a person."""
    out = []
    for i, s in enumerate(live["steps"]):
        now = (line_of(s), s["status"], s["reason"])
        if s["status"] != "todo" and seen.get(i) != now:
            out.append(" ".join(x for x in (f"{i + 1}. {now[0]}: {s['status']}", s["reason"], s["note"]) if x))
        seen[i] = now
    for t in live["turns"]:
        if t["at"] >= since and ("turn", t["at"]) not in seen:
            seen["turn", t["at"]] = True
            out.append(f"{t['who']}: {t['text']}" + (f" [photo {t['photo']}]" if t.get("photo") else ""))
    waits = live["phase"] if live["state"] == "running" and live["phase"] in ("asking", "waiting_start") else ""
    if waits and seen.get("waits") != waits:
        out.append("waits for a person at the page: " + (live["change"] or (live["question"] or {}).get("text", "")))
    seen["waits"] = waits
    return out


class Page:
    def __init__(self, ws):
        self.ws = ws

    async def send(self, **msg) -> None:
        await self.ws.send(json.dumps(msg))

    async def state(self) -> dict:
        """The next state; a message of ours the cockpit refused ends it."""
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), 20)
            got = json.loads(raw) if isinstance(raw, str) else {}
            if got.get("t") == "result" and not got.get("ok") and got.get("what") != "drop":
                raise RuntimeError(f"{got['what']} refused: {((got.get('error') or {}).get('note') or {}).get('code') or got.get('error')}")
            if got.get("t") == "state":
                return got

    async def plan(self, text: str, lang: str) -> tuple[dict, dict]:
        """Say it, and wait for its plan or answer: (the assistant's state, what was printed)."""
        turns = {t["at"] for t in ((await self.state()).get("assistant") or {}).get("turns", [])}
        seen: dict = {("turn", at): True for at in turns}
        await self.send(t="assistant_say", text=text, lang=lang)
        end = time.monotonic() + PLAN_S
        while time.monotonic() < end:
            live = (await self.state()).get("assistant")
            new = [t for t in (live or {}).get("turns", []) if t["at"] not in turns]
            if any(t["who"] == "person" for t in new) and live["state"] != "planning":
                for line in news(live, seen, 0.0):
                    say(line)
                for i, s in enumerate(live["steps"]):
                    print(f"         {i + 1}. {line_of(s)}")
                return live, seen
        raise RuntimeError("no plan came")

    async def go(self, lang: str, seen: dict, most: float, then: str | None, after: float) -> bool:
        """Press Start and follow it to its end; True when it was done."""
        await self.send(t="take")
        await self.send(t="assistant_start")
        t0, began = time.monotonic(), False
        over = False
        try:
            while time.monotonic() - t0 < most:
                got = await self.state()
                live = got["assistant"]
                began = began or live["state"] == "running" or live["state"] in ENDED
                for line in news(live, seen, 0.0):
                    say(line)
                if began and live["state"] in ENDED:
                    over = True
                    power = got.get("status") or {}
                    say(f"{live['state']} {live['why']}".strip() + f", {time.monotonic() - t0:.0f} s, battery {power.get('battery')}%")
                    return live["state"] == "done"
                if then and began and time.monotonic() - t0 >= after:
                    await self.send(t="assistant_say", text=then, lang=lang)
                    then = None
            say(f"stopped: not over after {most:.0f} s")
            return False
        finally:
            if not over:
                await self.send(t="assistant_stop")
            await self.send(t="drop")
            await asyncio.sleep(0.5)


async def run(args) -> bool:
    async with websockets.connect(args.url, open_timeout=10, max_size=None) as ws:
        page = Page(ws)
        for k in range(args.times if args.go else 1):
            for text in args.sentences:
                live, seen = await page.plan(text, args.lang)
                if live["state"] == "failed":
                    say(f"no plan: {live['why']}")
                    return False
                if args.go and live["state"] == "proposed":
                    if not await page.go(args.lang, seen, args.max, args.then if k == 0 else None, args.after):
                        return False
                    args.then = None
        return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sentences", nargs="+", help="what to say, one after another")
    ap.add_argument("--go", action="store_true", help="press Start: the robot does it")
    ap.add_argument("--times", type=int, default=1, help="with --go: all the sentences this many times over")
    ap.add_argument("--then", help="with --go: something more to say while the first plan runs")
    ap.add_argument("--after", type=float, default=5.0, help="seconds into the plan --then is said")
    ap.add_argument("--max", type=float, default=600.0, help="seconds a plan may take before it is stopped")
    ap.add_argument("--lang", default="en", choices=("en", "zh-TW", "ja"))
    ap.add_argument("--url", default="ws://127.0.0.1:8960/ws", help="the cockpit's WebSocket")
    args = ap.parse_args()
    try:
        return 0 if asyncio.run(run(args)) else 1
    except KeyboardInterrupt:
        return 130
    except (OSError, asyncio.TimeoutError, RuntimeError, websockets.exceptions.WebSocketException) as e:
        print(f"ended: {e or type(e).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
