"""Endpoints behind the desktop pages: sport intelligence, search, odds intelligence, value views,
performance center, discovery, saved items, exports, PDF report and explanations."""
from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime, timezone

import numpy as np
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response

from ..agents import llm_explainer
from ..config import CONFIG
from ..core.pdf import Report
from ..data_collection.admiralbet.providers import MODELLED_SPORTS, OTHER_SPORTS
from ..data_collection import odds_quality
from ..data_collection.archive import consensus
from ..data_collection.store import upcoming_events
from ..db import get_db, utcnow
from ..domain import COMPLETE_MARKETS, MARKETS, selection_label
from ..intelligence.signals import market_moves
from ..learning.consensus_strategy import CLOSE_RULE_TEXT, RULE_TEXT, expected_close
from ..learning.paper import CONSENSUS_PRICE, PREDICTED_CLOSE, paper_stats
from ..learning.reports import INSUFFICIENT, benjamini_hochberg, performance
from ..learning.settlement import AWAITING_DAYS, why_no_result
from ..pipeline import context
from ..pipeline.training import to_jsonable
from ..providers.provenance import for_event

router = APIRouter()
MIN_SEGMENT_BETS = 30
DISCLAIMER = ("Estimates, not certainties. Read-only research tool: it never places bets, deposits or withdraws. "
              "Not affiliated with AdmiralBet. 18+.")


def _j(s, default=None):
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default


def _pred(p: dict) -> dict:
    p = dict(p)
    p["reasons"] = _j(p.pop("reasons_json", None), {})
    p["details"] = _j(p.pop("details_json", None), {})
    p["selection_label"] = selection_label(p["market"], p["selection"], p["line"])
    return p


# ------------------------------------------------------------------------------------------- sports
def _evidence(sport: str, art) -> list[dict]:
    ev = getattr(art, "evidence", None) if art is not None and not isinstance(art, dict) else (art or {}).get("evidence")
    out = []
    for k, v in (ev or {}).items():
        if isinstance(v, dict):
            out.append({"market": k, **{x: v.get(x) for x in ("n", "optimal_blend_weight", "significant",
                                                                "blend_ci95", "log_loss_model", "log_loss_market")
                                         if x in v}})
    return to_jsonable(out)


@router.get("/api/sports/{sport}")
def sport_view(sport: str, hours: int = 168):
    db = get_db()
    if sport == "other":
        by: dict[str, list] = {}
        for e in upcoming_events(db, hours):
            if e["sport"] in MODELLED_SPORTS:
                continue
            n = db.one("SELECT COUNT(*) n FROM odds_snapshots WHERE event_id=?", (e["id"],))["n"]
            by.setdefault(e["sport"], []).append({"id": e["id"], "label": e["label"], "league": e["league"],
                                                  "start_time": e["start_time"], "n_odds": n})
        return {"sport": "other", "status": "INSUFFICIENT MODEL DATA", "by_sport": by,
                "importable_sports": sorted(OTHER_SPORTS),
                "note": "These sports can be imported and tracked, but no model has been built and validated for "
                        "them, so they are never analysed or recommended."}
    if sport not in MODELLED_SPORTS:
        raise HTTPException(404, "unknown sport")
    rows = []
    for e in upcoming_events(db, hours, sport=sport):
        mapping = db.one("SELECT dataset, league, home, away FROM event_mapping WHERE event_id=?", (e["id"],))
        preds = db.query("SELECT id, market, selection, line, odds, adjusted_prob, ev, qualified, confidence FROM "
                         "predictions WHERE event_id=? ORDER BY qualified DESC, ev DESC", (e["id"],))
        best = preds[0] if preds else None
        if best:
            best["selection_label"] = selection_label(best["market"], best["selection"], best["line"])
        rows.append({"id": e["id"], "label": e["label"], "league": e["league"], "start_time": e["start_time"],
                     "mapping": mapping, "n_predictions": len(preds), "n_qualified": sum(p["qualified"] for p in preds),
                     "best": best,
                     "n_odds": db.one("SELECT COUNT(*) n FROM odds_snapshots WHERE event_id=?", (e["id"],))["n"]})
    arts = context.active_artifacts(db)
    a = arts.get(sport)
    mv = db.one("SELECT version, created_at, status, metrics_json FROM model_versions WHERE sport=? AND "
                "status='active' ORDER BY id DESC LIMIT 1", (sport,))
    tracked = db.one("SELECT COUNT(*) n, SUM(result IS NOT NULL) settled, SUM(qualified) q FROM predictions "
                     "WHERE sport=?", (sport,))
    return {"sport": sport, "events": rows, "dataset": context.dataset_status().get(sport),
            "model": {**mv, "metrics": _j(mv.pop("metrics_json"), {})} if mv else None,
            "evidence": _evidence(sport, a["artifact"]) if a else [],
            "artifact_integrity": a.get("integrity") if a else None,
            "experimental": sport == "basketball",
            "tracked": {"predictions": tracked["n"] or 0, "settled": tracked["settled"] or 0,
                        "qualified": tracked["q"] or 0}}


