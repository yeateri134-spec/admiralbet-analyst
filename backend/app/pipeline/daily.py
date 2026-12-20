"""Daily Analysis: offers -> mapping -> models -> value -> ranking -> tickets -> report.

Every skipped event is reported with its reason. Nothing is invented: an event
without a statistical mapping, a fitted model or a complete market is skipped.
"""
from __future__ import annotations

import json
import traceback
from collections import Counter
from datetime import datetime, timezone

import pandas as pd

from ..data_collection.admiralbet.providers import AdmiralBetWebProvider, ProviderNotReady
from ..data_collection.http import SourceError
from ..data_collection.sports_data.names import NameMatcher, league_code, load_user_aliases
from ..data_collection.store import latest_odds, store_offers, upcoming_events
from ..db import Database, utcnow
from ..odds_monitor.monitor import check_value_changes, detect_moves, first_seen_map
from ..probability_engine.basketball.model import BasketballModel
from ..probability_engine.football.model import FootballArtifact, FootballModel
from ..probability_engine.tennis.model import TennisModel
from ..risk_management.risk import RiskManager
from ..learning.paper import record_qualified
from ..ticket_builder.builder import NO_BET_MESSAGE, build_tickets
from ..value_detection.engine import BetCandidate, best_per_event, evaluate_event, rank_candidates
from .context import active_artifacts, load_datasets
from .training import to_jsonable

GRAND_SLAMS = ("australian open", "french open", "roland garros", "wimbledon", "us open")


class Mapper:
    """Maps bookmaker events onto the statistical datasets."""

    def __init__(self, datasets: dict):
        self.aliases = load_user_aliases().get("teams", {})
        fb = datasets["football"]
        self.fb_recent = fb[fb["date"] >= fb["date"].max() - pd.Timedelta(days=500)] if not fb.empty else fb
        self.fb_teams = {lg: sorted(set(g["home"]) | set(g["away"])) for lg, g in self.fb_recent.groupby("league")} \
            if not fb.empty else {}
        self.fb_all = NameMatcher(sorted({t for ts in self.fb_teams.values() for t in ts}), self.aliases)
        tn = datasets["tennis"]
        self.tn = tn[tn["date"] >= tn["date"].max() - pd.Timedelta(days=730)] if not tn.empty else tn
        players = sorted(set(self.tn["winner"]) | set(self.tn["loser"])) if not tn.empty else []
        self.tn_players = NameMatcher(players, self.aliases, cutoff=0.9)
        self.tn_tournaments = NameMatcher(sorted(self.tn["tournament"].dropna().unique()) if not tn.empty else [])
        bb = datasets["basketball"]
        self.bb = NameMatcher(sorted(set(bb["home"]) | set(bb["away"])) if not bb.empty else [], self.aliases)

    def football(self, ev: dict) -> tuple[dict | None, str]:
        code = league_code(ev.get("league"))
        if code and code in self.fb_teams:
            m = NameMatcher(self.fb_teams[code], self.aliases)
            h, sh, _ = m.match(ev["home"])
            a, sa, _ = m.match(ev["away"])
        else:
            h, sh, _ = self.fb_all.match(ev["home"])
            a, sa, _ = self.fb_all.match(ev["away"])
            if h and a:
                lh = [lg for lg, ts in self.fb_teams.items() if h in ts]
                la = [lg for lg, ts in self.fb_teams.items() if a in ts]
                common = [lg for lg in lh if lg in la]
                code = common[0] if len(common) == 1 else None
                if code is None:
                    return None, "teams found but not in one common league dataset"
        if not code:
            return None, f"league '{ev.get('league')}' not covered by football datasets"
        if not h or not a:
            return None, f"team names not matched unambiguously ({ev['home']}: {h}, {ev['away']}: {a})"
        return {"dataset": "football-data.co.uk", "league": code, "home": h, "away": a,
                "match_scores": [sh, sa]}, "ok"

    def tennis(self, ev: dict) -> tuple[dict | None, str]:
        p1, s1, _ = self.tn_players.match(ev["home"])
        p2, s2, _ = self.tn_players.match(ev["away"])
        if not p1 or not p2:
            return None, f"players not matched ({ev['home']}: {p1}, {ev['away']}: {p2})"
        extra = ev.get("extra", {})
        surface, best_of, tour = extra.get("surface"), extra.get("best_of"), None
        rows = self.tn[(self.tn["winner"] == p1) | (self.tn["loser"] == p1)]
        if not rows.empty:
            tour = rows["tour"].mode().iloc[0]
        t, _, _ = self.tn_tournaments.match(ev.get("league") or "")
        if t is not None:
            tr = self.tn[self.tn["tournament"] == t]
            if tour:
                tr = tr[tr["tour"] == tour]
            if not tr.empty:
                surface = surface or tr.sort_values("date")["surface"].iloc[-1]
                best_of = best_of or int(tr["best_of"].mode().iloc[0])
        if not surface:
            return None, "surface unknown (add a 'surface' column on import)"
        return {"dataset": "tennis-data.co.uk", "league": t, "home": p1, "away": p2, "surface": surface,
                "best_of": int(best_of or 3), "tour": tour, "match_scores": [s1, s2]}, "ok"

    def basketball(self, ev: dict) -> tuple[dict | None, str]:
        h, _, _ = self.bb.match(ev["home"])
        a, _, _ = self.bb.match(ev["away"])
        if not h or not a:
            return None, "teams not found in basketball dataset (no dataset configured?)"
        return {"dataset": "basketball-csv", "league": ev.get("league"), "home": h, "away": a}, "ok"


