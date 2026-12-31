"""Settings from a TOML file (see cockpit.example.toml), overridable on the command line.

The token can also come from the AMR_COCKPIT_TOKEN environment variable, which wins over the file, and the data
folder from AMR_COCKPIT_DATA when the file does not set one.
"""
from __future__ import annotations

import os
import re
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
class RobotEntry:
    """One robot of several ([[robots]]; fleet.py)."""
    id: str
    name: str
    adapter: str = "mock"
    options: dict = field(default_factory=dict)
    restarts: tuple[str, str] | None = None


ROBOT_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


@dataclass
class Config:
    host: str = "0.0.0.0"
    port: int = 8960
    names: list[str] = field(default_factory=list)  # [server] names: names of its own it is opened at (auth.py)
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
    twin_data: Path | None = None  # the twin's cockpit's data folder, for comparing its runs (sim2real.py)
    twin_url: str = "http://127.0.0.1:8974"  # the twin's cockpit, for Patrol > Twin sync (twin_sync.py)
    twin_up: list[str] = field(default_factory=list)  # the command that starts the twin following this robot
    twin_down: list[str] = field(default_factory=list)  # and the one that stops it
    twin_follow: tuple[str, int] | None = ("127.0.0.1", 8975)  # where the twin takes poses over UDP (docs/sim2real.md)
    scene_build: list[str] = field(default_factory=list)  # [capture] build: makes a capture run into a scene
    tunnel: bool = False  # [tunnel] enabled, or --tunnel: reachable from outside through Cloudflare (tunnel.py)
    tunnel_token: str | None = None  # a tunnel made in the Cloudflare dashboard; without it, a quick one
    tunnel_url: str | None = None  # that tunnel's address
    ice_servers: list[dict] = field(default_factory=list)  # [webrtc] ice_servers: STUN/TURN, for video across routers
    assistant_url: str = ""  # [assistant] url: the planning model's OpenAI-compatible server (models.py)
    assistant_model: str = ""
    assistant_key: str = ""
    assistant_extra: dict = field(default_factory=dict)  # added to each request, e.g. {reasoning_effort = "none"}
    assistant_fallback: str = ""  # another model, tried when the first fails
    assistant_planner: str = "model"  # "claude": the Claude Code CLI on this machine plans
    assistant_decide: dict = field(default_factory=dict)  # [assistant.decide]: url, model, api_key, extra, fallback
    assistant_look: dict = field(default_factory=dict)  # [assistant.look]: the vision model
    assistant_judge: dict = field(default_factory=dict)  # [assistant.judge]: the vision model for the sentry, the guard and patrols (judge.py)
    assistant_dark: float = 40.0  # [assistant] dark: half of a picture darker than this (0 to 255): the front light goes on
    assistant_limits: dict = field(default_factory=dict)  # [assistant.limits]: max_steps, max_asks, max_minutes, answer_s, photo_hours, rethink
    people_log: bool = False  # [server] people_log: when and where people are about is kept (docs/people-log.md)
    voice: bool = True  # commands can be said too, with faster-whisper installed (hearing.py)
    whisper_model: str = "medium"
    robots: list[RobotEntry] = field(default_factory=list)  # [[robots]]: several robots in one cockpit (fleet.py)
    onboard_token: str | None = None  # [onboard] token: the robot's agent asks with it; without it, no agent
    onboard_lease_s: float = 120.0  # [onboard] lease_s: the robot's agent takes over after this long unheard
    onboard: bool = False  # this cockpit is the robot's own agent, driving it while it is on its own (onboard/)


def _ice_server(s: dict) -> dict:
    """One STUN or TURN server: urls (a string or a list), and for TURN username and credential."""
    urls = [s["urls"]] if isinstance(s.get("urls"), str) else list(s.get("urls") or [])
    if not urls or not all(isinstance(u, str) and u.startswith(("stun:", "turn:", "turns:")) for u in urls):
        raise ValueError(f"[webrtc] ice_servers: urls must start with stun:, turn: or turns: ({s!r})")
    return {"urls": urls, **{k: str(s[k]) for k in ("username", "credential") if s.get(k)}}


def _restarts(section: dict) -> tuple[str, str] | None:
    if "restarts" not in section:
        return None
    first, last = section["restarts"]
    return str(first), str(last)


