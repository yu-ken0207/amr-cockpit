"""Camera frames no faster than they get through, smaller when the link is slow.

Sending each frame the moment it arrives fills a slow link: frames wait in the proxies' and the system's buffers
(tailscale serve, a phone on 4G through a relay) and the picture falls behind by more every second, ten seconds
and more, while it still says it is quick. So the page says on its WebSocket which frame of a stream it has got
("frames_seen"), and the stream sends the next only while at most WINDOW are on the way; frames that came
meanwhile are skipped and the newest goes. How long a frame took to get there, sent to seen, also picks its
size: past SLOW_S the camera's frames go at half the width and lower quality (a third of the bytes or so), and
back at full size once a full one would take under QUICK_S again.

A page that never says (an <img>, a video player) is not held back past ALONE_S a frame.

The state messages on the page's WebSocket (ten a second, a few kB each with the lidar points) fill a link slower than
about 50 kB/s the same way, so a page that says which it has got ("state_seen") is sent the newest state only while
at most STATE_WINDOW are on the way (StatePace); a client that never says gets every one, as before.
"""
from __future__ import annotations

import asyncio
import io
import time

from PIL import Image

WINDOW = 2  # frames on the way at once
ALONE_S = 2.0  # without word from the page, the next frame goes after this long anyway
SLOW_S = 0.6  # a frame took longer than this (smoothed): small frames
QUICK_S = 0.35  # a full one would take under this: full frames again
SMOOTH = 0.3  # weight of the newest sample
SMALL_QUALITY = 60
STATE_WINDOW = 3  # state messages on the way at once, for a page that says which it has got


class Pace:
    """One stream's frames on the way, and whether they should be small."""

    def __init__(self) -> None:
        self.sent = 0
        self.seen = 0
        self.small = False
        self.took: float | None = None  # seconds a frame takes to get there, smoothed
        self._out: dict[int, tuple[float, int, int]] = {}  # frame number -> (sent at, bytes sent, bytes full size)
        self._ratio = 3.0  # how many times the bytes of a small frame a full one has
        self._event = asyncio.Event()

    async def room(self) -> None:
        """Until another frame may go: fewer than WINDOW on the way, or ALONE_S without word."""
        end = time.monotonic() + ALONE_S
        while self.sent - self.seen >= WINDOW:
            self._event.clear()
            left = end - time.monotonic()
            if left <= 0:
                return
            try:
                await asyncio.wait_for(self._event.wait(), left)
            except asyncio.TimeoutError:
                return

    def went(self, size: int, full_size: int) -> int:
        """A frame of `size` bytes was sent (`full_size` at full size): its number, for the page to say back."""
        self.sent += 1
        self._out[self.sent] = (time.monotonic(), size, full_size)
        for n in [n for n in self._out if n <= self.sent - 20]:  # never said: forget
            del self._out[n]
        return self.sent

    def got(self, n: int) -> None:
        """The page has frame `n` (and so every one before it)."""
        if n <= self.seen or n > self.sent:
            return
        self.seen = n
        out = self._out.pop(n, None)
        for k in [k for k in self._out if k < n]:
            del self._out[k]
        self._event.set()
        if out is None:
            return
        sent_at, size, full_size = out
        took = time.monotonic() - sent_at
        self.took = took if self.took is None else self.took + SMOOTH * (took - self.took)
        if size < full_size:
            self._ratio = full_size / max(1, size)
        if not self.small and self.took > SLOW_S:
            self.small = True
        elif self.small and self.took * self._ratio < QUICK_S:
            self.small = False


class Paces:
    """The streams open now, by the id each page gave its stream."""

    def __init__(self) -> None:
        self._by_id: dict[str, Pace] = {}

    def open(self, sid: str) -> Pace:
        pace = self._by_id[sid] = Pace()
        return pace

    def close(self, sid: str, pace: Pace) -> None:
        if self._by_id.get(sid) is pace:
            del self._by_id[sid]

    def seen(self, sid: str, n: int) -> None:
        pace = self._by_id.get(sid)
        if pace is not None:
            pace.got(n)


def shrink(jpg: bytes) -> bytes:
    """Half the width and height, at lower quality."""
    with Image.open(io.BytesIO(jpg)) as im:
        im = im.convert("RGB")
        small = im.resize((max(1, im.width // 2), max(1, im.height // 2)), Image.BILINEAR)
        out = io.BytesIO()
        small.save(out, "JPEG", quality=SMALL_QUALITY)
        return out.getvalue()


class StatePace:
    """The state messages of one WebSocket: whether the next may go now. Until the page first says it has one, all
    go; then while STATE_WINDOW are on the way the next waits (up to ALONE_S): the one after that is newer anyway."""

    def __init__(self) -> None:
        self.sent = 0
        self.seen: int | None = None  # the last the page said it has; None until it says
        self.last = 0.0  # when the last one went (monotonic)

    def due(self) -> bool:
        if self.seen is None or self.sent - self.seen < STATE_WINDOW:
            return True
        return time.monotonic() - self.last >= ALONE_S

    def went(self) -> None:
        self.sent += 1
        self.last = time.monotonic()

    def got(self, n: int) -> None:
        self.seen = max(self.seen or 0, min(n, self.sent))
