"""Patrol > Twin sync (twin_sync.py): starting and stopping the twin with the configured commands."""
import time

from fastapi.testclient import TestClient

from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config, load
from amr_cockpit.server import Cockpit, create_app
from amr_cockpit.twin_sync import TwinSync


def test_the_commands_come_from_the_config_their_program_relative_to_it(tmp_path):
    (tmp_path / "c.toml").write_text('[sim2real]\ntwin_up = ["../sim/twin.sh", "sync"]\ntwin_down = ["true"]\n'
                                     'twin_url = "http://127.0.0.1:9999/"\n')
    cfg = load(tmp_path / "c.toml")
    assert cfg.twin_up == [str((tmp_path / "../sim/twin.sh").resolve()), "sync"] and cfg.twin_down == ["true"]
    assert cfg.twin_url == "http://127.0.0.1:9999"


def wait_idle(tw):
    for _ in range(100):
        if tw.busy is None:
            return
        time.sleep(0.02)


def test_a_command_runs_once_at_a_time_and_its_error_is_kept(tmp_path):
    tw = TwinSync("http://127.0.0.1:9", ["sh", "-c", "sleep 0.2; echo up"], ["sh", "-c", "echo broken; exit 3"], tmp_path)
    assert tw.configured and tw.up() and tw.busy == "starting"
    assert not tw.down()  # one at a time
    wait_idle(tw)
    assert tw.failed is None and not tw.running()  # nothing answers on that port
    assert tw.down()
    wait_idle(tw)
    assert "broken" in tw.failed and "up" in (tmp_path / "twin_sync.log").read_text()


def test_without_commands_the_page_is_told_how_to_set_them(tmp_path):
    # a port nothing answers on: the default (8974) may have a twin running on this machine
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok", twin_url="http://127.0.0.1:9")
    ck = Cockpit(cfg, MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    s = c.get("/api/twin/sync").json()
    assert s == {"configured": False, "state": "off", "failed": None}
    r = c.post("/api/twin/sync/up")
    assert r.status_code == 409 and "twin_up" in r.json()["detail"]
    assert c.get("/api/twin/stream/front").status_code == 503  # nothing running to pass through
    assert TestClient(create_app(ck)).get("/api/twin/stream/front").status_code == 401  # only after a login


def test_a_capture_run_is_sent_off_to_be_made_into_a_scene_and_shows_how_far_it_got(tmp_path):
    import json

    from amr_cockpit import protocol as P
    script = tmp_path / "build.sh"
    script.write_text('#!/bin/sh\necho "{\\"state\\": \\"running\\", \\"stage\\": \\"4 refine-first\\", \\"started\\": 1, '
                      '\\"updated\\": $(date +%s)}" > "$1/reconstruct.json"\n')
    script.chmod(0o755)
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok", scene_build=[str(script)])
    ck = Cockpit(cfg, MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    assert c.get("/api/capture").json()["can_build"]
    ck.capture_store.save_run(P.CaptureRun(id="20261116-100000", route="", name="Day", settings=P.CaptureSettings(),
                                           started=0.0, ended=60.0, outcome="completed"))
    assert c.post("/api/capture/runs/nope/build").status_code == 404
    assert c.post("/api/capture/runs/20261116-100000/build").json() == {"ok": True}
    for _ in range(100):
        run = c.get("/api/capture/runs/20261116-100000").json()
        if run.get("build"):
            break
        time.sleep(0.05)
    assert run["build"]["state"] == "running" and run["build"]["stage"] == "4 refine-first"
    assert c.post("/api/capture/runs/20261116-100000/build").status_code == 409  # one at a time
    assert json.loads((tmp_path / "capture" / "runs" / "20261116-100000" / "reconstruct.json").read_text())


def test_without_a_build_command_nothing_is_sent(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    assert not c.get("/api/capture").json()["can_build"]
    assert c.post("/api/capture/runs/x/build").status_code == 409


def test_odd_names_are_not_found(tmp_path):
    client = TestClient(create_app(Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())))
    client.post("/api/login", json={"password": "tok"})
    assert client.get("/api/twin/stream/%E5%89%8D").status_code == 404
    assert client.get("/assets/%00").status_code == 404
    assert client.delete("/api/patrol/routes/%00/baseline").status_code == 404
