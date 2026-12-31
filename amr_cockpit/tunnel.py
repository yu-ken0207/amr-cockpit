"""Reach the cockpit from outside without a VPN, through a Cloudflare Tunnel (docs/remote.md).

`amr-cockpit --tunnel` (or `[tunnel] enabled = true`) runs `cloudflared`, which connects out to Cloudflare and gets
a https://….trycloudflare.com address that changes each time it starts, no account needed. With `[tunnel] token`
from a tunnel made in the Cloudflare dashboard, it runs that tunnel instead, at the fixed address given as `url`.

Whoever comes through the tunnel always has to sign in: cloudflared asks from this machine, so its requests would
otherwise look like this machine's own, which needs no sign-in by default. Each one carries Cloudflare's headers,
and is taken as coming from the address they name, never from here (Cockpit.who in server.py).
"""
from __future__ import annotations

import os
import ipaddress
import re
import shutil
import subprocess
import threading
import time

QUICK_URL = re.compile(r"https://[-a-z0-9]+\.trycloudflare\.com")
READY = "Registered tunnel connection"  # a named tunnel's line once Cloudflare takes its traffic
RETRY_S = (5, 15, 60)  # cloudflared stopped: start it again after this long, then longer
FROM_CLOUDFLARE = ("cf-ray", "cf-connecting-ip")  # headers every request through a tunnel carries


def through_tunnel(headers) -> str | None:
    """The address a request came from by the tunnel ("outside" when Cloudflare did not say), None if not by it.
    Anybody can write these headers: only for a request a program on this machine passed on (server.address). An
    address that is not a public one is never believed, so nobody passes for this machine or a network of ours."""
    if not any(h in headers for h in FROM_CLOUDFLARE):
        return None
    said = headers.get("cf-connecting-ip") or ""
    try:
        return said if ipaddress.ip_address(said).is_global else "outside"
    except ValueError:
        return "outside"


class Tunnel:
    """cloudflared, kept running while the cockpit runs. `url` is the address outside, None until it is up."""

    def __init__(self, port: int, token: str | None = None, url: str | None = None, program: str = "cloudflared",
                 log=print):
        self.port, self.token, self.fixed, self.program, self.log = port, token, url, program, log
        self.url: str | None = None
        self.problem = ""  # why there is no address: for the page
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if shutil.which(self.program) is None:
            self.problem = "no_cloudflared"
            self.log("tunnel: cloudflared is not installed, so there is no address outside. Install it from "
                     "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/")
            return
        self._thread = threading.Thread(target=self._run, name="tunnel", daemon=True)
        self._thread.start()

    def _command(self) -> tuple[list[str], dict]:
        if self.token:  # the token in the environment: not on the command line, where anyone on the machine sees it
            return [self.program, "tunnel", "--no-autoupdate", "run"], {**os.environ, "TUNNEL_TOKEN": self.token}
        return [self.program, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"], dict(os.environ)

    def _run(self) -> None:
        tries = 0
        while not self._stop.is_set():
            cmd, env = self._command()
            started = time.monotonic()
            try:
                self._proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            except OSError as e:
                self.problem = "start_failed"
                self.log(f"tunnel: cloudflared would not start: {e}")
                return
            if self._stop.is_set():  # closed while it was being started: close() did not see it
                self._proc.terminate()
            assert self._proc.stderr is not None
            for line in self._proc.stderr:  # cloudflared says everything on stderr
                if self.url is None:
                    found = self.fixed if self.token and READY in line else (m.group(0) if (m := QUICK_URL.search(line)) else None)
                    if found:
                        self.url, self.problem = found, ""
                        self.log(f"tunnel: outside at {found} (sign-in needed)")
            self._proc.wait()
            self.url = None
            if self._stop.is_set():
                return
            tries = 0 if time.monotonic() - started > 300 else tries + 1  # ran a good while: it was not failing
            self.problem = "stopped"
            wait = RETRY_S[min(tries, len(RETRY_S) - 1)]
            self.log(f"tunnel: cloudflared stopped (exit {self._proc.returncode}); trying again in {wait} s")
            self._stop.wait(wait)

    def close(self) -> None:
        self._stop.set()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
