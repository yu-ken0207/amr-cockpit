"""Run the cockpit:  amr-cockpit --config cockpit.toml   (without one: ~/.config/amr-cockpit/cockpit.toml if the page
saved a robot there, else the simulated robot)"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import uvicorn

from . import __version__, adapters, command_check, connect, fleet, look, people, service
from .config import load
from .patrol import PatrolStore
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
    ap.add_argument("--check-commands", nargs="?", const="", metavar="FILE",
                    help="ask [assistant]'s model to plan sentences made from the robot's places and routes, say which "
                         "came out wrong, then exit; FILE adds sentences of your own, one a line (nothing is driven)")
    ap.add_argument("--lang", choices=sorted(command_check.SENTENCES), default="en",
                    help="the language of --check-commands' sentences")
    ap.add_argument("--tunnel", action="store_true",
                    help="reachable from outside through a Cloudflare quick tunnel (needs cloudflared; sign-in needed)")
    ap.add_argument("--install-service", action="store_true",
                    help="start the cockpit at boot with these same options (a systemd user service), then exit")
    ap.add_argument("--remove-service", action="store_true", help="stop starting it at boot, then exit")
    ap.add_argument("--install-onboard", action="store_true",
                    help="put the onboard agent on the Kachaka named in the config, over SSH (needs [onboard] token; "
                         "docs/onboard.md), then exit")
    ap.add_argument("--onboard-cockpit-url", metavar="URL",
                    help="with --install-onboard: this cockpit's address as the robot reaches it (default: worked out)")
    ap.add_argument("--remove-onboard", action="store_true", help="take the onboard agent off the robot, then exit")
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
    if args.check_commands is not None:
        sys.exit(_check_commands(cfg, args))
    if args.install_onboard or args.remove_onboard:
        sys.exit(_onboard(cfg, args))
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
    # limit_concurrency caps how many connections are served at once, so a flood of slow or idle ones cannot use up
    # the machine's file handles and shut the cockpit out; a handful of people with a few camera streams each stay
    # well under it.
    uvicorn.run(_closing(app, part.close), host=cfg.host, port=cfg.port, log_level="warning",
                timeout_graceful_shutdown=2, proxy_headers=False, limit_concurrency=512)


def _closing(app, close):
    """The app, ending the background loops (cloudflared with them) when the server shuts down. Not after
    uvicorn.run returns: on SIGTERM uvicorn shuts down, then sends itself the signal again, which ends the process
    there."""
    async def wrapped(scope, receive, send):
        if scope["type"] != "lifespan":
            return await app(scope, receive, send)

        async def receiving():
            message = await receive()
            if message["type"] == "lifespan.shutdown":
                await asyncio.to_thread(close)
            return message
        return await app(scope, receiving, send)
    return wrapped


def _check_commands(cfg, args) -> int:
    """--check-commands for each robot: its places and routes as the cockpit would tell the model."""
    own = Path(args.check_commands) if args.check_commands else None
    worst = 0
    for c in [fleet.robot_config(cfg, r) for r in cfg.robots] or [cfg]:
        robot = _robot(c)
        places = robot.locations() if "navigation" in robot.features else []
        worst = max(worst, command_check.check(c, robot, places, PatrolStore(c.data_dir).routes(), args.lang, own))
    return worst


def _onboard(cfg, args) -> int:
    """--install-onboard and --remove-onboard (onboard/install.py)."""
    from .onboard import install
    robot = args.host or cfg.adapter_options.get("host")
    if (args.adapter or cfg.adapter) != "kachaka" or not robot:
        print("the onboard agent goes on a Kachaka: the config needs [robot] adapter = \"kachaka\" and its host")
        return 2
    if args.remove_onboard:
        return install.remove(robot)
    if not cfg.onboard_token:
        print("set [onboard] token first (at least 24 characters; the robot asks with it), and restart the cockpit")
        return 2
    url = args.onboard_cockpit_url or install.cockpit_url_for(robot, args.port or cfg.port)
    print(f"the agent will ask {url}", flush=True)
    return install.install(robot, url.rstrip("/"), cfg.onboard_token)


def _robot(cfg):
    """The robot adapter a config names."""
    if cfg.adapter == "kachaka":  # to find the robot again when its address changes (adapters/kachaka_find.py)
        cfg.adapter_options.setdefault("remember", str(cfg.data_dir / "kachaka.json"))
    return adapters.create(cfg.adapter, cfg.adapter_options)


if __name__ == "__main__":
    main()
