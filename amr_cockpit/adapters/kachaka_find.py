"""Finding a Kachaka that turned up at another address.

A Kachaka gets its address from the network's DHCP server, which can hand it another one: on 2026-11-16, after a
building power cut, the office router came back and gave the robot another address, and the cockpit kept calling
the old one. So the cockpit remembers the robot's serial number and the last address it answered at, and when the
robot has been silent for a while it looks for it in the /24 of each address it knew: first the known addresses, then
every other address there that has the API port open. Only an answer with the remembered serial number counts, so
another Kachaka on the same network is never taken for this one.
"""
from __future__ import annotations

import ipaddress
import json
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

PORT_TIMEOUT_S = 0.5  # a robot on the local network answers a connect in milliseconds
WORKERS = 64  # a /24 takes about 2 s


def neighbours(known: list[str]) -> list[str]:
    """The known addresses first, then every other host address of their /24 networks (IPv4 only)."""
    out = list(dict.fromkeys(h for h in known if h))
    for h in list(out):
        try:
            net = ipaddress.ip_network(f"{h}/24", strict=False)
        except ValueError:  # a host name, or IPv6: nothing around it to try
            continue
        if net.version == 4:
            out += [str(a) for a in net.hosts() if str(a) not in out]
    return out


def open_ports(hosts: list[str], port: int, timeout: float = PORT_TIMEOUT_S) -> list[str]:
    """The hosts that accept a connection on `port`, in the order given."""
    def answers(h: str) -> bool:
        try:
            with socket.create_connection((h, port), timeout=timeout):
                return True
        except OSError:
            return False

    with ThreadPoolExecutor(WORKERS) as pool:
        return [h for h, ok in zip(hosts, pool.map(answers, hosts)) if ok]


def find(serial: str, known: list[str], port: int, serial_of: Callable[[str], str | None],
         probe: Callable[[list[str], int], list[str]] = open_ports) -> str | None:
    """The address where the robot with `serial` answers now, or None."""
    for host in probe(neighbours(known), port):
        if serial_of(host) == serial:
            return host
    return None


class Memory:
    """The robot's serial number and the last address it answered at, kept in a small JSON file."""

    def __init__(self, path: Path | None):
        self.path = path
        self.serial: str | None = None
        self.host: str | None = None
        if path is not None:
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                self.serial, self.host = d.get("serial") or None, d.get("host") or None
            except (OSError, ValueError, AttributeError):
                pass

    def keep(self, serial: str, host: str) -> None:
        if (serial, host) == (self.serial, self.host):
            return
        self.serial, self.host = serial, host
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"serial": serial, "host": host}), encoding="utf-8")
            tmp.replace(self.path)