# ------------------------------------------------------------------------------------------- event board
@router.get("/api/event-board")
@router.get("/api/live")      # pre-0.3.0 path kept so old bookmarks/scripts keep working (audit L6)
def event_board(hours: int = 24, sport: str = "football"):
    """Event board by kick-off time for imported events (audit L6: formerly "Live Sports"). No live-score feed is
    connected: 'in progress' means the scheduled start has passed (up to 3 hours ago) and no result has been
    settled yet. Every row carries where the event came from and when it, and its latest odds, were imported."""
    db = get_db()
    hours = max(1, min(hours, 168))

    def enrich(rows: list[dict]) -> list[dict]:
        for e in rows:
            e["label"] = f"{e['home']} - {e['away']}"
            # latest time a price for this event was imported (a re-import of an unchanged price only moves
            # last_seen_at, so that counts too)
            last = db.one("SELECT source, COALESCE(last_seen_at, captured_at) AS t FROM odds_snapshots WHERE event_id=? "
                          "ORDER BY COALESCE(last_seen_at, captured_at) DESC, id DESC LIMIT 1", (e["id"],))
            e["last_odds_at"] = last["t"] if last else None
            e["last_odds_source"] = last["source"] if last else None
            e["n_qualified"] = db.one("SELECT COUNT(*) n FROM predictions WHERE event_id=? AND qualified=1",
                                      (e["id"],))["n"]
            e["open_paper_bets"] = db.one("SELECT COUNT(*) n FROM paper_bets WHERE event_id=? AND status='open'",
                                          (e["id"],))["n"]
        return rows

    started = db.query("SELECT id, sport, league, start_time, home, away, status, source, created_at AS imported_at FROM events WHERE status='scheduled' "
                       "AND start_time <= strftime('%Y-%m-%dT%H:%M:%S','now') AND start_time > "
                       "strftime('%Y-%m-%dT%H:%M:%S','now','-3 hours') AND sport=? ORDER BY start_time", (sport,))
    awaiting = db.query("SELECT id, sport, league, start_time, home, away, status, source, created_at AS imported_at FROM events WHERE status='scheduled' "
                        "AND start_time <= strftime('%Y-%m-%dT%H:%M:%S','now','-3 hours') AND start_time > "
                        "strftime('%Y-%m-%dT%H:%M:%S','now',?) AND sport=? ORDER BY start_time DESC LIMIT 200",
                        (f"-{AWAITING_DAYS} days", sport))
    for e in awaiting:
        e["awaiting_reason"] = why_no_result(db, e)
    upcoming = [{**{k: e[k] for k in ("id", "sport", "league", "start_time", "home", "away", "status", "source")},
                 "imported_at": e["created_at"]} for e in upcoming_events(db, hours, sport=sport)]
    return {"in_progress": enrich(started), "upcoming": enrich(upcoming), "awaiting_result": enrich(awaiting),
            "stored_ahead": db.one("SELECT COUNT(*) n FROM events WHERE status='scheduled' AND sport=? AND start_time > "
                                   "strftime('%Y-%m-%dT%H:%M:%S','now')", (sport,))["n"],
            "live_scores": False, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": "Stored matches only. No live-score provider is connected, so scores and in-play odds are not "
                    "shown. 'In progress' is based on the scheduled start time. Results arrive when finished events "
                    "are settled."}


