"""Agents, runs, providers and provenance endpoints."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from ..agents.orchestrator import contracts, request_stop, run_detail
from ..core import secrets as secrets_mod
from ..db import get_db
from ..pipeline.daily import run_daily_analysis
from ..pipeline.jobs import start_job
from ..providers import api_football, registry, the_odds_api
from ..providers.base import CallMeter, ProviderError

router = APIRouter()


@router.get("/api/agents")
def agents_list():
    return {"agents": contracts(),
            "notes": ["Agents run once each, in this fixed order; none can start another (no loops).",
                      "Only Value Detection sets probabilities or qualifies a selection; later agents can only "
                      "send a selection to manual review.",
                      "No language model is used to produce any number."]}


@router.post("/api/agents/run")
def agents_run(hours: int = 72):
    if not 1 <= hours <= 24 * 14:
        raise HTTPException(400, "hours must be between 1 and 336")
    if get_db().get_settings()["risk.system_stopped"]:
        raise HTTPException(409, "System is stopped (kill switch).")
    return start_job("analysis", lambda log: run_daily_analysis(get_db(), hours, log=log, trigger="manual"))


@router.get("/api/agents/runs")
def agents_runs(limit: int = 30):
    rows = get_db().query("SELECT id, started_at, finished_at, status, trigger, usage_json, decision_json, "
                          "analysis_run_id FROM agent_runs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 200)),))
    for r in rows:
        r["usage"] = json.loads(r.pop("usage_json") or "null")
        r["decision"] = json.loads(r.pop("decision_json") or "null")
    return rows


@router.get("/api/agents/runs/active")
def agents_run_active():
    r = get_db().one("SELECT id FROM agent_runs WHERE status='running' ORDER BY id DESC LIMIT 1")
    return run_detail(get_db(), r["id"]) if r else None


@router.get("/api/agents/runs/{rid}")
def agents_run_detail(rid: int):
    d = run_detail(get_db(), rid)
    if not d:
        raise HTTPException(404)
    return d


@router.post("/api/agents/runs/{rid}/stop")
def agents_run_stop(rid: int):
    r = get_db().one("SELECT status FROM agent_runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    if r["status"] != "running":
        raise HTTPException(409, f"run is {r['status']}, not running")
    request_stop(rid)
    return {"id": rid, "stopping": True,
            "note": "The current step is cancelled at its next checkpoint; remaining steps are skipped."}


@router.get("/api/providers")
def providers():
    return registry.status(get_db())


@router.get("/api/providers/health")
def providers_health(limit: int = 100):
    return get_db().query("SELECT * FROM provider_health ORDER BY id DESC LIMIT ?", (max(1, min(limit, 1000)),))


@router.post("/api/providers/{key}/check")
def provider_check(key: str):
    """User-triggered connectivity check. Uses one request of the provider's quota."""
    db = get_db()
    meter = CallMeter(limit=1)
    try:
        if key == "the_odds_api":
            n = len(the_odds_api.TheOddsAPI(db, secrets_mod.get_secret(key) or "", meter).sports())
            return {"provider": key, "ok": True, "message": f"{n} sports listed"}
        if key == "api_football":
            from datetime import date
            r = api_football.APIFootball(db, secrets_mod.get_secret(key) or "", meter).fixtures_on(date.today().isoformat())
            return {"provider": key, "ok": True, "message": f"{len(r['fixtures'])} fixtures today"}
    except ProviderError as e:
        return {"provider": key, "ok": False, "message": str(e)}
    raise HTTPException(400, "no connectivity check for this provider")


@router.get("/api/providers/the_odds_api/sports")
def odds_api_sports():
    try:
        return the_odds_api.TheOddsAPI(get_db(), secrets_mod.get_secret("the_odds_api") or "",
                                       CallMeter(limit=1)).sports()
    except ProviderError as e:
        raise HTTPException(400, str(e))


@router.get("/api/data-points")
def data_points(event_id: int | None = None, kind: str | None = None, limit: int = 200):
    sql, args = "SELECT id, kind, event_id, source, source_ref, source_ts, collected_at, validation_status, " \
                "validation_notes, payload_json FROM data_points WHERE kind != 'reference_odds_batch'", []
    if event_id is not None:
        sql += " AND event_id=?"
        args.append(event_id)
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    rows = get_db().query(sql + " ORDER BY id DESC LIMIT ?", (*args, max(1, min(limit, 1000))))
    for r in rows:
        r["payload"] = json.loads(r.pop("payload_json"))
    return rows
