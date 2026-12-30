"""The assistant's small moves and measurements (fine.py) on the mock robot: how far off each ends."""
import json
import math
import time
from types import SimpleNamespace

import pytest

from amr_cockpit import protocol as P
from amr_cockpit import sighting
from amr_cockpit.adapters.base import Intrinsics
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.adapters.mock_world import Person
from amr_cockpit.config import Config
from amr_cockpit.geometry import wrap
from amr_cockpit.server import Cockpit

NO = lambda: False  # noqa: E731


def until(f, s=15.0):
    end = time.monotonic() + s
    while not f() and time.monotonic() < end:
        time.sleep(0.05)
    return f()


class Eye:
    """A vision model that finds the "bin", which stands where the mock has a person: its box from the true bearing."""

    def __init__(self, ck):
        self.ck, self.at, self.asked = ck, None, 0

    def ask(self, job, system, question, images=()):
        self.asked += 1
        if "Find:" not in question:
            return '{"seen": true, "answer": "yes", "sure": true}'
        cam = next(c for c in self.ck.robot.cameras if c.id == "front")
        x, y, yaw = self.ck.robot.get("pose")[1]
        cx, cy = x + cam.x * math.cos(yaw), y + cam.x * math.sin(yaw)
        b, half = wrap(math.atan2(self.at.y - cy, self.at.x - cx) - yaw), 0.18 / max(math.dist((cx, cy), (self.at.x, self.at.y)), 0.3)
        info = self.ck.robot.camera_info("front")
        half_fov = math.atan(info.width / 2 / info.K[0]) if info else 0.7
        if abs(b) > half_fov:
            return '{"found": false}'
        px = lambda a: 500 - 500 * math.tan(max(-half_fov, min(half_fov, a))) / math.tan(half_fov)  # noqa: E731
        return json.dumps({"found": True, "box_2d": [300, px(b + half), 800, px(b - half)]})


