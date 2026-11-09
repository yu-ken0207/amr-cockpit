"""What a camera frame looks like, patch by patch: DINOv2 small, for telling a changed look from a changed shape.

DINOv2 (Meta, Apache-2.0) turns an image into one feature vector per 14 x 14 pixel patch; two photos of the same
spot from about the same pose give patches that point the same way, a new object or an open door does not.
The network runs here in plain numpy from the official weights (facebook/dinov2-small on Hugging Face, about
88 MB, a safetensors file): no deep learning framework to install. Optional, like the second person detector:
`amr-cockpit --get-look-model` downloads the weights into the data folder; without them, patrols simply do not
compare looks.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import threading
import urllib.request
from pathlib import Path

import numpy as np

MODEL_URL = "https://huggingface.co/facebook/dinov2-small/resolve/main/model.safetensors"
MODEL_SHA256 = "ae1e99fcefd534ed978cdeb8326f08030c96e28b7a81ffcbc98a857c84d14be1"
MODEL_FILE = "dinov2-small.safetensors"
PATCH = 14
LAYERS, HEADS, DIM = 12, 6, 384
EPS = 1e-6
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
SIZE = (336, 182)  # input width and height: 24 x 13 patches, about the frames' 16:9; 0.2 s a frame on a CPU


def read_safetensors(path: Path) -> dict[str, np.ndarray]:
    raw = Path(path).read_bytes()
    n = struct.unpack("<Q", raw[:8])[0]
    header = json.loads(raw[8:8 + n])
    kinds = {"F32": np.float32, "F16": np.float16}
    out = {}
    for name, t in header.items():
        if name == "__metadata__":
            continue
        a, b = t["data_offsets"]
        out[name] = np.frombuffer(raw[8 + n + a:8 + n + b], dtype=kinds[t["dtype"]]).reshape(t["shape"]).astype(np.float32)
    return out


def _erf(x: np.ndarray) -> np.ndarray:
    """Abramowitz and Stegun 7.1.26 (error under 1.5e-7): numpy has no erf, and exact GELU needs one."""
    s = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-a * a)
    return s * y


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1.0 + _erf(x / math.sqrt(2.0)))


def _norm(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    m = x.mean(axis=-1, keepdims=True)
    v = ((x - m) ** 2).mean(axis=-1, keepdims=True)
    return (x - m) / np.sqrt(v + EPS) * w + b


def _cubic_matrix(n_in: int, n_out: int) -> np.ndarray:
    """Bicubic resampling along one axis, as torch's interpolate does (align_corners False, a = -0.75)."""
    a, m = -0.75, np.zeros((n_out, n_in), dtype=np.float32)
    for i in range(n_out):
        src = (i + 0.5) * n_in / n_out - 0.5
        k = math.floor(src)
        t = src - k
        w = [((a * (t + 1) - 5 * a) * (t + 1) + 8 * a) * (t + 1) - 4 * a,
             ((a + 2) * t - (a + 3)) * t * t + 1,
             ((a + 2) * (1 - t) - (a + 3)) * (1 - t) * (1 - t) + 1,
             ((a * (2 - t) - 5 * a) * (2 - t) + 8 * a) * (2 - t) - 4 * a]
        for j, wj in enumerate(w):
            m[i, min(max(k - 1 + j, 0), n_in - 1)] += wj
    return m