# ------------------------------------------------------------------------------------------- search
@router.get("/api/search")
def search(q: str = ""):
    q = q.strip()
    if len(q) < 2:
        return {"events": [], "predictions": []}
    like = f"%{q}%"
    db = get_db()
    events = db.query("SELECT id, sport, league, start_time, home, away, status FROM events WHERE home LIKE ? OR "
                      "away LIKE ? OR league LIKE ? ORDER BY start_time DESC LIMIT 15", (like, like, like))
    preds = db.query("SELECT id, event_id, event_label, market, selection, line, odds, qualified, result, start_time "
                     "FROM predictions WHERE event_label LIKE ? ORDER BY start_time DESC LIMIT 15", (like,))
    for p in preds:
        p["selection_label"] = selection_label(p["market"], p["selection"], p["line"])
    return {"events": events, "predictions": preds}


# ------------------------------------------------------------------------------------------- odds intelligence
@router.get("/api/odds/intel")
def odds_intel(hours: int = 72):
    db = get_db()
    out, margins, with_ref, with_ab, tests = [], [], 0, 0, 0
    for e in upcoming_events(db, hours, sport="football"):
        snaps = db.query("SELECT market, selection, line, odds, captured_at FROM odds_snapshots WHERE event_id=? AND origin<>'simulated' "
                         "ORDER BY captured_at, id", (e["id"],))
        sel: dict[tuple, dict] = {}
        for s in snaps:
            k = (s["market"], s["selection"], s["line"])
            d = sel.setdefault(k, {"market": k[0], "selection": k[1], "line": k[2], "opening": s["odds"],
                                   "first_seen": s["captured_at"], "n": 0})
            d.update(current=s["odds"], last_seen=s["captured_at"])
            d["n"] += 1
        q = odds_quality.assess(db, e, reference=consensus(db, e["id"]))
        for k, p in q.prices.items():
            if k not in sel:                       # simulated prices have no history here, but they are shown as what they are
                sel[k] = {"market": k[0], "selection": k[1], "line": k[2], "opening": p.odds, "current": p.odds,
                          "first_seen": p.captured_at, "last_seen": p.seen_at, "n": 1}
            sel[k].update(status=p.status, origin=p.origin, age_hours=round(p.age_hours, 1), availability=p.availability,
                          reasons=p.reasons, snapshot_id=p.snapshot_id, last_seen=p.seen_at)
        ref = for_event(db, e["id"], "reference_odds")
        cons, real = {}, e["source"] != odds_quality.SIM_SOURCE       # a test match is shown, but not counted
        tests += not real
        if ref:
            with_ref += real
            for m, s_, ln, prob, nb, spread in ref[0]["payload"]["consensus"]:
                cons[(m, s_, ln)] = (prob, nb)
        else:                                     # The Odds API is optional; the archive has the other bookmakers too
            c = consensus(db, e["id"])
            with_ref += bool(c) and real
            cons = {k: (v["prob"], v["n_books"]) for k, v in (c or {}).get("consensus", {}).items()}
        with_ab += q.status in odds_quality.USABLE
        mk: dict[tuple, list] = {}
        for d in sel.values():
            d["movement_pct"] = round((d["current"] / d["opening"] - 1) * 100, 2)
            d["selection_label"] = selection_label(d["market"], d["selection"], d["line"])
            c = cons.get((d["market"], d["selection"], d["line"]))
            if c:
                d.update(reference_prob=c[0], reference_books=c[1], reference_fair_odds=1 / c[0],
                         ev_vs_reference=c[0] * d["current"] - 1)
            mk.setdefault((d["market"], d["line"]), []).append(d)
        markets = []
        for (m, ln), ds in mk.items():
            need = MARKETS.get(m, {}).get("selections", [])
            complete = m in COMPLETE_MARKETS and {d["selection"] for d in ds} >= set(need) and len(need) > 0
            mq = q.markets.get((m, ln))
            complete = complete and bool(mq and mq.comparable)     # prices seen apart or contradicting each other have no margin
            margin = (sum(1 / d["current"] for d in ds if d["selection"] in need) - 1) if complete else None
            if margin is not None and all(d.get("status") in odds_quality.USABLE for d in ds if d["selection"] in need):
                margins.append(margin)
            markets.append({"market": m, "line": ln, "margin": margin, "selections": ds, "problems": mq.problems if mq else []})
        out.append({"id": e["id"], "label": e["label"], "sport": e["sport"], "league": e["league"],
                    "start_time": e["start_time"], "markets": markets, "price_status": q.status, "issues": q.issues,
                    "reference": ref[0]["payload"]["books"] if ref else None,
                    "reference_collected_at": ref[0]["collected_at"] if ref else None,
                    "market_move": market_moves(db, e["id"]), "expected_close": expected_close(db, e["id"])})
    return {"events": out, "summary": {"events": len(out) - tests, "test_events": tests, "with_admiralbet": with_ab, "with_reference": with_ref,
                                       "avg_margin": float(np.mean(margins)) if margins else None,
                                       "markets_with_margin": len(margins)}}


