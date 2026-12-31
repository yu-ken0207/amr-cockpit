"""Start the cockpit when the machine starts:  amr-cockpit --install-service  (and --remove-service).

It writes a systemd user service that runs this same Python with the same options, enables it, and lets it run
before anyone logs in (linger). Schedules and the low-battery return home only work while the server runs, so a
machine that restarts after a power cut or an update should bring it back by itself. Linux with systemd only;
in Docker, use the container's restart policy instead.

A unit file this command did not write is never touched: one made by hand stays as it is.
"""
from __future__ import annotations

import getpass
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from .protocol import AutostartInfo

NAME = "amr-cockpit"
MARK = "# Written by amr-cockpit --install-service"
OWN_FLAGS = ("--install-service", "--remove-service")
PASSED_ENV = ("AMR_COCKPIT_CONFIG", "AMR_COCKPIT_DATA")  # where the files are: the service has to find them too


def unit_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser()
    return base / "systemd" / "user" / f"{NAME}.service"


def linger_path() -> Path:
    return Path("/var/lib/systemd/linger") / getpass.getuser()


def command(argv: list[str]) -> list[str]:
    """What the service runs: this Python with the options given here, but these flags, and the config file's full path."""
    out, it = [sys.executable, "-m", "amr_cockpit"], iter(argv)
    for a in it:
        if a in OWN_FLAGS:
            continue
        if a == "--config":
            out += [a, str(Path(next(it, "")).expanduser().resolve())]
        elif a.startswith("--config="):
            out.append("--config=" + str(Path(a.split("=", 1)[1]).expanduser().resolve()))
        else:
            out.append(a)
    return out


def unit_text(argv: list[str]) -> str:
    env = "".join(f"Environment={k}={shlex.quote(os.environ[k])}\n" for k in PASSED_ENV if os.environ.get(k))
    return f"""{MARK}. Run it again after moving the cockpit; amr-cockpit --remove-service takes it away.
[Unit]
Description=AMR Cockpit (browser driving console for robots)
After=network-online.target

[Service]
Type=simple
WorkingDirectory={Path.cwd()}
ExecStart={shlex.join(command(argv))}
Environment=PYTHONUNBUFFERED=1
{env}Restart=always
RestartSec=5
# The watch over the robot off its dock says it is alive every few seconds (autohome.py); a cockpit that hangs
# stops saying so and is restarted. Hung but still connected, it would keep the robot's own return home from acting.
WatchdogSec=120
NotifyAccess=main
# A ceiling on open files, so a flood of connections cannot use them all up and shut the cockpit out.
LimitNOFILE=4096

[Install]
WantedBy=default.target
"""


def _ours(path: Path) -> bool:
    try:
        return path.read_text(encoding="utf-8").startswith(MARK)
    except OSError:
        return False


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def supported() -> bool:
    return sys.platform.startswith("linux") and shutil.which("systemctl") is not None


def install(argv: list[str]) -> int:
    if not supported():
        print("Starting at boot needs Linux with systemd. In Docker, run the container with --restart unless-stopped.")
        return 1
    path = unit_path()
    if path.exists() and not _ours(path):
        print(f"{path} is there already and was not written by this command, so it is left as it is.\n"
              f"To use this command instead: systemctl --user disable --now {NAME}, move that file away, and run it again.")
        return 1
    if os.environ.get("AMR_COCKPIT_TOKEN"):
        print("Note: AMR_COCKPIT_TOKEN is set here, but the service will not have it. Put the token in the config file "
              "([auth] token) instead.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(unit_text(argv), encoding="utf-8")
    for step in (("daemon-reload",), ("enable", NAME), ("restart", NAME)):
        done = _systemctl(*step)
        if done.returncode != 0:
            print(f"systemctl --user {' '.join(step)} failed: {done.stderr.strip()}")
            return 1
    print(f"Installed {path}: the cockpit runs now and starts with this user's session. "
          "(A cockpit started by hand on the same port has to be stopped, or the service cannot start.)")
    if not linger_path().exists() and subprocess.run(["loginctl", "enable-linger"], capture_output=True).returncode != 0:
        print(f"To start it at boot, before anyone logs in, run once:  sudo loginctl enable-linger {getpass.getuser()}")
    else:
        print("It starts at boot, before anyone logs in.")
    print(f"Its output: journalctl --user -u {NAME} -f")
    return 0


def remove() -> int:
    path = unit_path()
    if not path.exists():
        print("There is no service to remove.")
        return 0
    if not _ours(path):
        print(f"{path} was not written by --install-service, so it is left as it is.")
        return 1
    _systemctl("disable", "--now", NAME)
    path.unlink()
    _systemctl("daemon-reload")
    print("Removed: the cockpit no longer starts at boot.")
    return 0


def info() -> AutostartInfo:
    """For Settings › Robot: whether the cockpit starts at boot, and how to change that."""
    if not supported():
        return AutostartInfo(state="unsupported", by_hand=False, command="")
    path = unit_path()
    enabled = (path.parent / "default.target.wants" / path.name).exists()
    state = "off" if not path.exists() or not enabled else "on" if linger_path().exists() else "no_linger"
    return AutostartInfo(state=state, by_hand=path.exists() and not _ours(path),
                         command=shlex.join([*command(sys.argv[1:]), "--install-service"]))
