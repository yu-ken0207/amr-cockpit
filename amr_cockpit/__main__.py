"""Run the cockpit:  python -m amr_cockpit --config cockpit.toml   (or: --adapter mock)"""
from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from . import __version__, adapters
from .config import load
from .server import Cockpit, create_app


def main() -> None:
    ap = argparse.ArgumentParser(prog="amr-cockpit", description=__doc__)
    ap.add_argument("--config", type=Path, help="TOML settings file (see cockpit.example.toml)")
    ap.add_argument("--adapter", choices=adapters.ADAPTERS, help="robot type; overrides the config file")
    ap.add_argument("--host", help="robot address for the kachaka adapter")
    ap.add_argument("--port", type=int, help="web server port")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args()

    cfg = load(args.config)
    if args.adapter and args.adapter != cfg.adapter:
        cfg.adapter, cfg.adapter_options = args.adapter, {}
    if args.host:
        cfg.adapter_options["host"] = args.host
    if args.port:
        cfg.port = args.port

    robot = adapters.create(cfg.adapter, cfg.adapter_options)
    cockpit = Cockpit(cfg, robot)
    cockpit.start()
    who = ", ".join(cfg.allow_networks) or "nobody"
    print(f"AMR Cockpit {__version__}: {cfg.adapter} robot on http://{cfg.host}:{cfg.port} "
          f"(no login from {who}; token login {'on' if cfg.token else 'off'})", flush=True)
    # Camera streams never end on their own; give connections 2 s to close on shutdown.
    uvicorn.run(create_app(cockpit), host=cfg.host, port=cfg.port, log_level="warning", timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