@router.get("/api/odds/quality")
def odds_quality_overview(hours: int = 72):
    """ODDS_DATA_QUALITY: how many matches have a real, manual, simulated, stale or no AdmiralBet price, and every problem."""
    return odds_quality.overview(get_db(), max(1, min(int(hours), 24 * 30)))


@router.get("/api/odds/quality/{event_id}")
def odds_quality_event(event_id: int):
    db = get_db()
    e = db.one("SELECT * FROM events WHERE id=?", (event_id,))
    if not e:
        raise HTTPException(404, "event not found")
    return {**odds_quality.assess(db, e, reference=consensus(db, event_id)).to_dict(), "definitions": odds_quality.DEFINITIONS,
            "checks": db.query("SELECT * FROM price_checks WHERE event_id=? ORDER BY id DESC", (event_id,)),
            "start_changes": db.query("SELECT changed_at, old_start, new_start FROM event_start_history WHERE event_id=? ORDER BY id",
                                      (event_id,))}


@router.post("/api/odds/price-check")
def odds_price_check(body: dict = Body(...)):
    """What the user really saw at AdmiralBet for a stored price: the same, another price, or nothing."""
    try:
        actual = body.get("actual_odds")
        return odds_quality.record_check(get_db(), int(body.get("snapshot_id") or 0), str(body.get("outcome") or ""),
                                         None if actual in (None, "") else float(str(actual).replace(",", ".")), str(body.get("note") or ""))
    except KeyError:
        raise HTTPException(404, "price not found")
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------------------------------- value views
@router.get("/api/value/views")
def value_views(limit: int = 10):
    now = datetime.now(timezone.utc).isoformat()
    rows = [_pred(p) for p in get_db().query("SELECT * FROM predictions WHERE qualified=1 AND sport='football' AND result IS NULL AND "
                                             "start_time > ? ORDER BY start_time", (now,))]
    def cons(p):   # conservative ranking (audit phase 4); rows from before phase 4 have no conservative EV
        return (-9.0 if p.get("ev_conservative") is None else p["ev_conservative"], p["ev"])

    by_event: dict[int, dict] = {}
    for p in rows:
        b = by_event.get(p["event_id"])
        if b is None or cons(p) > cons(b):
            by_event[p["event_id"]] = p
    singles = sorted(by_event.values(), key=cons, reverse=True)[:limit]
    value = sorted(rows, key=cons, reverse=True)[:limit]
    return {"best_singles": singles, "best_value": value, "qualified_open": len(rows),
            "note": "Best singles: the strongest qualified selection per event (one per match). Best value: all "
                    "qualified selections. Both are ranked by the EV at the conservative probability (lower end of "
                    "the uncertainty interval), then by the estimated EV; both are estimates with uncertainty."}


# ------------------------------------------------------------------------------------------- performance center
def _real_bets(db) -> dict:
    rows = db.query("SELECT * FROM user_bets ORDER BY id")
    settled = [r for r in rows if r["status"] in ("won", "lost")]
    # the P&L recorded at settlement (it uses the payout odds of a ticket with a void leg, audit L3)
    pnl = sum(r["pnl"] if r["pnl"] is not None else
              (r["stake"] * (r["total_odds"] - 1) if r["status"] == "won" else -r["stake"]) for r in settled)
    staked = sum(r["stake"] for r in settled)
    out = {"n_total": len(rows), "n_open": sum(r["status"] == "open" for r in rows), "n_settled": len(settled),
           "staked_settled": round(staked, 2), "profit": round(pnl, 2),
           "open_exposure": round(sum(r["stake"] for r in rows if r["status"] == "open"), 2)}
    if len(settled) < 30:
        out.update(yield_=INSUFFICIENT, win_rate=INSUFFICIENT)
    else:
        out.update(yield_=pnl / staked if staked else None,
                   win_rate=sum(r["status"] == "won" for r in settled) / len(settled))
    return out


