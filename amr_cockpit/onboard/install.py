"""Putting the onboard agent on a Kachaka (docs/onboard.md): over SSH into the robot's Playground, as its user,
without root. The Playground's Python is older than the cockpit needs, so uv puts a Python of its own into the
agent's folder, next to a virtual environment with this cockpit built as a wheel. The agent starts with the
Playground (a line in kachaka_startup.sh) and at once.

    amr-cockpit --config cockpit.toml --install-onboard [--onboard-cockpit-url http://192.0.2.10:8960]
    amr-cockpit --config cockpit.toml --remove-onboard
"""
from __future__ import annotations

import shlex
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

SSH_PORT = 26500  # the Playground's SSH
SSH_USER = "kachaka"
FOLDER = "amr-cockpit-onboard"  # in the Playground user's home
MARK = "# amr-cockpit onboard agent"
PYTHON = "3.12"


def cockpit_url_for(robot: str, port: int) -> str:
    """This machine's address as the robot reaches it (the way out toward the robot), with the cockpit's port."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((robot, 26400))  # nothing is sent: it only picks the way
        return f"http://{s.getsockname()[0]}:{port}"


def _ssh(robot: str, script: str) -> int:
    """Runs `script` with bash on the robot, given on stdin so that nothing of it shows in a process list."""
    return subprocess.run(["ssh", "-p", str(SSH_PORT), "-o", "BatchMode=yes", f"{SSH_USER}@{robot}", "bash", "-s"],
                          input=script.encode(), check=False).returncode


def _wheel(out: Path) -> Path:
    root = Path(__file__).resolve().parents[2]
    if not (root / "pyproject.toml").exists():
        raise SystemExit("--install-onboard builds the agent from the cockpit's source folder: run it from a clone")
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--quiet", "-w", str(out), str(root)], check=True)
    return next(out.glob("amr_cockpit-*.whl"))


def install(robot: str, cockpit_url: str, token: str) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        wheel = _wheel(Path(tmp))
        print(f"copying {wheel.name} to {SSH_USER}@{robot}:{FOLDER}/ ...", flush=True)
        if _ssh(robot, f"mkdir -p ~/{FOLDER}") != 0:
            return 1
        r = subprocess.run(["scp", "-q", "-P", str(SSH_PORT), "-o", "BatchMode=yes", str(wheel),
                            f"{SSH_USER}@{robot}:{FOLDER}/{wheel.name}"], check=False)
        if r.returncode != 0:
            return r.returncode
    toml = f'cockpit = "{cockpit_url}"\ntoken = "{token}"\ndata_dir = "data"\n'
    line = f"(cd ~/{FOLDER} && nohup ./run.sh >> /tmp/{FOLDER}.log 2>&1 &)  {MARK}"
    script = f"""set -e
D=~/{FOLDER}
cd "$D"
export UV_PYTHON_INSTALL_DIR="$D/python" UV_CACHE_DIR="$D/.cache"
if ! command -v uv >/dev/null && [ ! -x ~/.local/bin/uv ]; then python3 -m pip install --user --quiet uv; fi
UV=$(command -v uv || echo ~/.local/bin/uv)
"$UV" python install --quiet {PYTHON}
[ -x venv/bin/python ] || "$UV" venv --quiet --python {PYTHON} venv
"$UV" pip install --quiet --python venv/bin/python --reinstall-package amr-cockpit "./{wheel.name}[kachaka,onboard]"
rm -f amr_cockpit-*.whl
umask 077
cat > onboard.toml <<'TOML'
{toml}TOML
cat > run.sh <<'RUN'
#!/bin/bash
cd "$(dirname "$0")"
exec venv/bin/python -m amr_cockpit.onboard --config onboard.toml
RUN
chmod 700 run.sh
S=~/kachaka_startup.sh
if [ -f "$S" ] && ! grep -qF {shlex.quote(MARK)} "$S"; then
  # second line: before whatever the script starts and stays in
  sed -i '1a {line}' "$S"
fi
pkill -f 'amr_cockpit.onboard --config' || true
(nohup ./run.sh >> /tmp/{FOLDER}.log 2>&1 &)
sleep 3
pgrep -f 'amr_cockpit.onboard --config' >/dev/null && echo "the onboard agent runs; its log: /tmp/{FOLDER}.log"
"""
    return _ssh(robot, script)


def remove(robot: str) -> int:
    script = f"""pkill -f 'amr_cockpit.onboard --config' || true
S=~/kachaka_startup.sh
[ -f "$S" ] && sed -i '/{MARK}/d' "$S"
rm -rf ~/{FOLDER}
echo "the onboard agent is removed"
"""
    return _ssh(robot, script)
