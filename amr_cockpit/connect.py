"""Connecting the cockpit to a robot from the page (Settings > Robot), without editing the config file by hand.

Find a Kachaka on this machine's networks and try one, list a ROS 2 robot's topics, then save the robot to the
config file and start the server again with it. Only the [robot] table and the chosen robot's own table change;
everything else in the file, comments included, stays as it was.
"""
from __future__ import annotations

import base64
import ipaddress
import os
import re
import socket
import struct
import sys
import time
import tomllib
from pathlib import Path

from .adapters import kachaka_find

KACHAKA_PORT = 26400
SKIP_INTERFACES = ("lo", "docker", "br-", "veth", "virbr", "tailscale", "zt", "wg", "tun")  # not where robots are
TAILNET = ipaddress.ip_network("100.64.0.0/10")  # Tailscale's addresses
ROS2_DISCOVERY_S = 2.5  # topics of other machines take a moment to be heard of


def config_path(given: Path | None) -> Path:
    """The config file the page saves to: the one the server was started with, else AMR_COCKPIT_CONFIG, else
    ~/.config/amr-cockpit/cockpit.toml (which the server reads at start when it is not given one)."""
    if given is not None:
        return Path(given)
    if os.environ.get("AMR_COCKPIT_CONFIG"):
        return Path(os.environ["AMR_COCKPIT_CONFIG"]).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser()
    return base / "amr-cockpit" / "cockpit.toml"


# ---------- Kachaka ----------

def _interface_address(name: str) -> str | None:
    try:
        import fcntl
    except ImportError:  # not Linux
        return None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            packed = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))  # SIOCGIFADDR
        except OSError:
            return None
    return socket.inet_ntoa(packed[20:24])


def local_addresses() -> list[str]:
    """This machine's private IPv4 addresses on the networks a robot may be on (not loopback, containers or VPNs)."""
    found = []
    for _, name in socket.if_nameindex():
        if name.startswith(SKIP_INTERFACES):
            continue
        addr = _interface_address(name)
        if addr and ipaddress.ip_address(addr).is_private:
            found.append(addr)
    out = outward_address()
    if out and (out in found or not found):  # the one this machine reaches the outside from first: likeliest
        found = [out, *found]
    return list(dict.fromkeys(found))


def phone_addresses() -> list[str]:
    """Where a phone can open this machine: the address it reaches the outside from (the office network), then its
    Tailscale address (a phone on the tailnet). Not a direct link to another machine, nor containers."""
    out = outward_address()
    tailnet = [a for _, name in socket.if_nameindex()
               if (a := _interface_address(name)) and ipaddress.ip_address(a) in TAILNET]
    found = [*([out] if out and not ipaddress.ip_address(out).is_loopback else []), *tailnet]
    return list(dict.fromkeys(found)) or local_addresses()


def outward_address() -> str | None:
    """The address this machine would reach the outside from (a direct link between two machines is not it)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # nothing is sent
            return s.getsockname()[0]
        except OSError:
            return None


def _kachaka_stub(host: str):
    import kachaka_api
    return kachaka_api.KachakaApiClient(f"{host}:{KACHAKA_PORT}").stub


def kachaka_ready() -> bool:
    try:
        import kachaka_api  # noqa: F401
        return True
    except ImportError:
        return False


def kachaka_serial(host: str) -> str | None:
    import grpc
    from kachaka_api.generated import kachaka_api_pb2 as pb2
    try:
        return _kachaka_stub(host).GetRobotSerialNumber(pb2.GetRequest(), timeout=2).serial_number or None
    except (grpc.RpcError, ValueError):
        return None


def find_kachakas(probe=kachaka_find.open_ports, serial_of=None) -> list[dict]:
    """Every Kachaka that answers on this machine's /24 networks: [{host, serial}], in address order."""
    serial_of = serial_of or kachaka_serial
    mine = local_addresses()
    hosts = [h for h in kachaka_find.neighbours(mine) if h not in mine]
    out = []
    for host in probe(hosts, KACHAKA_PORT):
        serial = serial_of(host)
        if serial:
            out.append({"host": host, "serial": serial})
    return out


def try_kachaka(host: str) -> dict:
    """Whether a Kachaka answers at `host`: its serial number, software version and a front camera picture."""
    import grpc
    from kachaka_api.generated import kachaka_api_pb2 as pb2
    try:
        stub = _kachaka_stub(host)
        serial = stub.GetRobotSerialNumber(pb2.GetRequest(), timeout=3).serial_number
        version = stub.GetRobotVersion(pb2.GetRequest(), timeout=3).version
    except ValueError:
        return {"ok": False, "detail": "bad_address"}
    except grpc.RpcError:
        return {"ok": False, "detail": "no_answer"}
    picture = None
    try:
        image = stub.GetFrontCameraRosCompressedImage(pb2.GetRequest(), timeout=3).image
        if image.data:
            picture = base64.b64encode(image.data).decode()
    except grpc.RpcError:
        pass  # the robot is there; the picture is only a nicety
    return {"ok": True, "serial": serial, "version": version, "picture": picture}


# ---------- ROS 2 ----------

def ros2_ready() -> bool:
    try:
        import rclpy  # noqa: F401
        return True
    except ImportError:
        return False


