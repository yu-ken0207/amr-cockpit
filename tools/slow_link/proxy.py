"""A slow link on this machine, to see how the cockpit's page fares on one (docs/remote.md, On a slow link).

    python tools/slow_link/proxy.py --listen 8974 --to 8960 --rate 8000 --delay 0.05

A TCP proxy: what the cockpit sends to the page goes at most `--rate` bytes a second, and each way waits `--delay`
seconds more. Open http://127.0.0.1:8974 in a browser, or point frame_age.py or state_age.py at it. Nothing is ever
dropped: like the buffers of a phone network or a VPN relay, it holds everything that does not fit yet, so a cockpit
that sends faster than the link falls behind by more every second.
"""
from __future__ import annotations

import argparse
import asyncio
import time


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, rate: float, delay: float) -> None:
    queue: asyncio.Queue = asyncio.Queue()

    async def read() -> None:
        while data := await reader.read(8192):
            await queue.put((time.monotonic() + delay, data))
        await queue.put(None)

    async def write() -> None:
        while (item := await queue.get()) is not None:
            due, data = item
            await asyncio.sleep(max(0.0, due - time.monotonic()))
            if rate:
                await asyncio.sleep(len(data) / rate)
            writer.write(data)
            await writer.drain()
        writer.close()

    await asyncio.gather(read(), write(), return_exceptions=True)


async def main(listen: int, to: int, rate: float, delay: float) -> None:
    async def handle(page_r: asyncio.StreamReader, page_w: asyncio.StreamWriter) -> None:
        cockpit_r, cockpit_w = await asyncio.open_connection("127.0.0.1", to)
        await asyncio.gather(pipe(page_r, cockpit_w, 0, delay), pipe(cockpit_r, page_w, rate, delay),
                             return_exceptions=True)

    server = await asyncio.start_server(handle, "127.0.0.1", listen)
    print(f"127.0.0.1:{listen} -> 127.0.0.1:{to}, {rate / 1000:g} kB/s to the page, {delay * 1000:g} ms each way",
          flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--listen", type=int, default=8974, help="the port to open the page on")
    a.add_argument("--to", type=int, default=8960, help="the cockpit's port")
    a.add_argument("--rate", type=float, default=8000, help="bytes a second to the page (0: no limit)")
    a.add_argument("--delay", type=float, default=0.05, help="seconds added each way")
    args = a.parse_args()
    try:
        asyncio.run(main(args.listen, args.to, args.rate, args.delay))
    except KeyboardInterrupt:
        pass
