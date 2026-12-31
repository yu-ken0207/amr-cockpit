"""Check that no web request lets somebody do more than their role allows (docs/accounts.md).

    python tools/access_matrix.py

It builds a cockpit for the simulated robot in memory (no network, no real robot), signs in as a viewer, an
operator and an admin, and for every route works out the role it needs. For each role below that, it sends the
request and checks it is refused, trying path tricks a careful attacker would (a trailing slash, a double slash,
upper case, a `%00`, a `.` or `..` segment) in case one slips past the role check. Only requests that must be
refused are sent, so nothing is changed on the way.

Exits with 1 if any request meant to be refused was allowed. Run it after changing routes or roles; the server
tests cover the same rules, this is the quick all-at-once sweep.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from amr_cockpit import access
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

PW = "correct horse battery"
RANK = {"anon": -1, "viewer": 0, "operator": 1, "admin": 2}
OK_REFUSED = {401, 403, 404, 405, 307, 308}


def variants(path: str) -> list[str]:
    """`path` and the forms a careful attacker would try to slip a role check with."""
    out = [path, path + "/", path + "?x=1", path + "%00", path + "#x"]
    if "/api/" in path:
        out += [path.replace("/api/", "/api//"), path.replace("/api/", "/API/"),
                path.replace("/api/", "/%61pi/"), path.replace("/api/", "/api/./"),
                path.replace("/api/", "/x/../api/")]
    return out


def body_for(method: str) -> bytes | None:
    return b"{}" if method in ("POST", "PUT", "PATCH") else None


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    ck = Cockpit(Config(data_dir=tmp, web_dir=tmp / "web"), MockAdapter())
    for role in ("viewer", "operator", "admin"):
        ck.accounts.add(role, role, PW)  # type: ignore[arg-type]
    app = create_app(ck)

    clients: dict[str, TestClient] = {"anon": TestClient(app)}
    for role in ("viewer", "operator", "admin"):
        c = TestClient(app)
        assert c.post("/api/login", json={"name": role, "password": PW}).status_code == 200, role
        clients[role] = c

    routes = []
    for r in app.routes:
        path = getattr(r, "path", "")
        if not path.startswith(("/api/", "/stream/")):
            continue
        for method in sorted((getattr(r, "methods", None) or set()) - {"HEAD", "OPTIONS"}):
            routes.append((method, re.sub(r"\{[^}]+\}", "x", path)))

    tried = leaks = 0
    for method, path in routes:
        need = access.needed(method, path)
        if need is None:
            continue
        for role, rank in RANK.items():
            if rank >= RANK[need]:
                continue  # allowed here: sending it could change something, so it is not sent
            for p in variants(path):
                r = clients[role].request(method, p, content=body_for(method))
                tried += 1
                if r.status_code not in OK_REFUSED:
                    leaks += 1
                    print(f"LET THROUGH  {role:8} {method:6} {p}  -> {r.status_code} {r.text[:80]}")

    ck.close()
    print(f"{len(routes)} routes, {tried} requests that had to be refused, {leaks} let through")
    return 1 if leaks else 0


if __name__ == "__main__":
    sys.exit(main())
