"""Tennis research lab on Sackmann tour-level data (no odds in this source).

  python -m app.research.tennis_lab

* warm-up years 2010-2012 (ratings only), tuning years 2013-2018, evaluation years 2019+.
* parameters are chosen on the tuning years only, then all variants are compared on the
  same evaluation rows (both players with >= 20 prior matches, walkovers excluded),
  with a paired block bootstrap (weekly blocks) on per-match log loss.
* benchmark: a logistic model on the log-ranking difference fitted on earlier years only.
"""
from __future__ import annotations

import itertools
import json

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from ..backtesting.metrics import brier_binary, calibration_report, log_loss_binary
from ..data_collection.sports_data.tennis_sackmann import TennisSackmann
from ..probability_engine.tennis.model import TennisState, adjust_best_of, run_elo
from .football_lab import paired_delta

TUNE = range(2013, 2019)
MIN_MATCHES = 20


def run_variant(df: pd.DataFrame, surface_weight=0.5, k_num=250.0, k_off=5.0, k_exp=0.4) -> pd.DataFrame:
    st = TennisState(surface_weight=surface_weight, k_num=k_num, k_off=k_off, k_exp=k_exp)
    _, rec = run_elo(df, st, record=True)
    out = df[["date", "tour", "surface", "best_of", "comment", "wrank", "lrank"]].join(rec)
    out["p"] = [adjust_best_of(p, int(b)) for p, b in zip(out["p_winner_bo3"], out["best_of"])]
    out["year"] = out["date"].dt.year
    ok = (~out["comment"].astype(str).str.lower().str.startswith(("walkover", "w/o"))
          & (out["n_w"] >= MIN_MATCHES) & (out["n_l"] >= MIN_MATCHES))
    return out[ok]


def rank_benchmark(rows: pd.DataFrame) -> np.ndarray:
    """Logistic regression on log(rank_loser) - log(rank_winner), oriented randomly, fitted on prior years.

    No intercept (audit phase 7): with a random orientation the true intercept is 0 by symmetry, and the test rows
    are all scored from the winner's side, so a fitted intercept only adds seed noise that shifts every
    prediction the same way (log loss 0.6397 / 0.6436 / 0.6416 for orientation seeds 0 / 1 / 2). Without it the
    likelihood does not depend on the orientation at all, so the benchmark is deterministic."""
    x = (np.log(rows["lrank"].fillna(2000)) - np.log(rows["wrank"].fillna(2000))).to_numpy()
    p = np.full(len(rows), np.nan)
    years = rows["year"].to_numpy()
    rng = np.random.default_rng(0)
    sign = rng.choice([-1, 1], len(rows))
    X, y = (x * sign)[:, None], (sign > 0).astype(int)
    for Y in sorted(set(years)):
        tr, te = years < Y, years == Y
        if tr.sum() < 2000:
            continue
        m = LogisticRegression(max_iter=300, fit_intercept=False).fit(X[tr], y[tr])
        p[te] = m.predict_proba(x[te][:, None])[:, 1]       # prob. that the actual winner wins
    return p


def main() -> int:
    df = TennisSackmann().load()
    if df.empty:
        raise SystemExit("no Sackmann data - download it first")
    grid = list(itertools.product([0.0, 0.25, 0.5, 0.75], [200.0, 250.0, 300.0], [0.4]))
    tune = {}
    cache = {}
    for sw, kn, ke in grid:
        v = run_variant(df, sw, kn, 5.0, ke)
        cache[(sw, kn, ke)] = v
        t = v[v["year"].isin(TUNE)]
        tune[f"sw={sw},k={kn},exp={ke}"] = log_loss_binary(t["p"], np.ones(len(t)))
    best_key = min(tune, key=tune.get)
    best = cache[next(k for k in cache if f"sw={k[0]},k={k[1]},exp={k[2]}" == best_key)]
    base = cache[(0.5, 250.0, 0.4)]
    ev_idx = base.index[base["year"] >= 2019].intersection(best.index[best["year"] >= 2019])
    b, n = base.loc[ev_idx], best.loc[ev_idx]
    rb = rank_benchmark(pd.concat([base[base["year"] < 2019], b]))[-len(b):]
    ones = np.ones(len(b))
    ll = lambda p: -np.log(np.clip(np.asarray(p, float), 1e-12, 1))
    ok = ~np.isnan(rb)
    report = {
        "data": {"matches": int(len(df)), "from": str(df["date"].min().date()), "to": str(df["date"].max().date()),
                 "eval_rows": int(len(b)), "eval_years": "2019-" + str(int(b["year"].max()))},
        "tuning_logloss_2013_2018": tune, "chosen_on_tuning_years": best_key,
        "eval_logloss": {"surface_elo_default": log_loss_binary(b["p"], ones),
                         "surface_elo_tuned": log_loss_binary(n["p"], ones),
                         "overall_elo_only": log_loss_binary(
                             [adjust_best_of(p, int(bo)) for p, bo in zip(b["p_overall"], b["best_of"])], ones),
                         "ranking_logistic": float(ll(rb[ok]).mean())},
        "eval_brier": {"surface_elo_default": brier_binary(b["p"], ones), "surface_elo_tuned": brier_binary(n["p"], ones)},
        "tuned_vs_default": paired_delta(ll(n["p"]), ll(b["p"]), b["date"]),
        "default_vs_ranking": paired_delta(ll(b["p"])[ok], ll(rb)[ok], b["date"][ok]),
        "accuracy": {"surface_elo_default": float((b["p"] > 0.5).mean()), "ranking": float((rb[ok] > 0.5).mean())},
        "calibration_default": {k: v for k, v in calibration_report(
            np.concatenate([b["p"], 1 - b["p"]]), np.concatenate([ones, 0 * ones])).items() if k != "table"},
        "by_tour": {t: log_loss_binary(g["p"], np.ones(len(g))) for t, g in b.groupby("tour")},
        "by_surface": {s: {"n": int(len(g)), "logloss": log_loss_binary(g["p"], np.ones(len(g)))}
                       for s, g in b.groupby("surface")},
    }
    print(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
