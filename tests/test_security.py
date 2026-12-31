"""The hardening in 0.5.1: a model key that cannot be redirected, a body-size cap, the data folder kept to its user,
the API docs off, and a sweep that no request lets somebody past their role (tools/access_matrix.py's checks)."""
import stat

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import access, files
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.models import Models
from amr_cockpit.server import BODY_MAX, Cockpit, create_app

PW = "correct horse battery"


def test_a_saved_model_key_is_not_carried_to_another_server(tmp_path):
    m = Models(tmp_path, plan=None)
    base = P.AssistantModels()
    m.save(base.model_copy(update={"plan": P.AssistantModel(url="http://192.0.2.1/v1", model="x", api_key="SECRET")}))
    assert m.job("plan").api_key == "SECRET"  # kept
    # the key field comes back empty but key_set is true; the page re-saves with a new URL and no key
    m.save(base.model_copy(update={"plan": P.AssistantModel(url="http://192.0.2.9/v1", model="x", key_set=True)}))
    assert m.job("plan").api_key == ""  # not followed to the server somebody else chose
    # the same URL keeps the key
    m.save(base.model_copy(update={"plan": P.AssistantModel(url="http://192.0.2.1/v1", model="x", api_key="SECRET")}))
    m.save(base.model_copy(update={"plan": P.AssistantModel(url="http://192.0.2.1/v1", model="x", key_set=True)}))
    assert m.job("plan").api_key == "SECRET"


@pytest.fixture
def app(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    for role in ("viewer", "operator", "admin"):
        ck.accounts.add(role, role, PW)
    try:
        yield ck, create_app(ck)
    finally:
        ck.close()


def test_a_body_past_the_cap_is_refused_before_it_is_read(app):
    _, a = app
    c = TestClient(a)
    assert c.post("/api/login", content=b'{"name":"","password":"' + b"x" * (BODY_MAX + 10) + b'"}',
                  headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/api/login", json={"name": "admin", "password": PW}).status_code == 200  # the ordinary one still works


def test_the_big_upload_endpoints_get_a_higher_cap(app):
    _, a = app
    c = TestClient(a)
    assert c.post("/api/login", json={"name": "operator", "password": PW}).status_code == 200
    # 3 MB is over the ordinary cap but under the photo endpoint's: it reaches the endpoint, which says it is no photo
    r = c.post("/api/assistant/chats/photo", content=b"x" * 3_000_000, headers={"content-type": "application/octet-stream"})
    assert r.status_code == 422  # not 413 from the body cap


def test_the_api_docs_are_not_served(app):
    _, a = app
    c = TestClient(a)
    assert c.get("/openapi.json").status_code == 404
    assert c.get("/docs").status_code == 404


def test_the_data_folder_is_kept_to_its_user(tmp_path):
    d = tmp_path / "data"
    files.own_dir(d)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_no_request_lets_a_role_do_more_than_it_may(app):
    ck, a = app
    clients = {"anon": TestClient(a)}
    for role in ("viewer", "operator", "admin"):
        c = TestClient(a)
        assert c.post("/api/login", json={"name": role, "password": PW}).status_code == 200
        clients[role] = c
    rank = {"anon": -1, "viewer": 0, "operator": 1, "admin": 2}
    import re
    checked = 0
    for r in a.routes:
        path = getattr(r, "path", "")
        if not path.startswith(("/api/", "/stream/")):
            continue
        for method in (getattr(r, "methods", None) or set()) - {"HEAD", "OPTIONS"}:
            p = re.sub(r"\{[^}]+\}", "x", path)
            need = access.needed(method, p)
            if need is None:
                continue
            for role, lv in rank.items():
                if lv >= rank[need]:
                    continue
                for v in (p, p + "/", p.replace("/api/", "/API/"), p.replace("/api/", "/api//"), p + "%00"):
                    got = clients[role].request(method, v, content=b"{}" if method in ("POST", "PUT") else None)
                    checked += 1
                    assert got.status_code in {401, 403, 404, 405, 307, 308}, (role, method, v, got.status_code)
    assert checked > 500