@router.get("/api/performance/center")
def performance_center():
    db = get_db()
    bts = []
    for sport in ("football", "tennis", "basketball"):
        r = db.one("SELECT id, created_at, model_version, metrics_json FROM backtest_runs WHERE sport=? ORDER BY id "
                   "DESC LIMIT 1", (sport,))
        if r:
            bts.append({"sport": sport, "id": r["id"], "created_at": r["created_at"],
                        "model_version": r["model_version"], "metrics": _j(r["metrics_json"], {})})
    return {
        "backtest": {"label": "BACKTEST - simulated on historical data with walk-forward validation. Not money.",
                     "runs": bts},
        "paper": {"label": "PAPER - simulated forward bets recorded before kick-off, never placed. Not money.",
                  "stats": paper_stats(db)},
        "paper_consensus": {"label": "PAPER - second strategy (AdmiralBet price above the market consensus), measured "
                                     "separately. Not money.",
                            "rule": RULE_TEXT, "stats": paper_stats(db, strategy=CONSENSUS_PRICE)},
        "paper_predicted_close": {"label": "PAPER - third strategy (AdmiralBet price above the expected closing price), measured "
                                           "separately. Not money.",
                                  "rule": CLOSE_RULE_TEXT, "stats": paper_stats(db, strategy=PREDICTED_CLOSE)},
        "real": {"label": "REAL - bets you reported placing yourself on AdmiralBet. Actual money.",
                 "stats": _real_bets(db)},
        "tracked": {"label": "TRACKED PREDICTIONS - accuracy of every qualified prediction (flat 1 unit).",
                    "stats": performance(db)},
    }


# ------------------------------------------------------------------------------------------- discovery
def _p_from_summary(s: dict) -> float | None:
    from scipy.stats import norm
    ci, y = s.get("yield_ci95"), s.get("yield")
    if not ci or y is None or ci[0] is None or ci[1] is None or any(isinstance(v, float) and math.isnan(v) for v in ci):
        return None
    se = (ci[1] - ci[0]) / (2 * 1.96)
    return float(norm.sf(y / se)) if se > 0 else None


@router.get("/api/research/discovery")
def discovery(alpha: float = 0.05):
    """Scans segments (league, market, season of the latest backtests; league and market of settled paper bets)
    for positive yield, with Benjamini-Hochberg and Bonferroni correction for the number of segments tested."""
    from scipy.stats import norm
    db = get_db()
    segs = []
    for r in db.query("SELECT b.id, b.sport, b.report_json FROM backtest_runs b JOIN (SELECT sport, MAX(id) mid FROM "
                      "backtest_runs GROUP BY sport) m ON b.id=m.mid"):
        betting = (_j(r["report_json"], {}) or {}).get("betting", {})
        for dim, groups in betting.items():
            if not dim.startswith("by_") or not isinstance(groups, dict):
                continue
            for name, s in groups.items():
                if isinstance(s, dict) and s.get("n_bets", 0) >= MIN_SEGMENT_BETS:
                    p = _p_from_summary(s)
                    if p is not None:
                        segs.append({"source": "backtest", "sport": r["sport"], "dimension": dim[3:], "segment": str(name),
                                     "n": s["n_bets"], "yield": s["yield"], "ci95": s.get("yield_ci95"), "p": p})
    settled = db.query("SELECT sport, league, market, odds_taken, status FROM paper_bets WHERE strategy='model_value' "
                       "AND status IN ('won','lost')")
    for dim in ("league", "market"):
        groups: dict[tuple, list] = {}
        for b in settled:
            groups.setdefault((b["sport"], b[dim]), []).append(b["odds_taken"] - 1 if b["status"] == "won" else -1.0)
        for (sport, name), pnl in groups.items():
            if len(pnl) >= MIN_SEGMENT_BETS:
                a = np.array(pnl)
                se = a.std(ddof=1) / math.sqrt(len(a))
                if se > 0:
                    segs.append({"source": "paper", "sport": sport, "dimension": dim, "segment": str(name), "n": len(a),
                                 "yield": float(a.mean()), "ci95": [float(a.mean() - 1.96 * se), float(a.mean() + 1.96 * se)],
                                 "p": float(norm.sf(a.mean() / se))})
    q = benjamini_hochberg([s["p"] for s in segs]) if segs else []
    m = len(segs)
    for s, qq in zip(segs, q):
        s["q_bh"] = qq
        s["p_bonferroni"] = min(1.0, s["p"] * m)
        s["discovery"] = qq <= alpha and s["yield"] > 0
    segs.sort(key=lambda s: s["p"])
    return {"tested": m, "alpha": alpha, "min_segment_bets": MIN_SEGMENT_BETS, "segments": to_jsonable(segs),
            "discoveries": [s for s in segs if s["discovery"]],
            "method": "One-sided test of yield > 0 per segment; p-values corrected for the number of segments "
                      "(Benjamini-Hochberg FDR, Bonferroni shown for reference). A discovery is a hypothesis to test "
                      "forward on paper, never an instruction to bet; backtest segments share data with model "
                      "selection, so only paper results can confirm one."}


