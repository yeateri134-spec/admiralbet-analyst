"""Builds the locked models of the future holdout. Run once, before the first match of the holdout; never again for the same name.

  F=../data/research/quant_features.pkl; W=<work folder>
  python -m app.research.holdout.lock base  --market 1x2 --features $F --work $W      (also --market ou25)
  python -m app.research.holdout.lock trees --market 1x2 --kind xgb --work $W         (xgb, lgbm, catboost, forest; both markets)
  python -m app.research.holdout.lock write --features $F --work $W --date 2026-12-23

Nothing is chosen here by looking at a result. Every model is a recipe of the 0.5.0 study (research/quant/study.py) fitted on all
matches before the lock. Regularisation and number of trees come from the last complete season (VALIDATION), the weights of the
ensemble from the out-of-sample predictions of the study's seasons."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ...probability_engine.football import closing_model as cm
from .. import residual_data as rd
from .. import residual_lab as rl
from ..quant import ratings, study
from . import models, trees

VALIDATION = "2526"
MARKETS = ("1x2", "ou25")
TREES = ("xgb", "lgbm", "catboost", "forest")
TESTS = study.DISCOVERY + study.CONFIRMATION
RAW = ["league", "season", "date", "home", "away", "hg", "ag", "hs", "as", "hst", "ast", "hc", "ac"]


def masks(seas: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return seas < VALIDATION, seas == VALIDATION, np.ones(len(seas), bool)


def base(features: str, market: str, work: Path) -> None:
    d = pd.read_pickle(features)
    f, y, P, _ = study.frame(d, market)
    seas = f["season"].to_numpy().astype(str)
    lam, mu, rho, _ = study.dynamic_rates(f, TESTS, True)
    g, dyn = np.isfinite(lam) & np.isfinite(rho), np.full(P.shape, np.nan)
    dyn[g] = study.to_market(study.sd.score_matrices(lam[g], mu[g], "dixon_coles", rho[g]), market)
    logit, _ = study.wf_logit(f[study.cols(study.TEAM)].to_numpy(), np.zeros_like(P), y, seas, TESTS, False)
    np.savez_compressed(work / f"base_{market}.npz", y=y, seas=seas, P=P, team=f[study.cols(study.TEAM)].to_numpy(), dyn=dyn, logit=logit)


def tree_part(market: str, kind: str, work: Path) -> None:
    b = np.load(work / f"base_{market}.npz")
    y, seas, P, X = b["y"], b["seas"], b["P"], models.tree_inputs(b["team"], b["dyn"])
    zero = np.zeros_like(P)
    oos, info = study.wf_trees(kind, X, zero, y, seas, TESTS, False)
    keep = np.isin(seas, sorted(set(seas))[-study.TREE_SEASONS:])
    fit, val, tr = (m & keep for m in masks(seas))
    if kind == "forest":
        from sklearn.ensemble import RandomForestClassifier
        m, n = RandomForestClassifier(300, min_samples_leaf=100, max_features="sqrt", n_jobs=2, random_state=7).fit(X[tr], y[tr]), 300
        native = m.predict_proba(X[val])
    else:
        m, n = rl.boost_fit(kind, X[fit], zero[fit], y[fit], X[val], zero[val], y[val], X[tr], zero[tr], y[tr], P.shape[1])
        native = rl.boost_predict(kind, m, X[val], zero[val])
    A = trees.export(kind, m, X[val], native)
    np.savez_compressed(work / f"trees_{market}_{kind}.npz", oos=oos, n=n, **{f"a_{k}": v for k, v in A.items()})
    print(market, kind, n, info[TESTS[-1]], len(A["feature"]), "nodes")


def logit(X, off, y, seas, uses_market: bool) -> dict:
    """The study's rule for the regularisation, with the last complete season as validation."""
    fit, val, tr = masks(seas)
    grid = rl.L2_GRID if uses_market else [1.0, 30.0, 300.0]
    score = {l2: float(rl.ll_rows(rl.ResidualLogit(l2).fit(X[fit], off[fit], y[fit]).predict(X[val], off[val]), y[val]).mean()) for l2 in grid}
    if uses_market:
        score[float("inf")] = float(rl.ll_rows(rl._soft(off[val]), y[val]).mean())
    l2 = min(score, key=score.get)
    m = rl.ResidualLogit(l2).fit(X[tr], off[tr], y[tr])
    return {"l2": None if np.isinf(l2) else l2, "mean": m.mu.tolist(), "sd": m.sd.tolist(), "coef": m.B.tolist(), "matches": int(tr.sum())}