def _upsert_prediction(db: Database, run_id: int, c: BetCandidate) -> None:
    now = utcnow()
    existing = db.one("SELECT id, first_qualified_at, result FROM predictions WHERE event_id=? AND market=? AND "
                      "selection=? AND IFNULL(line,-999)=IFNULL(?,-999)", (c.event_id, c.market, c.selection, c.line))
    row = dict(run_id=run_id, sport=c.sport, league=c.league, event_label=c.event_label, start_time=c.start_time,
               odds=c.odds, implied_prob=c.implied_prob, fair_market_prob=c.fair_market_prob, model_prob=c.model_prob,
               adjusted_prob=c.adjusted_prob, ev=c.ev, confidence=c.confidence, data_quality=c.data_quality,
               risk_score=c.risk_score, value_score=c.value_score, qualified=int(c.qualified),
               reasons_json=json.dumps({"reasons": c.reasons, "notes": c.notes, "rationale": c.rationale}),
               details_json=json.dumps(to_jsonable(c.details)), model_version=c.model_version, updated_at=now)
    if existing:
        if existing["result"] is not None:
            return
        if c.qualified and not existing["first_qualified_at"]:
            row.update(first_qualified_at=now, first_qualified_odds=c.odds)
        sets = ",".join(f"{k}=?" for k in row)
        db.execute(f"UPDATE predictions SET {sets} WHERE id=?", (*row.values(), existing["id"]))
    else:
        row.update(event_id=c.event_id, created_at=now, market=c.market, selection=c.selection, line=c.line)
        if c.qualified:
            row.update(first_qualified_at=now, first_qualified_odds=c.odds)
        db.insert("predictions", row)


