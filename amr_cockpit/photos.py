"""Evidence photos: the latest frame of every camera plus where the robot was and what it saw."""
from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

from PIL import Image, ImageOps

from . import protocol as P
from .adapters.base import RobotAdapter
from .files import write_text

ID = re.compile(r"\d{8}-\d{6}")
CAMERA = re.compile(r"[a-z0-9_]+")


def made_small(raw: bytes, side: int = 1600) -> bytes:
    """A photo somebody sent as a JPEG no larger than `side`, the right way up and without what a phone writes into it (where it was taken)."""
    img = Image.open(io.BytesIO(raw))
    if img.width * img.height > 60_000_000:
        raise ValueError("too many pixels")
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((side, side))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def take(robot: RobotAdapter, data_dir: Path, map_id: str | None) -> tuple[str, list[str]]:
    """Save into data_dir/photos/<time>/; return the folder (relative to data_dir) and the cameras saved."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = Path(data_dir) / "photos" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for cam in robot.cameras:
        _, jpg = robot.fresh(cam.id)  # taken now, also when it rests
        if jpg is not None:
            (folder / f"{cam.id}.jpg").write_bytes(jpg)
            saved.append(cam.id)
    _, pose = robot.get("pose")
    _, status = robot.get("status")
    _, det = robot.get("detection")
    info = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "robot": robot.name, "map_id": map_id, "map_pose": pose,
            "status": status, "detection": det}
    write_text(folder / "info.json", json.dumps(info, ensure_ascii=False, indent=2))
    return f"photos/{stamp}", saved


def listing(data_dir: Path) -> list[P.EvidencePhoto]:
    """Every evidence photo with at least one picture, newest first."""
    root = Path(data_dir) / "photos"
    out = []
    for folder in sorted(root.iterdir(), reverse=True) if root.is_dir() else []:
        cameras = sorted((p.stem for p in folder.glob("*.jpg") if CAMERA.fullmatch(p.stem)),
                         key=lambda c: (c != "front", c != "back", c))
        if not ID.fullmatch(folder.name) or not cameras:
            continue
        try:
            info = json.loads((folder / "info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        pose = info.get("map_pose") if isinstance(info.get("map_pose"), list) else None
        status = info.get("status") if isinstance(info.get("status"), dict) else {}
        battery = status.get("battery")
        n = folder.name
        out.append(P.EvidencePhoto(
            id=n, time=info.get("time") or f"{n[:4]}-{n[4:6]}-{n[6:8]} {n[9:11]}:{n[11:13]}:{n[13:15]}", cameras=cameras,
            battery=battery if isinstance(battery, int) else None,
            x=pose[0] if pose and len(pose) >= 2 else None, y=pose[1] if pose and len(pose) >= 2 else None,
            map_id=info.get("map_id")))
    return out


def picture(data_dir: Path, photo: str, camera: str) -> Path | None:
    """One camera's picture of a photo, or None for anything that is not one."""
    if not ID.fullmatch(photo) or not CAMERA.fullmatch(camera):
        return None
    path = Path(data_dir) / "photos" / photo / f"{camera}.jpg"
    return path if path.is_file() else None
