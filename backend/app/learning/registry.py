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
* A scheduled training (allow_activation=False) never activates a model, also when it passes the comparison: it
  stays a candidate that the owner can review and promote.
* Every activation is recorded in the audit log with the criteria it passed. Manual promotion needs a written reason.

Artifact integrity: artifacts are pickles, and loading a pickle runs code, so a model file is loaded only if its
SHA-256 equals the one recorded in `model_versions` when it was registered. A file that was replaced or damaged is
NOT loaded: the sport then has no usable model and the result is NO BET (fail closed). Versions registered before
checksums existed (artifact_sha256 NULL) still load and are reported as "unverified (legacy)". This guards
against a swapped or corrupted file; it is not protection against someone who can rewrite the database too.
"""
from __future__ import annotations

import hashlib
import json
import logging
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import CONFIG
from ..db import Database, utcnow

log_ = logging.getLogger("aba.registry")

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


def artifact_path(sport: str, version: str) -> Path:
    return model_dir(sport) / f"{version}.pkl"


def artifact_sha256(sport: str, version: str) -> str | None:
    p = artifact_path(sport, version)
    if not p.exists():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()


class ArtifactIntegrityError(RuntimeError):
    pass


def check_artifact(sport: str, version: str, expected_sha256: str | None) -> dict:
    """status: ok | unverified (legacy) | missing | checksum mismatch."""
    actual = artifact_sha256(sport, version)
    if actual is None:
        return {"status": "missing", "sha256": None}
    if not expected_sha256:
        return {"status": "unverified (legacy)", "sha256": actual}
    if actual != expected_sha256:
        return {"status": "checksum mismatch", "sha256": actual, "expected": expected_sha256}
    return {"status": "ok", "sha256": actual}


def load_artifact(sport: str, version: str, expected_sha256: str | None = None, *, require_checksum: bool = False):
    """Load a registered artifact. With expected_sha256 the file is hashed first and a mismatch raises
    ArtifactIntegrityError before anything is unpickled."""
    p = artifact_path(sport, version)
    if not p.exists():
        return None
    data = p.read_bytes()
    if expected_sha256 is not None or require_checksum:
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_sha256:
            raise ArtifactIntegrityError(f"{sport} model {version}: file checksum {actual[:12]}… does not match "
                                         f"the registered {str(expected_sha256)[:12]}…; not loaded")
    return pickle.loads(data)


def active_version(db: Database, sport: str) -> dict | None:
    return db.one("SELECT * FROM model_versions WHERE sport=? AND status='active' ORDER BY id DESC LIMIT 1", (sport,))


def market_validation(evidence: dict | None) -> dict:
    """evidence: from research.holdout.evaluate.attach. MARKET-VALIDATED needs both: significant information over the market in
    the backtest, and a passed locked test of this exact version on matches that were played after the lock. A model that is only
    better than an earlier model, or only better on old matches, is NOT MARKET-VALIDATED."""
    sig = sorted(k for k, v in (evidence or {}).items() if isinstance(v, dict) and v.get("significant") is True
                 and v.get("n", 0) >= 500)
    ok = [k for k in sig if (evidence[k].get("holdout") or {}).get("passed") is True]
    return {"status": "MARKET-VALIDATED" if ok else "NOT MARKET-VALIDATED", "validated_markets": ok, "significant_markets": sig,
            "note": ("better than the market price in the backtest and in the locked test on future matches" if ok else
                     "better than the market price on old matches only: a candidate for the locked test on future matches, "
                     "recommendations stay disabled (NO BET)" if sig else
                     "no market where the model adds significant information over the market price: "
                     "recommendations stay disabled (NO BET)")}


NO_RECORD = {"status": "NOT MARKET-VALIDATED", "validated_markets": [], "significant_markets": [],
             "note": "no validation record: this version was registered before market validation was stored, "
                     "so it is treated as not validated (NO BET)"}


def shown_validation(db: Database, version: str | None, raw: str | None) -> dict:
    """The validation of a stored model as it may be shown today. Default-deny: no record means not validated, and an old
    MARKET-VALIDATED (given before 0.5.2 for a backtest) counts only with a holdout proof of this version."""
    from ..research.holdout.evaluate import proofs
    try:
        v = json.loads(raw) if raw else None
    except ValueError:
        v = None
    if not isinstance(v, dict) or not v.get("status"):
        return dict(NO_RECORD)
    if v["status"] == "MARKET-VALIDATED" and not proofs(db, version):
        return {**v, "status": "NOT MARKET-VALIDATED", "validated_markets": [], "status_at_registration": "MARKET-VALIDATED",
                "note": "validated by an older rule that used only past matches; the locked test on future matches is not passed (NO BET)"}
    return v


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
             oos_scores: dict | None = None, evidence: dict | None = None, *, allow_activation: bool = True,
             trigger: str = "manual") -> dict:
    """Registers a candidate and applies the promotion gate. Returns decision info. `passes_criteria` tells whether it
    would have become active; with allow_activation=False it stays a candidate either way."""
    from ..core.audit import audit
    cur = active_version(db, sport)
    ll_new, n_new = metrics.get("log_loss"), metrics.get("n_eval", 0)
    from ..research.holdout.evaluate import attach
    validation = market_validation(attach(db, version, evidence))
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
    passes = decision == "active"
    if passes and not allow_activation:
        decision = "candidate"
        why += "; not activated, because an automatic training may only propose a model"
    val = {**validation, "promotion": {"decision": decision, "passes_criteria": passes, "trigger": trigger,
                                        "reason": why, "comparison": comparison,
                                        "log_loss": ll_new, "n_eval": n_new}}
    with db.tx() as c:
        if decision == "active":
            c.execute("UPDATE model_versions SET status='retired' WHERE sport=? AND status='active'", (sport,))
        c.execute("INSERT OR REPLACE INTO model_versions(sport, version, created_at, status, metrics_json, params_json, "
                  "oos_scores_json, validation_json, artifact_sha256) VALUES (?,?,?,?,?,?,?,?,?)",
                  (sport, version, utcnow(), decision, json.dumps(metrics), json.dumps(params or {}),
                   json.dumps(oos_scores) if oos_scores else None, json.dumps(val),
                   artifact_sha256(sport, version)))
    audit(db, "model.activate" if decision == "active" else "model.candidate",
          {"sport": sport, "version": version, "previous_active": cur["version"] if cur else None, "trigger": trigger,
           "passes_criteria": passes, "criteria": {"min_eval_matches": MIN_EVAL_N, "min_common_matches": MIN_COMMON_N,
                                                   "rule": "95% interval of the log-loss difference below zero"},
           "n_eval": n_new, "log_loss": ll_new, "comparison": comparison, "validation": validation["status"],
           "artifact_sha256": artifact_sha256(sport, version)}, reason=why)
    return {"version": version, "status": decision, "passes_criteria": passes, "reason": why,
            "validation": validation["status"], "comparison": comparison}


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
