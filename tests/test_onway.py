"""On the way between stops: the track, every camera's frames, people, stuck, detours and new things in the corridor."""
import io
import time

import numpy as np
from PIL import Image

from amr_cockpit import onway, recording
from amr_cockpit.adapters.base import Camera, Intrinsics
from amr_cockpit.corridor import MIN_HITS, BaselineStore, Corridor
from amr_cockpit.onway import OnTheWay
from amr_cockpit.protocol import PatrolFinding, PatrolOptions

PATH = np.array([[0.0, 0.0], [10.0, 0.0]])  # the planned route: along y = 0


def box(cx, cy, half=0.1, n=5):
    """Lidar points on a small square (map frame)."""
    s = np.linspace(-half, half, n)
    return np.array([[cx + a, cy + b] for a in s for b in (-half, half)] + [[cx + a, cy + b] for a in (-half, half) for b in s])


def test_records_a_baseline_then_finds_what_is_new_beside_the_route():
    rec = Corridor(walls=np.empty((0, 2)), baseline=None)
    for _ in range(5):
        rec.add(box(3.0, 0.4), PATH, 0.0)  # a cart that is always there
    assert rec.recording and rec.blobs() == []
    run = Corridor(walls=np.empty((0, 2)), baseline=rec.seen)
    for k in range(MIN_HITS):
        scan = np.vstack([box(3.0, 0.4), box(6.0, -0.3), box(8.0, 2.0)])  # cart, a new box, something far off the route
        run.add(scan, PATH, float(k))
    found = run.blobs()
    assert len(found) == 1 and abs(found[0]["x"] - 6.0) < 0.15 and abs(found[0]["y"] + 0.3) < 0.15
    assert 0.15 <= found[0]["size"] <= 0.4


def test_walls_on_the_map_people_and_single_glimpses_do_not_count():
    walls = np.array([[5.0, 0.5 + 0.05 * i] for i in range(5)])
    run = Corridor(walls=walls, baseline=set())
    for k in range(MIN_HITS):
        run.add(np.vstack([box(5.0, 0.55), box(7.0, 0.2)]), PATH, float(k), people=[(7.0, 0.2)])
    run.add(box(2.0, 0.2), PATH, 9.0)  # seen once: someone walking past
    assert run.blobs() == []


def test_a_finding_marked_normal_joins_the_baseline(tmp_path):
    store = BaselineStore(tmp_path)
    assert store.load("r", "m") is None
    store.save("r", "m", {(0, 0)}, "run1")
    assert store.add_around("r", "m", 6.0, -0.3, 0.25)
    run = Corridor(walls=np.empty((0, 2)), baseline=store.load("r", "m"))
    for k in range(MIN_HITS):
        run.add(box(6.0, -0.3), PATH, float(k))
    assert run.blobs() == []
    assert store.load("r", "another map") is None


def jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 90, 90)).save(out, "JPEG")
    return out.getvalue()


class Store:
    def age(self, name):
        return None


class Robot:
    cameras = (Camera("front", "front", x=0.2, z=0.07),)

    def __init__(self):
        self.data = {"pose": (0.0, 0.0, 0.0), "front": jpeg(), "detection": [], "odom": {"v": 0.3, "w": 0.0},
                     "scan": None}
        self.t = {}
        self.store = Store()

    def get(self, name):
        return self.t.get(name, time.time()), self.data.get(name)

    def camera_info(self, cam):
        return Intrinsics(width=64, height=48, K=[50, 0, 32, 0, 50, 24, 0, 0, 1], D=[])


def drive(way, robot, xs):
    for x in xs:
        robot.data["pose"] = (x, 0.0, 0.0)
        way.observe()