# ------------------------------------------------------------------------------------------- saved items
@router.get("/api/saved")
def saved_list():
    rows = get_db().query("SELECT * FROM saved_items ORDER BY id DESC")
    for r in rows:
        r["payload"] = _j(r.pop("payload_json"), None)
    return rows


@router.post("/api/saved")
def saved_add(body: dict = Body(...)):
    kind, title = str(body.get("kind", "")), str(body.get("title", "")).strip()[:200]
    if kind not in ("match", "report", "prediction") or not title:
        raise HTTPException(400, "kind must be match|report|prediction and title is required")
    ref = body.get("ref_id")
    db = get_db()
    dup = db.one("SELECT id FROM saved_items WHERE kind=? AND IFNULL(ref_id,-1)=IFNULL(?,-1)", (kind, ref))
    if dup:
        return {"id": dup["id"], "duplicate": True}
    return {"id": db.insert("saved_items", dict(kind=kind, ref_id=ref, title=title,
                                                 payload_json=json.dumps(body.get("payload")), created_at=utcnow()))}


@router.delete("/api/saved/{sid}")
def saved_delete(sid: int):
    get_db().execute("DELETE FROM saved_items WHERE id=?", (sid,))
    return {"deleted": sid}


# ------------------------------------------------------------------------------------------- exports
EXPORTS = {
    "predictions": "SELECT id, created_at, sport, league, event_label, start_time, market, selection, line, odds, "
                   "implied_prob, fair_market_prob, model_prob, adjusted_prob, ev, confidence, data_quality, qualified, "
                   "result, closing_odds, model_version, json_extract(details_json, '$.price.status') AS price_status FROM predictions "
                   "ORDER BY start_time DESC",
    "value_bets": "SELECT id, sport, league, event_label, start_time, market, selection, line, odds, model_prob, "
                  "adjusted_prob, conservative_prob, ev, ev_conservative, confidence, data_quality FROM predictions "
                  "WHERE qualified=1 ORDER BY start_time DESC",
    "paper_bets": "SELECT id, created_at, sport, league, event_label, start_time, market, selection, line, odds_taken, "
                  "model_prob, adjusted_prob, ev, status, closing_odds, clv, pnl_flat, strategy, hash FROM paper_bets ORDER BY id",
    "tickets": "SELECT id, run_id, created_at, category, total_odds, est_prob, est_ev, suggested_stake, status, result, "
               "legs_json FROM tickets ORDER BY id DESC",
    "real_bets": "SELECT id, ticket_id, created_at, stake, total_odds, status FROM user_bets ORDER BY id",
    "agent_runs": "SELECT id, started_at, finished_at, status, trigger, usage_json, decision_json FROM agent_runs "
                  "ORDER BY id DESC",
}


def _csv(name: str) -> str:
    if name not in EXPORTS:
        raise HTTPException(404, f"unknown export; choose one of {sorted(EXPORTS)}")
    rows = get_db().query(EXPORTS[name])
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return buf.getvalue()


