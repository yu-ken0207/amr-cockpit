"""Patrols: stops in order, photos, skipping what cannot be reached, pausing, ending, and the trial run."""
import io
import math
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from amr_cockpit import compare, coverage, patrol, privacy, recording
from amr_cockpit.adapters.base import Camera, CommandResult
from amr_cockpit.patrol import RUN_KEEP_DAYS, TRAIL_KEEP_DAYS, PatrolRunner, PatrolStore, geometry
from amr_cockpit.protocol import (CompareSettings, Note, PatrolAnnotation, PatrolEventType, PatrolFrame, PatrolLookPlan,
                                  PatrolLookPoint, PatrolRoute, PatrolRun, PatrolStop, PatrolTrack, TrailPoint, KeepOut)


def jpeg(color=(200, 200, 200), size=(160, 120)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


class Routes:
    """Stands in for the route runner: every drive ends after `delay` with the outcome the test chose."""

    def __init__(self, delay=0.05):
        self.lock = threading.Lock()
        self.run_id, self.outcomes, self.delay = 0, {}, delay
        self.plan = {}  # stop name -> ("arrived" | "failed", note) ; default arrived
        self.held = set()  # stop names whose drive never ends by itself
        self.planned = []

    def drive(self, name):
        with self.lock:
            self.run_id += 1
            run = self.run_id
        if name in self.held:
            return run
        outcome = self.plan.get(name, ("arrived", None))
        threading.Timer(self.delay, lambda: self._end(run, outcome)).start()
        return run

    def _end(self, run, outcome):
        with self.lock:
            self.outcomes.setdefault(run, outcome)

    def cancel(self):
        with self.lock:
            self.outcomes.setdefault(self.run_id, ("cancelled", None))

    def wait(self, run, timeout=None):
        deadline = time.time() + (timeout or 0)
        while time.time() < deadline:
            with self.lock:
                if run in self.outcomes:
                    return self.outcomes[run]
            time.sleep(0.01)
        with self.lock:
            return self.outcomes.get(run, ("running", None))


def setup(fake, tmp_path, stops=("A", "B", "C"), battery=80, events=None):
    r = fake(pose=(0.0, 0.0, 0.0))
    r.cameras = (Camera("front", "front", x=0.2, z=0.07),)
    r.data["front"] = jpeg()
    r.data["detection"] = []
    r.data["status"]["battery"] = battery
    store = PatrolStore(tmp_path)
    routes = Routes()
    calls = []

    def go_stop(stop):
        calls.append(stop.name)
        if stop.name == "nowhere":
            return CommandResult(ok=False, detail="no_route")
        routes.drive(stop.name)
        return CommandResult(ok=True)

    def go_home():
        calls.append("home")
        routes.drive("home")
        return CommandResult(ok=True)

    lights = []
    runner = PatrolRunner(r, store, routes, go_stop, go_home, fingerprint=lambda route: "geo",
                          set_light=lambda which, v: lights.append((which, v)) or 0, lights=("front", "back"),
                          battery_floor=15, emit=(lambda **e: events.append(e)) if events is not None else (lambda **e: None))
    route = PatrolRoute(id="r1", name="Night round", map_id="m",
                        stops=[PatrolStop(id=f"s{i}", name=n, x=float(i), y=0.0, dwell=0.0) for i, n in enumerate(stops)])
    store.save_route(route)
    return r, store, routes, runner, route, calls, lights


def finish(runner, timeout=5):
    deadline = time.time() + timeout
    while runner.live is not None and time.time() < deadline:
        time.sleep(0.02)
    assert runner.live is None, "the run did not end"
    return runner.store.run(runner.run.id)


def test_drives_every_stop_takes_photos_goes_home_and_counts_as_the_trial(fake, tmp_path):
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path)
    assert runner.start(route).ok
    run = finish(runner)
    assert calls == ["A", "B", "C", "home"]
    assert run.outcome == "completed" and run.docked and run.trial
    assert [s.state for s in run.stops] == ["reached"] * 3
    assert run.stops[0].photos == ["01-stop-front.jpg"] and store.photo(run.id, "01-stop-front.jpg") is not None
    assert lights == [("front", 255), ("front", 0)]  # on for the run, back as it was; no back camera, no back light
    assert store.route("r1").trial.run == run.id  # a full trial validates the route


