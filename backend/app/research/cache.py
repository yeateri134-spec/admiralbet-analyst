"""Cache of walk-forward out-of-sample predictions so experiments can be compared on identical rows."""
from __future__ import annotations

import pickle

from ..config import CONFIG

DIR = CONFIG.data_dir / "research"


def save(name: str, obj) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / f"{name}.pkl", "wb") as f:
        pickle.dump(obj, f)


def load(name: str):
    p = DIR / f"{name}.pkl"
    if not p.exists():
        return None
    with open(p, "rb") as f:
        return pickle.load(f)
