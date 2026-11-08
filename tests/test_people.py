"""The cockpit's own person detector: where people are in a photo, and how it is installed."""
from pathlib import Path

import pytest

from amr_cockpit import people
from amr_cockpit.config import REPO

DATA = Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def detector():
    pytest.importorskip("cv2", reason="optional: pip install 'amr-cockpit[people]'")
    path = people.model_path(REPO / "data")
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
