"""The simulated office in 3D (adapters/office3d.py): drawn where OpenGL is, the flat office where it is not."""
import io
import time

import numpy as np
import pytest
from PIL import Image

from amr_cockpit.adapters import office3d
from amr_cockpit.adapters.mock_world import Person, World, clapping_hands

W, H = 480, 270


@pytest.fixture(scope="module")
def r3d():
    pytest.importorskip("moderngl")
    r = office3d.Renderer()
    if r.error:
        pytest.skip(f"no OpenGL here: {r.error}")
    return r


def pixels(jpg: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(jpg)).convert("RGB")).astype(float)


def test_the_office_files_are_in_the_package():
    for name in ("office.json", "office.npz", "lightmap.jpg", "CREDITS.txt"):
        assert (office3d.FILES / name).exists(), name
    assert "CC0" in (office3d.FILES / "CREDITS.txt").read_text()


def test_a_frame_is_the_camera_s_size_and_shows_the_office(r3d):
    img = pixels(r3d.render(1.0, 4.0, 0.0, 0.09, 0, W, H, 100.0))
    assert img.shape == (H, W, 3)
    assert img[H // 2:].std() > 3  # the floor's wood, not one colour
    assert img.mean() > 60  # lit


def test_someone_ahead_is_drawn_in_their_shirt_where_the_camera_sees_them(r3d):
    shirt = (0.1, 0.2, 0.9)
    img = pixels(r3d.render(1.0, 4.0, 0.0, 0.09, 0, W, H, 100.0, [Person(3.0, 4.0, shirt=shirt)]))
    f, cx, cy = World.intrinsics(W, H, 100.0)
    v = int(cy - f * (1.2 - 0.09) / 2.0)  # 1.2 m up their body, 2 m away: the shirt
    blue = img[v, W // 2]
    assert blue[2] > blue[0] + 40, blue


def test_the_robot_s_light_brightens_what_is_near(r3d):
    dark = pixels(r3d.render(1.0, 4.0, 0.0, 0.09, 0, W, H, 100.0))
    lit = pixels(r3d.render(1.0, 4.0, 0.0, 0.09, 255, W, H, 100.0))
    assert lit[-40:].mean() > dark[-40:].mean() + 5  # the floor just in front


def test_clapping_hands_come_together_in_front_of_them():
    q = Person(3.0, 4.0, clap_hz=1.0)
    apart = clapping_hands(1.0, 4.0, [q], 0.75)  # the second half of each beat: apart
    together = clapping_hands(1.0, 4.0, [q], 0.25)
    assert len(apart) == 2 and len(together) == 1
    assert all(abs(x - 2.77) < 0.01 for x, _, _ in apart + together)  # between them and the camera
    assert sorted(round(y, 2) for _, y, _ in apart) == [3.84, 4.16]
    assert clapping_hands(1.0, 4.0, [Person(3.0, 4.0)], 0.25) == []


def test_without_opengl_the_cameras_draw_the_flat_office(monkeypatch):
    monkeypatch.setattr(office3d, "renderer", lambda: None)
    w = World()
    jpg = w.render(1.0, 4.0, 0.0, 0.09, 0)
    assert jpg == w.render_flat(1.0, 4.0, 0.0, 0.09, 0)


def test_a_frame_that_fails_falls_back_to_the_flat_office(monkeypatch, capsys):
    class Broken:
        def render(self, *a, **k):
            raise RuntimeError("lost the device")
    monkeypatch.setattr(office3d, "renderer", lambda: Broken())
    w = World()
    assert w.render(1.0, 4.0, 0.0, 0.09, 0) == w.render_flat(1.0, 4.0, 0.0, 0.09, 0)
    w.render(1.0, 4.0, 0.0, 0.09, 0)
    assert capsys.readouterr().out.count("lost the device") == 1  # said once


def test_flat_is_asked_for_by_the_environment(monkeypatch):
    monkeypatch.setenv(office3d.FLAT_ENV, "1")
    assert office3d.renderer() is None


def test_it_keeps_up_with_the_cameras(r3d):
    r3d.render(1.0, 4.0, 0.0, 0.09, 0, W, H, 100.0)
    t = time.monotonic()
    for i in range(10):
        r3d.render(1.0 + i * 0.05, 4.0, 0.0, 0.09, 0, W, H, 100.0, [Person(4.0, 4.0)])
    assert (time.monotonic() - t) / 10 < 1 / 16  # two cameras at 8 frames a second
