"""One process at a time owns a data folder: the open app or a background run, never both.

At start-up a process marks jobs left `running` as interrupted, which is only right when no other process is running
them. The lock is an operating-system file lock, so it disappears with its process, also after a crash or a kill.

The open app has priority. When it finds a background run it writes a stop request; the background run cancels its
current job and ends within a few seconds, and the app continues that work itself. A background run that does not react
is ended: opening the app must always work. Its job is then marked as interrupted, like after a crash."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import CONFIG
from .process import terminate

GRACE_S = 25.0                    # a background run needs at most about 15 s to end by itself
_LOCK_BYTE = 1 << 30              # the lock covers one byte far behind the readable text at the start of the file
_held: dict[str, list] = {}       # path -> [file descriptor, role, count]; the same role may enter more than once


class DataFolderBusy(RuntimeError):
    pass


def folder() -> Path:
    from .. import db
    return Path(db._db.path if db._db is not None else CONFIG.db_path).parent


def lock_path() -> Path:
    return folder() / "app.lock"


def stop_request_path() -> Path:
    return folder() / "background.stop"


def _try_lock(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, _LOCK_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def acquire(role: str) -> bool:
    p = lock_path()
    h = _held.get(str(p))
    if h is not None:
        h[2] += h[1] == role
        return h[1] == role
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
    if not _try_lock(fd):
        os.close(fd)
        return False
    text = json.dumps({"role": role, "pid": os.getpid(), "since": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, text.ljust(256).encode())
    _held[str(p)] = [fd, role, 1]
    return True


def release() -> None:
    p = str(lock_path())
    h = _held.get(p)
    if h is None:
        return
    h[2] -= 1
    if h[2] <= 0:
        os.lseek(h[0], 0, os.SEEK_SET)
        os.write(h[0], b" " * 256)
        os.close(h[0])            # closing the file ends the lock
        del _held[p]


def owner() -> dict | None:
    try:
        # unbuffered: Windows refuses a read that touches the locked byte, and a buffered reader reads ahead
        with open(lock_path(), "rb", buffering=0) as f:
            return json.loads(f.read(256).decode().strip() or "null")
    except (OSError, ValueError):
        return None


def request_stop() -> None:
    stop_request_path().write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")


def stop_requested() -> bool:
    return stop_request_path().exists()


def clear_stop_request() -> None:
    stop_request_path().unlink(missing_ok=True)


def take_over(timeout_s: float = 45.0) -> str | None:
    """For the open app: waits for the folder and asks a background run to end. Returns what it waited for."""
    if acquire("app"):
        clear_stop_request()
        return None
    first = owner() or {}
    who = first.get("role") or "another process"
    start = time.monotonic()
    end, ended = start + timeout_s, False
    try:
        while time.monotonic() < end:
            request_stop()                 # again each time: a run that is just starting clears an old request
            time.sleep(0.2)
            if acquire("app"):
                return who
            if who == "background" and not ended and time.monotonic() - start > GRACE_S and owner() == first:
                ended = True
                terminate(int(first["pid"]))
    finally:
        clear_stop_request()
    raise DataFolderBusy("Another copy of the app is using this data folder. Close it and try again.")