def test_the_track_and_every_cameras_frames_with_where_they_were_taken(monkeypatch):
    monkeypatch.setattr(onway, "TRACK_S", 0.0)
    monkeypatch.setattr(recording, "FRAME_S", 0.0)  # in real time: about once a second
    saved = {}
    robot = Robot()
    save = lambda name, jpg, boxes, raw: saved.__setitem__(name, jpg)  # noqa: E731
    rec = recording.Recorder(robot, save, np.empty((0, 2)))
    way = OnTheWay(robot, save, PatrolOptions(), corridor=None, recorder=rec)
    way.leg("", "A", [(0, 0), (10, 0)])
    drive(way, robot, np.arange(0, 3.05, 0.25))
    xs = [round(f.x - 0.2, 2) for f in rec.frames]  # the front camera stands 0.2 m ahead of the robot's centre
    assert xs == [round(x, 2) for x in np.arange(0, 3.05, 0.25)] and len(saved) == len(xs)
    assert all(name.startswith("trail-front-") for name in saved)
    assert len(way.points) == len(xs) and not any(p.photo for p in way.points)
    drive(way, robot, [3.0, 3.02, 3.05])  # nearly standing still: nothing new to see
    assert len(rec.frames) == len(xs)


def test_people_once_per_person_and_place():
    robot = Robot()
    way = OnTheWay(robot, lambda *a: None, PatrolOptions(trail=False), corridor=None)
    way.leg("A", "B", [(0, 0), (10, 0)])
    robot.data["detection"] = [{"label": "person", "score": 0.9, "dist": 2.0, "camera": "front", "x": 27, "y": 5, "w": 10, "h": 30}]
    drive(way, robot, [1.0, 1.1, 1.2])
    people = [f for f in way.findings if f.kind == "person"]
    assert len(people) == 1 and abs(people[0].x - 3.0) < 0.1 and people[0].after == "A" and people[0].before == "B"


def test_stuck_and_detour_once_per_leg(monkeypatch):
    monkeypatch.setattr(onway, "STUCK_S", 0.0)
    robot = Robot()
    way = OnTheWay(robot, lambda *a: None, PatrolOptions(trail=False), corridor=None)
    way.leg("A", "B", [(0, 0), (10, 0)])
    robot.data["odom"] = {"v": 0.0, "w": 0.0}
    drive(way, robot, [2.0, 2.0, 2.0])
    robot.data["odom"] = {"v": 0.3, "w": 0.0}
    robot.data["pose"] = (4.0, 1.5, 0.0)  # 1.5 m off the route
    way.observe()
    way.observe()
    assert sorted(f.kind for f in way.findings) == ["detour", "stuck"]


def test_trying_the_dock_again_is_not_being_stuck(monkeypatch):
    # 2026-12-31: the third try got it onto the dock, and a trolley beside the way was told as standing in it
    monkeypatch.setattr(onway, "STUCK_S", 0.0)
    robot = Robot()
    robot.data["odom"] = {"v": 0.0, "w": 0.0}
    way = OnTheWay(robot, lambda *a: None, PatrolOptions(trail=False), corridor=None)
    way.leg("B", "", [(0, 0), (10, 0)])  # home
    drive(way, robot, [9.6, 9.6])
    assert way.findings == []
    drive(way, robot, [5.0, 5.0])  # on the way there it still is
    assert [f.kind for f in way.findings] == ["stuck"]
    way.leg("A", "B", [(0, 0), (10, 0)])  # and near a stop
    drive(way, robot, [9.6, 9.6])
    assert [f.kind for f in way.findings] == ["stuck", "stuck"]


def test_an_obstacle_is_a_candidate_until_the_next_run_sees_it_too():
    def run(previous):
        robot = Robot()
        way = OnTheWay(robot, lambda *a: None, PatrolOptions(trail=False),
                       corridor=Corridor(walls=np.empty((0, 2)), baseline=set()))
        way.leg("A", "B", [(0, 0), (10, 0)])
        for k in range(MIN_HITS + 1):
            robot.data["scan"] = box(2.0, 0.3)  # base_link = map frame at the origin
            robot.t["scan"] = time.time() + k  # a new scan each time
            way.observe()
        return way.finish(previous)

    first = [f for f in run([]) if f.kind == "obstacle"]
    assert len(first) == 1 and first[0].stage == "candidate"
    again = [f for f in run(first) if f.kind == "obstacle"]
    assert again[0].stage == "finding"
    gone_normal = [f.model_copy(update={"normal": True}) for f in first]
    assert [f.stage for f in run(gone_normal) if f.kind == "obstacle"] == ["candidate"]
    assert isinstance(first[0], PatrolFinding)
