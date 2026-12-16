"""Recording manual drives (drives.py): when a drive starts and ends, what is kept, and for how long."""
import time
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from amr_cockpit import drives as D
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

T0 = 1_800_000_000.0


class Teleop:
    def __init__(self):
        self.owner, self.keys, self.keys_at, self.amount, self.estop = None, {}, 0.0, (1.0, 1.0), None
        self.sent, self.scale, self.note = (0.0, 0.0), 1.0, None

    def state(self):
        return NS(max_v=0.2, max_w=0.4, sent=self.sent, scale=self.scale, note=self.note)

    def press(self, now, **keys):
        self.keys, self.keys_at = keys, now


class Robot:
    def __init__(self):
        self.cameras = [NS(id="front"), NS(id="back")]
        self.now = T0
        self.x = 0.0

    def get(self, name):
        if name == "pose":
            return self.now, (self.x, 0.0, 0.0)
        if name == "odom":
            return self.now, {"v": 0.1, "w": 0.0}
        if name in ("front", "back"):
            return self.now, b"jpg-" + str(self.now).encode()  # a new frame each tick
        return 0.0, None


def recorder(tmp_path, names=None):
    robot, tele = Robot(), Teleop()
    masked = []
    rec = D.DriveRecorder(robot, tele, D.DriveStore(tmp_path), names=names or (lambda c: {"me": "Wang"}.get(c, "")),
                          map_id=lambda: "m1", mask=lambda cam, jpg: masked.append(cam) or b"masked")
    return rec, robot, tele, masked


def run(rec, robot, tele, seconds, keys=None, step=0.2):
    for _ in range(int(round(seconds / step))):
        robot.now += step
        if keys:
            tele.press(robot.now, **keys)
            robot.x += 0.02
        rec.tick(robot.now)


def test_a_drive_starts_with_a_key_and_ends_when_control_is_let_go(tmp_path):
    rec, robot, tele, masked = recorder(tmp_path)
    tele.owner = "me"
    run(rec, robot, tele, 1.0)  # control taken, no key yet
    assert rec.live() is None
    tele.amount = (0.5, 1.0)
    run(rec, robot, tele, 3.0, keys={"up": True})
    live = rec.live()
    assert live is not None and live.frames == 12  # two cameras, twice a second, for 3 s
    rec.event("me", "photo", P.ResultMsg(what="photo", ok=True))
    rec.event("someone", "estop")
    rec.event("me", "keys")  # in the samples, not the events
    tele.owner = None
    run(rec, robot, tele, 0.2)
    assert rec.live() is None
    got = rec.store.record(live.id)
    assert got.by == "Wang" and got.map_id == "m1" and got.ended is not None and got.cameras == ["front", "back"]
    assert got.samples[0].keys == "u" and got.samples[0].push == (0.5, 1.0) and got.samples[0].top == (0.2, 0.4)
    assert [(e.kind, e.by, e.driver) for e in got.event_list] == [("photo", "Wang", True), ("estop", "", False)]
    assert got.estops == 1 and got.frames == 12 and abs(got.distance - 0.3) < 0.03
    assert set(masked) == {"front", "back"} and all(rec.store.photo(got.id, f.photo) for f in got.frame_list)
    assert (tmp_path / "drives" / got.id / got.frame_list[0].photo).read_bytes() == b"masked"
    assert rec.store.summaries()[0].id == got.id and rec.store.summaries()[0].size > 0


def test_a_quiet_drive_ends_and_its_quiet_end_is_cut(tmp_path):
    rec, robot, tele, _ = recorder(tmp_path)
    tele.owner = "me"
    run(rec, robot, tele, 2.0, keys={"left": True})
    last_key = robot.now
    run(rec, robot, tele, D.IDLE_S + 1)
    assert rec.live() is None
    got = rec.store.summaries()[0]
    full = rec.store.record(got.id)
    assert abs(got.ended - (last_key + D.TAIL_S)) < 0.3
    assert all(s.t <= got.ended for s in full.samples) and all(f.t <= got.ended for f in full.frame_list)
    on_disk = {p.name for p in (tmp_path / "drives" / got.id).glob("*.jpg")}
    assert on_disk == {f.photo for f in full.frame_list}  # the frames cut off are gone too


