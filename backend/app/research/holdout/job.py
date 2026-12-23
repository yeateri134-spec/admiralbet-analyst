"""The holdout inside the app: collects the matches of the locked leagues once a week and evaluates a checkpoint when its day has
come. The files are kept apart (data/raw/holdout), so the 22 leagues of the test never change what the app itself learns from."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from ...config import CONFIG
from ...data_collection.sports_data.football_data_uk import FootballDataUK, current_season_start, season_code
from .. import residual_data as rd
from . import evaluate as ev
from . import protocol

EVERY_DAYS = 7
HISTORY_FROM = 2023                 # first season file the static Dixon-Coles model needs (three years before the first match)


def source() -> FootballDataUK:
    src = FootballDataUK()
    src.dir = CONFIG.raw_dir / "holdout"
    src.dir.mkdir(parents=True, exist_ok=True)
    return src


def plan(p: dict, today: date, cp: dict | None, folder) -> dict:
    """What this run downloads: {season: only files saved before this time, None = only missing files}. Normally the current
    season and one older season, so the history is complete long before the first checkpoint. On a checkpoint day also everything
    that is still missing, and the scored seasons once more, because an old copy may lack the last matches."""
    now, first = current_season_start(today), current_season_start(date.fromisoformat(p["first_match_day"]))
    absent = [y for y in range(HISTORY_FROM, now) if any(not (folder / f"{lg}_{season_code(y)}.csv").exists() for lg in p["leagues"])]
    if cp is None:
        return {season_code(y): None for y in [*absent[-1:], now]}
    t = datetime.fromisoformat(cp["evaluate_from"]).replace(tzinfo=timezone.utc).timestamp()
    return {season_code(y): t if y >= first else None for y in range(HISTORY_FROM, now + 1)}


def files_to_get(p: dict, today: date, cp: dict | None, folder) -> int:
    now, n = season_code(current_season_start(today)), 0
    for s, t in plan(p, today, cp, folder).items():
        for lg in p["leagues"]:
            f = folder / f"{lg}_{s}.csv"
            n += s == now or not f.exists() or (t is not None and f.stat().st_mtime < t)
    return n


def last_run(db) -> dict | None:
    return db.one("SELECT finished_at, result_json FROM jobs WHERE kind='holdout' AND status='done' ORDER BY finished_at DESC LIMIT 1")


def due(db, now: datetime | None = None) -> tuple[bool, str]:
    now = now or datetime.now(timezone.utc)
    try:
        p = protocol.load()
    except protocol.HoldoutError as e:
        return False, str(e)
    last = last_run(db)
    if last and datetime.fromisoformat(last["finished_at"]) > now - timedelta(days=EVERY_DAYS):
        return False, f"matches were collected on {last['finished_at'][:10]}; next time after {EVERY_DAYS} days"
    if str(now.date()) < p["first_match_day"]:
        return False, f"the first match day is {p['first_match_day']}"
    cp = ev.due(db, p, now.date())
    return True, f"checkpoint {cp['id']} is due" if cp else "weekly collection of finished matches (no result is computed)"


def needed_calls(db) -> int:
    try:
        p, today = protocol.load(), datetime.now(timezone.utc).date()
    except protocol.HoldoutError:
        return 0
    return files_to_get(p, today, ev.due(db, p, today), source().dir)


def run(db, log=print, today: date | None = None, src: FootballDataUK | None = None) -> dict:
    from ...core import api_usage
    from ...notifications import notify
    today, src, p = today or datetime.now(timezone.utc).date(), src or source(), protocol.load()
    cp, got = ev.due(db, p, today), []
    try:
        for s, t in plan(p, today, cp, src.dir).items():
            src.download(p["leagues"], [s], log=lambda m: (got.append(m), log(m)), newer_than=t)
    finally:
        api_usage.charge(db, "football_data_uk", len(got))
    wide = rd.load_wide(leagues=p["leagues"], src=src)
    out = {"downloaded": len(got), **{k: v for k, v in ev.status(db, wide if len(wide) else None, today).items()
                                      if k in ("matches_collected", "leagues_collected", "data_until", "next_checkpoint")}}
    if cp is None:
        return {**out, "evaluated": None}
    log(f"checkpoint {cp['id']}: evaluation of the locked models")
    r = ev.evaluate(db, wide, today)
    out["evaluated"] = {"checkpoint": cp["id"], "status": r["status"], "reason": r.get("reason"), "run_id": r["run_id"]}
    if r["status"] == "EVALUATED":
        won = [v["id"] for v in ev.verdicts(db) if v["status"] == "MARKET-VALIDATED"]
        notify(db, "research", "info", f"Locked test: checkpoint {cp['id']} evaluated",
               f"Models better than the market on new matches: {', '.join(won) if won else 'none'}.", dedup_key=f"holdout:{p['name']}:{cp['id']}",
               link="/research")
    return out


def view(db, today: date | None = None) -> dict:
    """For the API: the protocol, the counts of the last collection and the stored results. Never a preliminary result."""
    today = today or datetime.now(timezone.utc).date()
    try:
        out = ev.status(db, None, today)
    except protocol.HoldoutError as e:
        return {"error": str(e)}
    last = last_run(db)
    seen = json.loads(last["result_json"] or "{}") if last else {}
    p = protocol.load()
    return {**out, "collected_at": last["finished_at"] if last else None,
            **{k: seen.get(k) for k in ("matches_collected", "leagues_collected", "data_until")},
            "benchmark": p["models"][p["benchmark"]], "models": p["models"], "success": p["success"], "not_success": p["not_success"],
            "price_rules": p["price_rules"], "rules": p["rules"], "alpha": p["alpha"],
            "runs": [{"id": r["id"], "created_at": r["created_at"], "checkpoint": r["checkpoint"], "status": r["status"],
                      "result": r["result"]} for r in ev.runs(db)]}