def ros2_topics(wait: float = ROS2_DISCOVERY_S) -> list[dict]:
    """The topics this machine hears of now: [{name, type}], sorted by name."""
    import rclpy
    from rclpy.node import Node
    ctx = rclpy.Context()
    rclpy.init(context=ctx)
    try:
        node = Node("amr_cockpit_setup", context=ctx)
        end, seen, still = time.monotonic() + wait, -1, 0
        while time.monotonic() < end:  # until the list stops growing for a while, or the time is up
            n = len(node.get_topic_names_and_types())
            still = still + 1 if n == seen else 0
            if still >= 5 and n:
                break
            seen = n
            time.sleep(0.1)
        topics = [{"name": name, "type": types[0]} for name, types in node.get_topic_names_and_types() if types]
        node.destroy_node()
    finally:
        rclpy.shutdown(context=ctx)
    return sorted(topics, key=lambda t: t["name"])


# ---------- saving ----------

def options_for(setup) -> dict:
    """The robot's own table from what the page sent (protocol.RobotSetup); ValueError when something is missing."""
    if setup.adapter == "mock":
        return {}
    if setup.adapter == "kachaka":
        host = (setup.kachaka_host or "").strip()
        if not host:
            raise ValueError("a Kachaka needs its address")
        return {"host": host}
    r = setup.ros2
    if r is None:
        raise ValueError("a ROS 2 robot needs its topics")
    x0, x1, y0, y1 = r.body
    if not (x0 < x1 and y0 < y1):
        raise ValueError("the body must be longer than nothing and wider than nothing")
    out = {"scan": r.scan, "odom": r.odom, "cmd_vel": r.cmd_vel, "map": r.map, "navigate": r.navigate,
           "use_sim_time": r.use_sim_time, "body": [x0, x1, y0, y1], "lidar_fov": r.lidar_fov}
    cameras = []
    for role, cam in (("front", r.front), ("back", r.back)):
        if cam is not None:
            cameras.append({"id": role, "role": role, "image": cam.image, **({"info": cam.info} if cam.info else {})})
    out["cameras"] = cameras
    return out


_HEADER = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?")


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(x)}" for k, x in v.items()) + " }"
    raise TypeError(f"cannot write {type(v).__name__} to TOML")


def _blocks(lines: list[str]) -> list[tuple[str | None, list[str]]]:
    """The file cut at each table header: (table name or None for the top, its lines)."""
    out: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in lines:
        m = _HEADER.match(line)
        if m:
            out.append((m.group(1), [line]))
        else:
            out[-1][1].append(line)
    return out


def _set(body: list[str], key: str, value) -> None:
    """Set `key` in a table's lines (after its header), keeping a comment at the end of the line it replaces."""
    line = f"{key} = {_toml_value(value)}"
    at = next((i for i, x in enumerate(body) if re.match(rf"^\s*{key}\s*=", x)), None)
    if at is None:
        body.insert(1, line)
        return
    comment = body[at].split("#", 1)[1] if "#" in body[at] else None
    body[at] = line + (f"  #{comment}" if comment else "")


def robot_toml(text: str, adapter: str, options: dict, name: str | None = None) -> str:
    """`text` (a config file) with [robot] adapter (and name) set, and [robot.<adapter>] holding `options` over
    what it had."""
    old = tomllib.loads(text) if text.strip() else {}
    merged = {**old.get("robot", {}).get(adapter, {}), **options}
    blocks = [b for b in _blocks(text.splitlines()) if b[0] != f"robot.{adapter}"]
    table = [f"[robot.{adapter}]"] + [f"{k} = {_toml_value(v)}" for k, v in merged.items()]
    robot = next((b for b in blocks if b[0] == "robot"), None)
    if robot is None:
        while blocks[-1][1] and not blocks[-1][1][-1].strip():
            blocks[-1][1].pop()
        tail = [""] if any(b[1] for b in blocks) else []
        blocks.append(("robot", tail + ["[robot]"]))
        robot = blocks[-1]
    body = robot[1]
    if name:
        _set(body, "name", name)
    _set(body, "adapter", adapter)
    while body and not body[-1].strip():
        body.pop()
    body.append("")
    i = blocks.index(robot)
    blocks.insert(i + 1, (f"robot.{adapter}", table + [""]))
    out = "\n".join(line for _, b in blocks for line in b).rstrip("\n") + "\n"
    tomllib.loads(out)  # never write a file the server cannot read
    return out


def save_robot(path: Path, adapter: str, options: dict, name: str | None = None) -> None:
    """Write the robot to the config file, keeping the one it replaces next to it as cockpit.toml.bak."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    new = robot_toml(text, adapter, options, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if text:
        path.with_name(path.name + ".bak").write_text(text, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(path)


def restart_argv(argv: list[str], path: Path) -> list[str]:
    """The command line to start again with: the same, but reading `path` and with no robot given on it."""
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--config", "--adapter", "--host"):
            skip = True
            continue
        if a.startswith(("--config=", "--adapter=", "--host=")):
            continue
        out.append(a)
    return [*out, "--config", str(path)]


def restart(argv: list[str]) -> None:
    """Replace this process with a new server (the same process id, so a service manager keeps following it)."""
    os.execv(sys.executable, [sys.executable, "-m", "amr_cockpit", *argv])
