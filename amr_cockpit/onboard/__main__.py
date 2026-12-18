"""The robot's onboard agent:  python -m amr_cockpit.onboard --config onboard.toml   (docs/onboard.md)"""
from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path

from . import secret
from .agent import Agent, load


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m amr_cockpit.onboard", description=__doc__)
    ap.add_argument("--config", type=Path, default=Path("onboard.toml"), help="the agent's settings (cockpit, token)")
    args = ap.parse_args()
    if not secret.available():
        sys.exit("the onboard agent needs the cryptography package: pip install 'amr-cockpit[onboard]'")
    agent = Agent(load(args.config))
    signal.signal(signal.SIGTERM, lambda *_: agent.close())
    try:
        agent.run()
    except KeyboardInterrupt:
        agent.close()


if __name__ == "__main__":
    main()
