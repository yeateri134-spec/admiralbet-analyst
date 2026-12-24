"""AdmiralBet odds feed: status, contract test, confirmation, refresh, and the odds archive."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..core import api_usage
from ..core import secrets as secrets_mod
from ..core.audit import audit
from ..data_collection.archive import line_history
from ..db import get_db
from ..pipeline import automation as automation_mod
from ..providers import admiralbet_feed as feed
from ..providers.base import request_usage

router = APIRouter()


@router.get("/api/feed")
def feed_state():
    db = get_db()
    s = db.get_settings()
    st = feed.status(db, s)
    off = "the automatic schedule is paused" if s["automation.paused"] or s["risk.system_stopped"] else \
        "off (Automation page)" if not int(s["automation.feed_hours"]) else None
    if st["state"] == "UNAVAILABLE" or off:
        return {**st, "next": off if st["state"] != "UNAVAILABLE" else None}
    purpose, why = feed.due(db, s)
    return {**st, "next": f"due now: {why}" if purpose else why}


class ContractBody(BaseModel):
    enable_on_success: bool = True


@router.post("/api/feed/contract-test")
def feed_contract_test(body: ContractBody):
    """Started by the user only. Uses at most feed.CONTRACT_MAX_CALLS requests of the user's quota."""
    db = get_db()
    if not secrets_mod.get_secret(feed.SOURCE):
        raise HTTPException(409, "Store your OddsPapi key first (Settings, API keys).")
    before = request_usage(db, feed.SOURCE)["requests_this_month"]
    r = feed.contract_test(db)
    api_usage.charge(db, feed.SOURCE, request_usage(db, feed.SOURCE)["requests_this_month"] - before)
    if r["ok"] and body.enable_on_success:
        db.set_settings({"providers.oddspapi.enabled": True})
    audit(db, "feed.contract_test", {"id": r["id"], "ok": r["ok"], "enabled": bool(r["ok"] and body.enable_on_success)})
    return {**r, "status": feed.status(db)}


class ConfirmBody(BaseModel):
    contract_id: int
    matches: bool
    note: str = ""


@router.post("/api/feed/confirm")
def feed_confirm(body: ConfirmBody):
    """The user's own comparison of the sample prices with admiralbet.rs."""
    db = get_db()
    try:
        st = feed.confirm(db, body.contract_id, body.matches, body.note)
    except ValueError as e:
        raise HTTPException(409, str(e))
    audit(db, "feed.confirm", {"contract_id": body.contract_id, "matches": body.matches})
    return st


@router.post("/api/feed/refresh")
def feed_refresh():
    db = get_db()
    ok, why = feed.usable(db, db.get_settings())
    if not ok:
        raise HTTPException(409, f"{feed.UNAVAILABLE_TEXT}: {why}")
    a = automation_mod.CURRENT or automation_mod.Automation(start=False)
    r = a.run_now("admiralbet_feed")
    if "job" not in r:
        raise HTTPException(409, r["reason"])
    return r["job"]


@router.get("/api/odds/archive/{event_id}")
def odds_archive(event_id: int):
    db = get_db()
    try:
        return line_history(db, event_id, float(db.get_settings()["settlement.max_closing_gap_minutes"]))
    except KeyError:
        raise HTTPException(404, "event not found")
