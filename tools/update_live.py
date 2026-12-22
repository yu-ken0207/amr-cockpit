"""Move a running cockpit to a newer commit without cutting off what the robot is doing, and back if it does not
come up. For a cockpit run from a git clone as a systemd user service (--install-service, or a unit of your own).

    .venv/bin/python tools/update_live.py --to origin/main
    .venv/bin/python tools/update_live.py --to origin/main --wait 3600 --sentry-rest 300
    .venv/bin/python tools/update_live.py --to origin/main --dry-run

In order, stopping at the first thing that is not right:

1. The clone is the one the service runs from, it has no changes of its own, and the commit is ahead of it (a
   fast-forward: nothing of the clone's is thrown away).
2. The page is built from that commit in a folder of its own (or taken from --dist), when it changed or the clone
   has none yet. A build that fails stops here, before anything is touched.
3. It waits until the robot rests on its dock with nothing running, seen twice 20 s apart (tools/idle_check.py).
   --wait gives up after that long; without it, a busy robot stops it at once.
4. The clone moves to the commit, the page is swapped in by renaming, and the service restarts. It must be
   active, answer on its port and have written no traceback within 60 s; otherwise the clone, the page and the
   service go back to what they were.
5. When the config has [onboard] and the agent's code changed (or --onboard yes), the agent on the robot is
   installed again (docs/onboard.md), and the log lines it leaves are shown. A failure there leaves the cockpit
   on the new commit and says so.

Exits 0 when done or already there, 1 when it stopped or went back, 2 when the cockpit moved but the agent did not.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTLE_S = 60.0  # a restarted service gets this long to be active, answer and stay free of tracebacks
IDLE_AGAIN_S = 20.0  # idle is seen twice, this far apart
ONBOARD_WATCH_S = 60.0  # after installing the agent, how long its log lines are watched for


class Stop(Exception):
    """Something is not right: nothing more is done."""


def _idle_check():
    spec = importlib.util.spec_from_file_location("idle_check", HERE / "idle_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Live:
    """The clone, its service and its page. Every outside call goes through here, so a test can stand in for it."""

    def __init__(self, folder: Path, service: str, url: str, config: str, log=print):
        self.folder, self.service, self.url, self.config, self.log = folder, service, url, config, log
        self.dist = folder / "web" / "dist"

    # git
    def git(self, *args: str, check: bool = True) -> str:
        r = subprocess.run(["git", "-C", str(self.folder), *args], capture_output=True, text=True)
        if check and r.returncode:
            raise Stop(f"git {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout.strip()

    def is_ancestor(self, old: str, new: str) -> bool:
        return subprocess.run(["git", "-C", str(self.folder), "merge-base", "--is-ancestor", old, new]).returncode == 0

    def changed(self, old: str, new: str, path: str) -> bool:
        return bool(self.git("diff", "--name-only", old, new, "--", path))

    # the service
    def systemctl(self, *args: str) -> str:
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)
        return r.stdout.strip()

    def runs_from(self) -> Path | None:
        wd = self.systemctl("show", "-p", "WorkingDirectory", "--value", self.service)
        return Path(wd).resolve() if wd else None

    def restart(self) -> None:
        subprocess.run(["systemctl", "--user", "restart", self.service], check=False)

    def active(self) -> bool:
        return self.systemctl("is-active", self.service) == "active"

    def answers(self) -> bool:
        http = self.url.replace("ws://", "http://").replace("wss://", "https://").removesuffix("/ws")
        try:
            with urllib.request.urlopen(http + "/api/session", timeout=5) as r:
                return r.status == 200
        except (urllib.error.URLError, OSError):
            return False

    def log_mark(self):
        """Where the service's output stands now, to read only what comes after."""
        out = self.systemctl("show", "-p", "StandardOutput", "--value", self.service)
        if out.startswith(("append:", "file:")):
            path = Path(out.split(":", 1)[1])
            return ("file", path, path.stat().st_size if path.exists() else 0)
        return ("journal", time.strftime("%Y-%m-%d %H:%M:%S"))

    def log_since(self, mark) -> str:
        if mark[0] == "file":
            _, path, at = mark
            if not path.exists():
                return ""
            with path.open("rb") as f:
                f.seek(at)
                return f.read().decode("utf-8", "replace")
        r = subprocess.run(["journalctl", "--user", "-u", self.service, "--since", mark[1], "-o", "cat", "--no-pager"],
                           capture_output=True, text=True)
        return r.stdout

    # the robot
    def busy(self, sentry_rest: float | None) -> list[str]:
        mod = _idle_check()
        try:
            state = asyncio.run(mod.first_state(self.url, 10.0))
        except Exception as e:  # noqa: BLE001 - no answer is a reason to wait, whatever it was
            return [f"no answer ({type(e).__name__})"]
        return ["no state"] if state is None else mod.why_busy(state, sentry_rest)

    def onboard_wanted(self) -> bool:
        try:
            return "onboard" in tomllib.loads((self.folder / self.config).read_text())
        except (OSError, tomllib.TOMLDecodeError):
            return False

    def install_onboard(self) -> bool:
        cmd = [sys.executable, "-m", "amr_cockpit", "--config", self.config, "--install-onboard"]
        return subprocess.run(cmd, cwd=self.folder).returncode == 0

    def build_page(self, commit: str, into: Path) -> None:
        """Build the page of `commit` in a worktree of its own, into `into`."""
        src = into.parent / "src"
        self.git("worktree", "add", "--detach", str(src), commit)
        try:
            for cmd in (["npm", "ci", "--no-audit", "--no-fund"], ["npm", "run", "build", "--", "--outDir", str(into)]):
                r = subprocess.run(cmd, cwd=src / "web", capture_output=True, text=True)
                if r.returncode:
                    raise Stop(f"{' '.join(cmd[:3])} failed:\n{(r.stdout + r.stderr)[-2000:]}")
        finally:
            self.git("worktree", "remove", "--force", str(src), check=False)

    def sleep(self, s: float) -> None:
        time.sleep(s)


