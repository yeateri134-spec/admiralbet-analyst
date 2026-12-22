"""Football intelligence: sources of public tips, player reports, signal overview of a match."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import PlainTextResponse

from ..data_collection.archive import dt
from ..db import get_db
from ..intelligence import catalogue, players, signals, sources
from ..pipeline.context import load_datasets
from ..providers import registry

router = APIRouter()


def _call(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (sources.IntelError, players.PlayerReportError, ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from None


def _pick(body: dict, *names: str) -> dict:
    unknown = set(body) - set(names)
    if unknown:
        raise HTTPException(422, "unknown field: " + ", ".join(sorted(unknown)))
    return {k: (None if v == "" else v) for k, v in body.items()}


@router.get("/api/intel/catalogue")
def intel_catalogue():
    """The examined sources. The state of the three that work with the user's own key is read live, never assumed."""
    c = json.loads(json.dumps(catalogue()))
    live = {p["key"]: p for p in registry.status(get_db()) if p["key"] in registry.CHECKABLE}
    c["statuses"]["KEY ENTERED, NOT CONFIRMED"] = "A key is stored, but no request has succeeded yet"
    for s in c["sources"]:
        p = live.get(s["id"])
        if p and p["configured"] and p["enabled"]:
            s["status"] = "CONNECTED" if (p["usage"] or {}).get("last_success") else "KEY ENTERED, NOT CONFIRMED"
    return c


@router.get("/api/intel/sources")
def intel_sources():
    return {"sources": sources.list_sources(get_db()), "types": sources.TYPES,
            "rules": {"min_tips": sources.MIN_TIPS, "min_days": sources.MIN_DAYS, "min_checked_odds": sources.MIN_ODDS_SHARE}}


@router.post("/api/intel/sources")
def intel_add_source(body: dict = Body(...)):
    b = _pick(body, "name", "type", "url", "note", "copies_of")
    return {"id": _call(sources.add_source, get_db(), **b)}


@router.post("/api/intel/sources/{source_id}")
def intel_update_source(source_id: int, body: dict = Body(...)):
    b = _pick(body, "history_complete", "tracked_from", "copies_of", "clear_copy", "note")
    _call(sources.update_source, get_db(), source_id, **b)
    return sources.quality(get_db(), source_id)


@router.get("/api/intel/tips")
def intel_tips(event_id: int | None = None, limit: int = 200):
    return {"tips": sources.tips(get_db(), event_id, max(1, min(limit, 1000)))}


@router.post("/api/intel/tips")
def intel_add_tip(body: dict = Body(...)):
    b = _pick(body, "source_id", "event_id", "published_at", "market", "selection", "line", "odds", "reason", "original_text", "url")
    return {"id": _call(sources.add_tip, get_db(), **b)}


@router.get("/api/intel/tips/template", response_class=PlainTextResponse)
def intel_template():
    return ",".join(sources.CSV_COLUMNS) + "\n"


@router.post("/api/intel/tips/import")
def intel_import(body: dict = Body(...)):
    text = _pick(body, "csv").get("csv") or ""
    if len(text) > 5_000_000:
        raise HTTPException(413, "the file is too large")
    return _call(sources.import_csv, get_db(), text)


@router.post("/api/intel/players")
def intel_add_player(body: dict = Body(...)):
    b = _pick(body, "event_id", "side", "player", "availability", "cause", "source_type", "source", "reliability", "position",
              "minutes_share", "goals_share", "source_url", "published_at", "note")
    return {"id": _call(players.add_report, get_db(), **b)}


@router.get("/api/intel/players")
def intel_players(days: int = 7):
    """Upcoming football matches with the state of their players. A match without a report is listed as such."""
    db, now = get_db(), datetime.now(timezone.utc)
    ev = db.query("SELECT id, league, home, away, start_time FROM events WHERE sport='football' AND status='scheduled' AND start_time>? "
                  "AND start_time<? ORDER BY start_time", (now.isoformat(), (now + timedelta(days=max(1, min(days, 30)))).isoformat()))
    out = [{**e, "state": players.state(db, e["id"])} for e in ev]
    return {"events": out, "with_reports": sum(e["state"]["reports"] > 0 for e in out),
            "source_types": players.SOURCE_LABELS, "max_level": players.MAX_LEVEL, "availability": players.AVAILABILITY,
            "causes": players.CAUSES, "positions": players.POSITIONS}


@router.get("/api/intel/events")
def intel_events(days: int = 7):
    db, now = get_db(), datetime.now(timezone.utc)
    res = load_datasets()["football"]
    ev = db.query("SELECT id, start_time FROM events WHERE sport='football' AND status='scheduled' AND start_time>? ORDER BY start_time LIMIT 400",
                  (now.isoformat(),))
    lim = now + timedelta(days=max(1, min(days, 30)))
    out = []
    for e in ev:
        if dt(e["start_time"]) < lim:
            o = signals.overview(db, e["id"], res, now)
            out.append({**{k: o[k] for k in ("event_id", "home", "away", "league", "start_time", "status", "text", "selection", "support", "against")},
                        "parts": {p["kind"]: p["evidence"] for p in o["parts"]}, "reports": o["players"]["reports"]})
    return {"events": out}


@router.get("/api/matches/{event_id}/trail")
def match_steps(event_id: int):
    """The ten steps of a match, each with its state and the stored rows behind it."""
    from ..pipeline.trail import match_trail
    try:
        return match_trail(get_db(), event_id)
    except KeyError:
        raise HTTPException(404, "no such football match") from None


@router.get("/api/intel/events/{event_id}")
def intel_event(event_id: int):
    try:
        return signals.overview(get_db(), event_id, load_datasets()["football"])
    except KeyError:
        raise HTTPException(404, "no such football match") from None
