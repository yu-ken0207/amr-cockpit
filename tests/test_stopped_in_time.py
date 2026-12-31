"""A stop that comes while a drive is only being asked for (asked.py), an emergency stop over a restart (teleop.py), a
shelf on board, a light that does not answer, and files written whole (files.py)."""
import math
import threading
import time
from http.client import RemoteDisconnected
from types import SimpleNamespace as N

import pytest

from amr_cockpit import commands, connect, files, lights, models, teleop
from amr_cockpit import protocol as P
from amr_cockpit.adapters.base import CommandResult
from amr_cockpit.adapters.ros2 import Ros2Adapter
from amr_cockpit.asked import only_while, wanted
from amr_cockpit.connect import save_robot
from amr_cockpit.route_runner import Finish, RouteRunner
from amr_cockpit.server import create_app
from amr_cockpit.shelf_mover import ShelfMover
from tests.test_modes import cockpit, until
from tests.test_patrol import finish, setup


# ---------- asked for only while wanted ----------
def test_what_is_asked_for_is_wanted_until_somebody_stops_it():
    flags, seen = set(), []
    assert wanted()
    with only_while(lambda: "stop" not in flags):
        assert wanted()
        with only_while(lambda: "pause" not in flags):
            assert wanted()
            flags.add("stop")
            assert not wanted()  # the outer one's stop counts in here too
        other = threading.Thread(target=lambda: seen.append(wanted()))
        other.start(), other.join()
        assert seen == [True]  # somebody else's drive is their own business
    assert wanted()


def test_a_route_or_a_shelf_move_no_longer_wanted_does_not_start_and_leaves_the_one_on_now(fake):
    r = fake(pose=(0.0, 0.0, 0.0))
    route = RouteRunner(r, lambda: [])
    mover = ShelfMover(r, route=route, go=None, carried=None, out=None)
    theirs = route.run_id = 7
    with only_while(lambda: False):
        assert route.start([(0, 0), (3, 0)], Finish(kind="point"), "x").detail == "cancelled"
        assert route.direct(lambda: pytest.fail("sent")).detail == "cancelled"
        assert mover.start(N(id="S01"), None, None, None, True).detail == "cancelled"
    assert route.run_id == theirs and mover.shelf is None


def test_a_stop_while_the_robots_own_command_is_sent_stops_it(fake):
    r, on = fake(pose=(0.0, 0.0, 0.0)), [True]

    def send():
        on.clear()
        return CommandResult(ok=True)
    with only_while(lambda: bool(on)):
        assert RouteRunner(r, lambda: []).direct(send).detail == "cancelled"
    assert r.cancelled == 1


@pytest.mark.parametrize("how", ["pause", "end", "abort"])
def test_a_patrol_stopped_while_its_way_is_planned_does_not_set_off(fake, tmp_path, how):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    planning, go_on, sent = threading.Event(), threading.Event(), []

    def go_stop(stop):
        planning.set()
        go_on.wait(5)
        if not wanted():
            return CommandResult(ok=False, detail="cancelled")
        sent.append(stop.name)
        routes.drive(stop.name)
        return CommandResult(ok=True)
    runner.go_stop = go_stop
    assert runner.start(route).ok and planning.wait(5)
    runner.pause() if how == "pause" else runner.end() if how == "end" else runner.abort("estop_active")
    go_on.set()
    if how == "pause":
        assert until(lambda: runner.live.phase == "paused", 5) and sent == []
        runner.resume()
    run = finish(runner)
    if how == "pause":
        assert run.outcome == "completed" and [s.state for s in run.stops] == ["reached"] * 3  # not skipped for it
    else:
        assert sent == [] and calls == (["home"] if how == "end" else [])