def swap_page(dist: Path, new: Path) -> None:
    """Put `new` in place of `dist` by renaming, so the page is never half there."""
    staged, old = dist.with_name("dist.new"), dist.with_name("dist.old")
    for p in (staged, old):
        shutil.rmtree(p, ignore_errors=True)
    shutil.copytree(new, staged, symlinks=True)
    if dist.exists():
        dist.rename(old)
    staged.rename(dist)
    shutil.rmtree(old, ignore_errors=True)


def check(live: Live, to: str) -> tuple[str, str]:
    """Step 1: (where the clone is, where it goes); Stop when it may not move."""
    old, new = live.git("rev-parse", "HEAD"), live.git("rev-parse", f"{to}^{{commit}}")
    runs = live.runs_from()
    if runs is None:
        raise Stop(f"no systemd user service {live.service}")
    if runs != live.folder.resolve():
        raise Stop(f"{live.service} runs from {runs}, not {live.folder}")
    if live.git("status", "--porcelain"):
        raise Stop("the clone has changes of its own: commit or put them away first")
    if old != new and not live.is_ancestor(old, new):
        raise Stop(f"{to} is not ahead of the clone ({old[:7]}): it would throw commits away")
    return old, new


def wait_idle(live: Live, wait: float, sentry_rest: float | None) -> None:
    """Step 3: return once the robot was seen idle twice; Stop when it was not within `wait` seconds."""
    deadline, told = time.monotonic() + wait, None
    while True:
        why = live.busy(sentry_rest)
        if not why:
            live.sleep(IDLE_AGAIN_S)
            why = live.busy(sentry_rest)
            if not why:
                return
        if time.monotonic() >= deadline:
            raise Stop("the robot is busy: " + ", ".join(why))
        if why != told:
            live.log("waiting: " + ", ".join(why))
            told = why
        live.sleep(min(60.0, max(1.0, deadline - time.monotonic())))


def settle(live: Live, mark) -> str | None:
    """After a restart: None when the service is active, answers and wrote no traceback; else what is wrong."""
    deadline = time.monotonic() + SETTLE_S
    while time.monotonic() < deadline:
        if live.active() and live.answers():
            break
        live.sleep(2.0)
    else:
        return "not active" if not live.active() else "does not answer"
    live.sleep(10.0)  # long enough for a loop that fails at its first round
    if not live.active():
        return "stopped after it started"
    if "Traceback" in live.log_since(mark):
        return "wrote a traceback"
    return None