@pytest.fixture
def ck(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    assert until(lambda: ck.map is not None and ck.places and ck.robot.get("scan")[1] is not None)
    ck.people = None
    ck.eye = Eye(ck)
    ck.assistant.models = ck.models = SimpleNamespace(ask=ck.eye.ask, job=lambda name: None, can_look=lambda: True, ready=True, close=lambda: None)
    ck.doer = ck.assistant.do
    ck.teleop.take("p1")
    yield ck
    ck.close()


def stand(ck, x, y, yaw):
    with ck.robot.lock:
        ck.robot.pose[:] = [x, y, yaw]
    assert until(lambda: math.dist(ck.robot.get("pose")[1][:2], (x, y)) < 0.05)
    time.sleep(0.4)


def do(ck, task="t", **kw):
    return ck.doer("p1", P.AssistantStep(**kw), NO, task)


def pose(ck):
    return tuple(ck.robot.get("pose")[1])


def test_it_goes_as_far_as_asked_and_back_again(ck):
    stand(ck, 3.0, 2.2, 0.0)
    a = pose(ck)
    r = do(ck, do="move", meters=0.5)
    b = pose(ck)
    assert r.result == "ok" and abs(b[0] - a[0] - 0.5) < 0.04 and abs(b[1] - a[1]) < 0.03, (r, a, b)
    r = do(ck, do="move", meters=-0.3)
    assert r.result == "ok" and abs(pose(ck)[0] - b[0] + 0.3) < 0.04, r
    assert do(ck, task="another sentence", do="go_back").result == "ok" and math.dist(pose(ck)[:2], b[:2]) < 0.15
    r = do(ck, do="move", meters=5)  # one step is short, and it says so
    assert r.result == "ok" and "one step is" in r.found


def test_something_in_the_way_ends_it_with_how_far_it_got(ck):
    stand(ck, 3.0, 2.2, 0.0)
    ck.robot.people[:] = [Person(3.9, 2.2)]
    time.sleep(0.5)
    gaps = ck.doer._gaps()
    assert 0.4 < gaps["ahead"] < 0.8
    r = do(ck, do="check_way", meters=1.0)
    assert r.result == "ok" and "only" in r.note and do(ck, do="measure").new
    r = do(ck, do="move", meters=1.0)
    assert r.reason == "blocked" and r.new and pose(ck)[0] < 3.7, r


@pytest.mark.parametrize(("saw", "door"), [
    ({"floor": "is crossed", "kind": "door", "what": "door sill", "sure": True}, True),
    ({"floor": "is crossed", "kind": "furniture", "what": "a cart", "sure": True}, False),
    ({"floor": "runs on", "kind": "door", "what": "none", "sure": True}, False),
    ({"floor": "is crossed", "kind": "door", "what": "door sill", "sure": False}, False),
    (None, False)])
def test_a_door_that_shut_the_way_is_told_as_one(ck, monkeypatch, saw, door):
    stand(ck, 3.0, 2.2, 0.0)
    ck.robot.people[:] = [Person(3.9, 2.2)]
    time.sleep(0.5)
    monkeypatch.setattr(ck.assistant.models, "ask", lambda *a: json.dumps(saw) if saw else 1 / 0)
    r = do(ck, do="move", meters=1.0)
    assert r.reason == "blocked" and r.photo
    assert ("closed door" in r.note and "cannot open it" in r.found) == door, r


def test_on_its_own_it_stays_near_where_it_was_sent(ck):
    stand(ck, 3.0, 2.2, 0.0)
    assert do(ck, do="measure").result == "ok"
    stand(ck, 4.6, 2.2, 0.0)
    r = do(ck, do="move", meters=1.0, own=True)
    assert (r.result, r.reason) == ("failed", "too_far") and pose(ck)[0] < 4.7
    assert do(ck, do="move", meters=0.3).result == "ok"  # a person's own plan may


def test_on_its_own_it_goes_up_to_a_far_thing_only_so_far(ck):
    stand(ck, 3.0, 2.2, 0.0)
    far = Person(6.4, 2.2)
    ck.robot.people[:], ck.eye.at = [far], far
    time.sleep(0.5)
    r = do(ck, do="approach", what="the bin", own=True)
    assert r.result == "ok" and "no nearer" in r.note and 1.7 < pose(ck)[0] - 3.0 < 2.1, (r, pose(ck))


def test_it_finds_faces_and_goes_up_to_a_thing_it_sees(ck):
    stand(ck, 3.0, 2.2, 0.0)
    bin_ = Person(4.8, 2.9)
    ck.robot.people[:], ck.eye.at = [bin_], bin_
    time.sleep(0.5)
    r = do(ck, do="locate", what="the bin")
    assert r.result == "ok" and "to the left" in r.found and r.photo, r
    x, y, yaw = pose(ck)
    r = do(ck, do="face", what="the bin")
    x, y, yaw = pose(ck)
    assert r.result == "ok" and abs(wrap(math.atan2(bin_.y - y, bin_.x - x) - yaw)) < math.radians(5), r
    r = do(ck, do="approach", what="the bin", distance=0.5)
    x, y, yaw = pose(ck)
    gap = math.dist((x, y), (bin_.x, bin_.y)) - ck.robot.body.x1
    assert r.result == "ok" and 0.45 < gap < 0.9, (r, gap)
    before = math.atan2(y - bin_.y, x - bin_.x)
    r = do(ck, do="other_side", what="the bin", degrees=90)
    x, y, yaw = pose(ck)
    assert r.result == "ok" and abs(wrap(math.atan2(y - bin_.y, x - bin_.x) - before)) > math.radians(40), r
    assert abs(wrap(math.atan2(bin_.y - y, bin_.x - x) - yaw)) < math.radians(12)


def test_what_is_not_there_is_not_found(ck):
    stand(ck, 3.0, 2.2, math.pi)
    far = Person(4.8, 2.2)
    ck.robot.people[:], ck.eye.at = [far], far
    r = do(ck, do="locate", what="the bin")
    assert (r.result, r.reason) == ("unsure", "not_in_view")
    assert do(ck, do="face", what="the bin").result == "ok"  # behind it: it looks round


def test_a_place_and_the_way_there(ck):
    r = do(ck, do="check_way", place="desk", name="Desk")
    assert r.result == "ok" and "to drive" in r.note
    stand(ck, 3.0, 2.2, 1.0)
    place = next(p for p in ck.places if p.id == "desk")
    assert do(ck, do="turn", place="desk", as_saved=True).result == "ok"
    assert abs(wrap(pose(ck)[2] - place.theta)) < math.radians(5)
    assert do(ck, do="look", question="Anyone?", camera="back").photo  # a camera that sends only while watched


def test_a_wide_lens_is_straightened():
    info = Intrinsics(width=1280, height=720, K=[509.4, 0, 651, 0, 504.4, 383, 0, 0, 1], D=[-0.274, 0.1006, 0.00083, -0.00049, -0.0196])
    r = SimpleNamespace(cameras=[SimpleNamespace(id="front", role="front", x=0, y=0, z=0.2, yaw=0)], camera_info=lambda c: info)
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720)).save(buf, "JPEG")
    x, y = 1.2, 0.0  # a ray 50.2 degrees to the right, through the lens and back
    k1, k2, p1, p2, k3 = info.D
    r2 = x * x
    u = (x * (1 + k1 * r2 + k2 * r2 ** 2 + k3 * r2 ** 3) + p2 * 3 * r2) * 509.4 + 651
    assert abs(math.degrees(sighting.bearing(r, buf.getvalue(), (u, 383, 0, 0), "front")) + 50.2) < 0.5
