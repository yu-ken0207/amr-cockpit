"""tools/update_live.py: moving a running cockpit's clone forward, and back when the cockpit does not come up.

A real git clone in a temporary folder; the service, the robot and the page build are stood in for.
"""
import importlib.util
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("update_live", Path(__file__).parents[1] / "tools" / "update_live.py")
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(folder: Path, files: dict[str, str], msg: str) -> str:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", msg)
    return git(folder, "rev-parse", "HEAD")


class FakeLive(U.Live):
    def __init__(self, folder: Path, **kw):
        self.said = []
        super().__init__(folder, "amr-cockpit.service", "ws://127.0.0.1:8960/ws", "cockpit.toml", log=self.said.append)
        self.restarts, self.installs, self.built = 0, 0, []
        self.busy_answers = list(kw.get("busy", [[]]))
        self.output = kw.get("output", "")
        self.folder_of_service = kw.get("runs_from", folder)

    def runs_from(self):
        return self.folder_of_service

    def restart(self):
        self.restarts += 1

    def active(self):
        return True

    def answers(self):
        return True

    def log_mark(self):
        return ("fake",)

    def log_since(self, mark):
        return self.output if self.restarts == 1 else ""

    def busy(self, sentry_rest):
        return self.busy_answers.pop(0) if len(self.busy_answers) > 1 else self.busy_answers[0]

    def build_page(self, commit, into):
        self.built.append(commit)
        into.mkdir(parents=True)
        (into / "index.html").write_text(f"page {commit[:7]}")

    def install_onboard(self):
        self.installs += 1
        return True

    def sleep(self, s):
        pass


@pytest.fixture
def clone(tmp_path):
    folder = tmp_path / "clone"
    folder.mkdir()
    git(folder, "init", "-q")
    old = commit(folder, {".gitignore": "web/dist/\ncockpit.toml\n", "web/app.ts": "1",
                          "amr_cockpit/onboard/agent.py": "1"}, "first")
    (folder / "web" / "dist").mkdir()
    (folder / "web" / "dist" / "index.html").write_text("page old")
    return folder, old


def test_it_moves_the_clone_swaps_the_page_and_restarts_once(clone):
    folder, old = clone
    new = commit(folder, {"web/app.ts": "2"}, "second")
    git(folder, "reset", "-q", "--hard", old)
    live = FakeLive(folder)
    assert U.update(live, new) == 0
    assert git(folder, "rev-parse", "HEAD") == new
    assert (folder / "web" / "dist" / "index.html").read_text() == f"page {new[:7]}"
    assert live.built == [new] and live.restarts == 1 and live.installs == 0
    assert not (folder / "web" / "dist.old").exists() and not (folder / "web" / "dist.new").exists()


def test_a_traceback_after_the_restart_puts_everything_back(clone):
    folder, old = clone
    new = commit(folder, {"web/app.ts": "2"}, "second")
    git(folder, "reset", "-q", "--hard", old)
    live = FakeLive(folder, output="Traceback (most recent call last):\n  ...\n")
    assert U.update(live, new) == 1
    assert git(folder, "rev-parse", "HEAD") == old
    assert (folder / "web" / "dist" / "index.html").read_text() == "page old"
    assert live.restarts == 2
    assert any("going back" in s for s in live.said)


def test_a_page_that_did_not_change_is_not_built(clone):
    folder, old = clone
    new = commit(folder, {"amr_cockpit/server.py": "x"}, "server only")
    git(folder, "reset", "-q", "--hard", old)
    live = FakeLive(folder)
    assert U.update(live, new) == 0
    assert live.built == [] and (folder / "web" / "dist" / "index.html").read_text() == "page old"


def test_a_busy_robot_stops_it_before_anything_is_touched(clone):
    folder, old = clone
    new = commit(folder, {"web/app.ts": "2"}, "second")
    git(folder, "reset", "-q", "--hard", old)
    live = FakeLive(folder, busy=[["sentry"]])
    with pytest.raises(U.Stop, match="busy: sentry"):
        U.update(live, new)
    assert git(folder, "rev-parse", "HEAD") == old and live.restarts == 0


def test_idle_must_be_seen_twice(clone):
    folder, old = clone
    live = FakeLive(folder, busy=[[], ["patrol"], ["patrol"]])
    with pytest.raises(U.Stop, match="patrol"):
        U.wait_idle(live, 0.0, None)


@pytest.mark.parametrize("why", ["changes", "behind", "elsewhere"])
def test_it_refuses_a_clone_it_may_not_move(clone, tmp_path, why):
    folder, old = clone
    new = commit(folder, {"web/app.ts": "2"}, "second")
    kw = {}
    if why == "changes":
        git(folder, "reset", "-q", "--hard", old)
        (folder / "web" / "app.ts").write_text("edited here")
        to, match = new, "changes of its own"
    elif why == "behind":
        to, match = old, "not ahead"
    else:
        git(folder, "reset", "-q", "--hard", old)
        to, match, kw = new, "runs from", {"runs_from": tmp_path / "other"}
    with pytest.raises(U.Stop, match=match):
        U.update(FakeLive(folder, **kw), to)


def test_the_agent_is_installed_again_when_its_code_changed(clone):
    folder, old = clone
    (folder / "cockpit.toml").write_text('[onboard]\ntoken = "t"\n')
    new = commit(folder, {"amr_cockpit/onboard/agent.py": "2"}, "agent")
    git(folder, "reset", "-q", "--hard", old)
    live = FakeLive(folder)
    assert U.update(live, new) == 0
    assert live.installs == 1


def test_a_dry_run_changes_nothing(clone):
    folder, old = clone
    new = commit(folder, {"web/app.ts": "2"}, "second")
    git(folder, "reset", "-q", "--hard", old)
    live = FakeLive(folder)
    assert U.update(live, new, dry_run=True) == 0
    assert git(folder, "rev-parse", "HEAD") == old and live.restarts == 0
    assert any("would swap the page" in s for s in live.said)
