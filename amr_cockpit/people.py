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
import time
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
# Tiles, for photos kept for 3D reconstruction (capture runs): the frame cut into 3 x 2 tiles overlapping by a quarter,
# each looked at like a whole frame, so a person a few dozen pixels tall (seated, half hidden, behind glass, far
# down a corridor) is as big to the model as a near one. On the first office captures (2026-11-10) tiles found
# people the whole frame missed in about half the photos.
TILES, TILE_OVERLAP = (3, 2), 0.25
BENCH_S = 1.0  # how long the masking rate is measured for (once per server, the first time it is asked)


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
        self.path = path
        self.rates: dict[tuple[bool, int], float] = {}  # (tiled, threads) -> photos a second, as measured here

    def __call__(self, jpg: bytes, tiles: bool = False) -> list[tuple[float, float, float, float]]:
        """People in a JPEG as (x, y, w, h) boxes in its pixels: in the whole frame, and with `tiles` in each tile
        too (boxes found twice merged)."""
        cv2 = self.cv2
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return []
        boxes, scores = self._look(img)
        if tiles:
            for x0, y0, part in _tiles(img):
                b, sc = self._look(part)
                boxes += [(x + x0, y + y0, w, h) for x, y, w, h in b]
                scores += sc
            if boxes:
                idx = cv2.dnn.NMSBoxes([list(b) for b in boxes], scores, SCORE, NMS)
                boxes = [boxes[i] for i in np.array(idx).reshape(-1)]
        return boxes

    def twin(self) -> PeopleDetector:
        """A detector of its own, for another thread (one network runs one photo at a time)."""
        return PeopleDetector(self.path)

    def rate(self, tiles: bool, threads: int) -> float:
        """Photos a second that many threads mask together, each with a detector of its own: measured once on this
        machine (they share its cores, so it is not `threads` times one)."""
        key = (tiles, threads)
        if key not in self.rates:
            dets = [self] + [self.twin() for _ in range(threads - 1)]
            ok, buf = self.cv2.imencode(".jpg", np.random.default_rng(0).integers(0, 255, (720, 1280, 3), np.uint8))
            jpg = buf.tobytes()
            count = [0] * threads
            until = time.perf_counter() + BENCH_S

            def work(i):
                while time.perf_counter() < until:
                    dets[i](jpg, tiles)
                    count[i] += 1

            pool = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(threads)]
            for t in pool:
                t.start()
            for t in pool:
                t.join()
            self.rates[key] = sum(count) / BENCH_S
        return self.rates[key]

    def _look(self, img: np.ndarray) -> tuple[list[tuple[float, float, float, float]], list[float]]:
        """People in one picture (BGR), boxes in its pixels, and their scores."""
        cv2 = self.cv2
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
            return [], []
        out, score = out[keep], score[keep]
        centre = (out[:, :2] + self.grid[keep]) * self.stride[keep] / r
        size = np.exp(out[:, 2:4]) * self.stride[keep] / r
        boxes = np.concatenate([centre - size / 2, size], 1)
        idx = np.array(cv2.dnn.NMSBoxes(boxes.tolist(), score.tolist(), SCORE, NMS)).reshape(-1)
        return [tuple(float(v) for v in boxes[i]) for i in idx], [float(score[i]) for i in idx]


def _tiles(img: np.ndarray):
    """The tiles of a picture: (left, top, tile), TILES columns and rows overlapping by TILE_OVERLAP."""
    h, w = img.shape[:2]
    nx, ny = TILES
    tw, th = int(w / (nx - (nx - 1) * TILE_OVERLAP)), int(h / (ny - (ny - 1) * TILE_OVERLAP))
    for j in range(ny):
        for i in range(nx):
            x0, y0 = int(i * tw * (1 - TILE_OVERLAP)), int(j * th * (1 - TILE_OVERLAP))
            yield x0, y0, img[y0:y0 + th, x0:x0 + tw]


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
