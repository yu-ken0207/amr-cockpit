"""An agent that reviews patrols as they drive (docs/patrol.md, Agent API): it judges each stop's photos with a vision
language model on an Ollama server, posts the verdict, and when the photos do not show enough, asks the run for a
closer look and judges that too.

    python examples/patrol_reviewer.py --cockpit http://127.0.0.1:8960 --ollama http://localhost:11434 --model gemma4:12b

Run it on an agent host (the [agent] networks in the config). What to check at each stop is the stop's note; what is
wrong is any of the patrol's events (Settings › Patrol events), so an abnormal verdict naming one gets that event's
reaction and message. The model's thinking is turned off: a verdict comes in a few seconds.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import time
import urllib.error
import urllib.request
from typing import Callable

import websockets

PROMPT = """These photos are from the cameras of a small floor robot on a patrol, about 8 cm above the floor.
Stop: {stop}. What to check here: {check}
Things that count as wrong:
{events}
Answer with JSON only: {{"verdict": "normal" | "abnormal" | "unclear", "severity": "low" | "medium" | "high" | null,
"event": the id of the wrong thing seen, or null, "note": "what you see, in a few words"}}.
Say "unclear" when the photos do not show enough to tell (too dark, too far, blocked); say "abnormal" only for what you
can see."""

Judge = Callable[[str, str, list[dict], list[bytes]], dict]


def ollama_judge(ollama: str, model: str) -> Judge:
    """A judge that asks a vision language model on an Ollama server."""
    def judge(stop: str, check: str, events: list[dict], photos: list[bytes]) -> dict:
        lines = "\n".join(f"- {e['id']}: {e.get('look_for') or e.get('name') or e['id']}" for e in events) or "- (none)"
        body = {"model": model, "stream": False, "think": False, "format": "json",
                "messages": [{"role": "user", "content": PROMPT.format(stop=stop, check=check or "anything unusual",
                                                                      events=lines),
                              "images": [base64.b64encode(p).decode() for p in photos]}]}
        req = urllib.request.Request(f"{ollama}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.loads(json.loads(urllib.request.urlopen(req, timeout=180).read())["message"]["content"])
    return judge


def verdict_of(reply: dict, events: list[dict], target: str, by: str) -> dict:
    """The model's reply as a verdict the cockpit takes (AnnotationRequest): anything off becomes unclear."""
    verdict = reply.get("verdict") if reply.get("verdict") in ("normal", "abnormal", "unclear") else "unclear"
    out = {"target": target, "verdict": verdict, "note": str(reply.get("note") or "")[:200], "by": by}
    if verdict == "abnormal":
        out["severity"] = reply.get("severity") if reply.get("severity") in ("low", "medium", "high") else "medium"
        if reply.get("event") in {e["id"] for e in events}:
            out["event"] = reply["event"]
    return out


def last_shots(photos: list[str]) -> list[str]:
    """Of a closer look's photos (look-<n>-<camera>-<shot>.jpg), the last shot from each camera."""
    best: dict[str, tuple[int, str]] = {}
    for p in photos:
        m = re.match(r"look-\d+-(.+)-(\d+)\.jpg$", p)
        if m and int(m.group(2)) >= best.get(m.group(1), (0, ""))[0]:
            best[m.group(1)] = (int(m.group(2)), p)
    return [p for _, p in best.values()] or photos[-2:]


