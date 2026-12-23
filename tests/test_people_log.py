"""When and where people are about (people_log.py): counted by the quarter hour, the looking too, no pictures."""
import json
import math
from types import SimpleNamespace

from amr_cockpit.people_log import PeopleLog

T0 = 1_800_000_000 // 900 * 900


class Robot:
    cameras = [SimpleNamespace(id="front", role="front", yaw=0.0)]

    def __init__(self):
        self.now, self.found = T0, []

    def camera_info(self, cam):
        return SimpleNamespace(width=640, K=[320.0, 0.0, 320.0, 0.0, 320.0, 240.0, 0.0, 0.0, 1.0], D=[])

    def get(self, name):
        return self.now, {"detection": self.found, "pose": (2.5, 3.5, math.pi / 2), "front": b"jpg"}[name]


def person(dist, **kw):
    return {"label": "person", "score": 0.9, "dist": dist, "camera": "front", "x": 300, "y": 0, "w": 40, "h": 90, **kw}


def rows(tmp_path):
    return [json.loads(x) for f in (tmp_path / "people").glob("*.jsonl") for x in f.read_text().splitlines()]


def test_people_and_the_looking_are_counted_by_the_quarter_hour(tmp_path):
    r = Robot()
    log = PeopleLog(tmp_path, r, lambda: "m1")
    for i, found in enumerate([[], [person(2.0), person(2.1)], [person(2.0)], [person(20.0), person(1.0, score=0.1),
                                                                             person(1.0, label="shelf")]]):
        r.now, r.found = T0 + i, found
        log.tick(T0 + i)
        log.tick(T0 + i)  # the same detection is not counted twice
    log.tick(T0 + 60)  # the sensors rest: an old detection is not looking
    assert rows(tmp_path) == []
    r.now, r.found = T0 + 900, []
    log.tick(T0 + 900)
    log.close()
    assert rows(tmp_path) == [{"at": T0, "map": "m1", "looked": {"2,3": 4}, "seen": {"2,5": [2, 2]}},
                              {"at": T0 + 900, "map": "m1", "looked": {"2,3": 1}, "seen": {}}]


def test_nothing_without_a_map_and_old_months_go(tmp_path):
    log = PeopleLog(tmp_path, Robot(), lambda: None)
    log.tick(T0)
    log.close()
    assert rows(tmp_path) == []
    d = tmp_path / "people"
    d.mkdir()
    (d / "2020-01.jsonl").write_text("{}\n")
    log.prune(T0)
    assert not (d / "2020-01.jsonl").exists()
