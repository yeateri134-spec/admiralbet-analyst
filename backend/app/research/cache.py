"""Cache of walk-forward out-of-sample predictions so experiments can be compared on identical rows.

Integrity (audit phase 7): the cache is a pickle, and unpickling runs code, so every file is written with a SHA-256
sidecar and is read only when the sidecar matches. A file without a sidecar (written before 0.3.0) or with a
different checksum is not unpickled; the caller gets None and the studies say the cache must be rebuilt
(python -m app.research.football_lab rates --name <name>). The cache only feeds research studies, never
recommendations, so refusing it costs a rebuild and nothing else."""
from __future__ import annotations

import hashlib
import logging
import pickle

from ..config import CONFIG

DIR = CONFIG.data_dir / "research"
log = logging.getLogger(__name__)


def save(name: str, obj) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    data = pickle.dumps(obj)
    (DIR / f"{name}.pkl").write_bytes(data)
    (DIR / f"{name}.pkl.sha256").write_text(hashlib.sha256(data).hexdigest(), encoding="ascii")


def status(name: str) -> str:
    """ok | missing | unverified (no checksum) | checksum mismatch"""
    p, s = DIR / f"{name}.pkl", DIR / f"{name}.pkl.sha256"
    if not p.exists():
        return "missing"
    if not s.exists():
        return "unverified (no checksum)"
    expected = s.read_text(encoding="ascii", errors="replace").strip()
    return "ok" if hashlib.sha256(p.read_bytes()).hexdigest() == expected else "checksum mismatch"


def load(name: str):
    p = DIR / f"{name}.pkl"
    if not p.exists():
        return None
    st = status(name)
    if st != "ok":
        log.warning("research cache %s not loaded: %s; rebuild it with "
                    "python -m app.research.football_lab rates --name %s", name, st, name.removeprefix("rates_"))
        return None
    return pickle.loads(p.read_bytes())
