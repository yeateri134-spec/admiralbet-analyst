"""What the first page shows besides the last run: automation, sources, current problems and model quality.

Every block says which kind of numbers it holds (historical, tracked, paper, real), because they must never be read
as one track record."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..db import Database
from ..data_collection.archive import complete_market, consensus
from ..intelligence import catalogue
from ..learning.paper import CONSENSUS_PRICE, PREDICTED_CLOSE, paper_stats
from ..learning.registry import shown_validation
from ..learning.reports import INSUFFICIENT
from ..providers import registry
from ..research import lab
from ..research.studies import latest_study

HOURS = 72


def _titles() -> dict:
    from ..pipeline.automation import TASKS
    return {k: t.title for k, t in TASKS.items()}


def automation_summary(db: Database) -> dict:
    """State, the last job that finished well, and problems that no later success has cleared."""
    from ..pipeline.automation import TASKS, enabled
    s = db.get_settings()
    titles = _titles()
    since = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    last = db.one("SELECT kind, finished_at FROM jobs WHERE status='done' ORDER BY finished_at DESC LIMIT 1")
    problems = []
    for r in db.query("SELECT kind, status, error, result_json, created_at, finished_at FROM jobs j WHERE created_at >= ? "
                      "AND rowid = (SELECT MAX(rowid) FROM jobs k WHERE k.kind=j.kind AND k.status NOT IN "
                      "('running','retry_wait','skipped','cancelled'))", (since,)):
        err = r["error"] or (json.loads(r["result_json"] or "{}") or {}).get("error")
        if r["status"] in ("failed", "timeout", "interrupted") or err:
            problems.append({"kind": r["kind"], "title": titles.get(r["kind"], r["kind"]), "status": r["status"],
                             "error": str(err or r["status"])[:300], "at": r["finished_at"] or r["created_at"]})
    return {"state": "stopped" if s["risk.system_stopped"] else "paused" if s["automation.paused"] else "active",
            "tasks_on": sum(enabled(k, s) for k in TASKS), "tasks_total": len(TASKS),
            "last_success": {**last, "title": titles.get(last["kind"], last["kind"])} if last else None,
            "problems": problems}


def provider_summary(db: Database) -> list[dict]:
    out = []
    for p in registry.status(db):
        if not p["implemented"] or "football" not in p["sports"]:
            continue                                          # sources of the archived sports are on the Data Providers page
        u = p["usage"] or {}
        err, ok = u.get("last_error"), (u.get("last_success") or {}).get("at")
        if not p["configured"]:
            state = "no key"
        elif not p["enabled"]:
            state = "off"
        elif err and (not ok or err["at"] > ok):
            state = "error"
        else:
            state = "on"
        out.append({"key": p["key"], "name": p["name"], "state": state, "last_success": ok, "last_error": err,
                    "freshness": p["freshness"]})
    return out


def edge_status(db: Database) -> dict:
    """Is there a proven edge? Two separate questions: a better forecast than the market, and money. Only settled paper bets
    of a strategy that passes every validation criterion count as proof of money; a historical study never does."""
    st = lab.published("football_quant") or {}
    s = st.get("summary") or {}
    v = db.one("SELECT version, status, validation_json, created_at FROM model_versions WHERE sport='football' AND status='active' "
               "ORDER BY id DESC LIMIT 1")
    val = shown_validation(db, v["version"], v["validation_json"])["status"] if v else None
    strategies = []
    for key, name in (("model_value", "Model strategy"), (CONSENSUS_PRICE, "Price above the market consensus"),
                      (PREDICTED_CLOSE, "Price above the expected closing price")):
        p = paper_stats(db, strategy=key)
        strategies.append({"key": key, "name": name, "settled": p["n_settled"], "status": p["validation"]["status"]})
    proven = [x["name"] for x in strategies if x["status"] != "NOT VALIDATED"]   # 500 bets, CLV and yield CI above 0, …
    return {"model": {"version": v["version"], "status": "ACTIVE", "validation": val or "NOT MARKET-VALIDATED", "since": v["created_at"]} if v else None,
            "model_beats_market": val == "MARKET-VALIDATED", "proven": bool(proven), "proven_by": proven, "strategies": strategies,
            "study": {"models_tested": s.get("models_tested"), "market_validated": s.get("market_validated"),
                      "matches": (st.get("dataset") or {}).get("matches"), "proven_profit": s.get("proven_profit")}}


def football_counts(db: Database, last_run: dict | None) -> dict:
    """The numbers of the football dashboard. Everything is counted from stored rows; nothing is estimated."""
    now = datetime.now(timezone.utc)
    ev = db.query("SELECT id FROM events WHERE sport='football' AND status='scheduled' AND start_time > ? AND start_time <= ?",
                  (now.isoformat(), (now + timedelta(hours=HOURS)).isoformat()))
    priced = {r["event_id"] for r in db.query("SELECT DISTINCT event_id FROM odds_snapshots WHERE withdrawn_at IS NULL")}
    ids = [e["id"] for e in ev]
    full = {i: complete_market(db, i, consensus(db, i, now=now)) for i in ids}
    complete = {i for i, c in full.items() if c["all"]}
    info = {k: 0 for k in ("confirmed", "probable", "rumour", "unknown")}
    reported = set()
    for r in db.query("SELECT event_id, reliability, COUNT(*) n FROM player_reports GROUP BY event_id, reliability"):
        if r["event_id"] in set(ids):
            info[r["reliability"]] += r["n"]
            reported.add(r["event_id"])
    lr = last_run or {}
    missing = [{"name": p["name"], "state": p["state"], "detail": (p["last_error"] or {}).get("error_code") if p["state"] == "error" else None}
               for p in provider_summary(db) if p["state"] != "on"]
    names = {m["name"] for m in missing}
    missing += [{"name": s["name"], "state": s["status"].lower(), "detail": None} for s in catalogue()["sources"]
                if s["status"] in ("NOT CONNECTED", "UNAVAILABLE") and s["name"] not in names]
    return {"hours": HOURS, "matches_found": len(ids), "with_admiralbet": len(priced & set(ids)), "complete_market": len(complete),
            "complete_1x2_books": sum(c["1X2"] == "books" for c in full.values()),
            "complete_goals_books": sum(c["OU 2.5"] == "books" for c in full.values()),
            "complete_both": len(complete & priced), "selections_analysed": lr.get("selections_evaluated"),
            "selections_qualified": lr.get("qualified_bets"), "tickets_qualified": lr.get("tickets"),
            "information": info, "matches_with_information": len(reported), "sources_unavailable": missing, "edge": edge_status(db)}


def model_quality(db: Database) -> list[dict]:
    """Out-of-sample log loss and Brier of the active models next to the market price on the same matches."""
    out = []
    for v in db.query("SELECT sport, version FROM model_versions WHERE status='active' AND sport='football'"):
        r = db.one("SELECT created_at, report_json FROM backtest_runs WHERE sport=? AND model_version=? ORDER BY id DESC "
                   "LIMIT 1", (v["sport"], v["version"]))
        rep = json.loads(r["report_json"]) if r else {}
        cmp_ = rep.get("model_comparison_1x2") or {}
        chosen = cmp_.get("nested_selection") or cmp_.get(rep.get("chosen_1x2_model") or "")
        rows = []
        if chosen:
            mk = (rep.get("market_baselines_1x2") or {}).get("bet365_prematch") or {}
            rows.append({"market": "1X2", "log_loss": chosen.get("log_loss_on_market_rows", chosen["log_loss"]),
                         "brier": chosen.get("brier"), "market_log_loss": mk.get("log_loss"), "market_brier": mk.get("brier"),
                         "n": chosen.get("n") or rep.get("n_eval_matches")})
        ou = rep.get("over_under_2_5") or {}
        o = ou.get("nested") or ou.get(ou.get("chosen") or "")
        if o:
            rows.append({"market": "O/U 2.5", "log_loss": o["log_loss"], "brier": o.get("brier"),
                         "market_log_loss": (ou.get("bet365_prematch") or {}).get("log_loss"), "market_brier": None,
                         "n": rep.get("n_eval_matches")})
        dr = latest_study(db, "drift", v["sport"])
        drift = ({"at": dr["created_at"], "status": dr["result"].get("status"), "headline": dr["result"].get("headline")}
                 if dr and dr["result"].get("model_version") == v["version"] else None)
        out.append({"sport": v["sport"], "version": v["version"], "drift": drift, "tested_at": r["created_at"] if r else None,
                    "nested": "nested_selection" in cmp_, "rows": rows})
    return out


def tracks(db: Database, tracked: dict, real: dict) -> list[dict]:
    """Model predictions, the three paper strategies and real bets side by side. They are never added together."""
    def paper(name, st):
        f = st.get("flat") or {}
        return {"track": "PAPER", "name": name, "settled": st["n_settled"], "open": st["n_open"],
                "awaiting": st.get("n_awaiting_result", 0), "win_rate": f.get("win_rate"), "yield": f.get("yield"),
                "yield_ci95": f.get("yield_ci95"), "clv": (st.get("clv") or {}).get("mean"),
                "brier": (st.get("calibration") or {}).get("brier"), "log_loss": None,
                "status": st["validation"]["status"]}

    def ok(x):
        return None if x == INSUFFICIENT else x

    return [
        {"track": "TRACKED", "name": "Qualified predictions, flat 1 unit", "settled": tracked["settled_qualified"],
         "open": None, "awaiting": 0, "win_rate": ok(tracked.get("win_rate")), "yield": ok(tracked.get("yield")),
         "yield_ci95": (tracked.get("summary") or {}).get("yield_ci95"), "clv": None, "brier": ok(tracked.get("brier")),
         "log_loss": ok(tracked.get("log_loss")), "status": "not money"},
        paper("Model strategy", paper_stats(db)),
        paper("Price above the market consensus", paper_stats(db, strategy=CONSENSUS_PRICE)),
        paper("Price above the expected closing price", paper_stats(db, strategy=PREDICTED_CLOSE)),
        {"track": "REAL", "name": "Bets you entered yourself", "settled": real["n_settled"], "open": real["n_open"],
         "awaiting": 0, "win_rate": ok(real["win_rate"]), "yield": ok(real["yield_"]), "yield_ci95": None, "clv": None,
         "brier": None, "log_loss": None, "status": "your money"},
    ]
