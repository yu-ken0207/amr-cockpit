"""The cockpit's own person detector: where people are in a photo, and how it is installed."""
from pathlib import Path

import numpy as np
import pytest

from amr_cockpit import people
from amr_cockpit.config import load

DATA = Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def detector():
    pytest.importorskip("cv2", reason="optional: pip install 'amr-cockpit[people]'")
    path = people.model_path(load(None).data_dir)  # where --get-people-model puts it
    if not path.is_file():
        pytest.skip("optional: amr-cockpit --get-people-model")
    return people.PeopleDetector(path)


def centre(box):
    x, y, w, h = box
    return x + w / 2, y + h / 2


@pytest.mark.parametrize("photo, expect", [
    ("people-walk.jpg", [(314, 144)]),  # walking towards the robot
    ("people-fallen.jpg", [(330, 227)]),  # lying on the floor: wider than tall
    ("people-desks.jpg", [(239, 114), (418, 112), (485, 89)]),  # two sitting, one standing
    ("people-none.jpg", []),  # a jacket on a coat stand is not a person
])
def test_finds_each_person_where_they_are(detector, photo, expect):
    boxes = sorted(detector((DATA / photo).read_bytes()))
    assert len(boxes) == len(expect)
    for box, (x, y) in zip(boxes, sorted(expect)):  # both left to right
        cx, cy = centre(box)
        assert abs(cx - x) < 20 and abs(cy - y) < 20, (photo, box)
    if photo == "people-fallen.jpg":
        assert boxes[0][2] > 2 * boxes[0][3]


def test_without_the_model_photos_are_masked_with_the_robots_boxes_only(tmp_path):
    detector, how = people.load(tmp_path)
    assert detector is None and how.startswith("robot's detections only")


def test_a_download_that_is_not_the_published_model_is_not_saved(tmp_path, monkeypatch):
    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"not the model"

    monkeypatch.setattr(people.urllib.request, "urlopen", lambda url, timeout: Reply())
    with pytest.raises(RuntimeError):
        people.fetch_model(tmp_path)
    assert not people.model_path(tmp_path).exists()


def test_tiles_find_a_person_too_small_for_the_whole_frame(detector):
    cv2 = pytest.importorskip("cv2")
    walk = cv2.imread(str(DATA / "people-walk.jpg"))
    small = cv2.resize(walk, None, fx=0.3, fy=0.3, interpolation=cv2.INTER_AREA)  # about 60 px tall, far off
    canvas = np.full((720, 1280, 3), 200, np.uint8)
    canvas[300:300 + small.shape[0], 900:900 + small.shape[1]] = small
    jpg = cv2.imencode(".jpg", canvas)[1].tobytes()
    assert detector(jpg) == []  # the whole frame shrinks them below what the model sees
    found = detector(jpg, tiles=True)
    assert len(found) == 1
    cx, cy = centre(found[0])
    assert 900 < cx < 900 + small.shape[1] and 300 < cy < 300 + small.shape[0]


def test_how_fast_masking_goes_is_measured_on_this_machine(detector):
    one, three = detector.rate(True, 1), detector.rate(True, 3)
    assert 0 < one < three and detector.rate(False, 1) > one  # tiles cost more; more threads manage more
    assert detector.rate(True, 3) == three  # measured once
