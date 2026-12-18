"""A minimal agent for the cockpit's questions (docs/asks.md): it watches the events, hands each question and its
photo to a vision language model on an Ollama server, and posts the answer back.

    python examples/vlm_agent.py --cockpit http://127.0.0.1:8960 --ollama http://localhost:11434 --model gemma4:12b

Run it on an agent host (the [agent] networks in the config). The model's thinking is turned off: answers come in a
few seconds and say only what was asked.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import time
import urllib.request

import websockets

PROMPT = """This photo is from the camera of a small floor robot, about 8 cm above the floor, looking ahead.
Question: {question}
Answer with JSON only: {{"answer": "yes" | "no" | "unsure", "confidence": a number 0 to 1, "note": "what you see, in a few words"}}."""


def ask_model(ollama: str, model: str, question: str, jpg: bytes) -> dict:
    body = {"model": model, "stream": False, "think": False, "format": "json",
            "messages": [{"role": "user", "content": PROMPT.format(question=question),
                          "images": [base64.b64encode(jpg).decode()]}]}
    req = urllib.request.Request(f"{ollama}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    out = json.loads(urllib.request.urlopen(req, timeout=120).read())
    reply = json.loads(out["message"]["content"])
    answer = reply.get("answer") if reply.get("answer") in ("yes", "no", "unsure") else "unsure"
    conf = reply.get("confidence")
    return {"answer": answer, "confidence": float(conf) if isinstance(conf, (int, float)) and 0 <= conf <= 1 else None,
            "note": str(reply.get("note", ""))[:200], "by": model[:40]}


def handle(cockpit: str, ollama: str, model: str, msg: dict) -> None:
    t0 = time.time()
    jpg = urllib.request.urlopen(f"{cockpit}/api/asks/{msg['id']}/photo", timeout=10).read()
    answer = ask_model(ollama, model, msg["question"], jpg)
    req = urllib.request.Request(f"{cockpit}/api/asks/{msg['id']}/answer", data=json.dumps(answer).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10)
    print(f"{time.strftime('%H:%M:%S')} {msg['question']!r}: {answer['answer']} ({answer['note']}) "
          f"in {time.time() - t0:.1f} s", flush=True)


async def main(cockpit: str, ollama: str, model: str) -> None:
    url = cockpit.replace("http", "ws", 1) + "/ws?listen=events"
    while True:
        try:
            async with websockets.connect(url, max_size=None) as ws:
                print(f"{time.strftime('%H:%M:%S')} listening on {url}", flush=True)
                async for text in ws:
                    msg = json.loads(text)
                    if msg.get("t") == "ask" and time.time() - msg["at"] < msg["timeout_s"]:
                        try:
                            await asyncio.to_thread(handle, cockpit, ollama, model, msg)
                        except Exception as e:  # noqa: BLE001  one question that fails is only one
                            print(f"{time.strftime('%H:%M:%S')} failed: {type(e).__name__}: {e}", flush=True)
        except (OSError, websockets.ConnectionClosed) as e:  # the cockpit restarted or went away: wait for it
            print(f"{time.strftime('%H:%M:%S')} connection: {e}; again in 5 s", flush=True)
            await asyncio.sleep(5)


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--cockpit", default="http://127.0.0.1:8960")
    a.add_argument("--ollama", default="http://localhost:11434")
    a.add_argument("--model", default="gemma4:12b")
    args = a.parse_args()
    asyncio.run(main(args.cockpit.rstrip("/"), args.ollama.rstrip("/"), args.model))