class LookModel:
    def __init__(self, path: Path):
        self.w = read_safetensors(path)
        self.lock = threading.Lock()
        self.pos: dict[tuple[int, int], np.ndarray] = {}

    def _pos(self, h: int, w: int) -> np.ndarray:
        if (h, w) not in self.pos:
            pe = self.w["embeddings.position_embeddings"][0]
            n = int(math.isqrt(pe.shape[0] - 1))
            grid = pe[1:].reshape(n, n, DIM)
            mh, mw = _cubic_matrix(n, h), _cubic_matrix(n, w)
            patch = np.einsum("ij,jkc,lk->ilc", mh, grid, mw).reshape(h * w, DIM)
            self.pos[(h, w)] = np.concatenate([pe[:1], patch]).astype(np.float32)
        return self.pos[(h, w)]

    def tokens(self, rgb: np.ndarray) -> np.ndarray:
        """Patch features of an RGB image (uint8, H x W x 3, both multiples of 14): h x w x 384."""
        hh, ww = rgb.shape[0] // PATCH, rgb.shape[1] // PATCH
        x = (rgb[:hh * PATCH, :ww * PATCH].astype(np.float32) / 255.0 - MEAN) / STD
        patches = x.reshape(hh, PATCH, ww, PATCH, 3).transpose(0, 2, 4, 1, 3).reshape(hh * ww, 3 * PATCH * PATCH)
        w = self.w
        conv = w["embeddings.patch_embeddings.projection.weight"].reshape(DIM, -1)
        h = patches @ conv.T + w["embeddings.patch_embeddings.projection.bias"]
        h = np.concatenate([w["embeddings.cls_token"][0], h]) + self._pos(hh, ww)
        d = DIM // HEADS
        for i in range(LAYERS):
            p = f"encoder.layer.{i}."
            y = _norm(h, w[p + "norm1.weight"], w[p + "norm1.bias"])
            q, k, v = (y @ w[p + f"attention.attention.{n}.weight"].T + w[p + f"attention.attention.{n}.bias"]
                       for n in ("query", "key", "value"))
            q, k, v = (a.reshape(-1, HEADS, d).transpose(1, 0, 2) for a in (q, k, v))
            att = q @ k.transpose(0, 2, 1) / math.sqrt(d)
            att = np.exp(att - att.max(axis=-1, keepdims=True))
            att /= att.sum(axis=-1, keepdims=True)
            y = (att @ v).transpose(1, 0, 2).reshape(-1, DIM)
            y = y @ w[p + "attention.output.dense.weight"].T + w[p + "attention.output.dense.bias"]
            h = h + y * w[p + "layer_scale1.lambda1"]
            y = _norm(h, w[p + "norm2.weight"], w[p + "norm2.bias"])
            y = _gelu(y @ w[p + "mlp.fc1.weight"].T + w[p + "mlp.fc1.bias"]) @ w[p + "mlp.fc2.weight"].T + w[p + "mlp.fc2.bias"]
            h = h + y * w[p + "layer_scale2.lambda1"]
        h = _norm(h, w["layernorm.weight"], w["layernorm.bias"])
        return h[1:].reshape(hh, ww, DIM)

    def features(self, jpg: bytes, size: tuple[int, int] = SIZE) -> np.ndarray:
        """A JPEG frame's patch features, unit length: 13 x 24 x 384 at the default size."""
        import cv2  # with the optional extras, like the person detector

        bgr = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        rgb = cv2.cvtColor(cv2.resize(bgr, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        with self.lock:
            t = self.tokens(rgb)
        return t / np.maximum(np.linalg.norm(t, axis=-1, keepdims=True), 1e-6)


def load(data_dir: Path) -> tuple[LookModel | None, str]:
    """The look model when its weights are in the data folder, and a line saying so."""
    path = Path(data_dir) / "models" / MODEL_FILE
    if not path.exists():
        return None, "looks not compared (for that: amr-cockpit --get-look-model)"
    try:
        import cv2  # noqa: F401
    except ImportError:
        return None, "looks not compared (needs: pip install 'amr-cockpit[people]')"
    return LookModel(path), "looks compared with DINOv2 small"


def fetch_model(data_dir: Path) -> Path:
    """Download the official weights into the data folder and check them."""
    path = Path(data_dir) / "models" / MODEL_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "amr-cockpit"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
    if digest != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"the downloaded weights do not match (sha256 {digest})")
    tmp.replace(path)
    return path
