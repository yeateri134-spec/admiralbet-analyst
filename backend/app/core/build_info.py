"""Which code produced a result: the git commit and a hash of the Python sources.

A packaged app has no repository and no .py files, so the build writes both into build_info.json (aba-backend.spec).
In a checkout they are read directly. A missing value is None and is shown as unknown, never guessed."""
from __future__ import annotations

import functools
import hashlib
import json
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]


def source_sha256(app_dir: Path = APP) -> str | None:
    files = sorted(app_dir.rglob("*.py"), key=lambda f: f.relative_to(app_dir).as_posix())
    if not files:
        return None
    h = hashlib.sha256()
    for f in files:
        h.update(f.relative_to(app_dir).as_posix().encode() + b"\0")
        h.update(f.read_bytes().replace(b"\r\n", b"\n") + b"\0")       # same hash on Windows and Linux checkouts
    return h.hexdigest()


def git_commit(repo: Path) -> str | None:
    try:
        head = (repo / ".git" / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:]
        f = repo / ".git" / ref
        if f.exists():
            return f.read_text().strip()
        for line in (repo / ".git" / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0]
    except OSError:
        pass
    return None


@functools.lru_cache(maxsize=1)
def build_info() -> dict:
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        try:
            d = json.loads((Path(bundle) / "build_info.json").read_text(encoding="utf-8"))
            return {"commit": d.get("commit"), "source_sha256": d.get("source_sha256"), "from": "build"}
        except (OSError, ValueError):
            return {"commit": None, "source_sha256": None, "from": "unknown"}
    return {"commit": git_commit(APP.parents[1]), "source_sha256": source_sha256(), "from": "checkout"}