def _save(filename: str, data: bytes) -> dict:
    d = CONFIG.data_dir / "exports"
    d.mkdir(parents=True, exist_ok=True)
    p = d / filename
    p.write_bytes(data)
    return {"path": str(p), "bytes": len(data), "folder": str(d)}


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


@router.get("/api/export/{name}.csv")
def export_download(name: str):
    return Response(_csv(name), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}-{_stamp()}.csv"'})


@router.post("/api/export/{name}")
def export_save(name: str):
    return _save(f"{name}-{_stamp()}.csv", _csv(name).encode("utf-8-sig"))


def build_report_pdf(run_id: int | None = None) -> bytes:
    db = get_db()
    run = db.one("SELECT * FROM analysis_runs WHERE id=?", (run_id,)) if run_id else \
        db.one("SELECT * FROM analysis_runs WHERE status IN ('ok','failed') ORDER BY id DESC LIMIT 1")
    r = Report("AdmiralBet Analyst - analysis report", DISCLAIMER)
    r.h1("AdmiralBet Analyst - analysis report")
    if not run:
        r.p("No analysis has been run yet.")
        return r.build()
    s = _j(run["summary_json"], {}) or {}
    r.p(f"Run #{run['id']} started {run['started_at']} - status {run['status']}.")
    if s.get("error"):
        r.p(f"The run did not complete: {s['error']}. No selection is recommended from it.")
    r.h2("Decision")
    if s.get("no_bet", True):
        r.p("NO QUALIFIED BETS. No selection met every statistical requirement. Not playing is the correct decision.")
    r.p(f"Events found {s.get('events_found', 0)}, analysed {s.get('events_analysed', 0)}, skipped "
        f"{s.get('events_skipped', 0)}; selections evaluated {s.get('selections_evaluated', 0)}; qualified "
        f"{s.get('qualified_bets', 0)}; sent to manual review {len(s.get('sent_to_review') or [])}.")
    preds = db.query("SELECT * FROM predictions WHERE run_id=? AND qualified=1 ORDER BY ev DESC", (run["id"],))
    if preds:
        r.h2("Qualified selections (review and confirm each one manually)")
        r.table(["Event", "Selection", "Odds", "Est. prob", "EV", "Conf"],
                [[p["event_label"], selection_label(p["market"], p["selection"], p["line"]), f"{p['odds']:.2f}",
                  f"{p['adjusted_prob'] * 100:.1f}%", f"{p['ev'] * 100:+.1f}%", f"{p['confidence']:.0f}"] for p in preds],
                [34, 20, 6, 9, 7, 5])
    tks = db.query("SELECT * FROM tickets WHERE run_id=? ORDER BY category, est_ev DESC", (run["id"],))
    if tks:
        r.h2("Tickets")
        for t in tks:
            legs = _j(t["legs_json"], [])
            stake = f"{t['suggested_stake']:.2f}" if t["suggested_stake"] else "not suggested"
            r.p(f"{t['category']}: total odds {t['total_odds']:.2f}, estimated probability {t['est_prob'] * 100:.1f}%, "
                f"EV {t['est_ev'] * 100:+.1f}%, suggested stake {stake}.")
            for lg in legs:
                r.mono(f"  - {lg.get('event_label', lg.get('event', ''))}: {lg.get('selection_label', '')} @ "
                       f"{lg.get('odds', '')}")
    if s.get("sent_to_review"):
        r.h2("Sent to manual review by the Final Decision agent")
        for d in s["sent_to_review"]:
            r.p(f"{d['event']} - {d['selection']}: " + "; ".join(d["reasons"]))
    if s.get("skipped"):
        r.h2("Skipped events")
        r.table(["Event", "Sport", "Reason"], [[k.get("event"), k.get("sport"), k.get("reason")]
                                               for k in s["skipped"][:60]], [32, 10, 48])
    r.h2("Important")
    r.p(DISCLAIMER + " Probabilities come only from validated statistical models; past results do not guarantee "
        "future results.")
    return r.build()


