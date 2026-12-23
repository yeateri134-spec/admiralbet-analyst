"""Research Lab: repeatable experiments, run by hand or on a schedule, stored append-only.

What it may do on its own: check for drift, repeat the walk-forward study on new data, train a candidate and compare it.
What it may never do: activate a model, change a threshold, or drop a result it does not like. A scheduled candidate
stays a candidate; only the owner can promote it, with a written reason in the audit log.

Every stored result carries `meta`: data set hash, feature version, model version, training / validation / test periods,
parameters, code (commit and source hash), app version, start, duration and who started it. The SHA-256 of the whole
result is stored next to it (research_studies), so an edited result is detected."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import APP_VERSION
from ..core.build_info import build_info
from ..db import Database
from ..learning.registry import active_version
from . import correlation_study, drift
from .studies import latest_study, store_study

NEW_MATCHES_RESIDUAL = 100        # a repeat on the same data would only repeat the answer
NEW_MATCHES_CANDIDATE = 300
MAX_THREADS = 2
PUBLISHED = Path(__file__).resolve().parent / "published"


@dataclass(frozen=True)
class Experiment:
    key: str
    title: str
    question: str
    protocol: str
    minutes: str
    sport: str = "football"


EXPERIMENTS = {
    "correlation": Experiment(
        "correlation", "Dependence between matches", "Do the results of different matches influence each other, so that a ticket's probability "
        "is not the product of its legs?",
        "Correlation of outcome residuals against the closing price, for pairs on the same day and 1 to 7 days apart, in the same and in "
        "different leagues; block bootstrap. The ticket builder uses the lower end of the interval, capped at zero. A pair of "
        "selections that is not measured here is never combined.", "under 1"),
    "drift": Experiment(
        "drift", "Model drift", "Has the active football model become worse on new matches than its own test promised?",
        "Rule fixed in advance: " + drift.RULE + ".", "about 2"),
    "market_residual": Experiment(
        "market_residual", "Can anything beat the market price?",
        "Does team information (Elo, goals, shots, pseudo-xG, rest) improve on the market price before the match, and is one "
        "bookmaker's price ever too high compared with the others?",
        "Season S is predicted by models fitted on earlier seasons; L2 strength and number of trees come from the last "
        "training season, never from S. Paired log loss with weekly block bootstrap, Holm correction over all models and "
        "over all leagues. Feature groups are added one by one (ablation). Every result is shown, also the bad ones.",
        "3 to 15"),
    "candidate": Experiment(
        "candidate", "Candidate football model", "Is a model retrained on all results better than the active one?",
        "Full walk-forward test, then per-match comparison with the active model on common matches (at least 1,000, 95% "
        "interval below zero). A model trained here is never activated automatically, also when it passes.", "5 to 25"),
    "tennis_features": Experiment(
        "tennis_features", "What improves the tennis forecast?",
        "Do ranking, form, opponent strength, serve and return, break points, fatigue, rest and match format add anything to the "
        "surface Elo?",
        "Year Y is predicted by models fitted on earlier years; L2 strength and number of trees come from the last training year. "
        "Every variant also corrects the confidence of the Elo, so a group is compared with the corrected Elo, not with the raw "
        "one: paired log loss, weekly block bootstrap, Holm correction. This data has no odds, so the "
        "study cannot show whether tennis beats a bookmaker, and it leads to no recommendations. Run by hand only: the archive "
        "it uses is not updated.", "2 to 5", "tennis"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def meta(*, trigger: str, started: float, dataset: dict, feature_version: str | None, model_version: str | None,
         periods: dict, parameters: dict) -> dict:
    return {"app_version": APP_VERSION, "code": build_info(), "trigger": trigger, "seconds": round(time.time() - started, 1),
            "dataset": dataset, "feature_version": feature_version, "model_version": model_version, "periods": periods,
            "parameters": parameters}


def _rows_known() -> int:
    from ..pipeline.context import load_datasets
    d = load_datasets()["football"]
    return 0 if d is None or d.empty else int(d["hg"].notna().sum())


# ------------------------------------------------------------------------------------------------ experiments
def run_drift(db: Database, trigger: str, log=print) -> dict:
    from ..pipeline.context import active_artifacts, load_datasets
    from .residual_data import dataset_fingerprint
    t0 = time.time()
    df = load_datasets()["football"]
    v = active_version(db, "football")
    art = (active_artifacts(db)["football"] or {}).get("artifact")
    if v is None or art is None or df is None or df.empty:
        raise RuntimeError("no active football model with a readable file, or no football data")
    scores = json.loads(v.get("oos_scores_json") or "null")
    res = drift.run(df, art, scores, log=log)
    res["data"] = {"sha256": dataset_fingerprint(df), "matches": int(len(df)), "local_rows": _rows_known(),
                   "period": [str(df["date"].min().date()), str(df["date"].max().date())]}
    res["meta"] = meta(trigger=trigger, started=t0, dataset=res["data"], feature_version="football-production",
                       model_version=v["version"],
                       periods={"training": f"everything up to {res.get('last_match_seen')}", "validation": None,
                                "test": res.get("period_new")},
                       parameters={"min_new": drift.MIN_NEW, "bootstrap": drift.N_BOOT, "refit_days": 7})
    return res


def run_residual(db: Database, trigger: str, log=print) -> dict:
    from . import cache, residual_data, residual_lab
    t0 = time.time()
    rates = cache.load("rates_main8")
    rep = residual_lab.run(rates=rates, log=log)
    ts = rep["test_seasons"]
    rep["data"] = {"sha256": rep["dataset_sha256"], "matches": rep["matches"], "leagues": rep["leagues"],
                   "period": rep["period"], "local_rows": _rows_known()}
    rep["meta"] = meta(trigger=trigger, started=t0, dataset=rep["data"], feature_version=residual_data.FEATURE_VERSION,
                       model_version=None,
                       periods={"training": f"for every test season: all earlier seasons (from {rep['period'][0]})",
                                "validation": "for every test season: the season just before it (L2, number of trees)",
                                "test": ts},
                       parameters={"l2_grid": residual_lab.L2_GRID, "bootstrap": residual_lab.N_BOOT,
                                   "feature_groups": residual_lab.RESIDUAL, "boosters": rep["boosters"]["used"],
                                   "trees_max": 250, "holm": "all residual models; all leagues"})
    return rep


def run_candidate(db: Database, trigger: str, log=print) -> dict:
    from ..pipeline.context import load_datasets
    from ..pipeline.training import train_football
    from .residual_data import dataset_fingerprint
    t0 = time.time()
    out = train_football(db, download=False, log=log, allow_activation=False, trigger=f"research lab, {trigger}")
    df = load_datasets()["football"]
    rep = json.loads(db.one("SELECT report_json FROM backtest_runs WHERE id=?", (out["backtest_id"],))["report_json"])
    res = {"status": out["decision"]["status"], "decision": out["decision"], "backtest_id": out["backtest_id"],
           "model_comparison_1x2": rep.get("model_comparison_1x2"), "market_baselines_1x2": rep.get("market_baselines_1x2"),
           "evidence": rep.get("evidence")}
    res["data"] = {"sha256": dataset_fingerprint(df), "matches": int(len(df)), "local_rows": _rows_known(),
                   "period": [str(df["date"].min().date()), str(df["date"].max().date())]}
    res["meta"] = meta(trigger=trigger, started=t0, dataset=res["data"], feature_version="football-production",
                       model_version=out["version"],
                       periods={"training": "for every test season: all earlier seasons",
                                "validation": "model and calibration choice on earlier evaluated seasons",
                                "test": rep.get("eval_seasons")},
                       parameters={"leagues": rep.get("leagues"), "refit_days": 7, "chosen": rep.get("chosen_1x2_model"),
                                   "chosen_nested": rep.get("chosen_1x2_model_nested")})
    return res


def run_tennis(db: Database, trigger: str, log=print) -> dict:
    from ..data_collection.sports_data.tennis_sackmann import TennisSackmann
    from . import tennis_features as tf
    t0 = time.time()
    df = TennisSackmann().load()
    if df.empty:
        raise RuntimeError("no tennis archive on this computer (Settings, Data & Models)")
    rep = tf.run(df, log=log)
    y = rep["test_years"]
    rep["data"] = {"sha256": rep["dataset_sha256"], "matches": rep["matches"], "period": rep["period"],
                   "source": "Jeff Sackmann / Tennis Abstract, CC BY-NC-SA 4.0"}
    rep["meta"] = meta(trigger=trigger, started=t0, dataset=rep["data"], feature_version=tf.FEATURE_VERSION, model_version=None,
                       periods={"training": f"for every test year: {tf.WARMUP_UNTIL} up to the year before (ratings from "
                                            f"{rep['period'][0][:4]})",
                                "validation": "for every test year: the year just before it (L2, number of trees)", "test": y},
                       parameters={"l2_grid": tf.L2_GRID, "feature_groups": tf.GROUPS, "min_matches": tf.MIN_MATCHES,
                                   "bootstrap": 2000, "holm": f"all {rep['holm_tests']} variants"})
    return rep


def run_correlation(db: Database, trigger: str, log=print) -> dict:
    from ..pipeline.context import load_datasets
    from .residual_data import dataset_fingerprint
    t0 = time.time()
    df = load_datasets()["football"]
    if df is None or df.empty:
        raise RuntimeError("no football data on this computer yet")
    res = correlation_study.run(df, log=log)
    res["data"].update(sha256=dataset_fingerprint(df), local_rows=_rows_known(), period=[res["data"]["from"], res["data"]["to"]])
    res["meta"] = meta(trigger=trigger, started=t0, dataset=res["data"], feature_version=None, model_version=None,
                       periods={"training": "none: nothing is fitted", "validation": None, "test": res["data"]["period"]},
                       parameters={"near_days": res["near_days"], "bootstrap": res["n_boot"], "version": res["version"]})
    return res


RUNNERS = {"correlation": run_correlation, "drift": run_drift, "market_residual": run_residual, "candidate": run_candidate, "tennis_features": run_tennis}


def run(db: Database, key: str, trigger: str = "manual", log=print) -> dict:
    """Runs one experiment, stores it and returns {"id", "experiment", "headline"}."""
    from ..pipeline.training import to_jsonable
    from threadpoolctl import threadpool_limits
    with threadpool_limits(MAX_THREADS):          # the user keeps working on this computer
        res = to_jsonable(RUNNERS[key](db, trigger, log))
    res["headline"] = headline(key, res)
    sid = store_study(db, key, EXPERIMENTS[key].sport, res)
    log(res["headline"])
    _report(db, key, res, sid)
    return {"id": sid, "experiment": key, "headline": res["headline"], "seconds": res["meta"]["seconds"]}


def _report(db: Database, key: str, res: dict, sid: int) -> None:
    from ..notifications import notify
    if key == "drift" and res["status"] == "DEGRADED":
        notify(db, "model", "critical", "The football model has become worse",
               res["headline"] + " Its selections cannot qualify until it is retrained and passes the test.",
               dedup_key=f"drift:{res['model_version']}", link="/models")
    if key == "candidate" and res["decision"].get("passes_criteria"):
        notify(db, "model", "warning", "A new football model passed the comparison", res["headline"],
               dedup_key=f"candidate:{sid}", link="/models")
    if key == "market_residual" and any(m["any_model_beats_market"] for m in res["markets"].values()):
        notify(db, "model", "warning", "Research result to review", res["headline"] + " Nothing was changed.",
               dedup_key=f"residual:{sid}", link="/models")


# ------------------------------------------------------------------------------------------------ reading results
def headline(key: str, r: dict) -> str:
    if key == "drift":
        if r["status"] in ("OK", "DEGRADED"):
            lo, hi = r["gap_change_ci95"]
            return (f"{'Degraded' if r['status'] == 'DEGRADED' else 'No proven degradation'}: on {r['n_new']} new matches the "
                    f"gap to the market is {r['gap_new']:+.4f} log loss, in the test it was {r['gap_reference']:+.4f} "
                    f"(change {r['gap_change']:+.4f}, 95% CI {lo:+.4f} to {hi:+.4f}).")
        return f"{r['status'].capitalize()}: {r['reason']}."
    if key == "market_residual":
        parts = []
        for mk, name in (("1x2", "1X2"), ("ou25", "O/U 2.5")):
            m = r["markets"][mk]
            win = [n for n, x in m["models"].items() if x.get("better_than_market_after_holm")]
            b = m["models"][m["lowest_log_loss_residual_model"]]
            parts.append(f"{name}: " + (f"{', '.join(win)} better than the market price after correction" if win else
                         f"no model is proven better than the market price (best {b['vs_market']['delta']:+.5f} log loss, "
                         f"{m['holm_tests']} tests)"))
        return "; ".join(parts) + f". {r['matches']:,} matches."
    if key == "correlation":
        return correlation_study.headline(r["relations"])
    if key == "candidate":
        d = r["decision"]
        return f"{d['version']}: {d['status']}. {d['reason']}."
    if key == "tennis_features":
        n = r["lowest_log_loss"]
        b = r["models"][n]
        v = b.get("vs_benchmark")
        if v is None or not b.get("better_after_holm"):
            return f"Nothing is proven better than the surface Elo. {r['evaluated']:,} test matches. Not compared with odds."
        name = {"elo+all": "Elo with all inputs", "elo+all_xgb": "Elo with all inputs, boosted trees"}.get(
            n, "Elo with " + n.removeprefix("elo+").replace("_", " and "))
        return (f"Best forecast: {name}, {v['delta']:+.4f} log loss against the corrected Elo (95% CI {v['ci95'][0]:+.4f} to "
                f"{v['ci95'][1]:+.4f}), {r['evaluated']:,} test matches. Not compared with odds, so no recommendations.")
    return ""


def condense(key: str, r: dict) -> dict:
    """What the page shows. The full result stays in the database."""
    out = {"headline": r.get("headline") or headline(key, r), "meta": r.get("meta"), "status": r.get("status")}
    if key == "market_residual":
        out["markets"] = {}
        for mk, m in r["markets"].items():
            seg = m["segments_market+all"]
            out["markets"][mk] = {
                "n": m["n"], "holm_tests": m["holm_tests"], "any_model_beats_market": m["any_model_beats_market"],
                "models": [{"name": n, "log_loss": x["log_loss"], "brier": x["brier"], "ece": x["ece"],
                            "accuracy": x["accuracy_top_pick"], "delta": (x.get("vs_market") or {}).get("delta"),
                            "ci95": (x.get("vs_market") or {}).get("ci95"), "p": (x.get("vs_market") or {}).get("p_better"),
                            "better": x.get("better_than_market_after_holm")} for n, x in m["models"].items()],
                "leagues": [{"league": lg, "n": x["n"], "delta": x["delta"], "ci95": x["ci95"],
                             "better": x["better_after_holm"]} for lg, x in m["per_league_market+all"].items()],
                "odds_bands": seg.get("odds_band")}
        sb = r.get("soft_book") or {}
        out["soft_book"] = {"pooled": {t: {k: x.get(k) for k in ("bets", "win_rate", "expected_win_rate", "yield", "yield_ci95",
                                                                 "clv", "clv_ci95", "max_drawdown_units", "profit_factor")}
                                       for t, x in (sb.get("pooled") or {}).items()},
                            "significant": (sb.get("holm") or {}).get("significant"), "tests": (sb.get("holm") or {}).get("tests"),
                            "note": sb.get("note")}
        out["period"], out["leagues"], out["test_seasons"] = r["period"], r["leagues"], r["test_seasons"]
    elif key == "drift":
        out.update({k: r.get(k) for k in ("model_version", "n_new", "n_reference", "period_new", "model_log_loss",
                                          "market_log_loss", "gap_new", "gap_reference", "gap_change", "gap_change_ci95",
                                          "calibration", "per_league", "inputs", "reason", "last_match_seen")})
    elif key == "correlation":
        out.update({k: r.get(k) for k in ("summary", "use_in_tickets", "near_days", "version")})
    elif key == "candidate":
        out.update({k: r.get(k) for k in ("decision", "backtest_id", "model_comparison_1x2", "market_baselines_1x2")})
    elif key == "tennis_features":
        out.update({k: r.get(k) for k in ("models", "benchmark", "evaluated", "test_years", "holm_tests", "note", "segments_elo+all")})
    return out


def published(key: str) -> dict | None:
    """A result produced during development and shipped with the app (condensed), so its evidence is visible at once."""
    f = PUBLISHED / f"{key}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def history(db: Database, key: str, limit: int = 20) -> list[dict]:
    out = []
    for r in db.query("SELECT id, created_at, result_sha256, json_extract(result_json,'$.headline') h, "
                      "json_extract(result_json,'$.status') s, json_extract(result_json,'$.meta.trigger') t, "
                      "json_extract(result_json,'$.meta.seconds') sec, json_extract(result_json,'$.data.matches') n "
                      "FROM research_studies WHERE kind=? ORDER BY id DESC LIMIT ?", (key, limit)):
        out.append({"id": r["id"], "created_at": r["created_at"], "sha256": r["result_sha256"], "headline": r["h"],
                    "status": r["s"], "trigger": r["t"], "seconds": r["sec"], "matches": r["n"]})
    return out


def degraded(db: Database) -> dict | None:
    """The drift result that blocks the active football model, or None. A result of another version does not count."""
    s, v = latest_study(db, "drift", "football"), active_version(db, "football")
    if not s or not v:
        return None
    if not s["integrity_ok"]:                     # fail closed: the stored text does not match its hash
        return {"study_id": s["id"], "at": s["created_at"], "headline": "The stored drift result was changed after it was "
                "written. Run the drift check again."}
    if s["result"].get("model_version") != v["version"] or s["result"].get("status") != "DEGRADED":
        return None
    return {"study_id": s["id"], "at": s["created_at"], "headline": s["result"].get("headline")}


# ------------------------------------------------------------------------------------------------ schedule
def due(db: Database, settings: dict, now: datetime | None = None) -> tuple[str | None, str]:
    """Which experiment should run next, and why (or why none)."""
    from ..pipeline.context import load_datasets
    now = now or _now()
    every, cand_every = int(settings["automation.research_days"]), int(settings["automation.candidate_days"])
    if every <= 0 and cand_every <= 0:
        return None, "switched off"
    df = load_datasets()["football"]
    if df is None or df.empty:
        return None, "no football data on this computer yet"
    rows = _rows_known()
    v = active_version(db, "football")
    waits = []

    def old_enough(kind: str, days: int) -> tuple[bool, dict | None]:
        s = latest_study(db, kind, "football")
        return (s is None or datetime.fromisoformat(s["created_at"]) <= now - timedelta(days=days)), s

    if every > 0:
        s = latest_study(db, "correlation", "football")
        if s is None or not s["integrity_ok"] or s["result"].get("version", 1) < correlation_study.VERSION:
            return "correlation", "the dependence between matches is not measured in the current form, so most combinations are refused"
    if every > 0 and v is not None:
        ok, s = old_enough("drift", every)
        cut = drift.last_seen(json.loads(v.get("oos_scores_json") or "null"))
        leagues = json.loads(v.get("params_json") or "{}").get("leagues") or list(settings["sources.football_leagues"])
        n = len(drift.new_matches(df, cut, leagues)) if cut else 0
        changed = s is None or s["result"].get("model_version") != v["version"] or s["result"]["data"]["local_rows"] != rows
        if cut and n >= drift.MIN_NEW and changed and (ok or s["result"].get("model_version") != v["version"]):
            return "drift", f"{n} new matches since the model was trained"
        waits.append(f"drift check: {n} of {drift.MIN_NEW} new matches" if n < drift.MIN_NEW else "drift check: done")
    if every > 0:
        ok, s = old_enough("market_residual", every)
        new = rows - (s["result"]["data"]["local_rows"] if s else 0)
        if ok and new >= NEW_MATCHES_RESIDUAL and df["season"].nunique() >= 3:
            return "market_residual", f"{new} matches not in the last study"
        waits.append(f"market study: {max(0, new)} of {NEW_MATCHES_RESIDUAL} new matches")
    if cand_every > 0 and v is not None:
        ok, s = old_enough("candidate", cand_every)
        cut = drift.last_seen(json.loads(v.get("oos_scores_json") or "null"))
        if cut is None and s is None:
            return "candidate", "the active model has no stored per-match test, so nothing can be compared with it"
        since = max([x for x in (cut, s["result"]["data"]["period"][1] if s else None) if x], default=None)
        new = int((df["date"] > since).sum()) if since else 0
        if ok and new >= NEW_MATCHES_CANDIDATE and datetime.fromisoformat(v["created_at"]) <= now - timedelta(days=cand_every):
            return "candidate", f"{new} matches since the last training"
        age = [datetime.fromisoformat(x) for x in (v["created_at"], s["created_at"] if s else None) if x]
        waits.append(f"candidate model: {new} of {NEW_MATCHES_CANDIDATE} new matches" if new < NEW_MATCHES_CANDIDATE else
                     f"candidate model: from {(max(age) + timedelta(days=cand_every)).date().isoformat()}")
    return None, "; ".join(waits) or "nothing due"
