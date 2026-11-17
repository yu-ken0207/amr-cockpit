"""Setting the twin's run of a route against the real robot's (sim2real.py), on runs made up here."""
import io
import math
import time

import numpy as np
from PIL import Image

from amr_cockpit import protocol as P
from amr_cockpit import sim2real as s2r
from amr_cockpit.patrol import PatrolStore

T0 = 1_794_430_000.0
WALL_Y = 1.0  # a wall along the way, 1 m to the left


def photo(seed: int, patch: bool = False) -> bytes:
    """A frame of 24 x 13 patches, each one colour: the same for the same seed; with `patch`, a block of them in the
    middle another colour."""
    grid = np.random.default_rng(seed).integers(0, 8, (13, 24, 3), dtype=np.uint8) * 32 + 16
    if patch:
        grid[4:9, 8:16] = 255 - grid[4:9, 8:16]
    img = np.repeat(np.repeat(grid, 14, axis=0), 14, axis=1)
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "PNG")  # no JPEG blur between the patches
    return buf.getvalue()


def cells(xs, y):
    return [(int(math.floor(x / 0.05)), int(math.floor(y / 0.05))) for x in xs]


def make(store: PatrolStore, run_id: str, started: float, *, lag: float = 0.0, stop_off: float = 0.0,
         extra: bool = False, patch: bool = False) -> None:
    """A run along y = 0 from x = 0 to 4 with one stop at x = 3. `extra`: its lidar finds a box no other run has;
    `patch`: its photos look different in the middle; `lag`: it reaches the stop that much later; `stop_off`: that
    much farther along."""
    (store.runs_dir / run_id / "photos").mkdir(parents=True)
    path = [(x, 0.0) for x in np.arange(0.0, 4.01, 0.25)]
    points = [P.TrailPoint(t=started + 2 * k, x=x, y=y, yaw=0.0) for k, (x, y) in enumerate(path)]
    at = started + 24 + lag
    points.append(P.TrailPoint(t=at, x=3.0 + stop_off, y=0.0, yaw=0.0))
    frames = []
    for k, (x, y) in enumerate(path[::2]):
        name = f"trail-front-{k + 1:04d}.jpg"
        store.save_photo(run_id, name, photo(k, patch=patch))
        frames.append(P.PatrolFrame(t=started + 4 * k, camera="front", x=x, y=y, yaw=math.pi / 2, photo=name))
    store.save_photo(run_id, "01-stop-front.jpg", photo(99, patch=patch))
    store.save_track(run_id, P.PatrolTrack(points=sorted(points, key=lambda p: p.t), frames=frames))
    hits = cells(np.arange(0.0, 4.0, 0.05), WALL_Y)
    if extra:
        hits += cells(np.arange(1.5, 1.8, 0.05), 0.6)  # a box on the twin's floor only
    free = [(i, j) for i in range(0, 80) for j in range(2, 19)]  # the floor between the way and the wall
    free = [c for c in free if c not in set(hits)]
    store.save_scans(run_id, {"hits": np.array([(i, j, 5) for i, j in hits], dtype=np.int32),
                              "free": np.array([(i, j, 20) for i, j in free], dtype=np.int32)})
    store.save_coverage(run_id, P.PatrolCoverageCells(cell=0.05), {"cell": 0.05, "reach": 1.5,
                                                                   "path": [(x, y, 0.0) for x, y in path]})
    store.save_run(P.PatrolRun(id=run_id, route="office", name="Office", trial=False, trigger="schedule",
                               started=started, ended=started + 40 + lag, outcome="completed", distance=8.0,
                               stops=[P.PatrolRunStop(id="s1", name="Printer", x=3.0, y=0.0, note="", state="reached",
                                                      at=at, photos=["01-stop-front.jpg"])]))


