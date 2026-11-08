"""A second person detector, run by the cockpit on every patrol photo before it is masked and saved.

The robot's own detector runs a few times a second and may miss the frame being saved, so masking does not rely
on it alone. This one is YOLOX-nano (Apache-2.0, Megvii) run with OpenCV. Both are optional:

    pip install 'amr-cockpit[people]'
    amr-cockpit --get-people-model        (downloads the model into the data folder)

Without them, patrol photos are masked with the robot's detections only, and the server says so at start.
"""
from __future__ import annotations

import hashlib
import sys
import threading
import urllib.request
from pathlib import Path

import numpy as np

MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx"
MODEL_SHA256 = "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d"
MODEL_NAME = "yolox_nano.onnx"
SIZE = 416  # the model's input, square
STRIDES = (8, 16, 32)
SCORE = 0.25  # low on purpose: masking a coat stand costs little, missing a person costs a lot
NMS = 0.45
PERSON = 0  # COCO class


def model_path(data_dir: Path) -> Path:
    return data_dir / "models" / MODEL_NAME


def fetch_model(data_dir: Path) -> Path:
    """Download the model once and check it is the published file."""
    path = model_path(data_dir)
    if path.is_file() and _sha256(path.read_bytes()) == MODEL_SHA256:
        return path
    with urllib.request.urlopen(MODEL_URL, timeout=60) as r:
        blob = r.read()
    if _sha256(blob) != MODEL_SHA256:
        raise RuntimeError(f"{MODEL_URL} is not the expected file (checksum differs); not saved")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(blob)
    tmp.replace(path)
    return path


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class PeopleDetector:
    def __init__(self, path: Path):
        import cv2  # optional dependency

        self.cv2 = cv2
        self.net = cv2.dnn.readNetFromONNX(str(path))
        self.lock = threading.Lock()  # one network, not safe to run from two threads at once
        grids, strides = [], []
        for s in STRIDES:
            n = SIZE // s
            ys, xs = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
            grids.append(np.stack([xs, ys], -1).reshape(-1, 2))
            strides.append(np.full((n * n, 1), s))
        self.grid = np.concatenate(grids).astype(np.float32)
        self.stride = np.concatenate(strides).astype(np.float32)

    def __call__(self, jpg: bytes) -> list[tuple[float, float, float, float]]:
        """People in a JPEG as (x, y, w, h) boxes in its pixels."""
        cv2 = self.cv2
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return []
        h, w = img.shape[:2]
        r = min(SIZE / h, SIZE / w)
        padded = np.full((SIZE, SIZE, 3), 114, np.uint8)  # letterbox as in training: top left, grey fill
        padded[: int(h * r), : int(w * r)] = cv2.resize(img, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
        with self.lock:
            self.net.setInput(padded.transpose(2, 0, 1)[None].astype(np.float32))
            out = self.net.forward()[0]  # (anchors, 85): cx, cy, w, h (grid units), objectness, 80 class scores
        score = out[:, 4] * out[:, 5 + PERSON]
        keep = score >= SCORE
        if not keep.any():
            return []
        out, score = out[keep], score[keep]
        centre = (out[:, :2] + self.grid[keep]) * self.stride[keep] / r
        size = np.exp(out[:, 2:4]) * self.stride[keep] / r
        boxes = np.concatenate([centre - size / 2, size], 1)
        idx = cv2.dnn.NMSBoxes(boxes.tolist(), score.tolist(), SCORE, NMS)
        return [tuple(float(v) for v in boxes[i]) for i in np.array(idx).reshape(-1)]


def load(data_dir: Path) -> tuple[PeopleDetector | None, str]:
    """The detector if it can run here, and a line saying how photos will be masked."""
    path = model_path(data_dir)
    try:
        import cv2  # noqa: F401
    except ImportError:
        return None, "robot's detections only (for a second detector: pip install 'amr-cockpit[people]')"
    if not path.is_file():
        return None, "robot's detections only (for a second detector: amr-cockpit --get-people-model)"
    try:
        return PeopleDetector(path), "robot's detections and YOLOX-nano"
    except Exception as e:  # noqa: BLE001  a broken model file must not keep the server from starting
        print(f"people detector did not load: {e}", file=sys.stderr, flush=True)
        return None, "robot's detections only (the YOLOX-nano model did not load)"
