"""Connecting a robot from the page (connect.py): the config file it writes, how it starts again, the search."""
import time
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import adapters, connect
from amr_cockpit import protocol as P
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

EXAMPLE = (Path(__file__).parents[1] / "cockpit.example.toml").read_text(encoding="utf-8")


def test_a_new_file_gets_the_robot_and_nothing_else():
    text = connect.robot_toml("", "kachaka", {"host": "192.0.2.5"}, name="Lab")
    assert tomllib.loads(text) == {"robot": {"adapter": "kachaka", "name": "Lab", "kachaka": {"host": "192.0.2.5"}}}


def test_the_rest_of_the_file_and_its_comments_stay():
    text = connect.robot_toml(EXAMPLE, "kachaka", {"host": "192.0.2.77"})
    old, new = tomllib.loads(EXAMPLE), tomllib.loads(text)
    assert new["robot"]["adapter"] == "kachaka" and new["robot"]["kachaka"]["host"] == "192.0.2.77"
    assert {k: v for k, v in new.items() if k != "robot"} == {k: v for k, v in old.items() if k != "robot"}
    assert "# Requests from these networks need no login" in text  # a comment far from [robot]
    assert "# mock | kachaka | ros2" in text  # the comment on the line that changed


def test_settings_the_page_does_not_know_are_kept():
    text = connect.robot_toml('[robot]\nadapter = "kachaka"\n\n[robot.kachaka]\nhost = "192.0.2.1"\nrest_on_dock = true\n',
                              "kachaka", {"host": "192.0.2.2"})
    assert tomllib.loads(text)["robot"]["kachaka"] == {"host": "192.0.2.2", "rest_on_dock": True}


def test_a_ros2_robot_is_written_with_its_cameras():
    setup = P.RobotSetup(adapter="ros2", ros2=P.Ros2Setup(
        scan="/scan", odom="/odom", body=(-0.6, 0.14, -0.25, 0.25), lidar_fov=180, use_sim_time=True,
        front=P.Ros2Camera(image="/front/image_raw", info="/front/camera_info"), back=P.Ros2Camera(image="/back/image")))
    table = tomllib.loads(connect.robot_toml("", "ros2", connect.options_for(setup)))["robot"]["ros2"]
    assert table["body"] == [-0.6, 0.14, -0.25, 0.25] and table["use_sim_time"] is True
    assert table["cameras"] == [{"id": "front", "role": "front", "image": "/front/image_raw", "info": "/front/camera_info"},
                                {"id": "back", "role": "back", "image": "/back/image"}]


@pytest.mark.parametrize("setup", [
    P.RobotSetup(adapter="kachaka", kachaka_host="  "),
    P.RobotSetup(adapter="ros2"),
    P.RobotSetup(adapter="ros2", ros2=P.Ros2Setup(scan="/scan", odom="/odom", body=(0.3, -0.3, -0.2, 0.2))),
])
def test_what_cannot_drive_a_robot_is_refused(setup):
    with pytest.raises(ValueError):
        connect.options_for(setup)


def test_it_starts_again_from_the_saved_file_with_the_rest_of_its_command_line():
    argv = ["--adapter", "mock", "--port", "9000", "--allow", "172.16.0.0/12", "--host=192.0.2.1"]
    assert connect.restart_argv(argv, Path("/c/cockpit.toml")) == [
        "--port", "9000", "--allow", "172.16.0.0/12", "--config", "/c/cockpit.toml"]
    assert connect.restart_argv(["--config", "old.toml"], Path("new.toml")) == ["--config", "new.toml"]


def test_the_file_is_the_one_given_else_the_users(monkeypatch, tmp_path):
    assert connect.config_path(Path("given.toml")) == Path("given.toml")
    monkeypatch.delenv("AMR_COCKPIT_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert connect.config_path(None) == tmp_path / "amr-cockpit" / "cockpit.toml"
    monkeypatch.setenv("AMR_COCKPIT_CONFIG", "/data/cockpit.toml")
    assert connect.config_path(None) == Path("/data/cockpit.toml")


def test_a_search_lists_each_kachaka_once_and_not_this_machine(monkeypatch):
    monkeypatch.setattr(connect, "local_addresses", lambda: ["192.0.2.10"])
    asked = []

    def probe(hosts, port):
        asked.extend(hosts)
        return ["192.0.2.30", "192.0.2.40"]

    serials = {"192.0.2.30": "KCK-1", "192.0.2.40": None}  # .40 has the port open but is no Kachaka
    found = connect.find_kachakas(probe=probe, serial_of=serials.get)
    assert found == [{"host": "192.0.2.30", "serial": "KCK-1"}]
    assert "192.0.2.10" not in asked and len(asked) == 253


def test_saving_writes_the_file_and_starts_again(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(connect, "restart", started.append)
    cfg = Config(data_dir=tmp_path / "data", token="tok", argv=["--port", "9000"])
    monkeypatch.setenv("AMR_COCKPIT_CONFIG", str(tmp_path / "cockpit.toml"))
    ck = Cockpit(cfg, adapters.create("mock", {}))
    with TestClient(create_app(ck)) as client:
        client.post("/api/login", json={"password": "tok"})
        info = client.get("/api/setup").json()
        assert info["configured"] is False and info["config_path"] == str(tmp_path / "cockpit.toml")
        assert client.post("/api/setup/save", json={"adapter": "kachaka"}).status_code == 422  # no address
        r = client.post("/api/setup/save", json={"adapter": "kachaka", "kachaka_host": "192.0.2.5", "name": "Lab"})
        assert r.status_code == 200 and r.json()["restarting"] is True
        for _ in range(50):
            if started:
                break
            time.sleep(0.1)
    assert started == [["--port", "9000", "--config", str(tmp_path / "cockpit.toml")]]
    saved = tomllib.loads((tmp_path / "cockpit.toml").read_text(encoding="utf-8"))
    assert saved["robot"] == {"adapter": "kachaka", "name": "Lab", "kachaka": {"host": "192.0.2.5"}}


def test_a_phone_gets_the_outward_address_and_tailscale_not_a_direct_link(monkeypatch):
    nics = {"lo": "127.0.0.1", "enp1": "198.51.100.1", "wlan0": "192.0.2.44", "tailscale0": "100.100.1.2",
            "docker0": "172.17.0.1"}
    monkeypatch.setattr(connect.socket, "if_nameindex", lambda: list(enumerate(nics, 1)))
    monkeypatch.setattr(connect, "_interface_address", nics.get)
    monkeypatch.setattr(connect, "outward_address", lambda: "192.0.2.44")
    assert connect.phone_addresses() == ["192.0.2.44", "100.100.1.2"]
    monkeypatch.setattr(connect, "outward_address", lambda: None)  # no way out: the private ones it has
    monkeypatch.setitem(nics, "tailscale0", None)
    assert connect.phone_addresses() == ["198.51.100.1", "192.0.2.44"]
