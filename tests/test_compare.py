"""Comparing runs (patrol-v2.md, step 3): which earlier runs count, what is new, what is gone."""
import math
import time

import numpy as np

from amr_cockpit import compare
from amr_cockpit import coverage as cv
from amr_cockpit.protocol import PatrolFrame

BOX = (0, 0, 59, 39)  # 3 m x 2 m of cells
SHAPE = (60, 40)


def snap(run, occ=(), free_all=True):
    """A run that saw the whole box: occupied where given, free elsewhere."""
    o = np.zeros(SHAPE, dtype=bool)
    for i, j in occ:
        o[i, j] = True
    f = ~o if free_all else np.zeros(SHAPE, dtype=bool)
    return compare.Snapshot(run, o, f)


def block(i0, j0, n, m):
    return {(i, j) for i in range(i0, i0 + n) for j in range(j0, j0 + m)}


WALL = {(i, 2) for i in range(60)}
EVERYWHERE = np.ones(SHAPE, dtype=bool)


def test_only_runs_started_near_the_same_clock_time_are_a_reference():
    day = time.mktime((2026, 11, 9, 22, 0, 0, 0, 0, -1))
    assert compare.same_time(day, day - 86400 + 40 * 60)  # 22:40 the night before
    assert not compare.same_time(day, day - 86400 + 8 * 3600)  # 06:00
    late = time.mktime((2026, 11, 9, 23, 50, 0, 0, 0, -1))
    assert compare.same_time(late, late + 86400 + 30 * 60)  # 00:20 the next night: across midnight


def test_something_new_and_something_gone_against_the_reference_runs():
    box = block(30, 20, 5, 5)  # 25 cm, where the earlier runs saw floor
    pillar = block(10, 30, 4, 4)  # 20 cm, there every earlier night
    refs = [snap("r2", WALL | pillar), snap("r1", WALL | pillar)]
    now = snap("now", WALL | box)
    found = compare.changes(now, refs, EVERYWHERE, BOX, min_size=0.15)
    kinds = {c.kind: c for c in found}
    assert set(kinds) == {"new", "gone"} and len(found) == 2
    assert set(kinds["new"].cells) == box and abs(kinds["new"].x - 1.625) < 0.01 and kinds["new"].size == 0.25
    assert set(kinds["gone"].cells) == pillar and kinds["gone"].refs == ["r2", "r1"]  # latest first


def test_a_few_centimetres_of_localisation_and_specks_are_not_changes():
    refs = [snap("r1", WALL)]
    shifted = {(i, 3) for i in range(60)}  # the same wall, 5 cm over
    speck = block(30, 20, 2, 2)  # 10 cm: under the minimum size
    assert compare.changes(snap("now", shifted | speck), refs, EVERYWHERE, BOX, min_size=0.15) == []


def test_places_that_usually_vary_need_a_bigger_change_and_marked_normal_ones_none():
    def flipping(area):  # there one night, gone the next: free in r4, r2, r0 and occupied in r3, r1 (latest first)
        return [snap(f"r{k}", WALL | (area if k % 2 else set())) for k in range(4, -1, -1)]
    chair = block(30, 20, 4, 4)  # 20 cm
    now = snap("now", WALL | chair)
    assert compare.changes(now, flipping(chair), EVERYWHERE, BOX, min_size=0.15) == []  # usually varies: needs 30 cm
    desk_row = block(26, 16, 8, 8)  # 40 cm of chairs that come and go
    found = compare.changes(snap("now", WALL | desk_row), flipping(desk_row), EVERYWHERE, BOX, min_size=0.15)
    assert len(found) == 1 and found[0].varies and found[0].kind == "new"
    calm = [snap(f"r{k}", WALL) for k in range(3)]
    found = compare.changes(now, calm, EVERYWHERE, BOX, min_size=0.15)
    assert len(found) == 1 and not found[0].varies
    assert compare.changes(now, calm, EVERYWHERE, BOX, min_size=0.15, accepted={"new": chair}) == []


def test_unseen_places_and_places_beyond_reach_are_not_compared():
    box = block(30, 20, 5, 5)
    blind_ref = [snap("r1", WALL, free_all=False)]  # the earlier run never saw that floor
    assert compare.changes(snap("now", WALL | box), blind_ref, EVERYWHERE, BOX, min_size=0.15) == []
    far = np.zeros(SHAPE, dtype=bool)
    assert compare.changes(snap("now", WALL | box), [snap("r1", WALL)], far, BOX, min_size=0.15) == []


def test_the_photo_that_shows_a_change_best_and_the_matching_one_from_the_reference_run():
    fov = {"front": math.radians(100)}
    mine = [PatrolFrame(t=1, camera="front", x=0.0, y=0.0, yaw=0.0, photo="a.jpg"),  # 2 m away, head on
            PatrolFrame(t=2, camera="front", x=1.0, y=0.0, yaw=math.pi / 2, photo="b.jpg"),  # looking away
            PatrolFrame(t=3, camera="front", x=1.4, y=0.3, yaw=0.0, photo="c.jpg")]  # closer, at an angle
    best = compare.best_frame(mine, 2.0, 0.0, fov)
    assert best.photo == "c.jpg"
    theirs = [PatrolFrame(t=1, camera="front", x=0.2, y=0.1, yaw=0.0, photo="x.jpg"),
              PatrolFrame(t=2, camera="front", x=1.35, y=0.3, yaw=0.05, photo="y.jpg")]
    assert compare.best_frame(theirs, 2.0, 0.0, fov, near_to=best).photo == "y.jpg"
    assert compare.best_frame(theirs, 9.0, 9.0, fov) is None  # out of light range


def test_region_is_the_cells_within_reach_of_the_path():
    box, near = compare.region(np.array([[0.0, 0.0], [2.0, 0.0]]), 1.0)
    i0, j0 = box[0], box[1]
    assert near[cv.cell_of(1.0, 0.9)[0] - i0, cv.cell_of(1.0, 0.9)[1] - j0]
    assert not near[cv.cell_of(1.0, 1.3)[0] - i0, cv.cell_of(1.0, 1.3)[1] - j0]
