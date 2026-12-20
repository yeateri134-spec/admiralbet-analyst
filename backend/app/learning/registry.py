"""Model registry: versioned artifacts with a statistical promotion gate.

Models are retrained only by an explicit training job (walk-forward backtest).
Individual won/lost tickets never change model parameters.

Promotion rules
* An evaluation sample below MIN_EVAL_N never becomes active.
* The FIRST model of a sport becomes the active research baseline. Its validation status records whether any
  market showed significant information over the market price ("MARKET-VALIDATED") or not
  ("NOT MARKET-VALIDATED"). Being active does not make recommendations possible: the value filter still
  requires significant per-market evidence.
* A later model replaces the active one only if it is SIGNIFICANTLY better on the same matches: per-match
  out-of-sample log loss of both versions on their common matches, weekly block bootstrap of the mean
  difference, 95% interval entirely below zero. A point estimate that is a little better (or worse) is not
  enough; there is no tolerance that lets a worse model through.
* Manual promotion needs a written reason and is recorded in the audit log.
"""
from __future__ import annotations

import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import CONFIG
from ..db import Database, utcnow

MIN_EVAL_N = 1000
MIN_COMMON_N = 1000
PROMOTION_BOOT = 1000


def model_dir(sport: str) -> Path:
    d = CONFIG.models_dir / sport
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


def market_validation(evidence: dict | None) -> dict:
    sig = sorted(k for k, v in (evidence or {}).items() if isinstance(v, dict) and v.get("significant") is True
                 and v.get("n", 0) >= 500)
    return {"status": "MARKET-VALIDATED" if sig else "NOT MARKET-VALIDATED", "significant_markets": sig,
            "note": ("the model showed significant information beyond the market price in these markets"
                     if sig else "no market where the model adds significant information over the market price: "
                                 "recommendations stay disabled (NO BET)")}


def paired_comparison(new: dict, cur: dict, n_boot: int = PROMOTION_BOOT, seed: int = 11) -> dict:
    """new/cur: match key -> {"ll", "date"}. Mean of (new - cur) on common matches with a weekly block bootstrap."""
    keys = sorted(set(new) & set(cur))
    out = {"n_common": len(keys)}
    if len(keys) < 2:
        return {**out, "mean_delta": None, "ci95": None, "significantly_better": False}
    d = np.array([new[k]["ll"] - cur[k]["ll"] for k in keys], float)
    wk = pd.to_datetime(pd.Series([new[k]["date"] for k in keys])).dt.to_period("W").astype(str).to_numpy()
    groups = [np.flatnonzero(wk == g) for g in np.unique(wk)]
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    for i in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        means[i] = d[np.concatenate([groups[g] for g in pick])].mean()
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {**out, "mean_delta": float(d.mean()), "ci95": [float(lo), float(hi)],
            "significantly_better": bool(hi < 0), "significantly_worse": bool(lo > 0)}


def register(db: Database, sport: str, version: str, metrics: dict, params: dict | None = None,
             oos_scores: dict | None = None, evidence: dict | None = None) -> dict:
    """Registers a candidate and applies the promotion gate. Returns decision info."""
    cur = active_version(db, sport)
    ll_new, n_new = metrics.get("log_loss"), metrics.get("n_eval", 0)
    validation = market_validation(evidence)
    decision, why, comparison = "candidate", "", None
    if n_new < MIN_EVAL_N:
        why = f"evaluation sample too small ({n_new} < {MIN_EVAL_N})"
    elif cur is None:
        decision = "active"
        why = f"first model of this sport: active research baseline ({validation['status']})"
    else:
        cur_scores = json.loads(cur.get("oos_scores_json") or "null")
        if not oos_scores or not cur_scores:
            why = ("cannot compare with the active model on common matches (per-match scores missing); kept as "
                   "candidate - manual promotion with a reason is possible")
        else:
            comparison = paired_comparison(oos_scores, cur_scores)
            if comparison["n_common"] < MIN_COMMON_N:
                why = f"only {comparison['n_common']} common matches with the active model (< {MIN_COMMON_N}); kept as candidate"
            elif comparison["significantly_better"]:
                decision = "active"
                why = (f"significantly better than the active model on {comparison['n_common']} common matches: "
                       f"mean log-loss difference {comparison['mean_delta']:+.4f}, 95% CI "
                       f"[{comparison['ci95'][0]:+.4f}, {comparison['ci95'][1]:+.4f}]")
            else:
                why = (f"not significantly better than the active model on {comparison['n_common']} common matches "
                       f"(mean difference {comparison['mean_delta']:+.4f}, 95% CI [{comparison['ci95'][0]:+.4f}, "
                       f"{comparison['ci95'][1]:+.4f}]); kept as candidate")
    val = {**validation, "promotion": {"decision": decision, "reason": why, "comparison": comparison,
                                        "log_loss": ll_new, "n_eval": n_new}}
    with db.tx() as c:
        if decision == "active":
            c.execute("UPDATE model_versions SET status='retired' WHERE sport=? AND status='active'", (sport,))
        c.execute("INSERT OR REPLACE INTO model_versions(sport, version, created_at, status, metrics_json, params_json, "
                  "oos_scores_json, validation_json) VALUES (?,?,?,?,?,?,?,?)",
                  (sport, version, utcnow(), decision, json.dumps(metrics), json.dumps(params or {}),
                   json.dumps(oos_scores) if oos_scores else None, json.dumps(val)))
    return {"version": version, "status": decision, "reason": why, "validation": validation["status"],
            "comparison": comparison}


def promote(db: Database, sport: str, version: str, reason: str) -> None:
    """Manual promotion by the user (e.g. after reviewing the backtest report). Requires a reason; audited."""
    from ..core.audit import audit
    if not reason or len(reason.strip()) < 10:
        raise ValueError("manual promotion needs a reason (at least 10 characters)")
    row = db.one("SELECT * FROM model_versions WHERE sport=? AND version=?", (sport, version))
    if not row:
        raise KeyError(version)
    cur = active_version(db, sport)
    with db.tx() as c:
        c.execute("UPDATE model_versions SET status='retired' WHERE sport=? AND status='active'", (sport,))
        c.execute("UPDATE model_versions SET status='active' WHERE sport=? AND version=?", (sport, version))
    audit(db, "model.promote", {"sport": sport, "version": version, "previous_active": cur["version"] if cur else None,
                                "validation": json.loads(row.get("validation_json") or "null")}, reason=reason.strip())
