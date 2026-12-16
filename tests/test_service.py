"""Starting at boot (service.py): the unit it writes, and that it never touches one made by hand."""
import sys

import pytest

from amr_cockpit import service


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A config folder of its own, and systemctl/loginctl that only note what they were asked."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("AMR_COCKPIT_TOKEN", raising=False)
    monkeypatch.setenv("AMR_COCKPIT_DATA", str(tmp_path / "data dir"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(service, "supported", lambda: True)
    monkeypatch.setattr(service, "linger_path", lambda: tmp_path / "linger")
    asked = []

    class Done:
        returncode, stderr = 0, ""

    def run(cmd, **_):
        asked.append(cmd)
        if cmd[:2] == ["systemctl", "--user"] and cmd[2] == "enable":  # what systemctl enable makes
            wants = service.unit_path().parent / "default.target.wants"
            wants.mkdir(parents=True, exist_ok=True)
            (wants / service.unit_path().name).touch()
        return Done()
    monkeypatch.setattr(service.subprocess, "run", run)
    return tmp_path, asked


def test_the_service_runs_this_python_with_the_same_options(box, monkeypatch):
    tmp_path, asked = box
    (tmp_path / "mine.toml").write_text("")
    assert service.info().state == "off"
    assert service.install(["--config", "mine.toml", "--port", "8970", "--install-service"]) == 0
    unit = service.unit_path().read_text()
    assert unit.startswith(service.MARK)
    assert f"ExecStart={sys.executable} -m amr_cockpit --config {tmp_path / 'mine.toml'} --port 8970\n" in unit
    assert f"Environment=AMR_COCKPIT_DATA='{tmp_path / 'data dir'}'" in unit and "WatchdogSec=120" in unit
    assert ["systemctl", "--user", "enable", "amr-cockpit"] in asked and ["loginctl", "enable-linger"] in asked
    assert service.info().state == "no_linger"  # loginctl here made nothing
    (tmp_path / "linger").touch()
    assert service.info().state == "on"
    assert service.remove() == 0 and not service.unit_path().exists()
    assert ["systemctl", "--user", "disable", "--now", "amr-cockpit"] in asked


def test_a_unit_made_by_hand_is_left_alone(box, capsys):
    _, asked = box
    service.unit_path().parent.mkdir(parents=True)
    service.unit_path().write_text("[Service]\nExecStart=/somewhere/else\n")
    assert service.install([]) == 1 and service.remove() == 1
    assert service.unit_path().read_text() == "[Service]\nExecStart=/somewhere/else\n" and asked == []
    assert service.info().by_hand


def test_without_systemd_it_says_what_to_do_instead(monkeypatch, capsys):
    monkeypatch.setattr(service, "supported", lambda: False)
    assert service.install([]) == 1 and "restart unless-stopped" in capsys.readouterr().out
    assert service.info().state == "unsupported"
