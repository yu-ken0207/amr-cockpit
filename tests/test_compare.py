"""Comparing runs (patrol-v2.md, step 3): which earlier runs count, what is new, what is gone."""
import math
import time

import numpy as np
from pytest import approx

from amr_cockpit import compare
from amr_cockpit import coverage as cv
from amr_cockpit.protocol import PatrolFrame

BOX = (0, 0, 59, 39)  # 3 m x 2 m of cells
FOV = math.radians(100)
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


def test_the_matching_photo_from_the_reference_run_is_by_the_same_camera_when_one_is_near_enough():
    fov = {"front": math.radians(100), "back": math.radians(100)}
    mine = PatrolFrame(t=1, camera="back", x=0.0, y=0.0, yaw=0.0, photo="mine.jpg")
    front_here = PatrolFrame(t=1, camera="front", x=0.0, y=0.0, yaw=0.0, photo="front.jpg")  # the same spot
    back_near = PatrolFrame(t=2, camera="back", x=0.5, y=0.1, yaw=0.1, photo="back.jpg")  # half a metre off
    back_far = PatrolFrame(t=3, camera="back", x=-1.5, y=0.0, yaw=0.0, photo="far.jpg")  # too far to prefer
    assert compare.best_frame([front_here, back_near], 2.0, 0.0, fov, near_to=mine).photo == "back.jpg"
    assert compare.best_frame([front_here, back_far], 2.0, 0.0, fov, near_to=mine).photo == "front.jpg"


def test_region_is_the_cells_within_reach_of_the_path():
    box, near = compare.region(np.array([[0.0, 0.0], [2.0, 0.0]]), 1.0)
    i0, j0 = box[0], box[1]
    assert near[cv.cell_of(1.0, 0.9)[0] - i0, cv.cell_of(1.0, 0.9)[1] - j0]
    assert not near[cv.cell_of(1.0, 1.3)[0] - i0, cv.cell_of(1.0, 1.3)[1] - j0]


# ---------- looks ----------

def unit(a):
    return a / np.linalg.norm(a, axis=-1, keepdims=True)


def test_a_patch_counts_as_unchanged_when_something_like_it_sits_a_little_over():
    rng = np.random.default_rng(3)
    ref = unit(rng.normal(size=(13, 24, 16)))
    shifted = np.roll(ref, 2, axis=1)  # the robot stood a little to the side
    assert (compare.near_best(shifted, ref)[:, 3:] > 0.99).all()
    assert (compare.near_best(unit(rng.normal(size=(13, 24, 16))), ref) < 0.9).mean() > 0.9


def test_masked_areas_cover_their_patches_and_one_around():
    m = compare.masked_patches([(640, 360, 700, 400)], (1280, 720), (13, 24))
    rows, cols = np.nonzero(m)
    assert rows.min() == 5 and cols.min() == 11 and m.sum() < 30


def look_scene(changed_frames=(0, 1), masked_frames=()):
    """Two runs photographing a wall 2 m ahead from the same poses; this run's frames see a new patch block."""
    rng = np.random.default_rng(5)
    base = unit(rng.normal(size=(13, 24, 16)))
    grid = cv.Grid((-10, -30, 60, 30), {(40, j) for j in range(-30, 30)})
    ref_frames, now_frames, ref_feats, now_feats = [], [], {}, {}
    for k, x in enumerate((0.0, 0.1, 0.2)):
        ref_frames.append(PatrolFrame(t=k, camera="front", x=x, y=0.0, yaw=0.0, photo=f"r{k}.jpg"))
        masked = [(560, 200, 720, 400)] if k in masked_frames else []
        now_frames.append(PatrolFrame(t=k, camera="front", x=x, y=0.0, yaw=0.0, photo=f"n{k}.jpg", masked=masked))
        ref_feats[f"r{k}.jpg"] = base
        f = base.copy()
        if k in changed_frames:
            f[5:8, 10:14] = unit(rng.normal(size=(3, 4, 16)))  # something new in the middle of the view
        now_feats[f"n{k}.jpg"] = f
    return now_frames, now_feats, ref_frames, ref_feats, grid


def test_a_look_change_seen_from_two_poses_is_placed_on_the_map():
    now_frames, now_feats, ref_frames, ref_feats, grid = look_scene()
    found = compare.look_changes(now_frames, now_feats, ref_frames, ref_feats, grid, {"front": FOV},
                                 {"front": (1280, 720)})
    assert len(found) == 1
    c = found[0]
    assert abs(c.x - 2.0) < 0.1 and abs(c.y) < 0.15 and c.frames == 2 and c.photo in ("n0.jpg", "n1.jpg")


