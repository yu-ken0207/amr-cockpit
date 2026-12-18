"""How old a camera's frames are when they arrive, read as a page reads them (docs/remote.md, On a slow link).

    python tools/slow_link/frame_age.py http://127.0.0.1:8974/stream/front --seconds 30

Reads the MJPEG stream and prints, every 2 s, how many frames came and how old the last one was (the time it
arrived less its X-Taken header), then the worst. Run it on the cockpit's machine: the clocks must agree. It does not
say which frames it has, as an <img> does not, so the cockpit sends it a frame at least every 2 s
(amr_cockpit/pacing.py); give `--pace ID` to say, as the page does: then it also connects the page's WebSocket.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import urllib.parse
import urllib.request


def main(url: str, seconds: float, pace: str | None) -> None:
    ws = None
    if pace:  # say which frames came, on a WebSocket of its own, as the page does
        from websockets.sync.client import connect
        parts = urllib.parse.urlsplit(url)
        ws = connect(f"{'wss' if parts.scheme == 'https' else 'ws'}://{parts.netloc}/ws", max_size=None)
        threading.Thread(target=lambda: [None for _ in ws], daemon=True).start()  # read what it sends, and drop it
        url += ("&" if "?" in url else "?") + f"pace={pace}"
    stream = urllib.request.urlopen(url, timeout=10)
    buf, start, last, n, worst = b"", time.time(), time.time(), 0, 0.0
    while time.time() - start < seconds:
        buf += stream.read1(65536)
        while (i := buf.find(b"\r\n\r\n")) >= 0:
            head = dict(line.split(":", 1) for line in buf[:i].decode("latin1").split("\r\n") if ":" in line)
            head = {k.strip().lower(): v.strip() for k, v in head.items()}
            if "content-length" not in head:
                buf = buf[i + 4:]
                continue
            size = int(head["content-length"])
            if len(buf) < i + 4 + size:
                break
            buf = buf[i + 4 + size:]
            n += 1
            age = time.time() - float(head["x-taken"])
            worst = max(worst, age)
            if ws is not None and "x-frame" in head:
                ws.send(json.dumps({"t": "frames_seen", "stream": pace, "n": int(head["x-frame"])}))
            if time.time() - last >= 2:
                print(f"{time.time() - start:5.1f} s  {n} frames  age {age:5.2f} s", flush=True)
                last = time.time()
    print(f"{n} frames in {seconds:g} s ({n / seconds:.1f}/s), worst age {worst:.2f} s", flush=True)
    if ws is not None:
        ws.close()


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("url", help="a camera stream, such as http://127.0.0.1:8974/stream/front")
    a.add_argument("--seconds", type=float, default=30)
    a.add_argument("--pace", metavar="ID", help="say which frames came, as the page does, under this stream id")
    args = a.parse_args()
    main(args.url, args.seconds, args.pace)
