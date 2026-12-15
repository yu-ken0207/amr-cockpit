"""Settings from a TOML file (see cockpit.example.toml), overridable on the command line.

The token can also come from the AMR_COCKPIT_TOKEN environment variable, which wins over the file, and the data
folder from AMR_COCKPIT_DATA when the file does not set one.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def _web_dir() -> Path:
    """The built page: inside the package when installed from a wheel, else web/dist of a source checkout."""
    bundled = PACKAGE / "web"
    return bundled if (bundled / "index.html").exists() else PACKAGE.parent / "web" / "dist"


def _data_dir() -> Path:
    """Where zones, photos and records go when the config file does not say: AMR_COCKPIT_DATA, else the user's
    data folder (~/.local/share/amr-cockpit)."""
    if os.environ.get("AMR_COCKPIT_DATA"):
        return Path(os.environ["AMR_COCKPIT_DATA"]).expanduser()
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share").expanduser() / "amr-cockpit"


@dataclass
class Config:
    host: str = "0.0.0.0"
    port: int = 8960
    data_dir: Path = field(default_factory=_data_dir)
    web_dir: Path = field(default_factory=_web_dir)
    token: str | None = None
    allow_networks: list[str] = field(default_factory=lambda: ["127.0.0.0/8", "::1/128"])
    # hosts that may fetch unmasked patrol frames and write verdicts (the agent API); they must also pass `auth`
    agent_networks: list[str] = field(default_factory=lambda: ["127.0.0.0/8", "::1/128"])
    source: Path | None = None  # the config file read, if any
    argv: list[str] = field(default_factory=list)  # the command line, to start again the same way (connect.py)
    adapter: str = "mock"
    robot_name: str | None = None
    adapter_options: dict = field(default_factory=dict)
    robot_restarts: tuple[str, str] | None = None  # [robot] restarts: when it restarts itself each day, HH:MM to HH:MM
    autohome_battery: int = 20  # 0 turns it off
    autohome_idle_sec: float = 60
    autohome_away_sec: float = 600  # off the dock with nothing driving it this long, it goes home
    autohome_retry_sec: float = 300  # not home this long after it was sent, it is sent again
    autohome_flat: int = 10  # off the dock at this or lower is told
    twin_data: Path | None = None  # the office twin's cockpit's data folder, for comparing its runs (sim2real.py)
    twin_url: str = "http://127.0.0.1:8974"  # the twin's cockpit, for Patrol > Twin sync (twin_sync.py)
    twin_up: list[str] = field(default_factory=list)  # the command that starts the twin following this robot
    twin_down: list[str] = field(default_factory=list)  # and the one that stops it
    twin_follow: tuple[str, int] | None = ("127.0.0.1", 8975)  # where the twin's scene takes poses (FOLLOW_UDP)
    scene_build: list[str] = field(default_factory=list)  # [capture] build: makes a capture run into a scene


def load(path: Path | None) -> Config:
    cfg = Config()
    if path is not None:
        cfg.source = Path(path).resolve()
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        sections = ("server", "auth", "agent", "robot", "autohome", "sim2real", "capture")
        server, auth, agent, robot, autohome, s2r, capture = (raw.get(k, {}) for k in sections)
        cfg.host = server.get("host", cfg.host)
        cfg.port = int(server.get("port", cfg.port))
        if "data_dir" in server:
            cfg.data_dir = (Path(path).parent / server["data_dir"]).resolve()
        cfg.token = auth.get("token") or None
        cfg.allow_networks = list(auth.get("allow_networks", cfg.allow_networks))
        cfg.agent_networks = list(agent.get("allow_networks", cfg.agent_networks))
        cfg.adapter = robot.get("adapter", cfg.adapter)
        cfg.robot_name = robot.get("name")
        cfg.adapter_options = dict(robot.get(cfg.adapter, {}))
        if "restarts" in robot:
            first, last = robot["restarts"]
            cfg.robot_restarts = (str(first), str(last))
        cfg.autohome_battery = int(autohome.get("battery", cfg.autohome_battery))
        cfg.autohome_idle_sec = float(autohome.get("idle_sec", cfg.autohome_idle_sec))
        cfg.autohome_away_sec = float(autohome.get("away_sec", cfg.autohome_away_sec))
        cfg.autohome_retry_sec = float(autohome.get("retry_sec", cfg.autohome_retry_sec))
        cfg.autohome_flat = int(autohome.get("flat", cfg.autohome_flat))
        if "twin_data" in s2r:
            cfg.twin_data = (Path(path).parent / Path(s2r["twin_data"]).expanduser()).resolve()
        cfg.twin_url = str(s2r.get("twin_url", cfg.twin_url)).rstrip("/")
        if "twin_follow" in s2r:
            host, _, port = str(s2r["twin_follow"]).rpartition(":")
            cfg.twin_follow = (host, int(port)) if host and port else None
        for key, section, name in (("twin_up", s2r, "twin_up"), ("twin_down", s2r, "twin_down"),
                                   ("scene_build", capture, "build")):  # a command: its program relative to this file
            cmd = list(section.get(name) or [])
            if cmd and "/" in cmd[0]:
                cmd[0] = str((Path(path).parent / Path(cmd[0]).expanduser()).resolve())
            setattr(cfg, key, cmd)
    cfg.token = os.environ.get("AMR_COCKPIT_TOKEN") or cfg.token
    return cfg