def test_a_guard_stopped_while_its_way_is_planned_does_not_set_off(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        assert ck.teleop.take("me")
        plan, planning, go_on = ck.plan, threading.Event(), threading.Event()

        def slow(*a, **k):
            planning.set()
            go_on.wait(5)
            return plan(*a, **k)
        ck.plan = slow
        run = ck.route.run_id
        far = max(ck.places, key=lambda p: math.hypot(p.x, p.y))
        started = ck.handle("me", P.GuardStartMsg(t="guard_start", where="spot", x=far.x, y=far.y, yaw=0.0))
        assert started.ok, started
        assert planning.wait(10)
        ck.guard.stop()
        go_on.set()
        assert until(lambda: ck.guard.state() is None or ck.guard.state().phase == "going_home", 10)
        assert ck.route.progress is None or ck.route.progress.kind == "home"
        assert ck.route.outcomes.get(run + 1, ("cancelled",))[0] == "cancelled"
    finally:
        ck.close()


# ---------- the emergency stop over a restart ----------
def test_an_emergency_stop_holds_over_a_restart_until_it_is_released(fake, tmp_path):
    kept = tmp_path / "estop.json"
    t = teleop.Teleop(fake(), kept=kept)
    assert t.estop is None and not kept.exists()
    t.emergency_stop("ann")
    again = teleop.Teleop(fake(), kept=kept)
    assert again.estop == t.estop and not again.start_spin(0.5)
    kept.write_text("")  # damaged: there was one all the same
    assert teleop.Teleop(fake(), kept=kept).estop is not None
    again.release_estop()
    assert not kept.exists() and teleop.Teleop(fake(), kept=kept).estop is None


def test_an_emergency_stop_that_cannot_be_written_down_holds_all_the_same(fake, tmp_path):
    (tmp_path / "file").write_text("")
    t = teleop.Teleop(fake(), kept=tmp_path / "file" / "estop.json")
    t.emergency_stop("ann")
    assert t.estop is not None


# ---------- a shelf on board ----------
def test_with_a_shelf_on_board_the_cockpit_neither_turns_nor_steers(fake):
    r = fake(pose=(0.0, 0.0, 0.0))
    t = teleop.Teleop(r)
    r.data["status"]["shelf"] = "S01"
    assert not t.start_spin(0.5) and not t.start_steer(lambda n, o: (0.1, 0.0)) and not t.start_follow([(0, 0), (1, 0)], 0.2)
    r.data["status"]["shelf"] = None
    assert t.start_spin(0.5)


# ---------- lights ----------
def test_a_light_that_does_not_answer_does_not_end_a_patrol(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(lights, "WAIT_S", 0.01)
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A", "B"))
    asked = []

    def dead(which, level):
        asked.append(which)
        raise TimeoutError("no answer")
    runner.set_light = dead
    check = P.PatrolCheck(id="c1", kind="custom", question="ok?", light=True)
    unlit = route.model_copy(update={"options": route.options.model_copy(update={"light": False}),
                                     "stops": [route.stops[0].model_copy(update={"checks": [check]}), route.stops[1]]})
    for one in (route, unlit):
        runner.start(one)
        run = finish(runner)
        assert run.outcome == "completed" and [s.state for s in run.stops] == ["reached"] * 2 and run.docked
    assert len(asked) == 2 * lights.TRIES


def test_a_bug_in_a_patrol_ends_it_on_the_dock(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    runner._photos = lambda *a: 1 / 0
    runner.start(route)
    run = finish(runner)
    assert run.outcome != "completed" and run.reason.code == "route_failed" and calls == ["A", "home"] and run.docked


# ---------- Nav2 taking a goal late ----------
@pytest.mark.parametrize("stop", [False, True])
def test_a_goal_nav2_takes_after_it_was_given_up_or_stopped_is_cancelled(monkeypatch, stop):
    a, cancelled, answer = Ros2Adapter.__new__(Ros2Adapter), [], []
    a.lock, a.goal, a.command, a.remaining, a.manual, a.stops, a.map_frame = threading.Lock(), None, None, None, False, 0, "map"
    done = N(add_done_callback=lambda f: None)
    goal = N(accepted=True, get_result_async=lambda: done, cancel_goal_async=lambda: cancelled.append(1) or done)
    a.nav = N(wait_for_server=lambda timeout_sec: True,
              send_goal_async=lambda g, feedback_callback: N(add_done_callback=answer.append))
    a._NavigateToPose = N(Goal=lambda: N(pose=N(header=N(), pose=N(position=N(), orientation=N()))))
    a.node = N(get_clock=lambda: N(now=lambda: N(to_msg=lambda: None)))
    a.cmd_pub, a._Twist = N(publish=lambda t: None), lambda: N(linear=N(), angular=N())
    accept = lambda: answer[0](N(result=lambda: goal))  # noqa: E731
    if stop:
        threading.Timer(0.2, lambda: (a.cancel(), accept())).start()
        assert a.move_to_pose(1, 1, 0).detail == "cancelled"
    else:
        wait = threading.Event.wait
        monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None: wait(self, 0.05))
        assert not a.move_to_pose(1, 1, 0).ok
        accept()
    assert cancelled == [1] and a.goal is None and a.command is None


# ---------- files ----------
def test_a_file_is_replaced_whole_or_not_at_all_and_stays_as_private_as_it_was(tmp_path, monkeypatch):
    p = tmp_path / "a" / "x.json"
    files.write_text(p, "one")
    p.chmod(0o600)
    files.write_text(p, "two")
    assert p.read_text() == "two" and p.stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr(files.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        files.write_text(p, "three")
    assert p.read_text() == "two" and [f.name for f in p.parent.iterdir()] == ["x.json"]


def test_a_config_file_kept_from_others_stays_so(tmp_path):
    p = tmp_path / "cockpit.toml"
    p.write_text('[auth]\ntoken = "s3cret"\n')
    p.chmod(0o600)
    save_robot(p, "mock", {})
    assert {f.name: f.stat().st_mode & 0o777 for f in tmp_path.iterdir()} == {"cockpit.toml": 0o600, "cockpit.toml.bak": 0o600}


def test_a_damaged_note_to_stay_does_not_keep_the_cockpit_from_starting(tmp_path):
    (tmp_path / "autohome.json").write_text("")
    robot, ck = cockpit(tmp_path)
    ck.close()
    assert ck.autohome.stay_until is None


# ---------- a stop with nothing to see yet ----------
def test_a_stop_with_nothing_to_stop_is_no_failure_and_one_that_failed_is(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        assert ck.teleop.take("me")
        robot.cancel = lambda: CommandResult(ok=False, code=10253)
        assert ck.handle("me", P.CancelMsg(t="cancel")).ok
        get = robot.get
        robot.get = lambda name: (time.time(), {**get("status")[1], "command": "dock_command"}) if name == "status" else get(name)
        assert not ck.handle("me", P.CancelMsg(t="cancel")).ok
    finally:
        ck.close()


def test_a_drive_stopped_while_its_way_is_planned_does_not_set_off_by_the_stop_word_either(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        ck.names["me"] = "Wang"
        ck.assistant.live = N(state="planning", chat="c", steps=[], at=0, phase="", question=None, change="", task="t", hands_off=False)
        asked = []
        handle, ck.handle = ck.handle, lambda me, m: asked.append(m.t) or None
        assert commands.wait_said(ck, "me", "en", "wait") and asked == ["assistant_stop"]
        ck.handle, ck.assistant.live = handle, None
        assert not commands.wait_said(ck, "me", "en", "wait")  # people say it to each other all day
    finally:
        ck.assistant.live = None
        ck.close()


# ---------- models ----------
def test_a_model_that_answers_nonsense_or_breaks_off_leaves_it_to_the_fallback(monkeypatch):
    asked = []

    def once(m, name, *a):
        asked.append(name)
        if name != "small":
            raise {"cut": RemoteDisconnected("gone"), "odd": TypeError("no list")}[name]
        return "{}"
    monkeypatch.setattr(models, "_chat", once)
    for first in ("cut", "odd"):
        assert models.chat(models.Model(url="http://192.0.2.1/v1", model=first, fallback="small"), "s", "u") == "{}"
    assert asked == ["cut", "small", "odd", "small"]


def test_keeping_a_model_loaded_survives_an_address_that_is_none():
    models._keep_loaded(models.Model(url="not an address:11434", model="m"))


def test_a_file_with_keys_is_for_its_user_alone(tmp_path):
    files.write_text(tmp_path / "keys.json", "{}", private=True)
    assert (tmp_path / "keys.json").stat().st_mode & 0o777 == 0o600
    (tmp_path / "keys.json").chmod(0o644)  # as an earlier version left it
    files.write_text(tmp_path / "keys.json", "{}", private=True)
    assert (tmp_path / "keys.json").stat().st_mode & 0o777 == 0o600


# ---------- odds and ends ----------
@pytest.mark.parametrize("line, kept", [('name = "A # 1"  # the first', '  # the first'), ('name = "A # 1"', ""), ("name = 'x'#y", "  #y"), ("name = 3", "")])
def test_a_line_of_the_config_keeps_its_comment_and_only_that(line, kept):
    body = ["[robot]", line]
    connect._set(body, "name", "B")
    assert body[1] == f'name = "B"{kept}'


def test_an_upload_is_not_read_past_its_limit(tmp_path):
    from fastapi.testclient import TestClient
    robot, ck = cockpit(tmp_path)
    try:
        read = []

        def parts():
            for _ in range(40):
                read.append(1)
                yield b"x" * 1_000_000
        assert TestClient(create_app(ck), client=("127.0.0.1", 1)).post("/api/assistant/chats/photo", content=parts()).status_code == 413
    finally:
        ck.close()


def test_a_name_typed_to_be_a_formula_is_only_text_in_the_spreadsheet():
    row = files.csv_bytes(["who", "m"], [['=HYPERLINK("http://192.0.2.1")', -1.5], ["Wang", 2]]).decode("utf-8-sig").splitlines()
    assert row[1].startswith("\"'=HYPERLINK") and row[1].endswith(",-1.5") and row[2] == "Wang,2"
