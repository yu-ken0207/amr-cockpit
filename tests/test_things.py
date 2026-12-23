"""Where things were seen, going back to them and looking everywhere (things.py), on the mock robot."""
import math
import time

from amr_cockpit import things
from amr_cockpit.adapters.mock_world import Person
from amr_cockpit.things import Things
from tests.test_fine import ck, do, pose, stand  # noqa: F401  the fixture


def test_the_latest_spot_of_each_name_is_kept_by_map(tmp_path):
    t = Things(tmp_path)
    t.saw("m", "red bin", 1, 2)
    t.saw("m", "Red bin", 3, 4)
    t.saw("m", "printer", 5, 6)
    assert len(t.all("m")) == 2 and t.find("m", "bin")["x"] == 3 and t.find("other", "bin") is None
    t.saw("m", "blue bin", 0, 0)
    assert t.find("m", "bin") is None and t.find("m", "blue bin")["x"] == 0  # which bin is not guessed


def test_what_it_found_is_remembered_and_gone_back_to(ck):
    stand(ck, 3.0, 2.2, 0.0)
    bin_ = Person(4.8, 2.6)
    ck.robot.people[:], ck.eye.at = [bin_], bin_
    assert "nothing" in do(ck, do="recall").found
    time.sleep(0.6)  # a scan with it in
    assert do(ck, do="locate", what="the bin").result == "ok"
    kept = ck.doer.things.all(ck.map_id)[0]
    assert math.dist((kept["x"], kept["y"]), (bin_.x, bin_.y)) < 0.35, kept
    assert "the bin" in do(ck, do="recall", what="the bin").found
    stand(ck, 2.4, 2.2, math.pi)
    r = do(ck, do="goto_thing", what="the bin")
    x, y, yaw = pose(ck)
    assert r.result == "ok" and 0.6 < math.dist((x, y), (bin_.x, bin_.y)) < 1.3, r


def test_it_looks_everywhere_for_a_thing(ck):
    stand(ck, 3.0, 2.2, math.pi)
    bin_ = Person(2.6, 5.2)
    ck.robot.people[:], ck.eye.at = [bin_], bin_
    eye, near = ck.eye.ask, []

    def ask(job, system, question, images=()):  # sees only so far
        far = math.dist(pose(ck)[:2], (bin_.x, bin_.y)) > 2.5
        near.append(not far)
        return '{"found": false}' if far else eye(job, system, question, images)
    ck.assistant.models.ask = ask
    r = do(ck, do="explore", what="the bin")
    assert r.result == "ok" and "found it" in r.found and not near[0], r


def test_what_only_looks_like_it_from_afar_is_not_found(ck, monkeypatch):
    monkeypatch.setattr(things, "STOPS", 1)
    stand(ck, 2.4, 2.2, 0.0)
    strip = Person(4.8, 2.2)
    ck.robot.people[:], ck.eye.at = [strip], strip
    time.sleep(0.6)
    eye = ck.eye.ask
    ck.assistant.models.ask = lambda job, system, question, images=(): eye(job, system, question, images) \
        if math.dist(pose(ck)[:2], (strip.x, strip.y)) > 1.6 else '{"found": false}'
    r = do(ck, do="explore", what="fire extinguisher")
    assert (r.result, r.reason) == ("failed", "not_in_view") and "from afar" in r.found, r
    assert ck.doer.things.find(ck.map_id, "fire extinguisher") is None