@router.get("/api/report/pdf")
def report_pdf_download(run_id: int | None = None):
    return Response(build_report_pdf(run_id), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="analysis-report-{_stamp()}.pdf"'})


@router.post("/api/report/pdf")
def report_pdf_save(run_id: int | None = None):
    return _save(f"analysis-report-{_stamp()}.pdf", build_report_pdf(run_id))


# ------------------------------------------------------------------------------------------- explanations
def explain(p: dict, db) -> dict:
    p = _pred(p)
    d, rs = p["details"] or {}, p["reasons"] or {}
    pts = [f"AdmiralBet offers {p['selection_label']} at {p['odds']:.2f}, which implies {p['implied_prob'] * 100:.1f}%."]
    if p.get("fair_market_prob"):
        pts.append(f"Removing the bookmaker margin, AdmiralBet's own prices imply {p['fair_market_prob'] * 100:.1f}%.")
    pts.append(f"The {p['sport']} model ({p['model_version']}) estimates {p['model_prob'] * 100:.1f}%; blended with the "
               f"market according to the model's validated evidence, the final estimate is "
               f"{p['adjusted_prob'] * 100:.1f}%.")
    pts.append(f"Estimated EV at these odds: {p['ev'] * 100:+.1f}% per unit staked (an estimate with uncertainty).")
    u = rs.get("uncertainty") or {}
    if u.get("prob_interval") and u.get("ev_interval"):
        lo, hi = u["prob_interval"]
        elo, ehi = u["ev_interval"]
        pts.append(f"Uncertainty: over the 95% range of the model weight and the de-vig methods the probability lies "
                   f"between {lo * 100:.1f}% and {hi * 100:.1f}%, so the EV lies between {elo * 100:+.1f}% and "
                   f"{ehi * 100:+.1f}%. The conservative EV (lower end) is the one used for ranking and stakes.")
    m = d.get("market") or {}
    if m.get("reference_prob"):
        pts.append(f"The consensus of {m['reference_books']} other bookmaker(s) implies {m['reference_prob'] * 100:.1f}% "
                   f"(fair odds {m['reference_fair_odds']:.2f}); EV against that consensus "
                   f"{m['ev_vs_reference'] * 100:+.1f}%.")
    inj = d.get("injuries") or {}
    if inj.get("status") == "ok":
        pts.append(f"Injury report (API-Football): {len(inj.get('home_missing', []))} missing for the home side, "
                   f"{len(inj.get('away_missing', []))} for the away side. The model does not price absences.")
    verdict = ("Qualified: it passed every statistical filter and the final cross-checks. Review it and decide "
               "yourself; nothing is placed automatically." if p["qualified"] else
               "Not recommended because: " + "; ".join(str(r).rstrip(". ") for r in rs.get("reasons", [])[:6]) + ".")
    sources = [f"AdmiralBet odds: {o['source']} (last captured {o['t']})" for o in db.query(
        "SELECT source, MAX(captured_at) t FROM odds_snapshots WHERE event_id=? GROUP BY source", (p["event_id"],))]
    mp = (d.get("mapping") or {})
    if mp.get("dataset"):
        sources.append(f"Statistics: {mp['dataset']} ({mp.get('home')} vs {mp.get('away')})")
    sources += [f"{x['kind']}: {x['source']} (collected {x['collected_at']})" for x in for_event(db, p["event_id"])
                if x["kind"] != "reference_odds_batch"]
    return {"id": p["id"], "title": f"{p['event_label']}: {p['selection_label']}", "points": pts, "verdict": verdict,
            "rationale": rs.get("rationale"), "notes": rs.get("notes", []), "sources": sources,
            "gates": rs.get("gates"), "evidence_grade": rs.get("evidence_grade"),
            "grade_notes": rs.get("grade_notes", []), "disclaimer": DISCLAIMER}


@router.get("/api/explain/{pid}")
def explain_prediction(pid: int):
    db = get_db()
    p = db.one("SELECT * FROM predictions WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    return explain(p, db)


@router.get("/api/llm/status")
def llm_status():
    return llm_explainer.status(get_db())


@router.post("/api/explain/{pid}/ai")
def explain_prediction_ai(pid: int):
    """Optional plain-language summary of the computed explanation. Display text only."""
    db = get_db()
    p = db.one("SELECT * FROM predictions WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    return llm_explainer.summarize(db, pid, explain(p, db))