def test_held_back_counts_each_time_the_safety_limits_start_to_hold(tmp_path):
    rec, robot, tele, _ = recorder(tmp_path)
    tele.owner = "me"
    run(rec, robot, tele, 0.4, keys={"up": True})
    tele.scale, tele.note = 0.0, NS(code="obstacle")
    run(rec, robot, tele, 0.6, keys={"up": True})
    tele.scale, tele.note = 1.0, None
    run(rec, robot, tele, 0.4, keys={"up": True})
    tele.scale = 0.5
    run(rec, robot, tele, 0.4, keys={"up": True})
    tele.scale, tele.note, tele.estop = 0.0, NS(code="estop_active"), {"by": "x"}
    run(rec, robot, tele, 0.4, keys={"up": True})
    rec.close()
    got = rec.store.record(rec.store.summaries()[0].id)
    assert got.held == 2 and "obstacle" in {s.note for s in got.samples}


def test_another_driver_starts_another_drive(tmp_path):
    rec, robot, tele, _ = recorder(tmp_path, names=lambda c: c)
    tele.owner = "a"
    run(rec, robot, tele, 1.0, keys={"up": True})
    tele.owner = "b"
    run(rec, robot, tele, 1.0, keys={"up": True})
    rec.close()
    assert [s.by for s in rec.store.summaries()] == ["b", "a"]


def test_old_and_too_many_drives_go_but_kept_ones_stay(tmp_path, monkeypatch):
    store = D.DriveStore(tmp_path)
    now = time.time()
    for age_days, size, keep in [(40, 10, False), (40, 10, True), (5, 60, False), (3, 60, False), (1, 60, False)]:
        started = now - age_days * 86400
        store.save(P.DriveRecord(id=store.new_id(started), started=started, ended=started + 60, size=size, keep=keep))
    monkeypatch.setattr(D, "MAX_BYTES", 130)
    store.prune(now)
    left = store.summaries()
    assert [(round((now - s.started) / 86400), s.keep) for s in left] == [(1, False), (3, False), (40, True)]


def test_a_drive_the_server_stopped_in_is_closed_at_its_last_sample(tmp_path):
    store = D.DriveStore(tmp_path)
    store.save(P.DriveRecord(id="20261216-101010", started=T0, samples=[
        P.DriveSample(t=T0 + 5, pose=(0, 0, 0), top=(0.2, 0.4), sent=(0, 0)),
        P.DriveSample(t=T0 + 9, pose=(1, 0, 0), top=(0.2, 0.4), sent=(0, 0))]))
    store.close_unfinished()
    got = store.record("20261216-101010")
    assert got.ended == T0 + 9 and got.distance == 1.0


def test_names_from_the_page_cannot_reach_outside_the_folder(tmp_path):
    store = D.DriveStore(tmp_path)
    assert store.record("../x") is None and store.photo("20261216-101010", "../drive.json") is None
    assert not store.delete("..")


def test_the_page_lists_replays_keeps_and_deletes_drives(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())
    c = TestClient(create_app(ck))
    assert c.post("/api/login", json={"password": "tok"}).status_code == 200
    rec = P.DriveRecord(id="20261216-101010", started=T0, ended=T0 + 30, cameras=["front"], size=3,
                        frame_list=[P.DriveFrame(t=T0 + 1, camera="front", photo="front-1.jpg")])
    ck.drive_store.save(rec)
    ck.drive_store.save_photo(rec.id, "front-1.jpg", b"abc")
    listed = c.get("/api/drives").json()
    assert [d["id"] for d in listed["drives"]] == [rec.id] and listed["keep_days"] == 30 and listed["used"] == 3
    assert c.get(f"/api/drives/{rec.id}").json()["frame_list"][0]["photo"] == "front-1.jpg"
    assert c.get(f"/api/drives/{rec.id}/frames/front-1.jpg").content == b"abc"
    assert c.get("/api/drives/20991231-000000").status_code == 404
    assert c.put(f"/api/drives/{rec.id}/keep", json={"keep": True}).json()["keep"] is True
    assert c.delete(f"/api/drives/{rec.id}").json() == {"ok": True}
    assert c.get("/api/drives").json()["drives"] == []
