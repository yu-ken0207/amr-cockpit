"""Posting to a Discord channel through a webhook.

Messages go through a queue and a thread of their own, so a slow or failing Discord never holds up a patrol.
When the network is down they wait, in order, and go out once it is back (for up to MAX_AGE_S), each embed stamped
with when it was made, so a late one shows its own time: on 2026-11-14 the office Wi-Fi was down for two days.
The webhook URL is a secret (whoever has it can post to the channel): it is never written to the log.
"""
from __future__ import annotations

import datetime
import json
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable

from . import __version__

TIMEOUT_S = 10.0
TRIES = 3
RETRY_S = (10.0, 300.0)  # waiting for the network: first wait, and the longest (doubling in between)
MAX_AGE_S = 3 * 86400.0  # a message still not sent after this long is dropped


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


class Discord:
    """`webhook()` gives the current URL, or None when none is set (messages are then dropped)."""

    def __init__(self, webhook: Callable[[], str | None]):
        self.webhook = webhook
        self.queue: queue.Queue = queue.Queue(maxsize=100)
        threading.Thread(target=self._loop, daemon=True, name="discord").start()

    def post(self, content: str, embed: dict | None = None, image: bytes | None = None) -> None:
        """Send later, in order; never blocks the caller."""
        if self.webhook() is None:
            return
        if embed is not None and "timestamp" not in embed:
            embed = {**embed, "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
        try:
            self.queue.put_nowait((content, embed, image, time.time()))
        except queue.Full:
            _log("discord: too many messages waiting, one dropped")

    def send_now(self, content: str, embed: dict | None = None, image: bytes | None = None) -> tuple[bool, str]:
        """Send right away (the settings page's test button): whether it went, and why not."""
        url = self.webhook()
        if url is None:
            return False, "no webhook set"
        return self._send(url, content, embed, image)

    def _loop(self) -> None:
        while True:
            content, embed, image, made = self.queue.get()
            wait = RETRY_S[0]
            while True:
                url = self.webhook()
                if url is None:
                    break
                ok, detail = self._send(url, content, embed, image)
                if ok or not detail.startswith("network"):
                    if not ok:
                        _log(f"discord: message not sent ({detail})")
                    break
                if time.time() - made > MAX_AGE_S:
                    _log(f"discord: message dropped, the network was down for too long ({detail})")
                    break
                _log(f"discord: {detail}; trying again in {wait:.0f} s")
                time.sleep(wait)
                wait = min(wait * 2, RETRY_S[1])

    def _send(self, url: str, content: str, embed: dict | None, image: bytes | None) -> tuple[bool, str]:
        payload = {"content": content[:2000], "allowed_mentions": {"parse": ["everyone", "roles", "users"]}}
        if embed is not None:
            if image is not None:
                embed = {**embed, "image": {"url": "attachment://photo.jpg"}}
            payload["embeds"] = [embed]
        if image is None:
            body, ctype = json.dumps(payload).encode(), "application/json"
        else:
            boundary = uuid.uuid4().hex
            body = b"".join([
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
                f"Content-Type: application/json\r\n\r\n".encode(), json.dumps(payload).encode(), b"\r\n",
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"photo.jpg\"\r\n"
                f"Content-Type: image/jpeg\r\n\r\n".encode(), image, b"\r\n", f"--{boundary}--\r\n".encode()])
            ctype = f"multipart/form-data; boundary={boundary}"
        headers = {"Content-Type": ctype, "User-Agent": f"amr-cockpit/{__version__}"}
        for _ in range(TRIES):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method="POST"),
                                            timeout=TIMEOUT_S):
                    return True, ""
            except urllib.error.HTTPError as e:
                if e.code == 429:  # rate limited: Discord says how long to wait
                    try:
                        wait = float(json.loads(e.read() or b"{}").get("retry_after", 1.0))
                    except ValueError:
                        wait = 1.0
                    time.sleep(min(wait, 10.0))
                    continue
                return False, f"HTTP {e.code}"
            except OSError as e:  # no route, name not resolved, refused, timed out: the network, try again later
                return False, f"network: {type(e).__name__}"
        return False, "rate limited"
