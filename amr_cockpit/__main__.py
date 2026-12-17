"""Run the cockpit:  amr-cockpit --config cockpit.toml   (without one: ~/.config/amr-cockpit/cockpit.toml if the page
saved a robot there, else the simulated robot)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

from . import __version__, adapters, connect, fleet, look, people, service
from .config import load
from .server import Cockpit, Shared, create_app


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

    who = ", ".join(cfg.allow_networks) or "nobody"
    if cfg.robots:  # several robots ([[robots]]; fleet.py)
        shared = Shared(cfg)
        cockpits = {r.id: Cockpit(c, _robot(c), shared) for r in cfg.robots for c in [fleet.robot_config(cfg, r)]}
        part = fleet.Fleet(cfg, cockpits, shared)
        app, what = fleet.create_fleet_app(part), f"{len(cockpits)} robots ({', '.join(cockpits)})"
        masking, looks = shared.masking, shared.looks_line
    else:
        part = Cockpit(cfg, _robot(cfg))
        app, what = create_app(part), f"{cfg.adapter} robot"
        masking, looks = part.masking, part.looks_line
    part.start()
    print(f"AMR Cockpit {__version__}: {what} on http://{cfg.host}:{cfg.port} "
          f"(no login from {who}; token login {'on' if cfg.token else 'off'}); "
          f"people in patrol photos masked from {masking}; {looks}", flush=True)
    # Camera streams never end on their own; give connections 2 s to close on shutdown.
    # proxy_headers off: the app reads forwarded addresses itself (server.TRUSTED_PROXIES).
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning", timeout_graceful_shutdown=2, proxy_headers=False)
    part.close()  # background loops end before the interpreter does, not while it tears down


def _robot(cfg):
    """The robot adapter a config names."""
    if cfg.adapter == "kachaka":  # to find the robot again when its address changes (adapters/kachaka_find.py)
        cfg.adapter_options.setdefault("remember", str(cfg.data_dir / "kachaka.json"))
    return adapters.create(cfg.adapter, cfg.adapter_options)


if __name__ == "__main__":
    main()