def _robots(raw: list, has_robot: bool) -> list[RobotEntry]:
    """[[robots]]: each with an id (used in its address, /r/<id>/), a name, and its adapter as under [robot]."""
    if not raw:
        return []
    if has_robot:
        raise ValueError("use either [robot] (one robot) or [[robots]] (several), not both")
    robots = []
    for r in raw:
        rid = str(r.get("id", ""))
        if not ROBOT_ID.fullmatch(rid):
            raise ValueError(f"[[robots]] id {rid!r}: lowercase letters, digits, - and _, at most 32")
        if any(x.id == rid for x in robots):
            raise ValueError(f"[[robots]] id {rid!r} is there twice")
        adapter = str(r.get("adapter", "mock"))
        robots.append(RobotEntry(id=rid, name=str(r.get("name") or rid), adapter=adapter,
                                 options=dict(r.get(adapter, {})), restarts=_restarts(r)))
    return robots


def load(path: Path | None) -> Config:
    cfg = Config()
    if path is not None:
        cfg.source = Path(path).resolve()
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        sections = ("server", "auth", "agent", "robot", "autohome", "sim2real", "capture", "tunnel", "webrtc", "assistant",
                    "onboard")
        server, auth, agent, robot, autohome, s2r, capture, tun, webrtc, helper, onboard = (raw.get(k, {}) for k in sections)
        cfg.host = server.get("host", cfg.host)
        cfg.port = int(server.get("port", cfg.port))
        cfg.names = [str(n) for n in server.get("names", [])]
        cfg.people_log = bool(server.get("people_log", False))
        if "data_dir" in server:
            cfg.data_dir = (Path(path).parent / server["data_dir"]).resolve()
        cfg.token = auth.get("token") or None
        cfg.allow_networks = list(auth.get("allow_networks", cfg.allow_networks))
        cfg.agent_networks = list(agent.get("allow_networks", cfg.agent_networks))
        cfg.adapter = robot.get("adapter", cfg.adapter)
        cfg.robot_name = robot.get("name")
        cfg.adapter_options = dict(robot.get(cfg.adapter, {}))
        cfg.robot_restarts = _restarts(robot)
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
        cfg.tunnel = bool(tun.get("enabled", False))
        cfg.tunnel_token = tun.get("token") or None
        cfg.tunnel_url = str(tun["url"]).rstrip("/") if tun.get("url") else None
        if cfg.tunnel_token and not cfg.tunnel_url:
            raise ValueError("[tunnel] token needs url: the address the tunnel was given in the Cloudflare dashboard")
        cfg.ice_servers = [_ice_server(s) for s in webrtc.get("ice_servers", [])]
        cfg.assistant_url = str(helper.get("url", "")).rstrip("/")
        cfg.assistant_model = str(helper.get("model", ""))
        cfg.assistant_key = str(helper.get("api_key", ""))
        cfg.assistant_extra = dict(helper.get("extra", {}))
        cfg.assistant_fallback = str(helper.get("fallback", ""))
        cfg.assistant_planner = str(helper.get("planner", "model"))
        if cfg.assistant_planner not in ("model", "claude"):
            raise ValueError('[assistant] planner is "model" or "claude"')
        cfg.assistant_decide = dict(helper.get("decide", {}))
        cfg.assistant_look = dict(helper.get("look", {}))
        cfg.assistant_judge = dict(helper.get("judge", {}))
        cfg.assistant_dark = float(helper.get("dark", cfg.assistant_dark))
        cfg.assistant_limits = dict(helper.get("limits", {}))
        unknown = set(cfg.assistant_limits) - {"max_steps", "max_asks", "max_minutes", "answer_s", "photo_hours", "rethink"}
        if unknown:
            raise ValueError(f"[assistant.limits] does not know {', '.join(sorted(unknown))}")
        cfg.voice = bool(helper.get("voice", True))
        cfg.whisper_model = str(helper.get("whisper_model", cfg.whisper_model))
        if bool(cfg.assistant_url) != bool(cfg.assistant_model):
            raise ValueError("[assistant] needs both url and model")
        cfg.robots = _robots(raw.get("robots", []), has_robot="robot" in raw)
        cfg.onboard_token = onboard.get("token") or None
        if cfg.onboard_token is not None and len(cfg.onboard_token) < 24:
            raise ValueError("[onboard] token must be at least 24 characters: it also seals the channels' key")
        cfg.onboard_lease_s = float(onboard.get("lease_s", cfg.onboard_lease_s))
        if cfg.onboard_lease_s < 30:
            raise ValueError("[onboard] lease_s must be at least 30: a restart of the cockpit must not look like a loss")
    cfg.token = os.environ.get("AMR_COCKPIT_TOKEN") or cfg.token
    cfg.onboard_token = os.environ.get("AMR_COCKPIT_ONBOARD_TOKEN") or cfg.onboard_token
    return cfg
