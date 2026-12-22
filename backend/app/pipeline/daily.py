"""Daily Analysis building blocks (event mapping, prediction storage) and its entry point.

The run itself is performed by the agent orchestrator (app.agents): offers -> data quality -> models ->
value -> market reference -> injuries -> final decision -> tickets -> report.

Every skipped event is reported with its reason. Nothing is invented: an event
without a statistical mapping, a fitted model or a complete market is skipped.
"""
from __future__ import annotations

import json

import pandas as pd

from ..data_collection.sports_data.names import NameMatcher, league_code, load_user_aliases
from ..db import Database, utcnow
from ..value_detection.engine import BetCandidate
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
        elif code:
            # a known league without local data must never borrow another league's data (relegated clubs overlap)
            return None, f"league {code} ({ev.get('league')}) is known, but its results are not downloaded"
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


HISTORY_FIELDS = ("odds", "implied_prob", "fair_market_prob", "model_prob", "adjusted_prob", "ev", "confidence",
                  "data_quality", "qualified", "model_version", "conservative_prob", "ev_conservative")


def _r(x, n=6):
    return None if x is None else round(float(x), n)


def _explain(c: BetCandidate) -> dict:
    """The explanation stored with a prediction: rejection reasons, the seven gates, the evidence grade and the
    uncertainty interval (audit phase 4)."""
    from ..ticket_builder.quality import reasons_against, reasons_for
    out = {"reasons": c.reasons, "notes": c.notes, "rationale": c.rationale}
    if getattr(c, "gates", None):
        out.update(gates=c.gates, **{"for": reasons_for(c), "against": reasons_against(c)})
    if getattr(c, "evidence_grade", None):
        out["evidence_grade"] = c.evidence_grade
        out["grade_notes"] = list(getattr(c, "grade_notes", []) or [])
    if getattr(c, "prob_interval", None):
        out["uncertainty"] = {
            "prob_interval": [_r(x) for x in c.prob_interval], "ev_interval": [_r(x) for x in c.ev_interval],
            "fair_prob_range": [_r(x) for x in c.fair_prob_range] if c.fair_prob_range else None,
            "model_weight": _r(c.model_weight, 4), "model_weight_lo": _r(c.model_weight_lo, 4),
            "model_weight_hi": _r(getattr(c, "model_weight_hi", None), 4),
            "validation_status": c.validation_status, "devig_method": c.devig_method,
            "fair_odds": _r(c.fair_odds, 4), "market_disagreement": _r(c.market_disagreement),
            "rank_score": c.rank_score}
    return out


def upsert_prediction(db: Database, run_id: int, c: BetCandidate) -> None:
    """`predictions` holds the latest pre-match state of a selection (TRACKED). Every state that differs from the
    previous one is also appended to `prediction_history`, which cannot be edited or deleted, so the original
    prediction and the first qualification (time and odds) are never lost or rewritten."""
    now = utcnow()
    existing = db.one("SELECT id, first_qualified_at, result FROM predictions WHERE event_id=? AND market=? AND "
                      "selection=? AND IFNULL(line,-999)=IFNULL(?,-999)", (c.event_id, c.market, c.selection, c.line))
    row = dict(run_id=run_id, sport=c.sport, league=c.league, event_label=c.event_label, start_time=c.start_time,
               odds=c.odds, implied_prob=c.implied_prob, fair_market_prob=c.fair_market_prob, model_prob=c.model_prob,
               adjusted_prob=c.adjusted_prob, ev=c.ev, confidence=c.confidence, data_quality=c.data_quality,
               risk_score=c.risk_score, value_score=c.value_score, qualified=int(c.qualified),
               conservative_prob=_r(getattr(c, "conservative_prob", None)),
               ev_conservative=_r(getattr(c, "ev_conservative", None)),
               reasons_json=json.dumps(to_jsonable(_explain(c))),
               details_json=json.dumps(to_jsonable(c.details)), model_version=c.model_version, updated_at=now)
    with db.tx():
        if existing:
            if existing["result"] is not None:
                return
            if c.qualified and not existing["first_qualified_at"]:
                row.update(first_qualified_at=now, first_qualified_odds=c.odds)
            sets = ",".join(f"{k}=?" for k in row)
            db.execute(f"UPDATE predictions SET {sets} WHERE id=?", (*row.values(), existing["id"]))
            pid = int(existing["id"])
        else:
            row.update(event_id=c.event_id, created_at=now, market=c.market, selection=c.selection, line=c.line)
            if c.qualified:
                row.update(first_qualified_at=now, first_qualified_odds=c.odds)
            pid = db.insert("predictions", row)
        last = db.one(f"SELECT {', '.join(HISTORY_FIELDS)} FROM prediction_history WHERE prediction_id=? "
                      "ORDER BY id DESC LIMIT 1", (pid,))
        state = {k: row[k] for k in HISTORY_FIELDS}
        if last is None or any(_differs(last[k], state[k]) for k in HISTORY_FIELDS):
            db.insert("prediction_history", dict(prediction_id=pid, recorded_at=now, run_id=run_id,
                                                 reasons_json=row["reasons_json"], **state))


def _differs(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return a is not b
        return abs(float(a) - float(b)) > 1e-12
    return a != b


def run_daily_analysis(db: Database, hours_ahead: int = 72, log=print, trigger: str = "manual") -> dict:
    """Runs the full multi-agent analysis (see app.agents). Kept as the single entry point used by the API,
    the scheduler and the CLI."""
    from ..agents.orchestrator import Orchestrator
    return Orchestrator(db).run(hours_ahead=hours_ahead, trigger=trigger, log=log)
