"""The settings the robot keeps a copy of, to carry on by itself (docs/onboard.md): files of the cockpit's data
folder, the same paths on both sides, brought over when they change. Records, photos and the channels (sent
sealed instead, secret.py) are not among them.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

# Paths under the data folder, as globs.
FILES = (
    "patrol/settings.json",  # hours, holidays, the sentry's and the events' settings
    "patrol/schedule.json",  # which scheduled patrols ran, so it does not run them again
    "patrol/routes/*.json",
    "patrol/sentry_areas/*.json",
    "patrol/sentry_range/*.json",
    "zones/*.json",
    "maps/*.json",
    "sentry/standing.json",  # things marked to stand, not somebody lying
)
MAX_BYTES = 2_000_000  # a file larger than this is not sent (none of these grows so)


def manifest(data_dir: Path) -> dict[str, str]:
    """Path -> sha256 of the files there."""
    out = {}
    for pattern in FILES:
        for p in sorted(data_dir.glob(pattern)):
            if p.is_file() and p.stat().st_size <= MAX_BYTES:
                out[p.relative_to(data_dir).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def changes(data_dir: Path, theirs: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """What the other side lacks of ours: (path -> content in base64) for new and changed files, and the paths it has
    that we no longer do."""
    ours = manifest(data_dir)
    send = {path: base64.b64encode((data_dir / path).read_bytes()).decode()
            for path, digest in ours.items() if theirs.get(path) != digest}
    return send, [path for path in theirs if path not in ours]


def apply(data_dir: Path, send: dict[str, str], gone: list[str]) -> None:
    """Brings `changes` in: each file written whole and then put in place."""
    allowed = lambda path: any(Path(path).match(p) for p in FILES) and ".." not in Path(path).parts  # noqa: E731
    for path, b64 in send.items():
        if not allowed(path):
            continue
        dest = data_dir / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_bytes(base64.b64decode(b64))
        os.replace(tmp, dest)
    for path in gone:
        if allowed(path):
            (data_dir / path).unlink(missing_ok=True)