def update(live: Live, to: str, *, wait: float = 0.0, sentry_rest: float | None = None, dist: Path | None = None,
           onboard: str = "auto", dry_run: bool = False) -> int:
    old, new = check(live, to)
    if old == new:
        live.log(f"already at {new[:7]}")
        return 0
    live.log(f"{old[:7]} to {new[:7]}: " + live.git("log", "--oneline", f"{old}..{new}").replace("\n", "; "))
    with tempfile.TemporaryDirectory(prefix="amr-update-") as tmp:
        tmp = Path(tmp)
        page = None
        if dist is not None:
            page = dist
        elif live.changed(old, new, "web") or not live.dist.exists():
            live.log("building the page")
            page = tmp / "dist"
            live.build_page(new, page)
        if page is not None and not (page / "index.html").exists():
            raise Stop(f"{page} has no index.html")
        reinstall = onboard == "yes" or (onboard == "auto" and live.onboard_wanted()
                                         and live.changed(old, new, "amr_cockpit/onboard"))
        if dry_run:
            live.log("dry run: would " + ", ".join(filter(None, [
                "swap the page" if page else "", f"restart {live.service}", "install the agent again" if reinstall else ""])))
            return 0

        wait_idle(live, wait, sentry_rest)
        live.log("idle: moving")
        before = tmp / "before"
        if live.dist.exists():
            shutil.copytree(live.dist, before, symlinks=True)
        mark = live.log_mark()
        live.git("merge", "--ff-only", "-q", new)
        if page is not None:
            swap_page(live.dist, page)
        live.restart()
        wrong = settle(live, mark)
        if wrong:
            live.log(f"the cockpit {wrong}: going back to {old[:7]}")
            live.git("reset", "--hard", "-q", old)
            if before.exists():
                swap_page(live.dist, before)
            live.restart()
            back = settle(live, live.log_mark())
            live.log(f"back on {old[:7]}" + (f", but it {back}" if back else ""))
            return 1
        live.log(f"the cockpit runs {new[:7]}")

    if not reinstall:
        return 0
    live.log("installing the agent on the robot again")
    mark = live.log_mark()
    if not live.install_onboard():
        live.log("the agent's install failed: the cockpit stays on the new commit, the robot on the old agent")
        return 2
    live.sleep(ONBOARD_WATCH_S)
    lines = [ln for ln in live.log_since(mark).splitlines() if "onboard" in ln]
    for ln in lines[-5:]:
        live.log("  " + ln)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", required=True, help="the commit, branch or tag to move to (fetch it first)")
    ap.add_argument("--folder", type=Path, default=HERE.parent, help="the clone the service runs from (default: this one)")
    ap.add_argument("--service", default="amr-cockpit.service", help="its systemd user service")
    ap.add_argument("--config", default="cockpit.toml", help="its config file, from the clone")
    ap.add_argument("--url", default="ws://127.0.0.1:8960/ws", help="its WebSocket")
    ap.add_argument("--wait", type=float, default=0.0, metavar="S", help="wait up to S seconds for the robot to be idle")
    ap.add_argument("--sentry-rest", type=float, metavar="S",
                    help="also move while the sentry rests on its dock with at least S seconds to its next walk")
    ap.add_argument("--dist", type=Path, help="a page already built from that commit, in place of building it")
    ap.add_argument("--onboard", choices=("auto", "yes", "no"), default="auto",
                    help="install the agent on the robot again: when its code changed (auto), always, or never")
    ap.add_argument("--dry-run", action="store_true", help="check and build, then say what it would do")
    args = ap.parse_args()
    live = Live(args.folder.resolve(), args.service, args.url, args.config,
                log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
    os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")
    try:
        return update(live, args.to, wait=args.wait, sentry_rest=args.sentry_rest, dist=args.dist,
                      onboard=args.onboard, dry_run=args.dry_run)
    except Stop as e:
        live.log(f"stopped: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
