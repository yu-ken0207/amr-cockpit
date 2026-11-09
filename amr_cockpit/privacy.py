"""Masking people in photos before they are written to disk.

Every person box gets a coarse mosaic: who it is cannot be read, but posture still can, so a person lying on
the floor still shows as lying. Nothing unmasked is stored; whoever needs the original frame (an agent judging
a stop) gets it in memory.
"""
from __future__ import annotations

import io

from PIL import Image

BLOCK = 0.12  # mosaic cell, as a share of the box's shorter side
MIN_CELL = 6  # px
GROW = 0.15  # widen boxes a little: detectors cut heads and feet short


def regions(boxes: list[tuple[float, float, float, float]], width: int, height: int) -> list[tuple[int, int, int, int]]:
    """The areas `mask` covers for these (x, y, w, h) boxes: (x0, y0, x1, y1), widened and kept on the image."""
    out = []
    for x, y, w, h in boxes:
        x0, y0 = max(0, int(x - w * GROW / 2)), max(0, int(y - h * GROW / 2))
        x1, y1 = min(width, int(x + w * (1 + GROW / 2))), min(height, int(y + h * (1 + GROW / 2)))
        if x1 - x0 >= 2 and y1 - y0 >= 2:
            out.append((x0, y0, x1, y1))
    return out


def size(jpg: bytes) -> tuple[int, int]:
    """Width and height, from the JPEG's header alone."""
    return Image.open(io.BytesIO(jpg)).size


def mask(jpg: bytes, boxes: list[tuple[float, float, float, float]]) -> bytes:
    """`boxes` are (x, y, w, h) in image pixels. Returns the JPEG unchanged when there is nothing to mask."""
    if not boxes:
        return jpg
    img = Image.open(io.BytesIO(jpg)).convert("RGB")
    for x0, y0, x1, y1 in regions(boxes, *img.size):
        cell = max(MIN_CELL, int(min(x1 - x0, y1 - y0) * BLOCK))
        region = img.crop((x0, y0, x1, y1))
        small = region.resize((max(1, (x1 - x0) // cell), max(1, (y1 - y0) // cell)), Image.Resampling.BILINEAR)
        img.paste(small.resize(region.size, Image.Resampling.NEAREST), (x0, y0))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()
