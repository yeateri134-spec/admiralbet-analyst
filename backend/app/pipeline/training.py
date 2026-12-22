"""Training jobs = download data -> walk-forward backtest -> register model version."""
from __future__ import annotations

import json
import math
from datetime import date

import numpy as np

from ..backtesting.football import run_football_backtest
from ..backtesting.tennis import run_tennis_backtest
from ..data_collection.sports_data.football_data_uk import FootballDataUK, seasons_for
from ..data_collection.sports_data.tennis_data_uk import TennisDataUK
from ..data_collection.sports_data.tennis_sackmann import TennisSackmann
from ..db import Database, utcnow
from ..learning.registry import register, save_artifact
from .context import invalidate, load_datasets


def to_jsonable(o):
    if isinstance(o, dict):
        return {str(k): to_jsonable(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [to_jsonable(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def store_backtest(db: Database, sport: str, version: str, report: dict, config: dict) -> int:
    rep = to_jsonable(report)
    metrics = rep.get("betting", {}).get("overall", {})
    return db.insert("backtest_runs", dict(created_at=utcnow(), sport=sport, model_version=version,
                                           config_json=json.dumps(config), metrics_json=json.dumps(metrics),
                                           report_json=json.dumps(rep)))


def train_football(db: Database, download: bool = True, log=print, *, allow_activation: bool = True,
                   trigger: str = "manual") -> dict:
    s = db.get_settings()
    leagues = list(s["sources.football_leagues"])
    seasons = seasons_for(int(s["sources.football_seasons_back"]) + 1)   # +1: first season = DC training only
    if download:
        FootballDataUK().download(leagues, seasons, log=log)
        invalidate()
    df = load_datasets()["football"]
    df = df[df["league"].isin(leagues)]
    if df.empty:
        raise RuntimeError("No football data available. Download failed or source not reachable.")
    have = sorted(df["season"].unique())
    test_seasons = have[1:]
    log(f"Football backtest: leagues {leagues}, seasons {have}, test {test_seasons}")
    res = run_football_backtest(df, test_seasons, settings=s, log=log)
    version = res.artifact.version
    save_artifact("football", version, res.artifact)
    decision = register(db, "football", version, {"log_loss": res.artifact.metrics["1x2_log_loss"],
                                                  "n_eval": res.artifact.metrics["n_eval"]},
                        {"chosen_1x2_model": res.report["chosen_1x2_model"],
                         "nested_choice": res.report.get("chosen_1x2_model_nested"),
                         "leagues": res.report.get("leagues")},
                        oos_scores=res.oos_scores, evidence=res.artifact.evidence,
                        allow_activation=allow_activation, trigger=trigger)
    res.report["registry_decision"] = decision
    bid = store_backtest(db, "football", version, res.report, {"leagues": leagues, "seasons": have})
    log(f"Registered {version}: {decision}")
    research = run_research(db, df, log=log)
    return {"backtest_id": bid, "version": version, "decision": decision, "research": research}


def run_research(db: Database, df=None, log=print) -> dict:
    """De-vig comparison and correlation study on the local football history (stored append-only; the ticket
    builder reads the latest correlation study). A failure is reported, never hidden, and does not undo training."""
    from ..research import cache
    from ..research.studies import run_football_studies
    if df is None:
        df = load_datasets()["football"]
    if df is None or df.empty:
        return {"status": "no football data"}
    try:
        out = run_football_studies(db, df, rates=cache.load("rates_main8"), log=log)
        log(f"Research studies stored: de-vig decision: {out['devig_decision']['reason']}")
        return {"status": "ok", **out}
    except Exception as e:      # noqa: BLE001 - reported to the caller and the job log
        log(f"Research studies FAILED: {e!r}")
        return {"status": "failed", "error": repr(e)}


def train_tennis(db: Database, download: bool = True, log=print) -> dict:
    s = db.get_settings()
    back = int(s["sources.tennis_years_back"])
    this = date.today().year
    years = list(range(this - back - 1, this + 1))
    if download:
        TennisDataUK().download(years, log=log)
        invalidate()
        if load_datasets()["tennis"].empty:
            log("tennis-data.co.uk unavailable - downloading the Sackmann results archive (no odds)")
            TennisSackmann().download(years, log=log)
            invalidate()
    df = load_datasets()["tennis"]
    if df.empty:
        raise RuntimeError("No tennis data available. Download failed or source not reachable.")
    have = sorted(df["date"].dt.year.unique())
    eval_years = [y for y in have if y >= have[0] + 2]     # first two years build ratings / warm-up
    log(f"Tennis backtest: years {have}, eval {eval_years}")
    rep = run_tennis_backtest(df, eval_years, settings=s, log=log)
    if "error" in rep:
        raise RuntimeError(rep["error"])
    version = f"{rep['model_version']}-{utcnow()[:16].replace(':', '').replace('-', '')}"
    artifact = {"version": version, "calibrator": rep.get("_calibrator"), "evidence": rep["evidence"]}
    save_artifact("tennis", version, artifact)
    m = rep["model_comparison"]
    ll = m["nested"]["log_loss"]          # honest estimate (nested calibration choice)
    decision = register(db, "tennis", version, {"log_loss": ll, "n_eval": m["n"]},
                        oos_scores=rep.get("_oos_scores"), evidence=rep.get("evidence"))
    rep["registry_decision"] = decision
    rep["model_version"] = version
    bid = store_backtest(db, "tennis", version, rep, {"years": [int(y) for y in have]})
    log(f"Registered {version}: {decision}")
    return {"backtest_id": bid, "version": version, "decision": decision}