class Reviewer:
    """Follows the patrol events of one cockpit. `get(path)` and `post(path, body)` talk to it; `judge` looks."""

    def __init__(self, get: Callable[[str], bytes], post: Callable[[str, dict], int], judge: Judge, by: str,
                 look: bool = True):
        self.get, self.post, self.judge, self.by, self.look = get, post, judge, by, look
        self.run = ""
        self.stops: dict[str, dict] = {}
        self.events: list[dict] = []
        self.photos: dict[str, list[str]] = {}  # stop id: its photos so far
        self.asked: set[str] = set()  # stops a closer look was asked for

    def on_event(self, msg: dict) -> list[str]:
        """Take one patrol event; returns what was done, one line each (for the log)."""
        e = msg["event"]
        if e == "started":
            self.run, self.stops, self.photos, self.asked = msg["run"], {s["id"]: s for s in msg["stops"]}, {}, set()
            self.events = msg.get("events") or []
            return [f"run {self.run}: {len(self.stops)} stops"]
        if msg["run"] != self.run:
            return []
        if e == "photo" and msg.get("purpose") == "stop" and msg.get("stop"):
            stop = self.stops.get(msg["stop"]["id"])
            if stop is None:
                return []
            got = self.photos.setdefault(stop["id"], []) + [msg["photo"]]
            self.photos[stop["id"]] = got
            if len(got) < max(1, len(stop.get("cameras") or [])):
                return []  # one photo a camera: the stop's last one closes it
            frames = [self.get(f"/api/patrol/runs/{self.run}/photos/{p}?raw=1") for p in got]
            return self._judge(stop, frames, ask_closer=self.look)
        if e == "looked" and msg.get("look") and msg["look"]["event"] == f"agent:{self.by}":
            stop = self.stops.get(msg["look"]["target"])
            if stop is None:
                return []
            frames = [self.get(f"/api/patrol/runs/{self.run}/photos/{p}") for p in last_shots(msg["look"]["photos"])]
            return self._judge(stop, frames, ask_closer=False)
        return []

    def _judge(self, stop: dict, frames: list[bytes], ask_closer: bool) -> list[str]:
        t0 = time.time()
        v = verdict_of(self.judge(stop["name"], stop.get("note", ""), self.events, frames), self.events, stop["id"],
                       self.by)
        code = self.post(f"/api/patrol/runs/{self.run}/annotations", v)
        done = [f"{stop['name']}: {v['verdict']}{' ' + v['event'] if 'event' in v else ''} ({v['note']}) "
                f"in {time.time() - t0:.1f} s, {code}"]
        if v["verdict"] == "unclear" and ask_closer and stop["id"] not in self.asked:
            self.asked.add(stop["id"])
            code = self.post(f"/api/patrol/runs/{self.run}/looks",
                             {"target": stop["id"], "note": v["note"] or "the photos do not show enough", "by": self.by})
            done.append(f"{stop['name']}: asked for a closer look, {code}")
        return done


def http(cockpit: str) -> tuple[Callable[[str], bytes], Callable[[str, dict], int]]:
    def get(path: str) -> bytes:
        return urllib.request.urlopen(cockpit + path, timeout=10).read()

    def post(path: str, body: dict) -> int:
        req = urllib.request.Request(cockpit + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(req, timeout=10).status
        except urllib.error.HTTPError as e:  # refused (a closer look already taken, the run ended): say so, go on
            return e.code
    return get, post


async def main(cockpit: str, reviewer: Reviewer) -> None:
    url = cockpit.replace("http", "ws", 1) + "/ws?listen=events"
    while True:
        try:
            async with websockets.connect(url, max_size=None) as ws:
                print(f"{time.strftime('%H:%M:%S')} listening on {url}", flush=True)
                async for text in ws:
                    msg = json.loads(text)
                    if msg.get("t") != "patrol_event":
                        continue
                    try:
                        for line in await asyncio.to_thread(reviewer.on_event, msg):
                            print(f"{time.strftime('%H:%M:%S')} {line}", flush=True)
                    except Exception as e:  # noqa: BLE001  one stop that fails is only one
                        print(f"{time.strftime('%H:%M:%S')} failed: {type(e).__name__}: {e}", flush=True)
        except (OSError, websockets.ConnectionClosed) as e:  # the cockpit restarted or went away: wait for it
            print(f"{time.strftime('%H:%M:%S')} connection: {e}; again in 5 s", flush=True)
            await asyncio.sleep(5)


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--cockpit", default="http://127.0.0.1:8960")
    a.add_argument("--ollama", default="http://localhost:11434")
    a.add_argument("--model", default="gemma4:12b")
    a.add_argument("--no-look", action="store_true", help="never ask for a closer look")
    args = a.parse_args()
    cockpit = args.cockpit.rstrip("/")
    get, post = http(cockpit)
    by = args.model.split(":")[0][:40]
    asyncio.run(main(cockpit, Reviewer(get, post, ollama_judge(args.ollama.rstrip("/"), args.model), by,
                                       look=not args.no_look)))
