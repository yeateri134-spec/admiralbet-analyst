"""Research Lab: experiments, their stored results and when the next one is due."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..db import get_db
from ..pipeline.jobs import RUNNER
from ..learning.registry import shown_validation
from ..research import lab
from ..research.studies import latest_study

router = APIRouter()


@router.get("/api/lab")
def lab_state():
    db = get_db()
    s = db.get_settings()
    exp, why = lab.due(db, s)
    out = []
    for key, e in lab.EXPERIMENTS.items():
        last = latest_study(db, key, e.sport)
        out.append({"key": key, "title": e.title, "question": e.question, "protocol": e.protocol, "minutes": e.minutes,
                    "latest": {"id": last["id"], "created_at": last["created_at"], "integrity_ok": last["integrity_ok"],
                               **lab.condense(key, last["result"])} if last else None,
                    "published": lab.published(key), "history": lab.history(db, key), "archived": e.sport != "football"})
    return {"experiments": out, "due": {"experiment": exp, "reason": why}, "blocked": lab.degraded(db),
            "schedule": {"research_days": s["automation.research_days"], "candidate_days": s["automation.candidate_days"]}}


@router.get("/api/lab/{study_id}")
def lab_result(study_id: int):
    """The complete stored result, exactly as it was written."""
    import hashlib
    import json
    r = get_db().one("SELECT * FROM research_studies WHERE id=?", (study_id,))
    if not r or r["kind"] not in lab.EXPERIMENTS:
        raise HTTPException(404, "no such experiment")
    return {"id": r["id"], "kind": r["kind"], "created_at": r["created_at"], "sha256": r["result_sha256"],
            "integrity_ok": hashlib.sha256(r["result_json"].encode()).hexdigest() == r["result_sha256"],
            "result": json.loads(r["result_json"])}


@router.post("/api/lab/{key}/run")
def lab_run(key: str):
    if key not in lab.EXPERIMENTS:
        raise HTTPException(404, "no such experiment")
    if get_db().get_settings()["risk.system_stopped"]:
        raise HTTPException(409, "The system is stopped (kill switch).")
    return RUNNER.start("research", lambda log: lab.run(get_db(), key, "manual", log), trigger="manual")


@router.get("/api/holdout")
def holdout():
    """The locked test on future matches: protocol, number of collected matches, stored checkpoint results."""
    from ..research.holdout import job
    return job.view(get_db())


@router.get("/api/experiments-ae")
def experiments_ae():
    """The 0.5.2 experiments on single features (QUANT_RESEARCH_A_E.md), computed during development and shipped with the app.
    Every experiment is listed, also the failed ones and the shuffled controls."""
    st = lab.published("experiments_ae") or {"meta": {}, "parts": {}}
    keep = ("n", "delta", "ci95", "p", "passes", "detectable")
    rows = [{"part": k, "market": r["market"], "feature": r["feature"], "against": r["against"], "control": r.get("control"),
             "phases": {n: {x: ph.get(x) for x in keep} for n, ph in r["phases"].items()}}
            for k, part in st["parts"].items() for r in part["rows"]]
    own = [r for r in rows if not r["control"]]
    return {"matches": st["meta"].get("matches"), "rows": rows, "tests": len(own),
            "passed": sum(bool(r["phases"].get("confirmation", {}).get("passes") and r["phases"].get("discovery", {}).get("passes")) for r in own)}


@router.get("/api/quant")
def quant():
    """Football quant study 0.5.0 (computed during development, shipped with the app) and the registry of every model:
    the ones on this computer and the candidates of the study."""
    import json

    from ..probability_engine.football import closing_model
    db, st = get_db(), lab.published("football_quant") or {}
    local = []
    for v in db.query("SELECT version, status, created_at, metrics_json, validation_json FROM model_versions WHERE sport='football' ORDER BY id DESC"):
        m, val = json.loads(v["metrics_json"] or "{}"), shown_validation(db, v["version"], v["validation_json"])
        local.append({"model": v["version"], "status": v["status"].upper(), "validation": val["status"],
                      "why": val.get("note"), "created_at": v["created_at"], "log_loss": m.get("log_loss"), "n": m.get("n_eval")})
    c = closing_model.load()
    return {"study": {k: v for k, v in st.items() if k != "registry"}, "registry": st.get("registry", []), "local_models": local,
            "closing_model": None if c is None else {"version": c["model"]["version"], "status": "CANDIDATE", "validation": "NOT MARKET-VALIDATED",
                                                     "used_for": "paper strategy predicted_close and information", "evidence": c["evidence"],
                                                     "trained_on": c["model"]["trained_on"]}}
