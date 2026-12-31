"""Files written whole: beside the one there was, then put in its place, so a power cut or a full disk leaves the old
one and never half of the new. And tables for a spreadsheet."""
from __future__ import annotations

import csv
import io
import os
import stat
import threading
from pathlib import Path


def write_bytes(path: Path, data: bytes, like: Path | None = None, private: bool = False) -> None:
    """`private`: for this user alone (keys, passwords); `like`: readable by whom that file is; else by whom the one it
    replaces was (a config file with a token in it, kept from others, stays so)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.unlink(missing_ok=True)  # one a power cut left
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o666), "wb") as f:
            if not private and (was := like or path).exists():
                os.chmod(tmp, was.stat().st_mode & 0o777)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())  # else a power cut can leave the new name on an empty file
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_text(path: Path, text: str, like: Path | None = None, private: bool = False) -> None:
    write_bytes(path, text.encode("utf-8"), like, private)


def csv_bytes(head: list[str], rows: list[list]) -> bytes:
    """A table for a spreadsheet, with the mark that lets it read UTF-8. A text that would be taken for a formula gets a
    "'" before it: some of them, such as the name in a failed sign-in, anybody can write."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    w.writerows([f"'{v}" if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v for v in row] for row in rows)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def own_dir(path: Path) -> None:
    """Make a folder and keep it to this user (others cannot even list it), so records, logs and photos under it are
    not read by another account on the same machine. Best effort: a file system without Unix modes is left alone."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, stat.S_IRWXU)  # 0700
    except OSError:
        pass
