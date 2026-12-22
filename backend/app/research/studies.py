"""Storage of research studies that production reads (append-only table research_studies, migration v7).

De-vig comparison (M11), correlation of outcomes between matches (M2) and the Research Lab experiments (lab.py).
A stored result is never edited; a new run adds a new row and production reads the latest one. The SHA-256 of
the stored JSON is kept with it so a change of the text can be detected."""
from __future__ import annotations

import hashlib
import json

import pandas as pd

from ..db import Database, utcnow

KINDS = ("devig", "correlation", "drift", "market_residual", "candidate", "tennis_features")


def store_study(db: Database, kind: str, sport: str, result: dict) -> int:
    if kind not in KINDS:
        raise ValueError(f"unknown study kind {kind!r}")
    txt = json.dumps(result, sort_keys=True, default=str)
    return db.insert("research_studies", dict(
        created_at=utcnow(), kind=kind, sport=sport, data_json=json.dumps(result.get("data", {}), default=str),
        result_json=txt, result_sha256=hashlib.sha256(txt.encode()).hexdigest()))


def latest_study(db: Database, kind: str, sport: str) -> dict | None:
    r = db.one("SELECT * FROM research_studies WHERE kind=? AND sport=? ORDER BY id DESC LIMIT 1", (kind, sport))
    if not r:
        return None
    ok = hashlib.sha256(r["result_json"].encode()).hexdigest() == r["result_sha256"]
    res = json.loads(r["result_json"])
    return {"id": r["id"], "created_at": r["created_at"], "integrity_ok": ok, "result": res}


def correlation_studies(db: Database) -> dict:
    """Latest correlation study per sport, as the ticket builder needs it ({sport: result}). A study whose
    stored text no longer matches its hash is ignored (treated as no evidence)."""
    out = {}
    for sport in ("football", "tennis", "basketball"):
        s = latest_study(db, "correlation", sport)
        if s and s["integrity_ok"]:
            out[sport] = s["result"]
    return out


def run_football_studies(db: Database, df: pd.DataFrame, rates: pd.DataFrame | None = None, log=print) -> dict:
    """Runs and stores both football studies on the given historical matches (local data)."""
    from . import correlation_study, devig_study
    out = {}
    cor = correlation_study.run(df, log=log)
    out["correlation_id"] = store_study(db, "correlation", "football", cor)
    dv = devig_study.run(df, rates=rates, log=log)
    out["devig_id"] = store_study(db, "devig", "football", dv)
    out["devig_decision"] = dv["decision"]
    out["correlation_summary"] = cor["summary"]
    return out
