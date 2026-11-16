"""Patrol > Twin sync: the office twin in Isaac following this robot, its camera next to the real one
(docs/sim2real.md). The cockpit starts and stops the twin with the commands set under [sim2real] (twin_up, twin_down:
novacarter-agent-sim's twin.sh sync and down), and passes the twin cockpit's camera stream through, so the page needs
nothing but this server. Isaac starts in 2 to 3 minutes; it runs only while someone wants it.
"""
from __future__ import annotations

import subprocess
import threading
import time
import urllib.request
from pathlib import Path

LOG_LINES = 20


class TwinSync:
    def __init__(self, url: str, up: list[str], down: list[str], log_dir: Path):
        self.url, self.up_cmd, self.down_cmd = url, up, down
        self.log = log_dir / "twin_sync.log"
        self.lock = threading.Lock()
        self.busy: str | None = None  # "starting" or "stopping" while a command runs
        self.failed: str | None = None  # the last command's error, until the next one

    @property
    def configured(self) -> bool:
        return bool(self.up_cmd and self.down_cmd)

    def up(self) -> bool:
        return self._run("starting", self.up_cmd)

    def down(self) -> bool:
        return self._run("stopping", self.down_cmd)

    def _run(self, what: str, cmd: list[str]) -> bool:
        with self.lock:
            if not cmd or self.busy:
                return False
            self.busy, self.failed = what, None
        threading.Thread(target=self._wait, args=(what, cmd), daemon=True, name="twin-sync").start()
        return True

    def _wait(self, what: str, cmd: list[str]) -> None:
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log, "a", encoding="utf-8") as out:
                out.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {what}: {' '.join(cmd)}\n")
                out.flush()
                code = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, timeout=900).returncode
            if code != 0:
                self.failed = self._tail() or f"exit {code}"
        except (OSError, subprocess.SubprocessError) as e:
            self.failed = f"{type(e).__name__}: {e}"
        finally:
            with self.lock:
                self.busy = None

    def _tail(self) -> str:
        try:
            return "\n".join(self.log.read_text(encoding="utf-8").splitlines()[-LOG_LINES:])
        except OSError:
            return ""

    def running(self) -> bool:
        """Whether the twin's cockpit answers."""
        try:
            with urllib.request.urlopen(self.url + "/api/robot", timeout=1.5):
                return True
        except OSError:
            return False

    def camera(self, camera_id: str):
        """The twin cockpit's MJPEG stream of a camera, opened (the caller reads it and closes it)."""
        return urllib.request.urlopen(f"{self.url}/stream/{camera_id}", timeout=5)
