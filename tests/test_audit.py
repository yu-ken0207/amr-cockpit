"""The audit log (audit.py, docs/audit.md): sign-ins, changes, commands and drives kept with who, when and from where;
never a request's body; admins only; a year of months."""
import json
import time
from datetime import datetime

from fastapi.testclient import TestClient

from amr_cockpit import audit as A
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

PW = "correct horse"


def test_the_device_is_the_system_and_the_browser_only():
    iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
    win = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0"
    assert A.device(iphone) == "iPhone Safari" and A.device(win) == "Windows Edge" and A.device("") == ""


def test_a_drive_is_one_entry_from_taking_the_controls_to_letting_go(tmp_path):
    state = {"owner": None, "pose": (0.0, 0.0, 0.0)}
    log = A.AuditLog(tmp_path, pose=lambda: state["pose"], owner=lambda: state["owner"])
    log.page("p1", "ann", "operator", "192.0.2.7", "Mac Safari")
    log.tick(100.0)
    state["owner"] = "p1"
    log.tick(101.0)
    for x in (1.0, 2.0, 3.0):
        state["pose"] = (x, 0.0, 0.0)
        log.tick(101.0 + x)
    state["owner"] = None
    log.tick(110.0)
    (e,) = log.entries(0, time.time() + 1)
    assert (e.action, e.who, e.ip, e.device) == ("drive", "ann", "192.0.2.7", "Mac Safari")
    assert json.loads(e.detail) == {"from": 101.0, "to": 110.0, "m": 3.0} and e.at == 101.0
    log.message("p1", "keys", {"up": True})  # many a second: not kept
    log.message("p1", "patrol_start", {"route": "r1"}, ok=False)
    newest = log.entries(0, time.time() + 1)[0]
    assert (newest.action, newest.what, newest.ok) == ("command", "patrol_start", False) and '"route":"r1"' in newest.detail


def test_months_older_than_a_year_go(tmp_path):
    log = A.AuditLog(tmp_path)
    log.dir.mkdir(parents=True)
    for name in ("2025-11.jsonl", "2025-12.jsonl", "2026-12.jsonl"):
        (log.dir / name).write_text("")
    log.prune(datetime(2026, 12, 22).timestamp())
    assert sorted(f.name for f in log.dir.iterdir()) == ["2025-12.jsonl", "2026-12.jsonl"]


def app_of(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    for role in ("viewer", "operator", "admin"):
        ck.accounts.add(role, role, PW)
    return ck, create_app(ck)


def test_sign_ins_and_changes_are_kept_without_their_bodies_and_only_admins_read_them(tmp_path):
    ck, app = app_of(tmp_path)
    try:
        ua = {"user-agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/131.0 Safari/537.36"}
        c = TestClient(app, headers=ua)
        assert c.post("/api/login", json={"name": "admin", "password": "wrong one"}).status_code == 401
        assert c.post("/api/login", json={"name": "admin", "password": PW}).status_code == 200
        r = c.put("/api/patrol/settings", json={"events": [e.model_dump() for e in ck.patrol_settings.events()],
                                                "messages": P.MessageSettings(language="zh-TW").model_dump()})
        assert r.status_code == 200
        c.post("/api/route", json={"x": 1.0, "y": 1.0})  # a preview: not kept
        viewer = TestClient(app)
        assert viewer.post("/api/login", json={"name": "viewer", "password": PW}).status_code == 200
        assert viewer.get("/api/audit").status_code == 403
        assert viewer.put("/api/zones", json={"zones": []}).status_code == 403  # refused: kept as refused
        c.post("/api/logout")
        admin = TestClient(app)
        admin.post("/api/login", json={"name": "admin", "password": PW})
        got = admin.get("/api/audit").json()
        kinds = [(e["action"], e["what"], e["who"], e["ok"]) for e in reversed(got)]
        assert kinds[:7] == [("login_failed", "password", "admin", False), ("login", "password", "admin", True),
                             ("request", "PUT /api/patrol/settings", "admin", True), ("login", "password", "viewer", True),
                             ("request", "GET /api/audit", "viewer", False),  # refused reads are kept too
                             ("request", "PUT /api/zones", "viewer", False), ("logout", "", "admin", True)]
        assert got[-1]["device"] == "Windows Chrome" and got[-1]["ip"]
        body = json.dumps(got)
        assert PW not in body and "wrong one" not in body
        only = admin.get("/api/audit", params={"who": "viewer"}).json()
        assert {e["who"] for e in only} == {"viewer"}
        csv = admin.get("/api/audit/csv")
        assert csv.status_code == 200 and csv.text.startswith("\ufefftime,who,role,ip,device,action,what,detail,ok")
        assert admin.get("/api/audit", params={"from": "2026-12-05", "to": "2026-12-01"}).status_code == 400
    finally:
        ck.close()


def test_a_command_from_the_page_is_kept_as_its_account(tmp_path):
    ck, app = app_of(tmp_path)
    try:
        c = TestClient(app)
        c.post("/api/login", json={"name": "operator", "password": PW})
        with c.websocket_connect("/ws") as ws:
            ws.receive_text()  # hello
            ws.send_text(json.dumps({"t": "keys", "up": False, "down": False, "left": False, "right": False}))
            ws.send_text(json.dumps({"t": "volume", "v": 3}))
            deadline = time.time() + 5
            while time.time() < deadline and not ck.audit.entries(0, time.time() + 1, action="command"):
                time.sleep(0.05)
        got = ck.audit.entries(0, time.time() + 1, action="command")
        assert [(e.what, e.who, e.role) for e in got] == [("volume", "operator", "operator")] and '"v":3' in got[0].detail
    finally:
        ck.close()
