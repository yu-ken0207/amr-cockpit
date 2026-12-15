"""The look model (look.py): reading its weights, resampling, and (when the weights are installed) a frame."""
import json
import struct
from pathlib import Path

import numpy as np
import pytest

from amr_cockpit import look
from amr_cockpit.config import load


def test_safetensors_are_read_without_a_framework(tmp_path):
    a = np.arange(6, dtype=np.float32).reshape(2, 3)
    header = json.dumps({"a": {"dtype": "F32", "shape": [2, 3], "data_offsets": [0, 24]}}).encode()
    (tmp_path / "w.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + a.tobytes())
    assert np.array_equal(look.read_safetensors(tmp_path / "w.safetensors")["a"], a)


def test_bicubic_resampling_keeps_constants_and_the_same_size():
    m = look._cubic_matrix(37, 13)
    assert np.allclose(m.sum(axis=1), 1.0)
    assert np.allclose(look._cubic_matrix(9, 9), np.eye(9), atol=1e-6)


def test_gelu_matches_the_exact_one():
    import math
    x = np.linspace(-4, 4, 81)
    exact = np.array([0.5 * v * (1 + math.erf(v / math.sqrt(2))) for v in x])
    assert np.abs(look._gelu(x) - exact).max() < 1e-6


def test_a_frame_gives_one_unit_vector_per_patch():
    weights = load(None).data_dir / "models" / look.MODEL_FILE  # where --get-look-model puts it
    if not weights.exists():
        pytest.skip("optional: amr-cockpit --get-look-model")
    pytest.importorskip("cv2")
    import cv2
    ok, jpg = cv2.imencode(".jpg", np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8))
    f = look.LookModel(weights).features(jpg.tobytes())
    assert f.shape == (13, 24, 384) and np.allclose(np.linalg.norm(f, axis=-1), 1.0, atol=1e-4)
