"""Run the cockpit:  amr-cockpit --config cockpit.toml   (without one: ~/.config/amr-cockpit/cockpit.toml if the page
saved a robot there, else the simulated robot)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

from . import __version__, adapters, connect, look, people, service
from .config import load
from .server import Cockpit, create_app


def main() -> None:
    ap = argparse.ArgumentParser(prog="amr-cockpit", description=__doc__)
    ap.add_argument("--config", type=Path, help="TOML settings file (see cockpit.example.toml)")
    ap.add_argument("--adapter", choices=adapters.ADAPTERS, help="robot type; overrides the config file")
    ap.add_argument("--host", help="robot address for the kachaka adapter")
    ap.add_argument("--port", type=int, help="web server port")
    ap.add_argument("--allow", action="append", metavar="NETWORK",
                    help="a network that needs no sign-in, such as 192.168.1.0/24 (repeat for more); replaces "
                         "[auth] allow_networks")
    ap.add_argument("--get-people-model", action="store_true",
                    help="download the second person detector's model into the data folder, then exit")
    ap.add_argument("--get-look-model", action="store_true",
                    help="download DINOv2 small's weights (for comparing patrol photos' looks) into the data folder, then exit")
    ap.add_argument("--tunnel", action="store_true",
                    help="reachable from outside through a Cloudflare quick tunnel (needs cloudflared; sign-in needed)")
    ap.add_argument("--install-service", action="store_true",
                    help="start the cockpit at boot with these same options (a systemd user service), then exit")
    ap.add_argument("--remove-service", action="store_true", help="stop starting it at boot, then exit")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args()
    if args.install_service:
        sys.exit(service.install(sys.argv[1:]))
    if args.remove_service:
        sys.exit(service.remove())

    saved = connect.config_path(None)  # where the page saves a robot (Settings > Robot)
    cfg = load(args.config or (saved if saved.exists() else None))
    cfg.argv = sys.argv[1:]
    if args.get_people_model:
        print(f"people detector model: {people.fetch_model(cfg.data_dir)}")
        return
    if args.get_look_model:
        print(f"look model: {look.fetch_model(cfg.data_dir)}")
        return
    if args.adapter and args.adapter != cfg.adapter:
        cfg.adapter, cfg.adapter_options = args.adapter, {}
    if args.host:
        cfg.adapter_options["host"] = args.host
    if args.port:
        cfg.port = args.port
    if args.allow:
        cfg.allow_networks = args.allow
    if args.tunnel:
        cfg.tunnel = True

    if cfg.adapter == "kachaka":  # to find the robot again when its address changes (adapters/kachaka_find.py)
        cfg.adapter_options.setdefault("remember", str(cfg.data_dir / "kachaka.json"))
    robot = adapters.create(cfg.adapter, cfg.adapter_options)
    cockpit = Cockpit(cfg, robot)
    cockpit.start()
    who = ", ".join(cfg.allow_networks) or "nobody"
    print(f"AMR Cockpit {__version__}: {cfg.adapter} robot on http://{cfg.host}:{cfg.port} "
          f"(no login from {who}; token login {'on' if cfg.token else 'off'}); "
          f"people in patrol photos masked from {cockpit.masking}; {cockpit.looks_line}", flush=True)
    # Camera streams never end on their own; give connections 2 s to close on shutdown.
    # proxy_headers off: the app reads forwarded addresses itself (server.TRUSTED_PROXIES).
    uvicorn.run(create_app(cockpit), host=cfg.host, port=cfg.port, log_level="warning", timeout_graceful_shutdown=2,
                proxy_headers=False)
    cockpit.close()  # background loops end before the interpreter does, not while it tears down


if __name__ == "__main__":
    main()
