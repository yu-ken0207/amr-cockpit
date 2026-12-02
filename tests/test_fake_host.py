"""The UI test host lets nothing out: checked in a process of its own, before anyone uses it."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PROBE = r"""
import socket, subprocess, sys, urllib.request
from tests import fake_host
fake_host.seal(18999)
results = []
for name, try_it in [
    ("real cockpit", lambda: socket.create_connection(("127.0.0.1", 8960), timeout=1)),
    ("twin", lambda: socket.create_connection(("127.0.0.1", 8974), timeout=1)),
    ("outside", lambda: socket.create_connection(("1.1.1.1", 443), timeout=1)),
    ("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 8975))),
    ("discord", lambda: urllib.request.urlopen("https://discord.com/api/webhooks/0/example-token", timeout=1)),
    ("command", lambda: subprocess.run(["true"])),
]:
    try:
        try_it()
        results.append(name + " went through")
    except OSError:
        pass
import ctypes.util
ctypes.util.find_library("c")  # looking up a library still works (and is not counted)
print(";".join(results) or "all refused")
print(len(fake_host.REFUSED))
"""


def test_the_test_host_refuses_every_way_out():
    out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, capture_output=True, text=True, timeout=30)
    lines = out.stdout.split()
    assert out.returncode == 0, out.stderr
    assert lines[0] == "all" and lines[1] == "refused", out.stdout
    assert lines[-1] == "6"