class Model:
    """Look features from the pixels: each patch's colour stands for a random direction of its own."""
    table = np.random.default_rng(7).normal(size=(512, 384))

    def features(self, jpg: bytes) -> np.ndarray:
        img = np.asarray(Image.open(io.BytesIO(jpg)).convert("RGB").resize((336, 182)), dtype=np.int64)
        mean = img.reshape(13, 14, 24, 14, 3).mean(axis=(1, 3))
        code = (np.clip(mean // 32, 0, 7).astype(np.int64) * [64, 8, 1]).sum(axis=-1)
        f = self.table[code]
        return f / np.linalg.norm(f, axis=-1, keepdims=True)


def test_the_twin_set_against_a_real_run_and_the_ruler(tmp_path):
    real, twin = PatrolStore(tmp_path / "real"), PatrolStore(tmp_path / "twin" / "data")
    make(real, "20261112-060004", T0)
    make(real, "20261111-220009", T0 - 30000)
    make(twin, "20261110-113728", T0 - 150000, lag=-5.0, stop_off=0.3, extra=True, patch=True)
    s = s2r.Sim2Real(tmp_path / "cockpit", real, tmp_path / "twin" / "data", look_model=Model())
    assert [r.id for r in s.twin_runs()] == ["20261110-113728"]
    assert s.start(P.Sim2RealRequest(real="20261112-060004", twin="nope", ruler="20261111-220009")) == "runs_missing"
    r = s.start(P.Sim2RealRequest(real="20261112-060004", twin="20261110-113728", ruler="20261111-220009"))
    assert isinstance(r, P.Sim2RealReport) and r.status == "working"
    deadline = time.time() + 60
    while s.busy and time.time() < deadline:
        time.sleep(0.1)
    rep = s.report(r.id)
    assert rep.status == "done", rep.note
    assert rep.lidar.ruler == 0.0 and rep.lidar.twin > 0 and rep.lidar.ratio is None  # real runs alike: no ratio
    assert rep.lidar_cells[0] >= 5 and rep.lidar_cells[1] == 0  # the twin's box, only the twin's
    box = next(p for p in rep.places if p.kind == "lidar_twin")
    assert abs(box.x - 1.65) < 0.2 and abs(box.y - 0.62) < 0.1
    assert rep.look is not None and rep.look.twin > 0.05 and rep.look.ruler == 0.0 and rep.look_pairs == 9
    assert any(p.kind == "look" for p in rep.places)
    stop = rep.stops[0]
    assert stop.arrived_s == [24.0, 19.0, 24.0] and stop.pose_m == [0.3, 0.0] and stop.heading_deg == [0.0, 0.0]
    assert stop.look.twin > 0.05 and stop.look.ruler == 0.0 and stop.photos == ["01-stop-front.jpg"] * 3
    assert len(stop.sharp) == 2 and stop.sharp[1] == 1.0 and rep.duration_s == [40.0, 35.0, 40.0]
    assert len(rep.brightness) == 3


def test_without_the_twin_set_up(tmp_path):
    s = s2r.Sim2Real(tmp_path, PatrolStore(tmp_path), None)
    assert s.twin_runs() == [] and s.start(P.Sim2RealRequest(real="a", twin="b", ruler="c")) == "no_twin"


def test_unlike_is_the_share_of_patches_with_nothing_alike_near_them():
    a = Model().features(photo(1))
    assert s2r.unlike(a, a) == 0.0
    assert 0.05 < s2r.unlike(Model().features(photo(1, patch=True)), a) < 0.5


def _kept(archive_dir, map_id: str, origin_x: float):
    from amr_cockpit.adapters.base import MapData
    from amr_cockpit.maps import MapArchive
    occ = np.zeros((40, 120), np.uint8)
    buf = io.BytesIO()
    Image.fromarray(occ).save(buf, "PNG")
    MapArchive(archive_dir).keep(MapData(map_id=map_id, png=buf.getvalue(), occupancy=occ, resolution=0.05,
                                         origin_x=origin_x, origin_y=-1.0))


def test_runs_on_another_drawing_of_the_map_and_the_twins_are_moved_into_the_real_runs_frame(tmp_path):
    from amr_cockpit.maps import MapArchive, Move
    real, twin = PatrolStore(tmp_path / "real"), PatrolStore(tmp_path / "twin" / "data")
    archive = MapArchive(tmp_path / "real")
    _kept(tmp_path / "real", "office.v1", -1.0)  # the drawing the twin is built from, and the older runs ran on
    _kept(tmp_path / "real", "office", -3.0)  # drawn again
    archive.add_move("office.v1", "office", Move(1.0, 0.0, 0.0), 0.99)  # everything 1 m over
    _kept(tmp_path / "twin" / "data", "ros2-twin", -1.0)  # the twin's map: the grid of office.v1
    make(real, "20261117-060007", T0)
    shifted = s2r.Run.load(real, "20261117-060007").moved(Move(1.0, 0.0, 0.0))  # a run on the new drawing
    real.save_track(shifted.id, shifted.track)
    real.save_scans(shifted.id, shifted.rows)
    real.save_coverage(shifted.id, P.PatrolCoverageCells(cell=0.05),
                       {"cell": 0.05, "reach": 1.5, "path": [(x, y, 0.0) for x, y in shifted.path]})
    real.save_run(shifted.record.model_copy(update={"map_id": "office"}))
    make(real, "20261112-060004", T0 - 30000)  # the ruler, on the old drawing
    real.save_run(real.run("20261112-060004").model_copy(update={"map_id": "office.v1"}))
    make(twin, "20261110-113728", T0 - 150000, extra=True)
    twin.save_run(twin.run("20261110-113728").model_copy(update={"map_id": "ros2-twin"}))
    s = s2r.Sim2Real(tmp_path / "cockpit", real, tmp_path / "twin" / "data", archive=archive)
    r = s.start(P.Sim2RealRequest(real="20261117-060007", twin="20261110-113728", ruler="20261112-060004"))
    deadline = time.time() + 60
    while s.busy and time.time() < deadline:
        time.sleep(0.1)
    rep = s.report(r.id)
    assert rep.status == "done", rep.note
    assert rep.lidar.ruler == 0.0 and rep.lidar_cells[1] == 0  # the ruler's walls where the real run's are
    box = next(p for p in rep.places if p.kind == "lidar_twin")
    assert abs(box.x - 2.65) < 0.2 and abs(box.y - 0.62) < 0.1  # the twin's box, 1 m over with everything else
    assert rep.stops[0].pose_m == [0.0, 0.0]
    real.save_run(real.run("20261112-060004").model_copy(update={"map_id": "elsewhere"}))
    assert s.start(P.Sim2RealRequest(real="20261117-060007", twin="20261110-113728",
                                     ruler="20261112-060004")) == "maps_apart"
