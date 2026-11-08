"""Evidence photos: the latest frame of every camera plus where the robot was and what it saw."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .adapters.base import RobotAdapter


def take(robot: RobotAdapter, data_dir: Path) -> tuple[str, list[str]]:
    """Save into data_dir/photos/<time>/; return the folder (relative to data_dir) and the cameras saved."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = Path(data_dir) / "photos" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for cam in robot.cameras:
        _, jpg = robot.get(cam.id)
        if jpg is not None:
            (folder / f"{cam.id}.jpg").write_bytes(jpg)
            saved.append(cam.id)
    _, pose = robot.get("pose")
    _, status = robot.get("status")
    _, det = robot.get("detection")
    info = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "robot": robot.name, "map_pose": pose,
            "status": status, "detection": det}
    (folder / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"photos/{stamp}", saved
