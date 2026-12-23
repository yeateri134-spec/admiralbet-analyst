"""The analysis agents, in their fixed order (PIPELINE). Each runs at most once per run: there is no loop.

Only `value_detection` turns model output into probabilities and qualifies selections. Every later agent can
only add information or make a selection MORE conservative (the orchestrator checks this after each step).
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from ..core import secrets as secrets_mod
from ..data_collection.admiralbet.providers import ACTIVE_SPORTS
from ..data_collection.archive import MIN_CONSENSUS_BOOKS, consensus, consensus_json, goal_prices, store_market
from ..data_collection import odds_quality
from ..data_collection.sports_data.names import NameMatcher, load_user_aliases, normalize
from ..data_collection.store import upcoming_events
from ..db import utcnow
from ..intelligence import players as player_reports
from ..learning import consensus_strategy
from ..learning.consensus_strategy import CONSENSUS_MIN_EV
from ..learning.paper import record_qualified, strategy_validated
from ..learning.reports import INSUFFICIENT, performance
from ..odds_monitor.monitor import check_value_changes, detect_moves, first_seen_map
from ..pipeline import context as data_ctx
from ..pipeline.daily import Mapper, upsert_prediction
from ..pipeline.training import to_jsonable
from ..probability_engine.basketball.model import BasketballModel
from ..probability_engine.football.model import FootballArtifact, FootballModel
from ..probability_engine.football import market_goals
from ..probability_engine.tennis.model import TennisModel
from ..providers import api_football, the_odds_api
from ..providers.base import ProviderError, QuotaExceeded
from ..providers.provenance import latest, record
from ..research.holdout import evaluate as holdout
from ..research.studies import correlation_studies
from ..risk_management.risk import RiskManager
from ..ticket_builder.builder import EXPERIMENTAL_STAKE, NO_BET_MESSAGE, build_research_tickets, build_tickets, open_exposure
from ..ticket_builder.quality import REFERENCE_MAX_AGE_H
from ..value_detection.engine import (best_per_event, evaluate_event, evidence_grade, fail_gate, note_gate,
                                      rank_candidates)
from .base import Agent, AgentContext, AgentSkip, Contract, StepResult

PIPELINE: list[Agent] = []
PRICE_MISSING = "ADMIRALBET PRICE MISSING"
PRICE_STALE = "ADMIRALBET PRICE STALE"


def agent(**kw):
    def deco(fn):
        PIPELINE.append(Agent(Contract(**kw), fn))
        return fn
    return deco


def _utc(s: str) -> datetime:
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------- 1 risk gate
@agent(name="risk_gate", title="Risk Manager (pre-run)",
       role="Checks the kill switch, budget and loss limits before anything runs. A stopped system stops the run.",
       provides=("risk_status",), timeout_s=15, critical=True)
def risk_gate(ctx: AgentContext) -> StepResult:
    st = RiskManager(ctx.db).status()
    if ctx.settings["risk.system_stopped"]:
        return StepResult("failed", error="System is stopped (kill switch). Re-enable it in Settings to run analysis.")
    w = list(st.get("warnings", []))
    return StepResult("warning" if w else "ok", output={"risk_status": st}, warnings=w,
                      summary={"stake_suggestions": "enabled" if st["can_suggest"] else "disabled",
                               "budget": st["budget"]})


# ------------------------------------------------------------------------------------------- 2 offer
@agent(name="odds_ingestion", title="Odds Intelligence: AdmiralBet offer",
       role="Loads the upcoming matches and the stored AdmiralBet prices (automatic feed or manual import). Matches "
            "without an AdmiralBet price are kept for the reference analysis and never recommended.",
       requires=("hours_ahead",), provides=("events",), timeout_s=120)
def odds_ingestion(ctx: AgentContext) -> StepResult:
    w: list[str] = []
    events = upcoming_events(ctx.db, int(ctx.get("hours_ahead")))
    priced = {r["event_id"] for r in ctx.db.query("SELECT DISTINCT event_id FROM odds_snapshots WHERE withdrawn_at IS NULL")}
    max_h = float(ctx.settings["decision.max_odds_age_hours"])
    for e in events:
        ctx.check()
        e["priced"] = e["id"] in priced
        # one status per match (odds_quality): an old, simulated or unconfirmed price is not an AdmiralBet price to act on
        e["price_status"] = odds_quality.assess(ctx.db, e, max_age_h=max_h).status if e["priced"] else odds_quality.MISSING
    by_status = Counter(e["price_status"] for e in events)
    n_priced = sum(by_status[s] for s in odds_quality.USABLE)
    if not events:
        w.append("No upcoming matches in the window: no fixtures found yet and no AdmiralBet offer imported.")
    elif not n_priced and not any(e["priced"] for e in events):
        w.append(f"{PRICE_MISSING} for all {len(events)} upcoming match(es): reference analysis only, NO BET.")
    elif not n_priced:
        w.append(f"No usable AdmiralBet price for any of {len(events)} upcoming match(es) ("
                 + ", ".join(f"{s}: {n}" for s, n in by_status.items()) + "): NO BET.")
    return StepResult("warning" if w else "ok", output={"events": events}, warnings=w,
                      summary={"events": len(events), "with_admiralbet_price": n_priced, "price_status": dict(by_status),
                               "by_sport": dict(Counter(e["sport"] for e in events)), "window_hours": int(ctx.get("hours_ahead"))})


# ------------------------------------------------------------------------------------------- 3 models
@agent(name="model_loader", title="Statistical Research: model loader",
       role="Loads the statistical datasets and the active (validated) model versions.",
       provides=("models", "mapper", "model_versions", "datasets_status"), timeout_s=300)
def model_loader(ctx: AgentContext) -> StepResult:
    s = ctx.settings
    data = data_ctx.load_datasets()
    arts = data_ctx.active_artifacts(ctx.db)
    now = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    models: dict = {}
    w: list[str] = []
    # a model file that does not match its registered checksum was not unpickled (context.active_artifacts);
    # that sport gets no model at all in this run, so nothing about it can be recommended (fail closed)
    broken = [k for k, v in arts.items() if v and v.get("integrity") == "checksum mismatch"]
    for k in broken:
        w.append(f"The {k} model file does not match the checksum recorded at registration; it was not loaded and "
                 f"{k} is skipped in this run. Retrain the model (Settings, Data & Models) or restore a backup.")
        data = {**data, k: data[k].iloc[0:0]}
    fb = data["football"]
    fa = arts["football"]["artifact"] if arts["football"] else None
    val_leagues = (getattr(fa, "metrics", {}) or {}).get("leagues") or list(s["sources.football_leagues"])
    if not fb.empty:
        fb = fb[fb["league"].isin(val_leagues)]
    if not fb.empty:
        models["football"] = FootballModel(fb, fa if isinstance(fa, FootballArtifact) else None)
        models["football"].prepare(now)
    ctx.check()
    if "tennis" in ACTIVE_SPORTS and not data["tennis"].empty:
        ta = arts["tennis"]["artifact"] if arts["tennis"] else None
        models["tennis"] = TennisModel(data["tennis"], calibrator=(ta or {}).get("calibrator"))
        models["tennis"].prepare(now)
        models["tennis_evidence"] = (ta or {}).get("evidence")
    ctx.check()
    if "basketball" in ACTIVE_SPORTS and not data["basketball"].empty:
        models["basketball"] = BasketballModel(data["basketball"])
        models["basketball"].prepare(now)
    status = {}
    for sport, df in data.items():
        if sport not in ACTIVE_SPORTS:
            continue
        if df is None or df.empty:
            status[sport] = {"rows": 0, "last_date": None}
        else:
            status[sport] = {"rows": int(len(df)), "last_date": str(df["date"].max().date())}
    versions = {k: (v or {}).get("version") for k, v in arts.items()}
    ready = [k for k in ("football", "tennis", "basketball") if k in models]
    if not ready:
        w.append("No statistical datasets available: download data first (Settings, Data & Models).")
    integrity = {k: (v or {}).get("integrity") for k, v in arts.items() if v}
    return StepResult("warning" if w else "ok", warnings=w,
                      output={"models": models, "mapper": Mapper(data), "model_versions": versions,
                              "datasets_status": status},
                      summary={"models_ready": ready, "active_versions": versions, "artifact_integrity": integrity})


# ------------------------------------------------------------------------------------------- 4 data quality
def price_key(market: str, selection: str, line) -> str:
    return f"{market}|{selection}|{'' if line is None else format(float(line), 'g')}"


@agent(name="data_quality", title="Data Quality",
       role="Checks how old each AdmiralBet price and each statistical dataset is, and flags stale inputs.",
       requires=("events", "datasets_status"), provides=("quality",), timeout_s=60)
def data_quality(ctx: AgentContext) -> StepResult:
    now = datetime.now(timezone.utc)
    max_h = float(ctx.settings["decision.max_odds_age_hours"])
    max_d = int(ctx.settings["decision.max_dataset_age_days"])
    per_event, issues = {}, []
    for e in ctx.get("events"):
        ctx.check()
        # Per selection, from when that price was last SEEN on offer (an unchanged price is still a current price). A fresh
        # price of one market says nothing about the age of another.
        q = odds_quality.assess(ctx.db, e, now=now, max_age_h=max_h, reference=consensus(ctx.db, e["id"], now=now)) if e["priced"] else None
        issues += q.issues if q else []
        per_event[e["id"]] = {"odds_age_hours": q.age_hours if q else None, "status": q.status if q else odds_quality.MISSING,
                              "stale_odds": q is None or not any(p.age_hours <= max_h and p.availability != "withdrawn" for p in q.prices.values()),
                              "n_odds": len(q.prices) if q else 0, "missing": not e["priced"],
                              "selections": {price_key(*k): {"age_hours": round(p.age_hours, 1), "stale": p.age_hours > max_h, "status": p.status}
                                             for k, p in (q.prices if q else {}).items()},
                              "issues": [f"{i['title']}: {i['detail']}" for i in q.issues if i["level"] != "info"] if q else []}
    datasets = {}
    for sport, st in ctx.get("datasets_status").items():
        age_d = (date.today() - date.fromisoformat(st["last_date"])).days if st["last_date"] else None
        datasets[sport] = {**st, "age_days": age_d, "stale": age_d is not None and age_d > max_d}
    w = []
    n_stale = sum(v["stale_odds"] and not v["missing"] for v in per_event.values())
    n_missing = sum(v["missing"] for v in per_event.values())
    codes = Counter(i["code"] for i in issues if i["level"] == "error")
    if codes:
        w.append("Problems found in AdmiralBet prices: " + ", ".join(f"{odds_quality.ISSUES[c].lower()} ({n})" for c, n in codes.items()))
    if n_stale:
        w.append(f"{n_stale} event(s) have AdmiralBet prices older than {max_h:g}h")
    for sport, d in datasets.items():
        if d["stale"]:
            w.append(f"{sport} dataset last updated {d['age_days']} days ago (limit {max_d})")
    events_by_sport = Counter(e["sport"] for e in ctx.get("events"))
    for sport in ACTIVE_SPORTS:
        if events_by_sport.get(sport) and not datasets.get(sport, {}).get("rows"):
            w.append(f"{events_by_sport[sport]} {sport} event(s) but no {sport} dataset")
    return StepResult("warning" if w else "ok", warnings=w,
                      output={"quality": {"events": per_event, "datasets": datasets}},
                      summary={"events_checked": len(per_event), "stale_prices": n_stale,
                               "missing_prices": n_missing, "price_issues": dict(Counter(i["code"] for i in issues)),
                               "price_issue_list": issues[:50],
                               "stale_datasets": [k for k, d in datasets.items() if d["stale"]]})


# ------------------------------------------------------------------------------------------- 5 sport agents
def _sport_agent(sport: str):
    def fn(ctx: AgentContext) -> StepResult:
        events = [e for e in ctx.get("events") if e["sport"] == sport]
        out_p, out_s = f"preds:{sport}", f"skipped:{sport}"
        if not events:
            return StepResult("skipped", output={out_p: [], out_s: []}, summary={"reason": f"no {sport} events"})
        models, mapper = ctx.get("models"), ctx.get("mapper")
        model = models.get(sport)
        if model is None:
            sk = [{"event": e["label"], "event_id": e["id"], "sport": sport,
                   "reason": f"no {sport} dataset/model available"} for e in events]
            return StepResult("skipped", output={out_p: [], out_s: sk},
                              summary={"reason": f"no {sport} dataset/model", "events": len(events)})
        preds, skipped = [], []
        max_h = float(ctx.settings["decision.max_odds_age_hours"])
        for ev in events:
            ctx.check()
            mapping, why = getattr(mapper, sport)(ev)
            if mapping is None:
                skipped.append({"event": ev["label"], "event_id": ev["id"], "sport": sport, "reason": why})
                continue
            ctx.db.execute("INSERT OR REPLACE INTO event_mapping(event_id, dataset, league, home, away, "
                           "match_info_json) VALUES (?,?,?,?,?,?)",
                           (ev["id"], mapping["dataset"], mapping.get("league"), mapping["home"], mapping["away"],
                            json.dumps(mapping)))
            kickoff = pd.Timestamp(_utc(ev["start_time"])).tz_convert(None)
            offered = odds_quality.assess(ctx.db, ev, max_age_h=max_h, reference=consensus(ctx.db, ev["id"])).offered()
            if sport == "football":
                pred = model.predict(mapping["league"], mapping["home"], mapping["away"], kickoff)
                evidence = holdout.attach(ctx.db, ctx.get("model_versions").get("football"), model.artifact.evidence)
            elif sport == "tennis":
                pred = model.predict(mapping.get("league"), mapping["home"], mapping["away"], kickoff,
                                     surface=mapping["surface"], best_of=mapping["best_of"])
                evidence = holdout.attach(ctx.db, None, models.get("tennis_evidence"))
            else:
                lines = {"TOTAL": sorted({o.line for o in offered if o.market == "TOTAL"}),
                         "SPREAD": sorted({o.line for o in offered if o.market == "SPREAD"})}
                pred = model.predict(ev.get("league"), mapping["home"], mapping["away"], kickoff, lines=lines)
                evidence = None
            if pred is None:
                skipped.append({"event": ev["label"], "event_id": ev["id"], "sport": sport,
                                "reason": "insufficient historical data for model"})
                continue
            pred.details["mapping"] = mapping
            preds.append({"event": ev, "pred": pred, "evidence": evidence, "offered": offered})
        return StepResult("ok", output={out_p: preds, out_s: skipped},
                          summary={"events": len(events), "modelled": len(preds), "skipped": len(skipped),
                                   "experimental": sport == "basketball"})
    return fn


for _sport, _title, _role in (
        ("football", "Football Intelligence",
         "Maps football events to the dataset and prices them with the validated Dixon-Coles based model."),
        ("tennis", "Tennis Intelligence", "Maps players and prices matches with the surface Elo model."),
        ("basketball", "Basketball Intelligence",
         "Experimental rating model. Never qualifies a bet until it has a walk-forward backtest.")):
    if _sport not in ACTIVE_SPORTS:
        continue
    agent(name=f"{_sport}_intel", title=_title, role=_role, requires=("events", "models", "mapper", "model_versions"),
          provides=(f"preds:{_sport}", f"skipped:{_sport}"), timeout_s=300)(_sport_agent(_sport))


@agent(name="other_sports", title="Other Sports",
       role="Lists stored matches of other sports. The app analyses football only, they are never recommended.",
       requires=("events",), provides=("skipped:other",), timeout_s=10)
def other_sports(ctx: AgentContext) -> StepResult:
    ev = [e for e in ctx.get("events") if e["sport"] not in ACTIVE_SPORTS]
    sk = [{"event": e["label"], "event_id": e["id"], "sport": e["sport"],
           "reason": "OUT OF SCOPE: the app analyses football only"} for e in ev]
    return StepResult("ok" if ev else "skipped", output={"skipped:other": sk},
                      summary={"events": len(ev), "by_sport": dict(Counter(e["sport"] for e in ev))})


# ------------------------------------------------------------------------------------------- 6 value
@agent(name="value_detection", title="Value Detection",
       role="Turns model output into calibrated, market-shrunk probabilities and applies the value filter. "
            "The only agent that sets probabilities or qualifies a selection.",
       requires=("events",), sets_probabilities=True, timeout_s=300,
       optional=tuple(f"preds:{s}" for s in sorted(ACTIVE_SPORTS))
       + tuple(f"skipped:{s}" for s in sorted(ACTIVE_SPORTS)) + ("skipped:other",),
       provides=("candidates", "skipped", "analysed"))
def value_detection(ctx: AgentContext) -> StepResult:
    cands, analysed, errors, unpriced = [], 0, [], []
    skipped = [x for k in ctx.contract.optional if k.startswith("skipped:") for x in ctx.opt(k, [])]
    from ..research.lab import degraded
    worse = degraded(ctx.db)
    for sport in sorted(ACTIVE_SPORTS):
        for p in ctx.opt(f"preds:{sport}", []):
            ctx.check()
            ev = p["event"]
            if not ev.get("priced", True):
                skipped.append({"event": ev["label"], "event_id": ev["id"], "sport": sport,
                                "reason": f"{PRICE_MISSING}: compared with other bookmakers only, no value check"})
                continue
            analysed += 1
            try:
                cs = evaluate_event(ev, p["offered"], p["pred"], ctx.settings, evidence=p["evidence"],
                                    first_seen_odds=first_seen_map(ctx.db, ev["id"]),
                                    sport_backtested=(sport != "basketball"), unpriced=unpriced)
            except Exception as e:  # one malformed event must not abort the whole run
                errors.append({"event": ev["label"], "event_id": ev["id"], "sport": sport,
                               "error": f"{type(e).__name__}: {e}"})
                skipped.append({"event": ev["label"], "event_id": ev["id"], "sport": sport,
                                "reason": f"evaluation error, event skipped ({type(e).__name__})"})
                continue
            if not cs:
                skipped.append({"event": ev["label"], "event_id": ev["id"], "sport": sport,
                                "reason": "no offered market with a fair price that the model prices"})
            if worse and sport == "football":
                why = f"Model drift (study #{worse['study_id']}): {worse['headline']}"
                for c in cs:
                    c.qualified = False
                    c.reasons = [why] + c.reasons
                    fail_gate(c, "model_validation", why)
            cands += cs
    ranked = rank_candidates(cands)
    return StepResult("warning" if errors else "ok",
                      output={"candidates": ranked, "skipped": skipped, "analysed": analysed},
                      summary={"events_analysed": analysed, "selections_evaluated": len(ranked),
                               "passed_value_filter": sum(c.qualified for c in ranked),
                               "unpriced_selections": len(unpriced), "unpriced": unpriced[:50],
                               "event_errors": errors},
                      warnings=[f"{e['event']}: {e['error']}" for e in errors])


# ------------------------------------------------------------------------------------------- 7 reference odds
@agent(name="reference_odds", title="Odds Intelligence: market reference",
       role="Other bookmakers' prices for the upcoming matches as a de-vigged consensus: from the odds archive and, when "
            "enabled with a key, fresh from The Odds API. Reference only: never stored or shown as AdmiralBet odds.",
       requires=("events", "candidates"), provides=("reference",), timeout_s=120, max_api_calls=10)
def reference_odds(ctx: AgentContext) -> StepResult:
    events = ctx.get("events")
    reference = {}
    for ev in events:
        c = consensus(ctx.db, ev["id"])
        if c:
            reference[ev["id"]] = c
    from_archive = len(reference)
    live, why = {}, None
    try:
        live, w, extra = _live_reference(ctx, events)
    except AgentSkip as e:
        w, extra, why = [], {}, str(e)
    for eid, r in live.items():                 # newer prices replace older archived ones; the age is the real one
        if eid not in reference or _utc(r["as_of"]) >= _utc(reference[eid]["as_of"]):
            reference[eid] = {**r, "source": "The Odds API",
                              "age_hours": round((datetime.now(timezone.utc) - _utc(r["as_of"])).total_seconds() / 3600, 1)}
    if not reference and why:
        raise AgentSkip(f"no archived prices of at least {MIN_CONSENSUS_BOOKS} other bookmakers; {why}")
    return StepResult("warning" if w else "ok", warnings=w, output={"reference": reference},
                      summary={"events_with_consensus": len(reference), "from_archive": from_archive,
                               "from_the_odds_api": len(live), "the_odds_api": why or "used", **extra})


def _live_reference(ctx: AgentContext, events: list[dict]) -> tuple[dict, list[str], dict]:
    s = ctx.settings
    if not s["providers.the_odds_api.enabled"]:
        raise AgentSkip("The Odds API is disabled (Data Providers page)")
    key = secrets_mod.get_secret("the_odds_api")
    if not key:
        raise AgentSkip("no The Odds API key stored (Settings, API keys)")
    sport_keys = [k for k in s["providers.the_odds_api.sport_keys"] if isinstance(k, str)]
    if not sport_keys:
        raise AgentSkip("no sport keys chosen for The Odds API (Data Providers page)")
    cands = ctx.get("candidates")
    target = {c.event_id for c in cands}
    if not target:
        raise AgentSkip("no priced selections to compare")
    api = the_odds_api.TheOddsAPI(ctx.db, key, ctx.meter.child(int(s["providers.the_odds_api.max_calls_per_run"])))
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=float(s["providers.the_odds_api.min_refresh_minutes"])))
    ref_events, w, quota, fetched = [], [], None, 0
    for sk in sport_keys:
        ctx.check()
        cached = latest(ctx.db, "reference_odds_batch", the_odds_api.SOURCE, sk)
        if cached and _utc(cached["collected_at"]) >= cutoff:
            batch, read_at = cached["payload"], cached["collected_at"]
        else:
            try:
                batch = api.odds(sk, s["providers.the_odds_api.regions"], s["providers.the_odds_api.markets"])
            except QuotaExceeded as e:
                w.append(str(e))
                break
            except ProviderError as e:
                w.append(f"{sk}: {e}")
                continue
            fetched += 1
            read_at = utcnow()
            quota = batch["quota"]
            record(ctx.db, "reference_odds_batch", the_odds_api.SOURCE, batch, source_ref=sk, source_ts=utcnow())
            if batch["discarded"]:
                w.append(f"{sk}: {batch['discarded']} record(s) failed validation and were discarded")
        ref_events += [{**e, "read_at": read_at} for e in batch["events"]]
    aliases = load_user_aliases().get("teams", {})
    reference, archived = {}, 0
    for ev in events:
        if ev["id"] not in target:
            continue
        start = _utc(ev["start_time"])
        window = [r for r in ref_events if abs(_utc(r["start"]) - start) <= timedelta(hours=3)]
        if not window:
            continue
        h = NameMatcher(sorted({r["home"] for r in window}), aliases).match(ev["home"])[0]
        a = NameMatcher(sorted({r["away"] for r in window}), aliases).match(ev["away"])[0]
        match = [r for r in window if r["home"] == h and r["away"] == a]
        if len(match) != 1:
            continue
        r = match[0]
        cons = the_odds_api.consensus(r, ev["sport"])
        if not cons:
            continue
        payload = {"ref_event": r["id"], "home": r["home"], "away": r["away"], "start": r["start"],
                   "books": [b["book"] for b in r["books"]], "as_of": the_odds_api.as_of(r, r["read_at"]),
                   "consensus": [[m, sel, ln, v["prob"], v["n_books"], v["spread"]] for (m, sel, ln), v in cons.items()]}
        record(ctx.db, "reference_odds", the_odds_api.SOURCE, payload, event_id=ev["id"], source_ref=r["id"],
               source_ts=r["start"])
        for b in r["books"]:                    # history for movement, consensus and closing prices
            if "admiral" in b["book"].lower():
                continue                        # a reference source is never the source of an AdmiralBet price
            s_ = store_market(ctx.db, ev["id"], provider=the_odds_api.SOURCE, bookmaker=the_odds_api.book_key(b["book"]),
                              prices=the_odds_api.archive_rows(b, ev["sport"]), seen_at=the_odds_api.seen_at(b, r["read_at"]),
                              source_ts=b.get("updated"), response_id=r["id"])
            archived += s_["new"]
            w += [f"{ev['label']}: {x}" for x in s_["issues"]]
        reference[ev["id"]] = {"consensus": cons, "books": payload["books"], "ref_event": r["id"], "as_of": payload["as_of"]}
    return reference, w, {"sport_keys": sport_keys, "requests_made": fetched, "reference_events": len(ref_events), "archived_prices": archived,
                          "matched_events": len(reference), "priced_events": len(target), "quota": quota}


# ------------------------------------------------------------------------------------------- 8 injuries
def _same_team(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


INJURY_REFRESH_H = 4.0        # the provider updates its reports about every 4 hours
INJURY_AHEAD_H = 72.0


@agent(name="injury_check", title="Injury & Lineup",
       role="Fetches the provider's reports for football matches of the next 3 days (API-Football, when enabled with a key): "
            "qualified selections first, then by kick-off, within the request limit. Context only: it can send a selection to "
            "manual review, never qualify one.",
       requires=("events", "candidates"), provides=("injuries",), timeout_s=120, max_api_calls=10)
def injury_check(ctx: AgentContext) -> StepResult:
    s = ctx.settings
    if not s["providers.api_football.enabled"]:
        raise AgentSkip("API-Football is disabled (Data Providers page)")
    key = secrets_mod.get_secret("api_football")
    if not key:
        raise AgentSkip("no API-Football key stored (Settings, API keys)")
    now = datetime.now(timezone.utc)
    qualified = {c.event_id for c in ctx.get("candidates") if c.qualified and c.sport == "football"}
    fresh = {r["event_id"] for r in ctx.db.query("SELECT event_id, MAX(collected_at) t FROM data_points WHERE kind='injury_report' "
                                                 "GROUP BY event_id") if now - _utc(r["t"]) < timedelta(hours=INJURY_REFRESH_H)}
    soon = [e for e in ctx.get("events") if e["sport"] == "football" and now < _utc(e["start_time"]) < now + timedelta(hours=INJURY_AHEAD_H)]
    order = [e["id"] for e in sorted(ctx.get("events"), key=lambda e: e["start_time"]) if e["id"] in qualified]
    order += [e["id"] for e in sorted(soon, key=lambda e: e["start_time"]) if e["id"] not in qualified and e["id"] not in fresh]
    if not order:
        raise AgentSkip("no football match of the next 3 days needs a new report")
    api = api_football.APIFootball(ctx.db, key, ctx.meter.child(int(s["providers.api_football.max_calls_per_run"])))
    events = {e["id"]: e for e in ctx.get("events")}
    aliases = load_user_aliases().get("teams", {})
    by_date: dict[str, list] = {}
    out, w = {}, []
    for eid in order:
        ctx.check()
        ev = events[eid]
        start = _utc(ev["start_time"])
        d = start.date().isoformat()
        try:
            if d not in by_date:
                by_date[d] = api.fixtures_on(d)["fixtures"]
            window = [f for f in by_date[d] if abs(_utc(f["date"]) - start) <= timedelta(hours=3)]
            h = NameMatcher(sorted({f["home"] for f in window}), aliases).match(ev["home"])[0] if window else None
            a = NameMatcher(sorted({f["away"] for f in window}), aliases).match(ev["away"])[0] if window else None
            fx = [f for f in window if f["home"] == h and f["away"] == a]
            if len(fx) != 1:
                out[eid] = {"status": "fixture_not_found"}
                w.append(f"{ev['label']}: fixture not found at API-Football (no injury check)")
                continue
            fx = fx[0]
            rep = api.injuries(fx["id"])
            if start - now <= timedelta(minutes=90):       # announced line-ups appear shortly before the start
                lu = api.lineups(fx["id"])
            else:
                lu = None
        except QuotaExceeded as e:
            w.append(str(e))
            break
        except ProviderError as e:
            w.append(f"{ev['label']}: {e}")
            continue
        inj = rep["injuries"]
        side = {"home": [i for i in inj if _same_team(i["team"], fx["home"])],
                "away": [i for i in inj if _same_team(i["team"], fx["away"])]}
        res = {"status": "ok", "fixture_id": fx["id"],
               "home_missing": [i["player"] for i in side["home"] if i["type"] == "Missing Fixture"],
               "away_missing": [i["player"] for i in side["away"] if i["type"] == "Missing Fixture"],
               "home_questionable": [i["player"] for i in side["home"] if i["type"] == "Questionable"],
               "away_questionable": [i["player"] for i in side["away"] if i["type"] == "Questionable"],
               "discarded_items": rep["discarded"]}
        record(ctx.db, "injury_report", api_football.SOURCE, {**res, "items": inj, "home": fx["home"],
                                                              "away": fx["away"]},
               event_id=eid, source_ref=str(fx["id"]))
        sides = {i["team"]: sd for sd in ("home", "away") for i in side[sd]}
        player_reports.from_provider(ctx.db, eid, inj, sides, "API-Football", utcnow())
        if lu:
            res["lineup_players"] = player_reports.from_lineup(
                ctx.db, eid, {sd: t for t in lu for sd in ("home", "away") if _same_team(t["team"], fx[sd])}, "API-Football")
        out[eid] = res
    return StepResult("warning" if w else "ok", warnings=w, output={"injuries": out},
                      summary={"qualified_football_events": len(qualified), "matches_to_check": len(order),
                               "checked": sum(1 for v in out.values() if v.get("status") == "ok")})


# ------------------------------------------------------------------------------------------- 9 market intel
@agent(name="market_intel", title="Odds Intelligence: market analysis",
       role="Annotates every priced selection with margin, price movement and, when available, the other "
            "bookmakers' consensus probability and EV against it.",
       requires=("candidates",), optional=("reference",), provides=("market_annotated",), timeout_s=60)
def market_intel(ctx: AgentContext) -> StepResult:
    reference = ctx.opt("reference", {}) or {}
    n_ref = 0
    for c in ctx.get("candidates"):
        m = {"margin": c.market_margin, "odds_movement_pct": c.odds_movement_pct}
        r = (reference.get(c.event_id) or {}).get("consensus", {}).get((c.market, c.selection, c.line))
        if r:
            n_ref += 1
            m.update(reference_prob=r["prob"], reference_books=r["n_books"], reference_spread=r["spread"],
                     reference_fair_odds=1.0 / r["prob"], ev_vs_reference=r["prob"] * c.odds - 1.0,
                     model_minus_reference=c.adjusted_prob - r["prob"],
                     reference_as_of=(reference.get(c.event_id) or {}).get("as_of"),
                     reference_age_hours=(reference.get(c.event_id) or {}).get("age_hours"),
                     reference_source=(reference.get(c.event_id) or {}).get("source"))
        c.details["market"] = m
    return StepResult("ok", output={"market_annotated": True},
                      summary={"selections": len(ctx.get("candidates")), "with_reference_price": n_ref})


# ------------------------------------------------------------------------------------------- 9b reference analysis
@agent(name="reference_analysis", title="Reference Analysis",
       role="For every modelled match, also without an AdmiralBet price: the model next to the other bookmakers' "
            "consensus and the lowest AdmiralBet price at which the paper rule would look at it. Information only: it "
            "never recommends and never changes a probability.",
       requires=("events",), optional=tuple(f"preds:{s}" for s in sorted(ACTIVE_SPORTS)) + ("reference", "quality", "analysis_run_id"),
       provides=("event_analyses",), timeout_s=60)
def reference_analysis(ctx: AgentContext) -> StepResult:
    reference, quality = ctx.opt("reference", {}) or {}, (ctx.opt("quality", {}) or {}).get("events", {})
    preds = {p["event"]["id"]: p["pred"] for s in sorted(ACTIVE_SPORTS) for p in ctx.opt(f"preds:{s}", []) or []}
    counts: Counter = Counter()
    n = 0
    for ev in ctx.get("events"):
        ctx.check()
        pred, ref = preds.get(ev["id"]), reference.get(ev["id"])
        if pred is None and ref is None:
            continue
        q = quality.get(ev["id"], {})
        st = PRICE_MISSING if not ev.get("priced", True) else PRICE_STALE if q.get("stale_odds") else "PRICED"
        counts[st] += 1
        payload = {"price_status": st, "odds_age_hours": q.get("odds_age_hours"),
                   "rows": reference_rows(pred, ref, ev["sport"]),
                   "consensus": {k: v for k, v in (consensus_json(ref) or {}).items() if k != "prices"} or None,
                   "model_available": pred is not None,
                   "note": "The consensus is the market's estimate, not a recommendation. The model has not beaten the "
                           "market out of sample; a difference between them is usually information the model lacks."}
        if ev["sport"] == "football":
            payload["goal_markets"] = market_goals.derive(goal_prices(ctx.db, ev["id"], ref))
            ec = consensus_strategy.expected_close(ctx.db, ev["id"])
            payload["expected_close"] = ec and {"probs": {k: _p(v) for k, v in ec["probs"].items()},
                                                "average": {k: _p(v) for k, v in ec["average"].items()},
                                                "books_used": ec["books_used"], "version": ec["version"]}
        prev = ctx.db.one("SELECT payload_json FROM event_analyses WHERE event_id=? ORDER BY id DESC LIMIT 1", (ev["id"],))
        raw = json.dumps(to_jsonable(payload), sort_keys=True)
        if not prev or _without_age(prev["payload_json"]) != _without_age(raw):
            ctx.db.insert("event_analyses", dict(at=utcnow(), run_id=ctx.opt("analysis_run_id"), event_id=ev["id"],
                                                 price_status=st, payload_json=raw))
        n += 1
    return StepResult("ok", output={"event_analyses": n}, summary={"events": n, "by_price_status": dict(counts),
                                                                  "with_consensus": len(reference)})


def _without_age(raw: str) -> str:
    d = json.loads(raw)
    d.pop("odds_age_hours", None)
    (d.get("consensus") or {}).pop("age_hours", None)
    return json.dumps(d, sort_keys=True)


def reference_rows(pred, ref: dict | None, sport: str) -> list[dict]:
    """1X2 (or match winner) rows: model, consensus, fair odds and the price from which the paper rule applies."""
    market, sels = ("1X2", ("1", "X", "2")) if sport == "football" else ("ML", ("1", "2"))
    out = []
    for s in sels:
        c = ((ref or {}).get("consensus") or {}).get((market, s, None))
        m = pred.probs.get((market, s, None)) if pred is not None else None
        out.append({"market": market, "selection": s, "model_prob": _p(m), "consensus_prob": _p(c["prob"]) if c else None,
                    "consensus_books": c["n_books"] if c else None,
                    "consensus_fair_odds": round(1 / c["prob"], 3) if c else None,
                    "watch_from_odds": round((1 + CONSENSUS_MIN_EV) / c["prob"], 2) if c else None,
                    "model_minus_consensus": _p(m - c["prob"]) if c and m is not None else None})
    return out


def _p(x):
    return None if x is None else round(float(x), 4)


# ------------------------------------------------------------------------------------------- 10 decision
TEAM_OF = {("1X2", "1"): "home", ("1X2", "2"): "away", ("DC", "1X"): "home", ("DC", "X2"): "away",
           ("ML", "1"): "home", ("ML", "2"): "away", ("SPREAD", "1"): "home", ("SPREAD", "2"): "away"}


def _price_age(c, quality: dict) -> dict | None:
    """Age of the price of THIS selection. The age of the match is used only when nothing is known per selection."""
    q = (quality.get("events") or {}).get(c.event_id)
    if not q or "selections" not in q:
        return q
    s = q["selections"].get(price_key(c.market, c.selection, c.line))
    return {"odds_age_hours": s["age_hours"] if s else None, "stale_odds": s is None or s["stale"]}


def contradiction_items(c, settings: dict, quality: dict, injuries: dict) -> list[tuple[str, str]]:
    """(gate, reason) pairs for which a qualified selection must NOT be recommended automatically. Pure function."""
    why: list[tuple[str, str]] = []
    q = _price_age(c, quality)
    if q and q["stale_odds"]:
        age = "unknown" if q["odds_age_hours"] is None else f"{q['odds_age_hours']}h"
        why.append(("freshness", f"AdmiralBet price age {age} exceeds {settings['decision.max_odds_age_hours']}h: "
                                 "re-check the current price"))
    d = (quality.get("datasets") or {}).get(c.sport)
    if d and d.get("stale"):
        why.append(("freshness", f"{c.sport} data last updated {d['age_days']} days ago: refresh data before "
                                 "relying on it"))
    m = c.details.get("market") or {}
    if "reference_prob" in m:
        if settings["decision.require_value_vs_reference"] and m["ev_vs_reference"] <= 0:
            why.append(("market_comparison", f"no value against the consensus of {m['reference_books']} other "
                                             f"bookmaker(s): their fair odds {m['reference_fair_odds']:.2f} vs "
                                             f"AdmiralBet {c.odds:.2f}"))
        gap = abs(m["model_minus_reference"])
        if gap > float(settings["decision.max_reference_disagreement"]):
            why.append(("market_comparison", f"model and market consensus differ by {gap * 100:.0f} points: likely "
                                             "information the model does not have"))
    inj = injuries.get(c.event_id)
    if inj and inj.get("status") == "ok":
        side = TEAM_OF.get((c.market, c.selection))
        sides = [side] if side else ["home", "away"]
        names = [n for sd in sides for n in inj.get(f"{sd}_missing", [])]
        worst = max(len(inj.get(f"{sd}_missing", [])) for sd in sides)
        if worst >= int(settings["decision.injury_review_min_missing"]):
            why.append(("data_quality", f"injury report lists {worst} missing player(s) ({', '.join(names[:4])}); "
                                        "the model does not price absences: review manually"))
    return why


def with_stored_reports(db, event_id: int, injuries: dict) -> dict:
    """Adds players who are out according to a confirmed or probable stored report. Rumours are not added."""
    st = player_reports.state(db, event_id)
    if not st["reports"]:
        return injuries
    inj = dict(injuries.get(event_id) or {})
    for sd in ("home", "away"):
        names = [p["player"] for p in st[sd] if p["availability"] == "out" and p["reliability"] in ("confirmed", "probable")]
        have = list(inj.get(f"{sd}_missing") or [])
        inj[f"{sd}_missing"] = have + [n for n in names if normalize(n) not in {normalize(x) for x in have}]
    return {**injuries, event_id: {**inj, "status": "ok"}}


def contradictions(c, settings: dict, quality: dict, injuries: dict) -> list[str]:
    """Reasons a qualified selection must NOT be recommended automatically. Pure function (tested)."""
    return [t for _, t in contradiction_items(c, settings, quality, injuries)]


def _final_checks(c, settings: dict, quality: dict) -> tuple[bool, bool]:
    """Notes on the gates for the checks that passed; returns (price age checked and fresh, consensus agrees)."""
    q = _price_age(c, quality)
    price_ok = bool(q) and q.get("odds_age_hours") is not None and not q["stale_odds"]
    if price_ok:
        note_gate(c, "freshness", f"AdmiralBet price seen {q['odds_age_hours']}h ago (limit "
                                  f"{settings['decision.max_odds_age_hours']}h)")
    d = (quality.get("datasets") or {}).get(c.sport)
    if d and not d.get("stale") and d.get("age_days") is not None:
        note_gate(c, "freshness", f"{c.sport} data {d['age_days']} days old (limit "
                                  f"{settings['decision.max_dataset_age_days']})")
    m = c.details.get("market") or {}
    ref_age = m.get("reference_age_hours")
    # an old consensus, or one of unknown age, can object but never confirm
    fresh = ref_age is not None and ref_age <= REFERENCE_MAX_AGE_H
    agrees = ("reference_prob" in m and fresh and m["ev_vs_reference"] > 0
              and abs(m["model_minus_reference"]) <= float(settings["decision.max_reference_disagreement"]))
    if agrees:
        note_gate(c, "market_comparison", f"+EV also against the consensus of {m['reference_books']} other "
                                          f"bookmaker(s) ({m['ev_vs_reference']:+.1%})")
    elif "reference_prob" in m and not fresh:
        note_gate(c, "market_comparison", "the other bookmakers' consensus is "
                                          + ("of unknown age" if ref_age is None else f"{ref_age:.0f} h old")
                                          + ": not counted as confirmation")
    elif "reference_prob" not in m:
        note_gate(c, "market_comparison", "other bookmakers' consensus not available (reference odds off or "
                                          "event not matched)")
    return price_ok, agrees


@agent(name="final_decision", title="Final Decision",
       role="Cross-checks every qualified selection against data freshness, the market consensus and injury "
            "reports. Contradictions send a selection to manual review. Returns NO BET when nothing survives.",
       requires=("candidates", "analysis_run_id"), optional=("quality", "injuries", "market_annotated"),
       provides=("final", "decision"), timeout_s=120, critical=True)
def final_decision(ctx: AgentContext) -> StepResult:
    s, cands = ctx.settings, ctx.get("candidates")
    quality, injuries = ctx.opt("quality", {}) or {}, ctx.opt("injuries", {}) or {}
    for eid in {c.event_id for c in cands if c.sport == "football"}:        # reports entered by the user count as well
        injuries = with_stored_reports(ctx.db, eid, injuries)
    before = sum(c.qualified for c in cands)
    demoted = []
    paper_ok = strategy_validated(ctx.db)
    grades: Counter = Counter()
    for c in cands:
        if not c.qualified:
            # an old price or old data is a reason of its own, also when something else already failed
            for gate, text in contradiction_items(c, s, quality, {}):
                if gate == "freshness" and not (text.startswith("AdmiralBet price age") and
                                                (c.details.get("price") or {}).get("status") == odds_quality.STALE):
                    c.reasons.append(text)
                    fail_gate(c, gate, text)
            grades[c.evidence_grade] += 1
            continue
        if c.event_id in injuries:
            c.details["injuries"] = injuries[c.event_id]
        price_ok, agrees = _final_checks(c, s, quality)
        items = contradiction_items(c, s, quality, injuries)
        if items:
            why = [t for _, t in items]
            c.qualified = False
            c.reasons = [f"Final decision: {x}" for x in why] + c.reasons
            for gate, text in items:
                fail_gate(c, gate, f"Final decision: {text}")
            demoted.append({"event": c.event_label, "market": c.market, "selection": c.selection_label,
                            "reasons": why})
        # the grade counts evidence; it is never derived from how large the model probability is
        c.evidence_grade, c.grade_notes = evidence_grade(c, s, price_age_checked=price_ok, reference_agrees=agrees,
                                                         paper_validated=paper_ok)
        grades[c.evidence_grade] += 1
    final = [c for c in cands if c.qualified]
    run_id = ctx.get("analysis_run_id")
    for c in cands:
        ctx.check()
        upsert_prediction(ctx.db, run_id, c)
    decision = {"no_bet": not final, "qualified": len(final), "demoted": demoted,
                "message": NO_BET_MESSAGE if not final else None,
                "checks_available": {"price_freshness": bool(quality), "market_consensus": any(
                    "reference_prob" in (c.details.get("market") or {}) for c in cands),
                    "injury_reports": any(v.get("status") == "ok" for v in injuries.values())}}
    return StepResult("ok", output={"final": final, "decision": decision},
                      summary={"passed_value_filter": before, "sent_to_review": len(demoted),
                               "final_qualified": len(final), "no_bet": not final,
                               "evidence_grades": dict(grades), "paper_strategy_validated": paper_ok})


# ------------------------------------------------------------------------------------------- 11 tickets
SUPERSEDE_MIN_LEAD = timedelta(minutes=10)


def _leg_start(db, leg: dict) -> datetime | None:
    raw = leg.get("start_time")
    if not raw:
        row = db.one("SELECT start_time FROM events WHERE id=?", (leg.get("event_id"),))
        raw = row["start_time"] if row else None
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def supersede_open_proposals(db, run_id, evaluated_event_ids: set, now: datetime | None = None) -> int:
    """Mark older proposals that a newer analysis replaced as 'superseded'.

    Only tickets still 'proposed' (not accepted or rejected by the user), unsettled, from another run, whose
    every leg starts more than 10 minutes from now and whose every leg's match this run evaluated again.
    The row is kept unchanged apart from its status, so the history stays auditable; settlement and the
    ticket statistics ignore superseded tickets, which prevents counting one proposal several times."""
    if not evaluated_event_ids:
        return 0
    now = now or datetime.now(timezone.utc)
    ids = []
    for t in db.query("SELECT id, legs_json FROM tickets WHERE status IN ('proposed','research') AND result IS NULL AND "
                      "(run_id IS NULL OR run_id != ?)", (run_id,)):
        try:
            legs = json.loads(t["legs_json"]) or []
        except (TypeError, ValueError):
            continue
        if not legs or any(leg.get("event_id") not in evaluated_event_ids for leg in legs):
            continue
        starts = [_leg_start(db, leg) for leg in legs]
        if any(s is None or s - now <= SUPERSEDE_MIN_LEAD for s in starts):
            continue
        ids.append(t["id"])
    n = 0
    with db.tx() as c:
        for i in ids:
            n += c.execute("UPDATE tickets SET status='superseded' WHERE id=? AND status IN ('proposed','research') AND "
                           "result IS NULL", (i,)).rowcount
    return n


@agent(name="ticket_optimizer", title="Ticket Optimization",
       role="Builds Conservative and Balanced tickets from final selections only, "
            "with correlation control, separately experimental Research combinations without a stake, and records qualified "
            "selections as paper bets (simulation).",
       requires=("final", "risk_status", "analysis_run_id"), optional=("candidates", "events", "reference", "quality", "injuries"),
       provides=("tickets", "new_paper_bets"), timeout_s=120)
def ticket_optimizer(ctx: AgentContext) -> StepResult:
    final = ctx.get("final")
    # a repeated (e.g. scheduled) run re-proposes tickets for the same matches; the older, still unconfirmed
    # proposals whose every leg this run re-evaluated are marked 'superseded' so that settlement and the
    # performance statistics count each proposal once (never deleted, never re-priced)
    superseded = supersede_open_proposals(ctx.db, ctx.get("analysis_run_id"),
                                          {c.event_id for c in ctx.opt("candidates", []) or []})
    # paper ledger: the best final selection per event, once per event (correlated selections excluded)
    new_paper = record_qualified(ctx.db, best_per_event(final), ctx.settings)
    # a separate paper strategy without a model; it never touches selections, tickets or the validation of the model
    second = consensus_strategy.record(ctx.db, ctx.opt("events", []) or [], ctx.opt("reference", {}) or {}) \
        if ctx.settings["paper.consensus_strategy"] else {"new": 0, "off": True}
    validated = strategy_validated(ctx.db)
    tk = build_tickets(best_per_event(final), ctx.settings,
                       stake_label=None if validated else EXPERIMENTAL_STAKE,
                       correlation=correlation_studies(ctx.db), open_exposure=open_exposure(ctx.db), paper_validated=validated)
    quality, injuries = ctx.opt("quality", {}) or {}, ctx.opt("injuries", {}) or {}
    for eid in {c.event_id for c in ctx.opt("candidates", []) or []}:
        injuries = with_stored_reports(ctx.db, eid, injuries)
    rs = build_research_tickets(ctx.opt("candidates", []) or [], ctx.settings, correlation_studies(ctx.db),
                                exclude=lambda c: bool(contradiction_items(c, ctx.settings, quality, injuries)))
    tk["tickets"] = {**tk["tickets"], **rs["tickets"]}
    risk = RiskManager(ctx.db)
    stored, by_cat = 0, {}
    for cat, tickets in tk["tickets"].items():
        by_cat[cat] = len(tickets)
        for t in tickets:
            ctx.db.insert("tickets", dict(
                run_id=ctx.get("analysis_run_id"), created_at=utcnow(), category=cat,
                status="research" if cat == "research" else "proposed", legs_json=json.dumps(t.legs),
                total_odds=t.total_odds, est_prob=t.est_prob, est_ev=t.est_ev,
                suggested_stake=risk.suggest_stake(t.suggested_stake_fraction),
                risks_json=json.dumps(to_jsonable({
                    "risks": t.risks, "assumptions": t.assumptions, "pessimistic_ev": t.pessimistic_ev,
                    "pessimistic_prob": t.pessimistic_prob, "growth_conservative": t.growth_conservative,
                    "stake_fraction": t.suggested_stake_fraction,
                    "prob_method": t.prob_method, "stake_label": t.stake_label, "stake_basis": t.stake_basis,
                    "why": t.why, "exposure": t.exposure, "dependence": t.dependence, "analysis": t.analysis}))))
            stored += cat != "research"
    rep = tk.get("report") or {}
    research = {"message": rs["message"], "tickets": by_cat["research"], **(rs["report"].get("profiles") or {}).get("research", {})}
    rejected = {k: sum(p["rejected"].get(k, 0) for p in rep.get("profiles", {}).values())
                for k in rep.get("reason_text", {})}
    return StepResult("ok", output={"tickets": {"stored": stored, "by_category": by_cat, "message": tk["message"]},
                                    "new_paper_bets": new_paper + second["new"]},
                      summary={"tickets": stored, "by_category": by_cat, "new_paper_bets": new_paper,
                               "consensus_paper": second,
                               "superseded_proposals": superseded, "message": tk["message"], "pool_size": tk.get("pool_size", 0),
                               "rejected_combinations": {k: v for k, v in rejected.items() if v},
                               "report": rep, "research": research})


# ------------------------------------------------------------------------------------------- 12 evaluation
@agent(name="model_evaluation", title="Model Evaluation",
       role="Reports tracked accuracy and calibration of settled predictions. Never changes model parameters.",
       provides=("evaluation",), timeout_s=60)
def model_evaluation(ctx: AgentContext) -> StepResult:
    p = performance(ctx.db)
    ev = {"status": p["status"], "settled_qualified": p["settled_qualified"],
          "total_predictions": p["total_predictions"]}
    if p["status"] != INSUFFICIENT:
        ev.update(brier=p.get("brier"), roi=p.get("roi"), win_rate=p.get("win_rate"))
    return StepResult("ok", output={"evaluation": ev}, summary=ev)


# ------------------------------------------------------------------------------------------- 13 report
@agent(name="report", title="Explanation & Report",
       role="Assembles the run report: what was analysed, what was skipped and why, the decision, alerts.",
       requires=("analysis_run_id", "events", "decision"),
       optional=("candidates", "skipped", "analysed", "tickets", "new_paper_bets", "risk_status", "evaluation",
                 "quality"),
       provides=("summary",), timeout_s=60)
def report(ctx: AgentContext) -> StepResult:
    everything = ctx.opt("candidates", []) or []
    # selections on a test price are shown with their reason, but are not counted as analysed selections
    cands = [c for c in everything if (c.details.get("price") or {}).get("status") != odds_quality.SIMULATED]
    decision = ctx.get("decision")
    final = [c for c in cands if c.qualified]
    rejection = Counter(r.split(" - ")[0].split(":")[0][:80] if not r.startswith("Final decision")
                        else r.split(":")[0] + ": " + r.split(":")[1][:60]
                        for c in cands if not c.qualified for r in c.reasons)
    tickets = ctx.opt("tickets", {}) or {}
    skipped = ctx.opt("skipped", []) or []
    summary = {
        "run_id": ctx.get("analysis_run_id"), "events_found": len(ctx.get("events")),
        "events_analysed": ctx.opt("analysed", 0), "events_skipped": len(skipped), "skipped": skipped,
        "selections_evaluated": len(cands), "selections_simulated": len(everything) - len(cands), "qualified_bets": len(final),
        "qualified_events": len({c.event_id for c in final}), "tickets": tickets.get("stored", 0),
        "new_paper_bets": ctx.opt("new_paper_bets", 0),
        "avg_model_confidence": round(sum(c.confidence for c in cands) / len(cands), 1) if cands else None,
        "no_bet": not final, "message": NO_BET_MESSAGE if not final else tickets.get("message"),
        "sent_to_review": decision.get("demoted", []), "checks_available": decision.get("checks_available", {}),
        "top_rejection_reasons": rejection.most_common(8),
        "value_changes": check_value_changes(ctx.db, ctx.settings["filter.min_ev"]),
        "odds_moves": detect_moves(ctx.db)[:50], "risk": RiskManager(ctx.db).status(),
        "evaluation": ctx.opt("evaluation"),
    }
    return StepResult("ok", output={"summary": summary},
                      summary={"no_bet": summary["no_bet"], "qualified_bets": summary["qualified_bets"],
                               "tickets": summary["tickets"]})
