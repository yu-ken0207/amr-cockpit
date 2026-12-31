"""Reaching the cockpit from outside (tunnel.py, [webrtc] ice_servers)."""
import sys
import time

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import tunnel as tunnel_mod
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config, load
from amr_cockpit.server import Cockpit, create_app

HERE = ("127.0.0.1", 50000)  # how cloudflared's requests reach the cockpit


def fake_cloudflared(tmp_path, lines: str, then: str = "sleep 30") -> str:
    """A program that says what cloudflared says on stderr, and notes how it was started."""
    prog = tmp_path / "cloudflared"
    prog.write_text(f"#!/bin/sh\necho \"$@\" TOKEN=$TUNNEL_TOKEN >> {tmp_path}/asked\nprintf '{lines}' >&2\n{then}\n")
    prog.chmod(0o755)
    return str(prog)


def until(f, s=5.0):
    end = time.monotonic() + s
    while not f() and time.monotonic() < end:
        time.sleep(0.05)
    return f()


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for cloudflared")
def test_a_quick_tunnel_gives_the_address_cloudflared_says_and_ends_with_the_cockpit(tmp_path):
    t = tunnel_mod.Tunnel(8960, program=fake_cloudflared(tmp_path,
        "INF Requesting new quick Tunnel\\nINF |  https://some-words-here.trycloudflare.com   |\\n"), log=lambda _: None)
    t.start()
    assert until(lambda: t.url == "https://some-words-here.trycloudflare.com")
    assert "--url http://127.0.0.1:8960" in (tmp_path / "asked").read_text()
    t.close()
    assert t._proc.poll() is not None


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for cloudflared")
def test_a_named_tunnel_takes_its_token_out_of_sight_and_comes_back_when_it_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(tunnel_mod, "RETRY_S", (0.1,))
    t = tunnel_mod.Tunnel(8960, token="tok", url="https://cockpit.example.com", log=lambda _: None,
                          program=fake_cloudflared(tmp_path, "INF Registered tunnel connection\\n", then="sleep 0.3"))
    t.start()
    assert until(lambda: t.url == "https://cockpit.example.com")
    assert until(lambda: (tmp_path / "asked").read_text().count("run") >= 2)  # stopped, and started again
    assert "tok" not in (tmp_path / "asked").read_text().split("TOKEN=")[0]  # not on the command line
    t.close()


def test_without_cloudflared_it_says_so(tmp_path):
    t = tunnel_mod.Tunnel(8960, program=str(tmp_path / "none"), log=lambda _: None)
    t.start()
    assert t.url is None and t.problem == "no_cloudflared"


def test_whoever_comes_through_a_tunnel_signs_in_though_cloudflared_asks_from_here(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())  # this machine: no sign-in
    app = create_app(ck)
    assert TestClient(app, client=HERE).get("/api/robot").status_code == 200
    far = TestClient(app, client=HERE, headers={"cf-ray": "8a1b2c-TPE", "cf-connecting-ip": "203.0.113.9"})
    assert far.get("/api/robot").status_code == 401
    assert TestClient(app, client=HERE, headers={"cf-ray": "8a1b2c-TPE"}).get("/api/robot").status_code == 401
    with pytest.raises(Exception):
        with far.websocket_connect("/ws") as ws:
            ws.receive_text()


def test_nobody_passes_for_this_machine_by_what_a_request_says_of_itself(tmp_path):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8", "198.51.100.0/24", "8.8.8.0/24"])
    app = create_app(Cockpit(cfg, MockAdapter()))

    def status(client: str, **headers) -> int:
        return TestClient(app, client=(client, 5000), headers={k.replace("_", "-"): v for k, v in headers.items()}).get("/api/robot").status_code
    for said in ("127.0.0.1", "::1", "198.51.100.7", "8.8.8.8"):
        assert status("192.0.2.9", cf_ray="x", cf_connecting_ip=said) == 401  # straight from the network
        assert status("192.0.2.9", x_forwarded_for=said) == 401
        # by another proxy on this machine, which passes on whatever headers it is sent
        assert status("127.0.0.1", cf_ray="x", cf_connecting_ip=said, x_forwarded_for="192.0.2.9") == 401
    for said in ("127.0.0.1", "198.51.100.7"):  # not a public address: Cloudflare says none such
        assert status("127.0.0.1", cf_ray="x", cf_connecting_ip=said) == 401
    assert status("8.8.8.8", cf_ray="x") == 200  # one that needs no sign-in is still itself
    assert status("127.0.0.1", cf_ray="x", cf_connecting_ip="8.8.8.8", x_forwarded_for="8.8.8.8") == 200  # by the tunnel


def test_phone_links_add_the_tunnel_and_the_page_gets_the_ice_servers(tmp_path):
    (tmp_path / "c.toml").write_text('[tunnel]\nenabled = true\n[webrtc]\nice_servers = [{ urls = "stun:stun.example.org:3478" },'
                                     ' { urls = ["turn:turn.example.org:3478"], username = "u", credential = "p" }]\n')
    cfg = load(tmp_path / "c.toml")
    cfg.data_dir, cfg.web_dir = tmp_path, tmp_path / "web"
    ck = Cockpit(cfg, MockAdapter())
    ck.tunnel.url = "https://some-words-here.trycloudflare.com"  # as if cloudflared had said so
    app = create_app(ck)
    links = TestClient(app, client=HERE).post("/api/phone").json()
    assert links["tunnel"] == "up" and links["links"][-1]["outside"]
    assert links["links"][-1]["url"].startswith("https://some-words-here.trycloudflare.com/?phone=")
    with TestClient(app, client=HERE).websocket_connect("/ws") as ws:
        hello = ws.receive_json()
    assert hello["ice_servers"] == [{"urls": ["stun:stun.example.org:3478"], "username": None, "credential": None},
                                    {"urls": ["turn:turn.example.org:3478"], "username": "u", "credential": "p"}]


def test_settings_that_cannot_work_stop_the_start(tmp_path):
    (tmp_path / "a.toml").write_text('[tunnel]\nenabled = true\ntoken = "tok"\n')
    with pytest.raises(ValueError, match="url"):
        load(tmp_path / "a.toml")
    (tmp_path / "b.toml").write_text('[webrtc]\nice_servers = [{ urls = "stun.example.org" }]\n')
    with pytest.raises(ValueError, match="stun:"):
        load(tmp_path / "b.toml")
