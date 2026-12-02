"""A cockpit for UI tests with people: the simulated robot, this machine only, nothing leaves.

    python -m tests.fake_host <folder> <port>

<folder>/web is the page (npx vite build --outDir <folder>/web builds it), <folder>/cockpit the cockpit's data. Before the cockpit
is made, `seal` shuts every way out: connections to anything but this host's own port (the real cockpit on 8960,
the twin's on 8974, Discord), commands (the twin's start and stop, a scene build), and systemd's watchdog.
What was refused is written to <folder>/refused.log.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REFUSED: list[str] = []


def seal(port: int, log: Path | None = None) -> None:
    """Refuse every connection but to 127.0.0.1:<port>, every command and every URL, from now on in this process."""
    def note(what: str) -> None:
        REFUSED.append(what)
        if log is not None:
            with open(log, "a", encoding="utf-8") as f:
                f.write(what + "\n")

    def own(sock: socket.socket, address) -> bool:
        return sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) \
            and address[0] in ("127.0.0.1", "::1", "localhost") and address[1] == port

    connect, connect_ex, sendto = socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto

    def guarded_connect(self, address):
        if not own(self, address):
            note(f"connect {address!r}")
            raise ConnectionRefusedError(f"the test host connects nowhere ({address!r})")
        return connect(self, address)

    def guarded_connect_ex(self, address):
        if not own(self, address):
            note(f"connect {address!r}")
            return 111  # ECONNREFUSED
        return connect_ex(self, address)

    def guarded_sendto(self, data, *rest):
        address = rest[-1]
        if not own(self, address):
            note(f"sendto {address!r}")
            raise ConnectionRefusedError(f"the test host sends nowhere ({address!r})")
        return sendto(self, data, *rest)

    def no_url(url, *args, **kwargs):
        note(f"url {getattr(url, 'full_url', url)}")
        raise urllib.error.URLError("the test host opens no URL")

    class NoCommand(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs):
            if sys._getframe(1).f_globals.get("__name__") == "ctypes.util":  # finding a shared library (ldconfig -p)
                super().__init__(args, *rest, **kwargs)
                return
            note(f"command {args!r}")
            raise OSError("the test host runs no command")

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.socket.sendto = guarded_sendto
    urllib.request.urlopen = no_url
    subprocess.Popen = NoCommand
    os.environ.pop("NOTIFY_SOCKET", None)


def main() -> None:
    folder, port = Path(sys.argv[1]).resolve(), int(sys.argv[2])
    seal(port, folder / "refused.log")

    import uvicorn  # after seal: nothing imported later keeps a way out of its own

    from amr_cockpit import adapters
    from amr_cockpit.config import Config
    from amr_cockpit.server import Cockpit, create_app

    cfg = Config(host="127.0.0.1", port=port, data_dir=folder / "cockpit", web_dir=folder / "web", adapter="mock",
                 robot_name="Kachaka", twin_url="http://127.0.0.1:9", twin_follow=None)
    cockpit = Cockpit(cfg, adapters.create("mock", {}))
    cockpit.start()
    print(f"test host on http://127.0.0.1:{port}, data in {cfg.data_dir}", flush=True)
    uvicorn.run(create_app(cockpit), host=cfg.host, port=port, log_level="warning", timeout_graceful_shutdown=2,
                proxy_headers=False)
    cockpit.close()
    if REFUSED:
        print(f"refused {len(REFUSED)}: see {folder / 'refused.log'}", flush=True)


if __name__ == "__main__":
    main()
