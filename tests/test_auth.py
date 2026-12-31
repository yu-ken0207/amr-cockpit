"""Signing in and what each role may do (auth.py, access.py)."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from amr_cockpit import access, auth as auth_mod
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.auth import COOKIE, AccountError, Accounts, Auth, Who
from amr_cockpit.config import Config, load
from amr_cockpit.server import Cockpit, create_app

FAR = "203.0.113.5"  # a documentation address (RFC 5737), in no allowed network
PW = "correct horse"


def make(tmp_path, token=None, networks=()):
    return Auth(token, list(networks), Accounts(tmp_path, token=bool(token)))


def test_allowed_network_needs_no_login(tmp_path):
    a = make(tmp_path, networks=["127.0.0.0/8", "198.51.100.0/24"])
    assert a.who("127.0.0.1", None) == a.who("198.51.100.7", None) == Who("", "admin", False)
    assert a.who(FAR, None) is None
    assert make(tmp_path, networks=["0.0.0.0/0"]).who("testclient", None) is None  # not an address


def test_the_token_signs_in_as_admin_until_it_changes(tmp_path):
    a = make(tmp_path, "s3cret")
    cookie = a.login("", "s3cret")
    assert a.login("", "wrong") is None and a.who(FAR, cookie) == Who("", "admin", True)
    assert a.who(FAR, "forged") is None and make(tmp_path, "other").who(FAR, cookie) is None
    assert make(tmp_path).login("", "") is None  # no token set: an empty one is not it


def test_an_account_signs_in_with_its_role_until_the_password_changes_or_it_is_removed(tmp_path):
    a = make(tmp_path)
    a.accounts.add("王小明", "operator", PW)
    assert a.login("王小明", "wrong") is None and a.login("nobody", PW) is None
    cookie = a.login("王小明", PW)
    assert a.who(FAR, cookie) == Who("王小明", "operator", True)
    assert make(tmp_path).who(FAR, cookie)  # kept over a restart
    a.accounts.change("王小明", role="viewer")
    assert a.who(FAR, cookie).role == "viewer"  # at once
    name, until, sig = cookie.split(".")
    assert a.who(FAR, f"{name}.{int(until) + 9999}.{sig}") is None  # its end is signed too
    a.accounts.change("王小明", password="another one")
    assert a.who(FAR, cookie) is None
    cookie = a.login("王小明", "another one")
    a.accounts.remove("王小明")
    assert a.who(FAR, cookie) is None
    a.accounts.add("王小明", "admin", PW)  # somebody else later under the same name: the old cookie stays out
    assert a.who(FAR, cookie) is None


def test_passwords_are_kept_as_hashes_in_a_file_of_the_users_own(tmp_path):
    ac = Accounts(tmp_path)
    ac.add("ann", "admin", PW)
    assert PW not in ac.path.read_text() and ac.path.stat().st_mode & 0o777 == 0o600
    for name, pw, why in [("ann", PW, "name_taken"), ("ANN", PW, "name_taken"), ("a/b", PW, "bad_name"), ("", PW, "bad_name"),
                          ("bob", "short", "short_password")]:
        with pytest.raises(AccountError, match=why):
            ac.add(name, "viewer", pw)
    ac.path.write_text("{")
    with pytest.raises(ValueError):  # going on without it would let every trusted network in as admin
        Accounts(tmp_path)


def test_there_is_always_a_way_in_as_admin(tmp_path):
    ac = Accounts(tmp_path)
    with pytest.raises(AccountError, match="no_admin_left"):
        ac.set_network_role("viewer")
    ac.add("ann", "admin", PW)
    ac.set_network_role("viewer")
    for change in (lambda: ac.remove("ann"), lambda: ac.change("ann", role="operator")):
        with pytest.raises(AccountError, match="no_admin_left"):
            change()
    assert Accounts(tmp_path).network_role == "viewer"
    with_token = Accounts(tmp_path / "other", token=True)
    with_token.set_network_role("viewer")


def test_signing_in_on_a_trusted_network_goes_by_the_account(tmp_path):
    a = make(tmp_path, networks=["127.0.0.0/8"])
    a.accounts.add("ann", "viewer", PW)
    assert a.who("127.0.0.1", a.login("ann", PW)) == Who("ann", "viewer", True)


def app_of(tmp_path, networks=()):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=list(networks)), MockAdapter())
    for role in ("viewer", "operator", "admin"):
        ck.accounts.add(role, role, PW)
    return ck, create_app(ck)


def signed_in(app, name):
    c = TestClient(app)
    assert c.post("/api/login", json={"name": name, "password": PW}).status_code == 200
    return c


def test_every_request_that_changes_something_has_been_given_a_role(tmp_path):
    """A new endpoint is for admins until it is listed; this fails so that somebody decides."""
    _, app = app_of(tmp_path)
    for route in app.routes:
        path = re.sub(r"\{[^}]+\}", "x", route.path)
        for method in (getattr(route, "methods", None) or set()) - {"GET", "HEAD", "OPTIONS"}:
            if path not in access.PUBLIC:
                named = [r for r in (access.VIEWER_WRITES, access.OPERATOR_WRITES, access.ADMIN_WRITES) if r.fullmatch(path)]
                assert len(named) == 1, f"{method} {route.path}: add it to access.py"


def test_each_role_does_what_is_its_own_and_no_more(tmp_path):
    _, app = app_of(tmp_path)
    out = TestClient(app)
    viewer, operator, admin = (signed_in(app, r) for r in ("viewer", "operator", "admin"))
    for ask, allowed in [
        (lambda c: c.get("/api/robot"), (viewer, operator, admin)),
        (lambda c: c.put("/api/guide/settings", json={}), (operator, admin)),
        (lambda c: c.delete("/api/patrol/routes/none"), (operator, admin)),
        (lambda c: c.put("/api/zones", json={"zones": []}), (admin,)),
        (lambda c: c.get("/api/channels"), (admin,)), (lambda c: c.get("/api/accounts"), (admin,)), (lambda c: c.get("/api/setup"), (admin,)),
        (lambda c: c.post("/api/accounts", json={"name": "x", "role": "admin", "password": PW}), (admin,)),
        (lambda c: c.get("/api/drives"), (viewer, operator, admin)),
        (lambda c: c.put("/api/drives/20261216-101010/keep", json={"keep": True}), (operator, admin)),
        (lambda c: c.delete("/api/drives/20261216-101010"), (admin,)),
    ]:
        assert ask(out).status_code == 401
        for c in (viewer, operator, admin):
            assert (ask(c).status_code == 403) == (c not in allowed)
    assert viewer.get("/api/session").json() == {"user": {"name": "viewer", "role": "viewer", "signed_in": True},
                                                 "accounts": True, "token": False, "fleet_page": False, "name": None}


def receive(ws, kind):
    while True:
        m = json.loads(ws.receive_text())
        if m["t"] == kind:
            return m


def test_a_viewer_can_stop_the_robot_but_not_drive_it(tmp_path):
    ck, app = app_of(tmp_path)
    ck.start()
    with signed_in(app, "viewer").websocket_connect("/ws") as ws:
        assert receive(ws, "hello")["user"]["role"] == "viewer"
        for m in ({"t": "take"}, {"t": "estop_release"}, {"t": "home"}):
            ws.send_text(json.dumps(m))
        assert receive(ws, "result")["error"]["note"]["code"] == "not_allowed" and ck.teleop.owner is None  # the last one's
        ws.send_text(json.dumps({"t": "estop"}))
        ws.send_text(json.dumps({"t": "estop_release"}))
        ws.send_text(json.dumps({"t": "ping", "ts": 1}))
        receive(ws, "pong")
        assert ck.teleop.estop is not None


def test_who_drives_is_shown_by_name_and_a_changed_role_takes_hold_on_an_open_page(tmp_path):
    ck, app = app_of(tmp_path)
    with signed_in(app, "operator").websocket_connect("/ws") as ws:
        receive(ws, "hello")
        ws.send_text(json.dumps({"t": "take"}))
        while receive(ws, "state")["teleop"]["owner_name"] != "operator":
            pass
        ck.accounts.change("operator", role="viewer")
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                ws.receive_text()
        assert closed.value.code == 4408  # it connects again and is told its new role
    assert not ck.names


def test_changing_ones_own_password_keeps_this_page_signed_in(tmp_path):
    _, app = app_of(tmp_path)
    here, elsewhere = signed_in(app, "viewer"), signed_in(app, "viewer")
    assert here.post("/api/account/password", json={"old": PW, "new": "short"}).json() == {"detail": "short_password"}
    assert here.post("/api/account/password", json={"old": PW, "new": "a longer one"}).status_code == 200
    assert here.get("/api/robot").status_code == 200 and elsewhere.get("/api/robot").status_code == 401


def test_guessing_passwords_has_to_wait(tmp_path, monkeypatch):
    _, app = app_of(tmp_path)

    async def at_once(_):
        pass
    monkeypatch.setattr("amr_cockpit.server.asyncio.sleep", at_once)
    c = TestClient(app)
    for _ in range(auth_mod.TRIES):
        assert c.post("/api/login", json={"name": "admin", "password": "guess"}).status_code == 401
    assert c.post("/api/login", json={"name": "admin", "password": PW}).status_code == 429


def test_agent_hosts_come_from_their_own_section(tmp_path):
    assert load(Path(__file__).parents[1] / "cockpit.example.toml").agent_networks == ["127.0.0.0/8", "::1/128"]
    f = tmp_path / "c.toml"
    f.write_text('[auth]\nallow_networks = ["198.51.100.0/24"]\n[agent]\nallow_networks = ["198.51.100.7/32"]\n')
    cfg = load(f)
    assert cfg.allow_networks == ["198.51.100.0/24"] and cfg.agent_networks == ["198.51.100.7/32"]


def test_a_phone_signs_in_once_with_a_code_as_whoever_made_it(tmp_path, monkeypatch):
    a = make(tmp_path, networks=["127.0.0.0/8"])
    a.accounts.add("ann", "operator", PW)
    here = a.who("127.0.0.1", None)  # on this machine, no account
    phone = a.scan(a.phone_code(here))
    assert a.who(FAR, phone) == Who("", "admin", True)
    assert make(tmp_path).who(FAR, phone) == Who("", "admin", True)  # kept over a restart
    code = a.phone_code(a.who(FAR, a.login("ann", PW)))
    assert a.who(FAR, a.scan(code)) == Who("ann", "operator", True)  # an account's: goes by the account
    assert a.scan(code) is None and a.scan("made up") is None  # once
    late = a.phone_code(here)
    now = auth_mod.time.monotonic()
    monkeypatch.setattr(auth_mod.time, "monotonic", lambda: now + auth_mod.QR_S + 1)
    assert a.scan(late) is None  # too old
    _, role, until, mac = phone.split(".")
    assert a.who(FAR, f"phone.admin.{int(until) + 9999}.{mac}") is None and a.who(FAR, f"phone.viewer.{until}.{mac}") is None
    a.accounts.sign_out_phones()
    assert a.who(FAR, phone) is None


def test_a_phone_link_signs_in_from_elsewhere(tmp_path):
    ck, app = app_of(tmp_path)
    links = signed_in(app, "viewer").post("/api/phone").json()
    assert links["valid_s"] == 600 and not links["local_only"]
    code = links["links"][0]["url"].rpartition("?phone=")[2] if links["links"] else ck.auth.phone_code(Who("viewer", "viewer", True))
    assert all(link["qr"].startswith("data:image/svg+xml") for link in links["links"])
    phone = TestClient(app)
    assert phone.get("/api/robot").status_code == 401
    assert phone.post("/api/login/phone", json={"code": code}).status_code == 200
    assert phone.get("/api/session").json()["user"] == {"name": "viewer", "role": "viewer", "signed_in": True}
    assert TestClient(app).post("/api/login/phone", json={"code": code}).status_code == 401  # used
    assert TestClient(app).post("/api/phone").status_code == 401  # only whoever is in makes one


def test_a_network_lets_nobody_in_at_a_name_that_is_not_ours(tmp_path):
    a = Auth(None, ["127.0.0.0/8"], Accounts(tmp_path), names=["Cockpit.example.com"])
    ours = ("127.0.0.1:8960", "[::1]:8960", "192.0.2.4", "localhost:8960", "robot-pc:8960", "robot-pc.local",
            "robot-pc.tail1234.ts.net", "cockpit.example.com:8960", "COCKPIT.example.com.")
    for name in ours:
        assert a.who("127.0.0.1", None, (name,)) is not None, name
    for name in ("evil.example:8960", "evil.example", "localhost.evil.example", "127.0.0.1.evil.example", "", None, "a]b"):
        assert a.who("127.0.0.1", None, (name,)) is None, name
    assert a.who("127.0.0.1", None, ("evil.example", "localhost")) is None  # its page can write X-Forwarded-Host


def test_a_website_open_in_a_browser_here_changes_nothing_and_sees_nothing(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    try:
        c = TestClient(create_app(ck), client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8960")
        new = {"name": "evil", "role": "admin", "password": PW}
        for origin in ("https://evil.example", "http://localhost:3000", "null"):
            r = c.post("/api/accounts/phones/sign-out", headers={"origin": origin})
            assert (r.status_code, r.json()["detail"]) == (403, "other_site"), origin
        # its own name answering with this machine's address (DNS rebinding): it is the same site then
        there = {"host": "evil.example:8960", "origin": "http://evil.example:8960"}
        for more in ({}, {"x-forwarded-host": "localhost"}):
            assert c.post("/api/accounts", json=new, headers=there | more).status_code == 401
            assert c.get("/api/accounts", headers=there | more).status_code == 401
            with pytest.raises(WebSocketDisconnect) as e, c.websocket_connect("/ws", headers=there | more) as ws:
                ws.receive_text()
            assert e.value.code == 4401
        assert c.get("/api/session", headers=there).json()["name"] == "evil.example"  # the page says why
        assert not ck.accounts.all
        # the cockpit's own page, one behind a proxy that says the name it was asked by, and a program
        for head in ({"origin": "http://127.0.0.1:8960"}, {},
                     {"origin": "https://pc.tail1.ts.net", "x-forwarded-host": "pc.tail1.ts.net"}):
            assert c.post("/api/accounts/phones/sign-out", headers=head).status_code == 200, head
    finally:
        ck.close()


def test_an_account_signs_in_at_any_name(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    try:
        ck.accounts.add("ann", "admin", PW)
        c = TestClient(create_app(ck), client=(FAR, 5000), base_url="https://cockpit.example.org")
        assert c.post("/api/login", json={"name": "ann", "password": PW}).status_code == 200
        assert c.get("/api/accounts").status_code == 200
    finally:
        ck.close()


def test_the_config_names_the_cockpit(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('[server]\nnames = ["cockpit.example.com"]\n')
    assert load(f).names == ["cockpit.example.com"]