def test_the_photo_of_a_shut_way_looks_the_way_it_was_to_go(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A", "C"))
    routes.plan["C"] = ("failed", Note(code="route_stuck"))
    routes.planned = [(-3.0, 0.0), (0.0, 0.0), (0.0, 4.0)]  # a door on its left; it looks along the hall
    looks = []

    def look(x, y, yaw):
        looks.append((x, y, yaw))
        routes.drive("look")
        return CommandResult(ok=True)
    runner.go_look = look
    runner.start(route)
    run = finish(runner)
    assert looks == [(0.0, 0.0, pytest.approx(math.pi / 2))]
    assert run.stops[1].photos == ["02-ahead-front.jpg"]


def test_a_stop_that_cannot_be_reached_is_recorded_and_the_run_goes_on(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A", "nowhere", "C"))
    routes.plan["C"] = ("failed", Note(code="route_blocked", params={"codes": "22002"}))
    runner.start(route)
    run = finish(runner)
    assert calls == ["A", "nowhere", "C", "home"]
    assert [s.state for s in run.stops] == ["reached", "skipped", "skipped"]
    assert run.stops[1].reason.code == "no_route" and run.stops[2].reason.code == "route_blocked"
    assert run.stops[2].photos == ["03-ahead-front.jpg"]  # what was in the way
    assert run.outcome == "incomplete" and run.docked
    assert store.route("r1").trial is None  # not a full trial


def test_a_driver_pauses_it_and_resume_heads_for_the_same_stop(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    routes.held.add("B")
    runner.start(route)
    deadline = time.time() + 3
    while calls[-1:] != ["B"] and time.time() < deadline:
        time.sleep(0.01)
    assert runner.pause("patrol_driver")
    time.sleep(0.2)
    assert runner.live.phase == "paused" and runner.live.paused.code == "patrol_driver"
    routes.held.clear()
    runner.resume()
    run = finish(runner)
    assert calls == ["A", "B", "B", "C", "home"] and run.outcome == "completed"


def test_skip_moves_on_and_end_goes_home(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    routes.held.update({"A", "B"})
    runner.start(route)
    time.sleep(0.2)
    runner.skip()
    deadline = time.time() + 3
    while "B" not in calls and time.time() < deadline:
        time.sleep(0.01)
    time.sleep(0.1)
    runner.end()
    run = finish(runner)
    assert calls == ["A", "B", "home"]
    assert run.stops[0].state == "skipped" and run.stops[0].reason.code == "patrol_skipped"
    assert run.outcome == "aborted" and run.reason.code == "patrol_ended" and run.docked


def test_an_emergency_stop_ends_it_where_it_is(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    routes.held.add("A")
    runner.start(route)
    time.sleep(0.2)
    runner.abort("estop_active")
    run = finish(runner)
    assert calls == ["A"]  # no driving home after someone pressed stop
    assert run.outcome == "aborted" and run.reason.code == "estop_active" and not run.docked


def test_low_battery_ends_the_run_and_goes_home(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, battery=12)
    runner.start(route)
    run = finish(runner)
    assert calls == ["home"] and run.outcome == "aborted" and run.reason.code == "battery_low"


def test_only_one_run_at_a_time(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    routes.held.add("A")
    assert runner.start(route).ok
    assert runner.start(route).detail == "patrol_running"
    runner.abort("estop_active")
    finish(runner)


def test_a_run_left_running_by_a_restart_is_closed(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    routes.held.add("A")
    runner.start(route)
    run_id = runner.run.id
    PatrolStore(tmp_path).close_unfinished()  # what a restarted server does
    assert store.run(run_id).outcome == "aborted" and store.run(run_id).reason.code == "server_restart"
    runner.abort("estop_active")
    finish(runner)


def test_trail_photos_go_after_a_month_and_runs_after_a_year(tmp_path):
    store = PatrolStore(tmp_path)
    now, day = time.time(), 86400

    def make(days_ago, outcome="completed"):
        at = now - days_ago * day
        run = PatrolRun(id=store.new_run_id(at=at), route="r", name="R", trial=False, trigger="schedule",
                        started=at, ended=at + 60, outcome=outcome)
        store.save_run(run)
        for name in ("01-stop-front.jpg", "trail-0001.jpg"):
            store.save_photo(run.id, name, jpeg())
        store.save_track(run.id, PatrolTrack(points=[TrailPoint(t=at, x=0, y=0, yaw=0, photo="trail-0001.jpg")]))
        return run.id

    fresh, month, year = make(2), make(TRAIL_KEEP_DAYS + 1), make(RUN_KEEP_DAYS + 1)
    store.prune(now)
    assert store.photo(fresh, "trail-0001.jpg") and not store.run(fresh).trail_cleared
    assert store.photo(month, "trail-0001.jpg") is None and store.photo(month, "01-stop-front.jpg")
    assert store.run(month).trail_cleared and store.track(month).points[0].photo is None
    assert store.run(year) is None
    store.prune(now)  # nothing more to do
    assert store.run(month).trail_cleared


def test_the_trial_is_tied_to_stops_zones_and_places():
    route = PatrolRoute(id="r", name="n", map_id="m", stops=[PatrolStop(id="a", name="A", x=1.0, y=2.0)])
    zone = KeepOut(id="z", x1=0, y1=0, x2=1, y2=1)
    base = geometry(route, [zone], [])
    moved = route.model_copy(update={"stops": [PatrolStop(id="a", name="A", x=1.5, y=2.0)]})
    assert geometry(moved, [zone], []) != base
    assert geometry(route, [zone.model_copy(update={"x2": 2})], []) != base
    renamed = route.model_copy(update={"stops": [PatrolStop(id="a", name="Front door", x=1.0, y=2.0, dwell=9)]})
    assert geometry(renamed, [zone], []) == base  # names, dwell and cameras do not need a new trial


def test_people_are_masked_before_a_photo_is_stored():
    src = Image.new("RGB", (200, 100), (255, 255, 255))
    for x in range(60, 140):
        for y in range(20, 80):
            src.putpixel((x, y), ((x * 37) % 256, (y * 53) % 256, (x * y) % 256))  # a busy pattern
    buf = io.BytesIO()
    src.save(buf, "JPEG", quality=95)
    masked = Image.open(io.BytesIO(privacy.mask(buf.getvalue(), [(60, 20, 80, 60)])))

    def busyness(img):  # how much neighbouring pixels differ inside the box
        a = np.asarray(img.convert("L"), dtype=float)[25:75, 65:135]
        return np.abs(np.diff(a, axis=1)).mean()
    assert busyness(masked) < busyness(src) / 5  # the pattern (a face, say) is gone
    assert masked.getpixel((10, 10))[0] > 240  # outside the box nothing changed
    assert privacy.mask(buf.getvalue(), []) == buf.getvalue()


def busy_jpeg() -> bytes:
    a = np.fromfunction(lambda y, x, c: (x * 37 + y * 53 + c * 91) % 256, (120, 160, 3)).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(a).save(out, "JPEG", quality=95)
    return out.getvalue()


def test_the_cockpits_own_detector_masks_people_the_robot_missed(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A",))
    r.data["front"] = busy_jpeg()  # the robot's detection is empty: it missed the person
    seen = []
    runner.people = lambda jpg: seen.append(jpg) or [(0, 0, 160, 120)]
    runner.start(route)
    run = finish(runner)
    stored = store.photo(run.id, "01-stop-front.jpg").read_bytes()
    assert seen and seen[0] == r.data["front"]  # it looked at the very frame being saved
    plain = np.asarray(Image.open(io.BytesIO(stored)).convert("L"), dtype=float)
    assert np.abs(np.diff(plain, axis=1)).mean() < 10  # mosaic all over

    def broken(jpg):
        raise RuntimeError("model gone")
    runner.people = broken  # a broken detector does not stop the run; the robot's boxes still apply
    runner.start(route)
    assert finish(runner).outcome == "completed"


def test_a_closer_look_stops_drives_up_photographs_and_carries_on(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(patrol, "LOOK_SHOTS", 2)
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A", "B"))
    looked = []

    class Hooks(patrol.PatrolHooks):
        def look_done(self, run, look):
            looked.append(look)

    def go_look(x, y, yaw):
        calls.append(("look", round(x, 2), round(y, 2), round(yaw, 2)))
        routes.drive("look")
        return CommandResult(ok=True)

    runner.hooks, runner.go_look = Hooks(), go_look
    routes.held.add("A")  # still driving to the first stop when the look is asked for
    runner.start(route)
    time.sleep(0.2)
    routes.held.discard("A")
    assert runner.look("person_down", "f1", 5.0, 0.0)  # 5 m ahead: stop 1.5 m short of it, facing it
    assert not runner.look("person_down", "f1", 5.0, 0.0)  # once per event and spot
    run = finish(runner, timeout=10)
    assert calls == ["A", ("look", 3.5, 0.0, 0.0), "A", "B", "home"]
    assert run.outcome == "completed" and [s.state for s in run.stops] == ["reached", "reached"]
    assert [(lk.event, lk.target, lk.outcome) for lk in run.looks] == [("person_down", "f1", "approached")]
    assert run.looks[0].photos == ["look-1-front-1.jpg", "look-1-front-2.jpg"] and looked == run.looks
    assert store.photo(run.id, "look-1-front-1.jpg") is not None


def test_a_closer_look_without_a_position_goes_back_to_where_the_stop_was_photographed(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(patrol, "LOOK_SHOTS", 1)
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A", "B"))

    def go_look(x, y, yaw):
        calls.append(("look", x, y, yaw))
        routes.drive("look")
        return CommandResult(ok=True)

    runner.go_look = go_look
    routes.held.add("B")
    runner.start(route)
    deadline = time.time() + 5
    while "s0" not in runner.shot_from and time.time() < deadline:
        time.sleep(0.02)
    r.data["pose"] = (9.0, 9.0, 1.0)  # driving on to B
    assert runner.look("smoke_fire", "s0")
    routes.held.discard("B")
    run = finish(runner, timeout=10)
    assert ("look", 0.0, 0.0, 0.0) in calls and run.looks[0].outcome == "approached"


def test_agents_hear_each_step_and_get_the_unmasked_frame_only_from_memory(fake, tmp_path, monkeypatch):
    events = []
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path, stops=("A", "B"), events=events)
    r.data["front"] = jpeg((10, 200, 10))
    r.data["detection"] = [{"label": "person", "score": 0.9, "dist": 2.0, "camera": "front",
                            "x": 0, "y": 0, "w": 160, "h": 120}]  # someone fills the frame
    runner.start(route)
    run = finish(runner)
    kinds = [e["event"] for e in events if e["event"] != "finding"]
    assert kinds == ["started", "arrived", "photo", "arrived", "photo", "ended"]
    met = [e["finding"] for e in events if e["event"] == "finding"]
    assert met and met[0].kind == "person" and runner.raw_photo(run.id, met[0].photo) == r.data["front"]
    assert [s.id for s in events[0]["stops"]] == ["s0", "s1"] and events[-1]["outcome"] == "completed"
    photo = next(e for e in events if e["event"] == "photo")
    assert photo["stop"].id == "s0" and photo["photo"] == "01-stop-front.jpg" and photo["purpose"] == "stop"
    assert all(e["run"] == run.id for e in events)
    raw = runner.raw_photo(run.id, "01-stop-front.jpg")
    assert raw == r.data["front"]  # what the camera saw...
    assert store.photo(run.id, "01-stop-front.jpg").read_bytes() != raw  # ...is not what was written
    assert runner.raw_photo("another run", "01-stop-front.jpg") is None
    monkeypatch.setattr(patrol.time, "time", lambda: run.ended + patrol.RAW_KEEP_S + 1)
    assert runner.raw_photo(run.id, "01-stop-front.jpg") is None  # gone a while after the run


def test_an_agents_verdicts_sit_beside_the_run_and_the_latest_one_counts(fake, tmp_path):
    r, store, routes, runner, route, calls, _ = setup(fake, tmp_path)
    runner.start(route)
    run = finish(runner)

    def verdict(target, v, by="vlm", note=""):
        store.annotate(run.id, PatrolAnnotation(target=target, verdict=v, by=by, note=note, kind="stop", at=time.time()))
    verdict("s0", "abnormal", note="a box on the floor")
    verdict("s0", "normal")  # the same agent changed its mind
    verdict("s0", "abnormal", by="person")
    verdict("s1", "normal")
    got = store.run(run.id).annotations
    assert [(a.target, a.verdict, a.by) for a in got] == [("s0", "normal", "vlm"), ("s0", "abnormal", "person"),
                                                          ("s1", "normal", "vlm")]
    assert store.runs_since(run.started)[0].annotations == got  # what the assistant and the period report read
    store.save_run(store.run(run.id))  # rewriting the run keeps its verdicts apart
    assert "annotations" not in (tmp_path / "patrol" / "runs" / run.id / "run.json").read_text()
    assert len(store.runs()[0].annotations) == 3


# ---------- recording everything, coverage and look points (patrol-v2.md, step 2) ----------

def room_walls(half=2.0, step=0.05):
    xs = np.arange(-half, half + 1e-9, step)
    return np.vstack([np.column_stack((xs, np.full(len(xs), -half))), np.column_stack((xs, np.full(len(xs), half))),
                      np.column_stack((np.full(len(xs), -half), xs)), np.column_stack((np.full(len(xs), half), xs))])


def test_a_run_records_both_cameras_works_out_its_coverage_and_the_routes_look_points(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "SCAN_S", 0.0)
    monkeypatch.setattr(coverage, "MIN_HITS", 2)
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path)
    r.cameras = (Camera("front", "front", x=0.2, z=0.07), Camera("back", "back", x=-0.14, z=0.07, yaw=math.pi))
    r.data["back"] = jpeg((90, 90, 90))
    walls = room_walls()
    runner.walls = lambda: walls
    r.data["scan"] = walls  # standing at the origin facing east, the robot's frame is the map's
    assert runner.start(route).ok
    run = finish(runner)
    track = store.track(run.id)
    assert {f.camera for f in track.frames} == {"front", "back"} and all(f.photo for f in track.frames)
    back = next(f for f in track.frames if f.camera == "back")
    assert abs(back.x + 0.14) < 1e-3 and abs(abs(back.yaw) - math.pi) < 1e-3  # where that camera stood and looked
    assert store.photo(run.id, back.photo) is not None
    cov = run.coverage
    assert cov is not None and 0 < cov.covered < cov.target and cov.blind  # front and back, not the side walls
    assert len(store.coverage(run.id)[0].target) == cov.target
    plan = store.route("r1").look
    assert plan is not None and plan.run == run.id and plan.geometry == "geo" and plan.points
    # The fake robot never moves, so every leg passes the same spot: which leg a look point falls on depends on
    # which legs happened to record a pose (under load the first one may record none). It is one of them.
    assert plan.expected > plan.before and all(0 <= p.leg <= len(route.stops) for p in plan.points)
    assert ("back", 255) in lights  # the back camera records the whole run: its light is on too


def test_runs_stop_at_the_look_points_leg_by_leg_and_photograph_every_heading(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(patrol, "SETTLE_S", 0.0)
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path)

    def go_look(x, y, yaw):
        calls.append(f"look {x:g},{y:g}")
        r.data["pose"] = (x, y, yaw)
        routes.drive("look")
        return CommandResult(ok=True)

    runner.go_look = go_look
    plan = PatrolLookPlan(points=[PatrolLookPoint(x=5, y=0, yaws=[1.5], leg=1, gain=20),
                                  PatrolLookPoint(x=1, y=1, yaws=[0.0, 3.0], leg=0, gain=30),
                                  PatrolLookPoint(x=9, y=9, yaws=[0.0], leg=3, gain=10)],
                          run="before", geometry="geo", at=0, before=0.5, expected=0.9)
    assert runner.start(route.model_copy(update={"look": plan})).ok
    run = finish(runner)
    assert calls == ["look 1,1", "look 1,1", "A", "look 5,0", "B", "C", "look 9,9", "home"]
    frames = store.track(run.id).frames
    assert sorted({f.look for f in frames if f.look is not None}) == [0, 1, 2]
    assert run.coverage.looks == 3 and run.coverage.looks_missed == 0
    calls.clear()
    stale = plan.model_copy(update={"geometry": "older"})  # worked out before the route last changed
    assert runner.start(route.model_copy(update={"look": stale})).ok
    finish(runner)
    assert calls == ["A", "B", "C", "home"]


def test_a_look_point_out_of_reach_is_counted_and_the_run_goes_on(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(patrol, "SETTLE_S", 0.0)
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path, stops=("A",))
    runner.go_look = lambda x, y, yaw: CommandResult(ok=False, detail="no_route")
    plan = PatrolLookPlan(points=[PatrolLookPoint(x=5, y=0, yaws=[1.5], leg=0, gain=20)], run="before",
                          geometry="geo", at=0, before=0.5, expected=0.9)
    run = (runner.start(route.model_copy(update={"look": plan})), finish(runner))[1]
    assert run.outcome == "completed" and run.coverage.looks == 0 and run.coverage.looks_missed == 1


def test_trail_frames_go_with_the_trail_photos(tmp_path):
    store = PatrolStore(tmp_path)
    old = time.time() - (TRAIL_KEEP_DAYS + 1) * 86400
    run = PatrolRun(id=store.new_run_id(old), route="r", name="n", trial=False, trigger="manual", started=old,
                    ended=old + 60, outcome="completed")
    store.save_run(run)
    store.save_photo(run.id, "trail-front-0001.jpg", jpeg())
    store.save_track(run.id, PatrolTrack(frames=[
        PatrolFrame(t=old, camera="front", x=0, y=0, yaw=0, photo="trail-front-0001.jpg"),
        PatrolFrame(t=old, camera="front", x=0, y=0, yaw=0, photo="01-stop-front.jpg")]))
    store.prune()
    assert [f.photo for f in store.track(run.id).frames] == [None, "01-stop-front.jpg"]



# ---------- comparing runs (patrol-v2.md, step 3) ----------

class Hooks(patrol.PatrolHooks):
    def __init__(self):
        self.changes = []

    def change(self, run, c, live_run=False):
        self.changes.append(c)


def test_a_run_compares_with_the_earlier_one_and_hands_its_changes_to_agents(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "SCAN_S", 0.0)
    walls = room_walls()  # the robot drives along y = 0 from x = 0 to 2
    box = np.array([[1.0 + a, 0.5 + b] for a in np.linspace(0, 0.25, 6) for b in (0.0, 0.25)]
                   + [[1.0 + a, 0.5 + b] for a in (0.0, 0.25) for b in np.linspace(0, 0.25, 6)])
    events = []
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path, events=events)
    runner.walls = lambda: walls
    hooks = runner.hooks = Hooks()
    world = {"pts": walls}

    def go_stop(stop):  # drive there; the lidar sees the room from where the robot now is
        r.data["pose"] = (stop.x, stop.y, 0.0)
        r.data["scan"] = world["pts"] - np.array([stop.x, stop.y])
        routes.drive(stop.name)
        return CommandResult(ok=True)

    runner.go_stop = go_stop
    r.data["scan"] = walls
    runner.start(route)
    first = finish(runner)
    assert first.compared == 0 and first.changes == [] and store.scans(first.id) is not None
    world["pts"] = np.vstack([walls, box])  # someone put a box down beside the way
    r.data["pose"], r.data["scan"] = (0.0, 0.0, 0.0), world["pts"]
    events.clear()
    runner.start(route)
    second = finish(runner)
    assert second.compared == 1 and len(second.changes) == 1
    c = second.changes[0]
    assert c.kind == "new" and c.in_way and c.judged and abs(c.x - 1.12) < 0.1 and abs(c.y - 0.62) < 0.1
    assert c.photo and c.ref_run == first.id and c.ref_photo
    names = [e["event"] for e in events]
    assert names.index("change") < names.index("ended") and hooks.changes == [c]
    assert set(store.change_cells(second.id)) == {c.id}


def test_changes_only_compare_with_runs_at_the_same_time_of_day(tmp_path):
    store = PatrolStore(tmp_path)
    day = time.mktime((2026, 11, 9, 22, 0, 0, 0, 0, -1))
    for k, at in enumerate((day - 86400, day - 86400 + 8 * 3600)):  # last night at 22:00, this morning at 06:00
        run = PatrolRun(id=store.new_run_id(at), route="r1", name="n", trial=False, trigger="schedule", started=at,
                        ended=at + 60, outcome="completed")
        store.save_run(run)
        store.save_scans(run.id, {"hits": np.array([[0, 0, 5]], dtype=np.int32), "free": np.array([[1, 1, 3]], dtype=np.int32)})
    from amr_cockpit import compare
    refs = [r for r in store.runs() if compare.same_time(r.started, day)]
    assert [time.localtime(r.started).tm_hour for r in refs] == [22]


def test_stop_photos_come_with_that_stops_photo_from_the_last_run_at_this_time(fake, tmp_path):
    events = []
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path, events=events)
    runner.start(route)
    first = finish(runner)
    assert all(e["ref_photo"] is None for e in events if e["event"] == "photo")  # nothing to compare with yet
    events.clear()
    runner.start(route)
    finish(runner)
    photos = [e for e in events if e["event"] == "photo"]
    assert len(photos) == 3 and all(e["ref_run"] == first.id and e["ref_photo"] == e["photo"] for e in photos)


class LiveHooks(Hooks):
    """Something new in the way is looked for while driving, or not."""

    def __init__(self, live=True):
        super().__init__()
        self.live = live

    def events(self, started):
        return [PatrolEventType(id="new_object", live=self.live, reaction="look_closer", builtin=True)]


def a_box_appears(fake, tmp_path, monkeypatch, hooks):
    """A run with the fast layer on, after one without it, and a 25 cm box beside the way that was not there."""
    monkeypatch.setattr(recording, "SCAN_S", 0.0)
    monkeypatch.setattr(compare, "LIVE_EVERY_S", 0.0)
    walls = room_walls()
    box = np.array([[1.0 + a, 0.5 + b] for a in np.linspace(0, 0.25, 6) for b in (0.0, 0.25)]
                   + [[1.0 + a, 0.5 + b] for a in (0.0, 0.25) for b in np.linspace(0, 0.25, 6)])
    events = []
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path, events=events)
    runner.hooks = hooks
    runner.walls = lambda: walls
    world = {"pts": walls}

    def go_stop(stop):
        r.data["pose"] = (stop.x, stop.y, 0.0)
        r.data["scan"] = world["pts"] - np.array([stop.x, stop.y])
        routes.drive(stop.name)
        return CommandResult(ok=True)

    runner.go_stop = go_stop
    r.data["scan"] = walls
    runner.start(route)
    finish(runner)
    runner.compare_settings = lambda: CompareSettings(live=True)
    world["pts"] = np.vstack([walls, box])
    r.data["pose"], r.data["scan"] = (0.0, 0.0, 0.0), world["pts"]
    events.clear()
    runner.start(route)
    return finish(runner), events


def test_with_the_fast_layer_on_a_change_goes_to_agents_while_driving_and_keeps_its_id(fake, tmp_path, monkeypatch):
    run, events = a_box_appears(fake, tmp_path, monkeypatch, LiveHooks())
    live = [e for e in events if e["event"] == "change"]
    assert len(live) == 1 and live[0]["change"].id == "l1" and live[0]["change"].live
    assert [e["event"] for e in events].index("change") < [e["event"] for e in events].index("ended")
    assert [(c.id, c.kind, c.live) for c in run.changes] == [("l1", "new", True)]  # the end found it again: one


def test_the_fast_layer_waits_for_something_new_in_the_way_to_be_looked_for_while_driving(fake, tmp_path, monkeypatch):
    run, events = a_box_appears(fake, tmp_path, monkeypatch, LiveHooks(live=False))
    assert not [e for e in events if e["event"] == "change" and e["change"].live]
    assert [(c.kind, c.live) for c in run.changes] == [("new", False)]  # the end of the run still finds it


def test_changes_the_minute_has_no_room_for_wait_and_the_ones_in_the_way_go_first(fake, tmp_path, monkeypatch):
    """On a real run (2026-11-09) ten wrong changes near the dock filled the minute, and the shelf that came into
    view meanwhile was never handed out: what had no room was dropped. Now it waits for room."""
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path)
    runner.hooks = hooks = LiveHooks()
    grid = (0, 0, 79, 79)  # 4 m by 4 m; the earlier run saw free floor all over
    live = compare.LiveShape([compare.Snapshot("r0", np.zeros((80, 80), bool), np.ones((80, 80), bool))], grid,
                             min_size=0.15, reach=3.0)
    scans = coverage.Scans(grid)
    scans.free[:] = coverage.FREE_MIN
    scans.hits[40:44, 38:42] = coverage.MIN_HITS  # 20 cm on the way ahead (y = 2)
    scans.hits[20:26, 60:66] = coverage.MIN_HITS  # 30 cm, a metre beside it
    rec = SimpleNamespace(scans=scans, path=[(0.5, 2.0, 0.0), (1.5, 2.0, 0.0)], mounts={}, frames=[],
                          lock=threading.Lock())
    runner.way = SimpleNamespace(recorder=rec, path=[(1.5, 2.0), (3.5, 2.0)])
    runner.live_cmp = (live, [], "r0")
    runner.run = PatrolRun(id="run1", route="r1", name="Night round", trial=False, trigger="manual",
                           started=1000.0, outcome="running")
    r.data["pose"] = (1.5, 2.0, 0.0)
    clock = [1000.0]
    monkeypatch.setattr(patrol, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(patrol, "LIVE_PER_MIN", 1)
    runner._live_check()
    assert [(c.id, c.in_way) for c in hooks.changes] == [("l1", True)]  # in the way first, though smaller
    clock[0] += 30
    runner._live_check()
    assert len(hooks.changes) == 1  # no room yet this minute
    clock[0] += 31
    runner._live_check()
    assert [(c.id, c.in_way) for c in hooks.changes] == [("l1", True), ("l2", False)]  # it waited, not dropped
    clock[0] += 61
    runner._live_check()
    assert len(hooks.changes) == 2  # each once


def test_a_stops_checks_are_photographed_asked_and_a_no_is_an_alert(fake, tmp_path):
    from amr_cockpit.protocol import AskAnswer, PatrolCheck, PatrolOptions
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path, stops=("Exit",))
    asked, failed = [], []

    def ask(kind, question, jpg, camera, pose, context, timeout):
        asked.append((kind, question, context["check"]))
        return AskAnswer(answer="no" if "door" in question else "yes", note="it stands open" if "door" in question else "")
    runner.ask = ask
    runner.hooks = SimpleNamespace(events=lambda started: [], finding=lambda *a: None, look_done=lambda *a: None,
                                   change=lambda *a, **k: None, ended=lambda *a: None,
                                   check_failed=lambda run, stop, res: failed.append((stop.id, res.id)))
    stop = route.stops[0].model_copy(update={"checks": [
        PatrolCheck(id="c1", kind="door_closed", question="Is the door shut?"),
        PatrolCheck(id="c2", kind="lights_off", question="Are the lights off?", light=False)]})
    route = route.model_copy(update={"stops": [stop], "options": PatrolOptions(light=False)})
    store.save_route(route)
    assert runner.start(route).ok
    run = finish(runner)
    got = run.stops[0].checks
    assert [(c.id, c.answer, c.ok) for c in got] == [("c1", "no", False), ("c2", "yes", True)]
    assert got[0].photo == "01-check1-front.jpg" and store.photo(run.id, got[0].photo) is not None
    assert asked == [("check", "Is the door shut?", "c1"), ("check", "Are the lights off?", "c2")]
    assert failed == [("s0", "c1")]
    assert ("front", 255) in lights  # the light for the door's photo, not for the lights' one
    assert lights.count(("front", 255)) == 1


def test_without_an_agent_a_check_is_unknown_but_a_person_seen_is_not_nobody(fake, tmp_path):
    from amr_cockpit.protocol import PatrolCheck
    r, store, routes, runner, route, calls, lights = setup(fake, tmp_path, stops=("Office",))
    r.data["detection"] = [{"label": "person", "score": 0.9, "dist": 2.0, "camera": "front", "x": 10, "y": 10, "w": 40, "h": 80}]
    stop = route.stops[0].model_copy(update={"checks": [
        PatrolCheck(id="c1", kind="nobody", question="Is anyone there?", expect="no"),
        PatrolCheck(id="c2", kind="window_closed", question="Is the window shut?")]})
    route = route.model_copy(update={"stops": [stop]})
    assert runner.start(route).ok
    run = finish(runner)
    assert [(c.id, c.answer, c.ok) for c in run.stops[0].checks] == [("c1", None, False), ("c2", None, None)]


def test_a_patrol_whose_robot_stops_answering_mid_way_ends_and_does_not_stay_running(fake, tmp_path, monkeypatch):
    # 2026-11-25 22:02: on the way from the third stop to the fourth one "go to pose" timed out. With the route
    # runner itself (no stand-in): the patrol must end, each stop it could not go to said, and say it is not home.
    from amr_cockpit import route_runner
    from amr_cockpit.route_runner import Finish, RouteRunner
    monkeypatch.setattr(route_runner, "ASK_WAIT_S", 0.01)
    r = fake(pose=(0.0, 0.0, 0.0))
    r.cameras = (Camera("front", "front", x=0.2, z=0.07),)
    r.data.update(front=jpeg(), detection=[])
    answers = {"n": 0}

    def move_to_pose(x, y, yaw):
        answers["n"] += 1
        if answers["n"] > 1:  # the first stop is driven; from then on the robot does not answer
            raise TimeoutError("Deadline Exceeded")
        r.data["pose"] = (x, y, yaw)
        r.data["status"]["command"] = "move_to_pose_command"
        threading.Timer(0.1, lambda: r.data["status"].update(command=None)).start()
        return CommandResult(ok=True)

    def return_home():
        raise TimeoutError("Deadline Exceeded")
    r.move_to_pose, r.return_home = move_to_pose, return_home
    store, routes = PatrolStore(tmp_path), RouteRunner(r, lambda: [])
    here = lambda: r.data["pose"][:2]  # noqa: E731
    runner = PatrolRunner(r, store, routes,
                          lambda stop: routes.start([here(), (stop.x, stop.y)], Finish(kind="point"), stop.name),
                          lambda: routes.start([here(), (0.0, -3.0)], Finish(kind="home"), "home"),
                          fingerprint=lambda route: "geo", battery_floor=15, emit=lambda **e: None)
    route = PatrolRoute(id="r1", name="Night round", map_id="m",
                        stops=[PatrolStop(id=f"s{i}", name=n, x=2.0 * (i + 1), y=0.0, dwell=0.0) for i, n in enumerate("ABC")])
    store.save_route(route)
    assert runner.start(route).ok
    run = finish(runner, timeout=20)
    assert [s.state for s in run.stops] == ["reached", "skipped", "skipped"]
    assert [s.reason.code for s in run.stops[1:]] == ["robot_unreachable"] * 2
    assert run.outcome == "incomplete" and not run.docked and run.reason.code == "home_failed"


def test_nobody_is_asked_about_a_stop_the_robot_did_not_get_to(fake, tmp_path):
    events = []
    _, store, routes, runner, route, _, _ = setup(fake, tmp_path, stops=("A", "B", "C"), events=events)
    route = route.model_copy(update={"stops": [s.model_copy(update={"note": "Is anybody there?"}) for s in route.stops]})
    store.save_route(route)
    routes.plan["B"] = ("failed", Note(code="route_blocked", params={"codes": "22002"}))
    routes.plan["C"] = ("failed", Note(code="goal_after_hours"))
    runner.start(route)
    run = finish(runner)
    assert run.stops[1].photos and not run.stops[2].photos  # nothing is in the way of what is closed after hours
    assert run.outcome == "incomplete"  # for B
    asked = {e["stop"].id: e["stop"].note for e in events if e["event"] == "photo" and e.get("stop")}
    assert asked == {"s0": "Is anybody there?", "s1": ""}
