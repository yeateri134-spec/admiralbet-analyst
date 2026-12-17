"""Model registry: versioned artifacts with a promotion gate.

Models are retrained only by an explicit training job (walk-forward backtest).
A new version becomes active only if it is at least as good out-of-sample as
the active one; individual won/lost tickets never change model parameters.
"""
from __future__ import annotations

import json
import pickle
from pathlib import Path

from ..config import CONFIG
from ..db import Database, utcnow

PROMOTION_TOLERANCE = 0.001   # log-loss units
MIN_EVAL_N = 1000


def model_dir(sport: str) -> Path:
    d = CONFIG.data_dir / "models" / sport
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_artifact(sport: str, version: str, artifact) -> Path:
    p = model_dir(sport) / f"{version}.pkl"
    with open(p, "wb") as f:
        pickle.dump(artifact, f)
    return p


def load_artifact(sport: str, version: str):
    p = model_dir(sport) / f"{version}.pkl"
    if not p.exists():
        return None
    with open(p, "rb") as f:
        return pickle.load(f)


def active_version(db: Database, sport: str) -> dict | None:
    return db.one("SELECT * FROM model_versions WHERE sport=? AND status='active' ORDER BY id DESC LIMIT 1", (sport,))


def register(db: Database, sport: str, version: str, metrics: dict, params: dict | None = None) -> dict:
    """Registers a candidate and applies the promotion gate. Returns decision info."""
    cur = active_version(db, sport)
    ll_new, n_new = metrics.get("log_loss"), metrics.get("n_eval", 0)
    decision, why = "candidate", ""
    if n_new < MIN_EVAL_N:
        why = f"evaluation sample too small ({n_new} < {MIN_EVAL_N})"
    elif cur is None:
        decision, why = "active", "first validated model"
    else:
        ll_cur = json.loads(cur["metrics_json"] or "{}").get("log_loss")
        if ll_cur is None or (ll_new is not None and ll_new <= ll_cur + PROMOTION_TOLERANCE):
            decision, why = "active", (f"out-of-sample log loss {ll_new:.4f} vs active {ll_cur:.4f}" if ll_cur is not None
                                  else "active model has no stored log loss")
        else:
            why = f"worse than active ({ll_new:.4f} > {ll_cur:.4f}); kept as candidate"
    with db.tx() as c:
        if decision == "active":
            c.execute("UPDATE model_versions SET status='retired' WHERE sport=? AND status='active'", (sport,))
        c.execute("INSERT OR REPLACE INTO model_versions(sport, version, created_at, status, metrics_json, params_json) "
                  "VALUES (?,?,?,?,?,?)", (sport, version, utcnow(), decision, json.dumps(metrics),
                                           json.dumps(params or {})))
    return {"version": version, "status": decision, "reason": why}


def promote(db: Database, sport: str, version: str) -> None:
    """Manual promotion by the user (e.g. after reviewing the backtest report)."""
    if not db.one("SELECT 1 FROM model_versions WHERE sport=? AND version=?", (sport, version)):
        raise KeyError(version)
    with db.tx() as c:
        c.execute("UPDATE model_versions SET status='retired' WHERE sport=? AND status='active'", (sport,))
        c.execute("UPDATE model_versions SET status='active' WHERE sport=? AND version=?", (sport, version))
