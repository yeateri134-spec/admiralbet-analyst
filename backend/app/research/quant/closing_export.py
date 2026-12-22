"""Tests and exports the coefficients of probability_engine/football/closing_model.py.

The same feature function as in the app, walk-forward by season: season S uses coefficients fitted on closing prices of
earlier seasons. This variant (only prices the app can collect, without Pinnacle) was defined after the pre-registered study
had shown that prices of single bookmakers predict the closing price. Its numbers are therefore a description of what is
shipped, not a separate proof; the proof has to come from new matches (paper strategy `predicted_close`).

python -m app.research.quant.closing_export --features ../data/research/quant_features.pkl"""
from __future__ import annotations

import argparse
import hashlib
import json

import numpy as np
import pandas as pd

from ...probability_engine.football import closing_model as cm
from .. import residual_data as rd
from .. import residual_lab as rl
from . import study

VERSION = "closing-1"
L2 = 100.0
TESTS = ["2122", "2223", "2324", "2425", "2526", "2627"]


def inputs(d: pd.DataFrame):
    P, C = rd.fair(d, "avg", "1x2"), rd.fair(d, "avg", "1x2", closing=True)
    B = {b: rd.fair(d, col) for b, col in cm.BOOKS.items()}
    ok = np.isfinite(P[:, 0]) & np.isfinite(C[:, 0]) & d["hg"].notna().to_numpy() & (
        sum(np.isfinite(x[:, 0]).astype(int) for x in B.values()) >= cm.MIN_BOOKS)
    f = d[ok].reset_index(drop=True)
    ratio = (f[["o_max_1", "o_max_x", "o_max_2"]].to_numpy(dtype=float) / f[["o_avg_1", "o_avg_x", "o_avg_2"]].to_numpy(dtype=float))
    return f, P[ok], C[ok], cm.feature_matrix(P[ok], {b: x[ok] for b, x in B.items()}, np.nan_to_num(ratio, nan=1.0))


def fit(X, P, C) -> dict:
    m = study.SoftLogit(L2).fit(X, np.log(np.clip(P, 1e-9, 1)), C)
    return {"mean": m.mu.tolist(), "scale": m.sd.tolist(), "coef": m.B.tolist()}


def run(d: pd.DataFrame) -> dict:
    f, P, C, X = inputs(d)
    seas, y, wk = f["season"].to_numpy(), f["y"].to_numpy(dtype=int), rl.weeks(f["date"])
    Q = np.full(P.shape, np.nan)
    for S in TESTS:
        tr, te = seas < S, seas == S
        Q[te] = cm.apply(fit(X[tr], P[tr], C[tr]), P[te], X[te])
    kl = lambda q: (C * (np.log(C) - np.log(np.clip(q, 1e-12, 1)))).sum(1)
    ev = {"per_season": {}, "n": int(np.isfinite(Q[:, 0]).sum())}
    for k, ss in {**{s: [s] for s in TESTS}, "all": TESTS, "since_2023": TESTS[2:]}.items():
        m = np.isin(seas, ss)
        ev["per_season"][k] = {"matches": int(m.sum()), "log_loss_average": float(rl.ll_rows(P[m], y[m]).mean()),
                               "log_loss_model": float(rl.ll_rows(Q[m], y[m]).mean()),
                               "log_loss_closing": float(rl.ll_rows(C[m], y[m]).mean()),
                               "vs_average": rl.paired(rl.ll_rows(Q[m], y[m]), rl.ll_rows(P[m], y[m]), wk[m], 1000),
                               "share_of_move_explained": float(1 - kl(Q)[m].mean() / kl(P)[m].mean())}
    ev["paper_rule"] = {}
    for name, q in (("consensus", P), ("predicted_close", Q)):
        pool = []
        for b in rd.BOOKS:
            O = f[[f"o_{b}_{s}" for s in ("1", "x", "2")]].to_numpy(dtype=float)
            e = np.where(np.isfinite(O) & np.isfinite(Q), O * q - 1, -np.inf)
            k, i = e.argmax(1), np.arange(len(f))
            m = (e[i, k] >= 0.02) & (e[i, k] <= 0.15)
            pool.append(pd.DataFrame({"odds": O[i, k][m], "won": (y == k)[m], "p": q[i, k][m], "clv": O[i, k][m] * C[i, k][m] - 1,
                                      "wk": wk[m], "date": f["date"].to_numpy()[m]}))
        ev["paper_rule"][name] = rl.bet_table(pd.concat(pool).sort_values("date"))
    ev["note"] = __doc__.split("\n\n")[1].replace("\n", " ")
    model = {"version": VERSION, "features": cm.FEATURES, "l2": L2, **fit(X, P, C),
             "trained_on": {"matches": len(f), "period": [str(f["date"].min().date()), str(f["date"].max().date())],
                            "leagues": int(f["league"].nunique()), "dataset_sha256": rd.dataset_fingerprint(d)}}
    return {"model": model, "sha256": hashlib.sha256(json.dumps(model, sort_keys=True).encode()).hexdigest(), "evidence": ev}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    a = ap.parse_args(argv)
    r = run(pd.read_pickle(a.features))
    cm.FILE.write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(json.dumps(r["evidence"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