def run_daily_analysis(db: Database, hours_ahead: int = 72, log=print) -> dict:
    settings = db.get_settings()
    run_id = db.insert("analysis_runs", dict(started_at=utcnow(), status="running"))
    lines: list[str] = []

    def L(msg: str):
        lines.append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}")
        log(msg)

    try:
        if settings["risk.system_stopped"]:
            raise RuntimeError("System is stopped (kill switch). Re-enable it in Settings to run analysis.")
        # 1) offers from automatic providers (manual imports are already stored)
        web = AdmiralBetWebProvider(settings)
        if web.enabled:
            try:
                r = store_offers(db, web.fetch_offers())
                L(f"AdmiralBet web: {r}")
            except (ProviderNotReady, SourceError) as e:
                L(f"AdmiralBet web source unavailable: {e}")
        events = upcoming_events(db, hours_ahead)
        L(f"{len(events)} upcoming AdmiralBet events in the next {hours_ahead}h")
        # 2) data + models
        data = load_datasets()
        arts = active_artifacts(db)
        now = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
        models: dict = {}
        # only leagues the active model was validated on (other downloaded leagues are research data)
        fb_data = data["football"]
        fa = arts["football"]["artifact"] if arts["football"] else None
        val_leagues = (getattr(fa, "metrics", {}) or {}).get("leagues") or list(settings["sources.football_leagues"])
        if not fb_data.empty:
            fb_data = fb_data[fb_data["league"].isin(val_leagues)]
        if not fb_data.empty:
            models["football"] = FootballModel(fb_data, fa if isinstance(fa, FootballArtifact) else None)
            models["football"].prepare(now)
        if not data["tennis"].empty:
            ta = arts["tennis"]["artifact"] if arts["tennis"] else None
            models["tennis"] = TennisModel(data["tennis"], calibrator=(ta or {}).get("calibrator"))
            models["tennis"].prepare(now)
            models["tennis_evidence"] = (ta or {}).get("evidence")
        if not data["basketball"].empty:
            models["basketball"] = BasketballModel(data["basketball"])
            models["basketball"].prepare(now)
        L("models ready: " + ", ".join(k for k in ("football", "tennis", "basketball") if k in models)
          + f" | active versions: { {k: (v or {}).get('version') for k, v in arts.items()} }")
        mapper = Mapper(data)
        skipped: list[dict] = []
        cands: list[BetCandidate] = []
        analysed = 0
        for ev in events:
            sport = ev["sport"]
            model = models.get(sport)
            if model is None:
                skipped.append({"event": ev["label"], "sport": sport, "reason": f"no {sport} dataset/model available"})
                continue
            mapping, why = getattr(mapper, sport)(ev)
            if mapping is None:
                skipped.append({"event": ev["label"], "sport": sport, "reason": why})
                continue
            db.execute("INSERT OR REPLACE INTO event_mapping(event_id, dataset, league, home, away, match_info_json) "
                       "VALUES (?,?,?,?,?,?)", (ev["id"], mapping["dataset"], mapping.get("league"), mapping["home"],
                                                mapping["away"], json.dumps(mapping)))
            kickoff = pd.Timestamp(datetime.fromisoformat(ev["start_time"])).tz_convert(None)
            offered = latest_odds(db, ev["id"])
            if sport == "football":
                pred = model.predict(mapping["league"], mapping["home"], mapping["away"], kickoff)
                evidence = model.artifact.evidence
            elif sport == "tennis":
                pred = model.predict(mapping.get("league"), mapping["home"], mapping["away"], kickoff,
                                     surface=mapping["surface"], best_of=mapping["best_of"])
                evidence = models.get("tennis_evidence")
            else:
                lines_ = {"TOTAL": sorted({o.line for o in offered if o.market == "TOTAL"}),
                          "SPREAD": sorted({o.line for o in offered if o.market == "SPREAD"})}
                pred = model.predict(ev.get("league"), mapping["home"], mapping["away"], kickoff, lines=lines_)
                evidence = None
            if pred is None:
                skipped.append({"event": ev["label"], "sport": sport, "reason": "insufficient historical data for model"})
                continue
            analysed += 1
            pred.details["mapping"] = mapping
            cs = evaluate_event(ev, offered, pred, settings, evidence=evidence,
                                first_seen_odds=first_seen_map(db, ev["id"]),
                                sport_backtested=(sport != "basketball"))
            if not cs:
                skipped.append({"event": ev["label"], "sport": sport,
                                "reason": "no offered market that the model prices"})
            for c in cs:
                _upsert_prediction(db, run_id, c)
            cands += cs
        ranked = rank_candidates(cands)
        qualified = [c for c in ranked if c.qualified]
        new_paper = record_qualified(db, qualified, settings)
        best = best_per_event(cands)
        tk = build_tickets(best, settings)
        risk = RiskManager(db)
        stored_tickets = 0
        for cat, tickets in tk["tickets"].items():
            for t in tickets:
                stake = risk.suggest_stake(t.suggested_stake_fraction)
                db.insert("tickets", dict(run_id=run_id, created_at=utcnow(), category=cat,
                                          legs_json=json.dumps(t.legs), total_odds=t.total_odds, est_prob=t.est_prob,
                                          est_ev=t.est_ev, suggested_stake=stake,
                                          risks_json=json.dumps({"risks": t.risks, "assumptions": t.assumptions,
                                                                 "pessimistic_ev": t.pessimistic_ev,
                                                                 "prob_method": t.prob_method})))
                stored_tickets += 1
        changes = check_value_changes(db, settings["filter.min_ev"])
        moves = detect_moves(db)
        rejection_reasons = Counter(r.split(" - ")[0].split(":")[0][:80] for c in ranked if not c.qualified
                                    for r in c.reasons)
        summary = {
            "run_id": run_id, "events_found": len(events), "events_analysed": analysed, "events_skipped": len(skipped),
            "skipped": skipped, "selections_evaluated": len(cands), "qualified_bets": len(qualified),
            "qualified_events": len(best), "tickets": stored_tickets, "new_paper_bets": new_paper,
            "avg_model_confidence": round(sum(c.confidence for c in cands) / len(cands), 1) if cands else None,
            "message": tk["message"] if not qualified else (tk["message"] or None),
            "no_bet": not qualified, "top_rejection_reasons": rejection_reasons.most_common(8),
            "value_changes": changes, "odds_moves": moves[:50], "risk": risk.status(),
        }
        if not qualified:
            summary["message"] = NO_BET_MESSAGE
        L(f"analysed {analysed}, skipped {len(skipped)}, qualified {len(qualified)}, tickets {stored_tickets}")
        db.execute("UPDATE analysis_runs SET finished_at=?, status='ok', summary_json=?, log=? WHERE id=?",
                   (utcnow(), json.dumps(to_jsonable(summary)), "\n".join(lines), run_id))
        return summary
    except Exception as e:  # noqa: BLE001 - report every failure in the run record
        L(f"FAILED: {e}")
        db.execute("UPDATE analysis_runs SET finished_at=?, status='failed', summary_json=?, log=? WHERE id=?",
                   (utcnow(), json.dumps({"error": str(e)}), "\n".join(lines) + "\n" + traceback.format_exc(), run_id))
        return {"run_id": run_id, "error": str(e)}
