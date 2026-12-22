"""Audit of the football model before the 0.5.0 work: which inputs contribute, and where the model loses to the market.

Everything is out of sample: season S is predicted by a ridge multinomial logit fitted on seasons < S, without any
price. The market is the de-vigged average price before the match; the closing price is a benchmark only.

Run (from backend/):  python -m app.research.football_audit --out ../data/research/football_audit.json
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from . import cache
from . import residual_data as rd
from . import residual_lab as rl

GROUPS = ["elo", "goals", "shots", "pxg", "schedule", "dc"]
L2 = 30.0


def team_model(f: pd.DataFrame, y: np.ndarray, P: np.ndarray, groups: list[str], market: str, seasons: list[str]) -> np.ndarray:
    """Walk-forward probabilities of the model that never sees a price."""
    X, seas, zero = rl.design(f, groups, market), f["season"].to_numpy(), np.zeros_like(P)
    out = np.full(P.shape, np.nan)
    for s in seasons:
        tr, te = seas < s, seas == s
        if te.any():
            out[te] = rl.ResidualLogit(L2).fit(X[tr], zero[tr], y[tr]).predict(X[te], zero[te])
    return out


def attribution(d: pd.DataFrame, market: str) -> dict:
    """Effect of leaving one group out of the full model, and of using one group alone."""
    f, y, P, C = rl.market_frame(d, market)
    seasons = rl.test_seasons_of(d)          # chosen on the full data, as in residual_lab
    te = np.isin(f["season"].to_numpy(), seasons)
    wk = rl.weeks(f["date"])[te]
    groups = [g for g in GROUPS if g != "dc" or "dc_h" in f]
    ll = lambda g: rl.ll_rows(team_model(f, y, P, g, market, seasons), y)[te]
    full, mkt = ll(groups), rl.ll_rows(P, y)[te]
    return {"n": int(te.sum()), "seasons": seasons, "market": float(mkt.mean()), "closing": float(rl.ll_rows(C, y)[te].mean()),
            "all_groups": float(full.mean()), "all_groups_vs_market": rl.paired(full, mkt, wk),
            "without": {g: rl.paired(ll([x for x in groups if x != g]), full, wk) for g in groups},
            "alone": {g: float(ll([g]).mean()) for g in groups}}


def where_it_loses(d: pd.DataFrame) -> dict:
    """1X2: log-loss gap to the market by season stage, favourite strength, newcomers, disagreement and league, and how
    much of the disagreement the closing price later confirms."""
    f, y, P, C = rl.market_frame(d, "1x2")
    seasons = rl.test_seasons_of(d)          # chosen on the full data, as in residual_lab
    Q = team_model(f, y, P, [g for g in GROUPS if g != "dc" or "dc_h" in f], "1x2", seasons)
    te = np.isin(f["season"].to_numpy(), seasons)
    f, y, P, Q, C = f[te].reset_index(drop=True), y[te], P[te], Q[te], C[te]
    f["gap"] = rl.ll_rows(Q, y) - rl.ll_rows(P, y)
    cuts = {"season": f["season"], "league": f["league"],
            "matches_played": pd.cut(np.minimum(f["played_h"], f["played_a"]), [-1, 5, 15, 25, 60], labels=["0-5", "6-15", "16-25", "26+"]),
            "favourite_probability": pd.cut(P.max(1), [0, .4, .5, .6, .7, 1], labels=["<40%", "40-50%", "50-60%", "60-70%", "70%+"]),
            "new_team_in_league": np.where((f["new_h"] + f["new_a"]) > 0, "yes", "no"),
            "largest_disagreement": pd.cut(np.abs(Q - P).max(1), [0, .03, .06, .1, 1], labels=["<3pp", "3-6pp", "6-10pp", ">10pp"])}
    out = {k: {str(i): {"gap": float(r["mean"]), "n": int(r["size"])}
               for i, r in f.groupby(np.asarray(v), observed=True)["gap"].agg(["mean", "size"]).iterrows()} for k, v in cuts.items()}
    lo = lambda p: np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))
    out["confirmed_by_closing"] = {}
    for k, n in enumerate(("home", "draw", "away")):
        a, b = lo(Q[:, k]) - lo(P[:, k]), lo(C[:, k]) - lo(P[:, k])
        out["confirmed_by_closing"][n] = {"share": float((a @ b) / (a @ a)), "correlation": float(np.corrcoef(a, b)[0, 1])}
    return out


def run(d: pd.DataFrame | None = None) -> dict:
    if d is None:
        d = rd.add_features(rd.load_wide())
        parts = [r for r in (cache.load(f"rates_all22_{i}") for i in range(1, 5)) if r is not None]
        d = rl.attach_dc(d, pd.concat(parts, ignore_index=True) if parts else None)
    return {"dataset_sha256": rd.dataset_fingerprint(d), "matches": int(len(d)), "dixon_coles_rates": "dc_h" in d,
            "attribution": {m: attribution(d, m) for m in ("1x2", "ou25")}, "where_it_loses": where_it_loses(d)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(run(), fh, indent=1)
    print(f"written {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