def fitted(d: pd.DataFrame, market: str, work: Path) -> tuple[dict, dict]:
    f, y, P, _ = study.frame(d, market)
    seas = f["season"].to_numpy().astype(str)
    b = np.load(work / f"base_{market}.npz")
    if not (np.array_equal(b["y"], y) and np.array_equal(b["seas"], seas)):
        raise ValueError("the parts were built from another table")
    zero, off = np.zeros_like(P), np.log(np.clip(P, 1e-9, 1))
    H, A = study.dynamic_design(f)
    out = {"elo": {"columns": study.cols(["elo_all"]), **logit(f[study.cols(["elo_all"])].to_numpy(), zero, y, seas, False)},
           "dynamic": study.fit_dynamic(H, A, f["hg"].to_numpy(dtype=float), f["ag"].to_numpy(dtype=float)),
           "logistic": {"columns": study.cols(study.TEAM), **logit(f[study.cols(study.TEAM)].to_numpy(), zero, y, seas, False)},
           "market_plus_model": {"columns": study.cols(study.TEAM), **logit(f[study.cols(study.TEAM)].to_numpy(), off, y, seas, True)}}
    T = {k: np.load(work / f"trees_{market}_{k}.npz") for k in TREES}
    G = np.stack([np.log(np.clip(q, 1e-9, 1)) for q in (b["dyn"], b["logit"], *(T[k]["oos"] for k in TREES))])
    ok = np.isin(seas, TESTS) & np.isfinite(G).all((0, 2))
    out["ensemble"] = {"members": ["dynamic", "logistic", *TREES], "weights": study.stack_weights(G[:, ok], y[ok]).tolist(),
                       "trees": {k: int(T[k]["n"]) for k in TREES}}
    return out, {f"{market}_{k}_{a[2:]}": T[k][a] for k in TREES for a in T[k].files if a.startswith("a_")}


def golden(P0: dict, arrays: dict, state: dict) -> dict:
    """A small invented competition with the predictions the locked code gives for it today. Before every evaluation the same
    predictions are computed again: changed code, a changed library or a changed computer shows up here."""
    r = np.random.default_rng(20261223)
    rows = []
    for lg in ("E0", "SP1"):
        t = [f"Sim {lg} {i}" for i in range(12)]
        q = dict(zip(t, r.normal(0, 0.25, 12)))
        day = pd.Timestamp("2027-01-02")
        for rnd in range(26):
            o = r.permutation(12)
            for h, a in zip(o[:6], o[6:]):
                h, a = t[h], t[a]
                lh, la = np.exp(0.35 + q[h] - q[a]), np.exp(0.1 + q[a] - q[h])
                hg, ag, hst, ast = r.poisson([lh, la, 3.2 * lh, 3.2 * la])
                p = study.sd.p_1x2(study.sd.score_matrices(lh, la, "poisson"))[0]
                o25 = float(study.sd.p_over(study.sd.score_matrices(lh, la, "poisson"), 2.5)[0])
                x = {"league": lg, "season": "2627", "date": str(day.date()), "home": h, "away": a, "hg": hg, "ag": ag, "hst": hst + hg, "ast": ast + ag,
                     "hs": 2 * hst + hg + 3, "as": 2 * ast + ag + 3, "hc": r.poisson(5), "ac": r.poisson(4)}
                for b, noise, margin in (("avg", 0, 1.05), ("max", 0, 1.0), ("b365", .02, 1.05), ("bwin", .02, 1.06), ("betvictor", .02, 1.05), ("exchange", .02, 1.02)):
                    z = p * np.exp(r.normal(0, noise, 3)) if noise else p
                    for s, v in zip("1x2", z / z.sum()):
                        x[f"o_{b}_{s}"] = round(float(np.clip(1 / (v * margin), 1.02, 60)), 2)
                x["o_avg_o"], x["o_avg_u"] = round(1 / (o25 * 1.05), 2), round(1 / ((1 - o25) * 1.05), 2)
                rows.append({k: (v if isinstance(v, (str, float)) else int(v)) for k, v in x.items()})
            day += pd.Timedelta(days=7)
    f = models.features(models.table(rows), state, P0)
    f = f[f["date"] >= f["date"].max() - pd.Timedelta(days=28)]
    pred = models.predict(f, models.table(rows), P0, arrays)
    return {"rows": rows, "expected": {m: {n: np.round(q, 8).tolist() for n, q in v.items()} for m, v in pred.items()}}


