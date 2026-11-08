"""Low-battery return home."""
import time

from amr_cockpit import teleop
from amr_cockpit.autohome import AutoHomeWatch


def low_battery(fake):
    r = fake()
    r.data["status"]["battery"] = 10
    calls = []
    r.return_home = lambda: calls.append(1) or type("R", (), {"ok": True})()
    t = teleop.Teleop(r)
    t.drove_at = time.time() - 120
    return r, t, calls


def test_goes_home_when_low_and_nobody_drives(fake):
    r, t, calls = low_battery(fake)
    w = AutoHomeWatch(r, t, threshold=15, idle_sec=60)
    w.check()
    assert calls == [1] and w.state.state == "sent"


def test_waits_while_someone_drives(fake):
    r, t, calls = low_battery(fake)
    t.drove_at = time.time()
    w = AutoHomeWatch(r, t, threshold=15, idle_sec=60)
    w.check()
    assert calls == [] and w.state.reason == "idle_wait"


def test_waits_the_idle_time_after_a_restart(fake):
    # 2026-11-08 on a real robot: the cockpit sent it home 6 s after a restart, without the idle wait.
    r, _, calls = low_battery(fake)
    w = AutoHomeWatch(r, teleop.Teleop(r), threshold=15, idle_sec=60)
    w.check()
    assert calls == [] and w.state.reason == "idle_wait"


def test_not_during_an_emergency_stop(fake):
    r, t, calls = low_battery(fake)
    t.emergency_stop("viewer")
    AutoHomeWatch(r, t, threshold=15, idle_sec=60).check()
    assert calls == []