def test_one_frame_masked_people_and_changes_found_by_shape_are_not_look_changes():
    for kw in ({"changed_frames": (1,)}, {"masked_frames": (0, 1)}):
        now_frames, now_feats, ref_frames, ref_feats, grid = look_scene(**kw)
        assert compare.look_changes(now_frames, now_feats, ref_frames, ref_feats, grid, {"front": FOV},
                                    {"front": (1280, 720)}) == []
    now_frames, now_feats, ref_frames, ref_feats, grid = look_scene()
    assert compare.look_changes(now_frames, now_feats, ref_frames, ref_feats, grid, {"front": FOV},
                                {"front": (1280, 720)}, skip=[(2.0, 0.0)]) == []


def live_scans():
    """The run's lidar so far over the box: the floor seen free, the wall where it was before."""
    scans = cv.Scans(BOX)
    scans.free[:] = cv.FREE_MIN
    scans.hits[:, 2] = cv.MIN_HITS
    return scans


def seen(scans, cells):
    for i, j in cells:
        scans.hits[i, j] = cv.MIN_HITS


def test_the_fast_layer_offers_a_change_from_the_minimum_size_until_it_is_handed_out():
    live = compare.LiveShape([snap("r1", WALL)], BOX, min_size=0.15, reach=3.0)
    scans = live_scans()
    seen(scans, block(30, 20, 2, 2))  # 10 cm so far: not yet
    assert live.check(scans, 1.5, 1.0) == []
    seen(scans, block(30, 20, 4, 4))  # 20 cm
    found = live.check(scans, 1.5, 1.0)
    assert len(found) == 1 and found[0].kind == "new"
    again = live.check(scans, 1.5, 1.0)  # not handed out (no room this minute): offered again
    assert [(c.x, c.y, c.size) for c in again] == [(c.x, c.y, c.size) for c in found]
    live.hand(found[0])
    assert live.check(scans, 1.5, 1.0) == []  # once out, not again
    assert live.check(scans, 40.0, 40.0) == []  # nowhere near the box


def test_the_fast_layer_looks_within_the_runs_reach_and_leaves_out_what_is_marked_normal():
    box = block(50, 30, 4, 4)  # about 2.6 m from (0.1, 1.0)
    for reach, offered in ((3.0, 1), (2.0, 0)):
        live = compare.LiveShape([snap("r1", WALL)], BOX, min_size=0.15, reach=reach)
        scans = live_scans()
        seen(scans, box)
        assert len(live.check(scans, 0.1, 1.0)) == offered
    live = compare.LiveShape([snap("r1", WALL)], BOX, min_size=0.15, reach=3.0, accepted=box)
    scans = live_scans()
    seen(scans, box)
    assert live.check(scans, 2.6, 1.6) == []  # someone said it belongs there


def test_the_fast_layer_leaves_something_gone_to_the_end_of_the_run():
    pillar = block(10, 30, 4, 4)  # there on the earlier run, seen free now
    live = compare.LiveShape([snap("r1", WALL | pillar)], BOX, min_size=0.15, reach=3.0)
    scans = live_scans()
    scans.free[10:14, 30:34] = 10 * cv.FREE_MIN
    assert live.check(scans, 0.6, 1.6) == []


def test_a_change_straight_ahead_is_boxed_in_the_middle_of_the_photo_and_one_behind_is_not():
    from types import SimpleNamespace as NS

    from amr_cockpit.adapters.base import Intrinsics
    cam = NS(z=0.075, pitch=0.0)
    intr = Intrinsics(width=1280, height=720, K=[500.0, 0, 640.0, 0, 500.0, 360.0, 0, 0, 1], D=[0, 0, 0, 0, 0])
    frame = NS(x=0.0, y=0.0, yaw=0.0)
    x0, y0, x1, y1 = compare.box_in_photo(frame, 2.0, 0.0, 0.4, cam, intr)
    assert abs((x0 + x1) / 2 - 640) < 2  # centred
    assert x1 - x0 == approx(500 * 0.4 / 2 + 2 * compare.BOX_PAD_PX, abs=2)  # 0.4 m at 2 m
    assert y1 > 360  # reaches below the horizon, down to the floor
    left = compare.box_in_photo(frame, 2.0, 0.5, 0.4, cam, intr)
    assert left[2] < x1  # to the left of the robot: further left in the photo
    assert compare.box_in_photo(frame, -2.0, 0.0, 0.4, cam, intr) is None  # behind the camera
    turned = NS(x=0.0, y=0.0, yaw=math.pi / 2)  # looking along +y: the same spot is now to its right, out of view
    assert compare.box_in_photo(turned, 2.0, 0.0, 0.4, cam, intr) is None