def write(features: str, work: Path, day: str, name: str) -> None:
    from . import protocol
    out = models.LOCKED / name
    if (out / "protocol.json").exists():
        raise SystemExit(f"{name} is locked. A change needs a new name (new version), not a new file.")
    d = pd.read_pickle(features)
    raw = d[RAW].copy()
    fs, rs = rd.FeatureState(), ratings.RatingState()
    coef = rd.pseudo_xg_coef(raw)
    again = ratings.prepare(raw, (fs, rs), coef)
    c = study.cols(study.TEAM)
    if float(np.nanmax(np.abs(again[c].to_numpy() - d[c].to_numpy()))) > 1e-9:
        raise SystemExit("the feature code no longer gives the features of the study")
    state = {"features": fs.to_dict(), "ratings": rs.to_dict(), "last_match": {k: str(v.date()) for k, v in d.groupby("league")["date"].max().items()}}
    arrays, fits = {}, {}
    for m in MARKETS:
        fits[m], a = fitted(d, m, work)
        arrays.update(a)
    P0 = {"pseudo_xg": list(coef), "dixon_coles": models.DIXON_COLES, "markets": fits, "closing": cm.load()["model"]}
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "trees.npz", **arrays)
    for fn, x in (("models.json", P0), ("golden.json", golden(P0, arrays, state))):
        (out / fn).write_text(json.dumps(x), encoding="utf-8", newline="\n")
    (out / "state.json.gz").write_bytes(gzip.compress(json.dumps(state).encode(), mtime=0))
    body = protocol.body(name, day, {fn: hashlib.sha256((out / fn).read_bytes()).hexdigest() for fn in models.FILES},
                         {"matches": len(d), "period": [str(d["date"].min().date()), str(d["date"].max().date())],
                          "dataset_sha256": rd.dataset_fingerprint(d), "validation_season": VALIDATION})
    (out / "protocol.json").write_text(json.dumps({"protocol": body, "sha256": protocol.digest(body)}, indent=1, ensure_ascii=False),
                                       encoding="utf-8", newline="\n")
    print(json.dumps({"locked": name, "sha256": protocol.digest(body), "weights": {m: fits[m]["ensemble"] for m in MARKETS},
                      "l2": {m: {k: fits[m][k]["l2"] for k in ("elo", "logistic", "market_plus_model")} for m in MARKETS}}, indent=1))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["base", "trees", "write"])
    ap.add_argument("--features")
    ap.add_argument("--market", choices=MARKETS)
    ap.add_argument("--kind", choices=TREES)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--date")
    ap.add_argument("--name", default="holdout-1")
    a = ap.parse_args(argv)
    a.work.mkdir(parents=True, exist_ok=True)
    if a.step == "base":
        base(a.features, a.market, a.work)
    elif a.step == "trees":
        tree_part(a.market, a.kind, a.work)
    else:
        write(a.features, a.work, a.date, a.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
