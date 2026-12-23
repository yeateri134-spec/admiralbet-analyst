"""Market-residual research (directive phases 2 and 3).

Question 1: does any model that starts from the pre-match market price and adds team information predict results
better than that price? (market-only, market + Elo, + team statistics, + pseudo-xG, + schedule, + Dixon-Coles,
everything; linear and boosted.)
Question 2: how good are the models that do not see the market?
Question 3 (soft_book_study): is a single bookmaker's price ever too high compared with the consensus of the others?
That is the real AdmiralBet situation: one retail bookmaker against the market.

Protocol (fixed before looking at results)
  * test seasons 2023/24, 2024/25, 2025/26, 2026/27; season S is predicted by models fitted on seasons < S only
  * hyper-parameters (L2 strength / number of trees) are chosen on the last training season, never on S. "No
    adjustment" is always a candidate, so a residual model can return exactly the market price
  * the nested choice of a model family for S uses its results on earlier test seasons only
  * market input: de-vigged market average BEFORE the match. Closing prices are a benchmark and CLV reference only
  * paired log-loss difference per match, weekly block bootstrap, Holm correction over every tested model and over
    every league. All results are reported, also the bad ones.

Run (from backend/):  python -m app.research.residual_lab --out ../data/research/residual_report.json
LightGBM and CatBoost are optional research packages: when they are not installed the study says so and goes on.
"""
from __future__ import annotations

import argparse
import json
import math
import time

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from ..backtesting.metrics import block_bootstrap_means, expected_calibration_error
from . import residual_data as rd
from .football_lab import holm

TEST_SEASONS = ["2324", "2425", "2526", "2627"]     # default; run() takes the last four seasons of its data


def test_seasons_of(d: pd.DataFrame, n: int = 4) -> list[str]:
    """The last n seasons, never the first two (warm-up of the ratings and first training season)."""
    return sorted(d["season"].unique())[2:][-n:]


test_seasons_of.__test__ = False
BANDS = [(1.0, 1.2), (1.2, 1.5), (1.5, 1.8), (1.8, 2.2), (2.2, 3.0), (3.0, 1000.0)]
L2_GRID = [30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0]
N_BOOT = 1000


def ll_rows(P: np.ndarray, y: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1.0))


def weeks(dates) -> np.ndarray:
    return pd.to_datetime(pd.Series(np.asarray(dates))).dt.to_period("W").astype(str).to_numpy()


def paired(a: np.ndarray, b: np.ndarray, wk: np.ndarray, n_boot: int = N_BOOT, seed: int = 5) -> dict:
    """Mean of a-b (negative: a is better) with a weekly block-bootstrap 95% interval and a one-sided p-value for
    'a is better', computed under the recentred null."""
    d = a - b
    m = block_bootstrap_means(d, wk, n_boot=n_boot, seed=seed)
    lo, hi = np.percentile(m, [2.5, 97.5])
    p = float((np.sum(m - m.mean() <= d.mean()) + 1) / (len(m) + 1))
    return {"delta": float(d.mean()), "ci95": [float(lo), float(hi)], "p_better": p, "n": int(len(d))}


# ------------------------------------------------------------------------------------------------ models
class ResidualLogit:
    """P(k) proportional to exp(offset_k + x.b_k), b_0 = 0 for identifiability, ridge on every coefficient incl. the
    intercepts. offset = log market probability; with l2 = infinity the prediction is the market itself."""

    def __init__(self, l2: float):
        self.l2 = l2

    def fit(self, X, off, y):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.hstack([np.ones((len(X), 1)), (X - self.mu) / self.sd])
        K, n, m = off.shape[1], len(y), Z.shape[1]
        Y = np.eye(K)[y]
        if math.isinf(self.l2):
            self.B = np.zeros((m, K))
            return self

        def f(b):
            B = np.zeros((m, K))
            B[:, 1:] = b.reshape(m, K - 1)
            s = off + Z @ B
            s -= s.max(1, keepdims=True)
            P = np.exp(s)
            P /= P.sum(1, keepdims=True)
            loss = -np.log(np.clip(P[np.arange(n), y], 1e-12, 1)).sum() + 0.5 * self.l2 * (b @ b)
            return loss, (Z.T @ (P - Y))[:, 1:].ravel() + self.l2 * b

        r = minimize(f, np.zeros(m * (K - 1)), jac=True, method="L-BFGS-B", options={"maxiter": 300})
        self.B = np.zeros((m, K))
        self.B[:, 1:] = r.x.reshape(m, K - 1)
        return self

    def predict(self, X, off):
        Z = np.hstack([np.ones((len(X), 1)), (X - self.mu) / self.sd])
        s = off + Z @ self.B
        P = np.exp(s - s.max(1, keepdims=True))
        return P / P.sum(1, keepdims=True)


def boost_fit(kind: str, Xt, ot, yt, Xv, ov, yv, X_all, o_all, y_all, K: int, max_trees: int = 250):
    """(model, number of trees). The number of trees comes from the validation rows; the model is then refitted on all
    training rows. (None, 0) when no number of trees beats the offset alone."""
    lr = 0.03
    if kind == "xgb":
        import xgboost as xgb
        par = {"objective": "multi:softprob", "num_class": K, "eta": lr, "max_depth": 3, "min_child_weight": 50,
               "subsample": 0.8, "colsample_bytree": 0.7, "lambda": 10.0, "nthread": 2, "seed": 7,
               "eval_metric": "mlogloss"}
        dt = xgb.DMatrix(Xt, label=yt, base_margin=ot.ravel())
        dv = xgb.DMatrix(Xv, label=yv, base_margin=ov.ravel())
        h: dict = {}
        xgb.train(par, dt, max_trees, evals=[(dv, "v")], evals_result=h, early_stopping_rounds=40, verbose_eval=False)
        sc = h["v"]["mlogloss"]
        n = int(np.argmin(sc)) + 1
        if min(sc) >= ll_rows(_soft(ov), yv).mean():
            return None, 0
        return xgb.train(par, xgb.DMatrix(X_all, label=y_all, base_margin=o_all.ravel()), n), n
    if kind == "lgbm":
        import lightgbm as lgb
        par = {"objective": "multiclass", "num_class": K, "learning_rate": lr, "num_leaves": 8, "verbosity": -1,
               "min_data_in_leaf": 200, "bagging_fraction": 0.8, "bagging_freq": 1, "feature_fraction": 0.7,
               "lambda_l2": 10.0, "num_threads": 2, "seed": 7, "deterministic": True}
        dt = lgb.Dataset(Xt, yt, init_score=ot.T.ravel())
        dv = lgb.Dataset(Xv, yv, init_score=ov.T.ravel(), reference=dt)
        h = {}
        lgb.train(par, dt, max_trees, valid_sets=[dv], callbacks=[lgb.record_evaluation(h), lgb.early_stopping(40, verbose=False)])
        sc = h["valid_0"]["multi_logloss"]
        n = int(np.argmin(sc)) + 1
        if min(sc) >= ll_rows(_soft(ov), yv).mean():
            return None, 0
        return lgb.train(par, lgb.Dataset(X_all, y_all, init_score=o_all.T.ravel()), n), n
    if kind == "catboost":
        import catboost as cb
        par = dict(loss_function="MultiClass", learning_rate=lr, depth=4, l2_leaf_reg=10.0, random_seed=7,
                   thread_count=2, verbose=False, allow_writing_files=False, classes_count=K)
        m = cb.CatBoostClassifier(iterations=max_trees, **par)
        m.fit(cb.Pool(Xt, yt, baseline=ot), eval_set=cb.Pool(Xv, yv, baseline=ov), early_stopping_rounds=40)
        sc = m.get_evals_result()["validation"]["MultiClass"]
        n = int(np.argmin(sc)) + 1
        if min(sc) >= ll_rows(_soft(ov), yv).mean():
            return None, 0
        m = cb.CatBoostClassifier(iterations=n, **par)
        return m.fit(cb.Pool(X_all, y_all, baseline=o_all)), n
    raise KeyError(kind)


def boost_predict(kind: str, m, X, off) -> np.ndarray:
    if kind == "xgb":
        import xgboost as xgb
        return m.predict(xgb.DMatrix(X, base_margin=off.ravel())).reshape(-1, off.shape[1])
    if kind == "lgbm":
        return _soft(m.predict(X, raw_score=True) + off)
    import catboost as cb
    return _soft(m.predict(cb.Pool(X, baseline=off), prediction_type="RawFormulaVal"))


def _boost(kind: str, Xt, ot, yt, Xv, ov, yv, X_all, o_all, y_all, X_te, o_te, K: int, max_trees: int = 250):
    """Boosted trees on top of an offset (zeros when the model must not see the market)."""
    m, n = boost_fit(kind, Xt, ot, yt, Xv, ov, yv, X_all, o_all, y_all, K, max_trees)
    return (_soft(o_te), 0) if m is None else (boost_predict(kind, m, X_te, o_te), n)


def _soft(s: np.ndarray) -> np.ndarray:
    P = np.exp(s - s.max(1, keepdims=True))
    return P / P.sum(1, keepdims=True)


def available_boosters() -> tuple[list[str], list[str]]:
    import importlib.util as u
    names = {"xgb": "xgboost", "lgbm": "lightgbm", "catboost": "catboost"}
    have = [k for k, m in names.items() if u.find_spec(m) is not None]
    return have, [k for k in names if k not in have]


# ------------------------------------------------------------------------------------------------ data for a market
def attach_dc(d: pd.DataFrame, rates: pd.DataFrame | None) -> pd.DataFrame:
    """Walk-forward Dixon-Coles probabilities (football_lab rates; weekly refits on earlier matches only)."""
    if rates is None or rates.empty:
        return d
    from .football_lab import probs_from_rates
    p = probs_from_rates(rates, 0.5)
    r = rates[["date", "league", "home", "away"]].copy()
    r[["dc_h", "dc_d", "dc_a", "dc_o"]] = p.to_numpy()
    r["dc_lam"], r["dc_mu"], r["dc_rho"] = rates["lam_g"], rates["mu_g"], rates["rho"]
    return d.merge(r.drop_duplicates(["date", "league", "home", "away"]), on=["date", "league", "home", "away"], how="left")


def market_frame(d: pd.DataFrame, market: str) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    """Rows usable for every compared model (identical rows), target, pre-match market and closing market."""
    P = rd.fair(d, "avg", market)
    C = rd.fair(d, "avg", market, closing=True)
    need = d[[c for g in rd.FEATURE_GROUPS.values() for c in g]].notna().all(axis=1).to_numpy()
    ok = np.isfinite(P[:, 0]) & np.isfinite(C[:, 0]) & need & d["hg"].notna().to_numpy()
    if "dc_h" in d:
        ok &= d["dc_h"].notna().to_numpy()
    y = (d["y"] if market == "1x2" else d["y_ou"]).to_numpy()
    return d[ok].reset_index(drop=True), y[ok], P[ok], C[ok]


def design(d: pd.DataFrame, groups: list[str], market: str) -> np.ndarray:
    cols = [c for g in groups if g != "dc" for c in rd.FEATURE_GROUPS[g]]
    X = d[cols].to_numpy(dtype=float) if cols else np.zeros((len(d), 0))
    if "dc" in groups and "dc_h" in d:       # without cached rates the study runs without this group (and says so)
        D = d[["dc_h", "dc_d", "dc_a"]].to_numpy() if market == "1x2" else np.stack([d["dc_o"], 1 - d["dc_o"]], 1)
        L = np.log(np.clip(D, 1e-4, 1))
        X = np.hstack([X, L[:, 1:] - L[:, :1]])
    return X


RESIDUAL = {"market+elo": ["elo"], "market+goals": ["goals"], "market+team_stats": ["goals", "shots"],
            "market+pseudo_xg": ["pxg"], "market+schedule": ["schedule"], "market+dixon_coles": ["dc"],
            "market+all": ["elo", "goals", "shots", "pxg", "schedule", "dc"]}
NO_MARKET = {"elo": ["elo"], "team_stats": ["elo", "goals", "shots", "pxg"],
             "all": ["elo", "goals", "shots", "pxg", "schedule", "dc"]}


def walk_forward(d: pd.DataFrame, y: np.ndarray, P: np.ndarray, market: str, log=print,
                 seasons: list[str] | None = None) -> tuple[dict, dict]:
    """Out-of-sample probabilities of every model on the test seasons, and the choices made per season."""
    seasons = seasons or TEST_SEASONS
    have, _ = available_boosters()
    seas = d["season"].to_numpy()
    off = np.log(np.clip(P, 1e-9, 1))
    zero = np.zeros_like(off)
    K = P.shape[1]
    preds: dict[str, np.ndarray] = {"market": P.copy()}
    info: dict[str, dict] = {}
    if "dc_h" in d:
        preds["dixon_coles"] = (d[["dc_h", "dc_d", "dc_a"]].to_numpy() if market == "1x2"
                                else np.stack([d["dc_o"], 1 - d["dc_o"]], 1))
    jobs = [("market_recalibrated", [], "logit", True)]
    jobs += [(n, g, "logit", True) for n, g in RESIDUAL.items() if g != ["dc"] or "dc_h" in d]
    jobs += [(f"market+all_{k}", RESIDUAL["market+all"], k, True) for k in have]
    jobs += [(f"{n}_logit", g, "logit", False) for n, g in NO_MARKET.items()]
    jobs += [(f"all_{k}", NO_MARKET["all"], k, False) for k in have]
    for name, groups, kind, uses_mkt in jobs:
        t0 = time.time()
        X = design(d, groups, market)
        if name == "market_recalibrated":
            X = off[:, 1:] - off[:, :1]            # slope of the market log-odds: favourite/longshot correction
        o = off if uses_mkt else zero
        out = np.full(P.shape, np.nan)
        ch = {}
        for S in seasons:
            te = seas == S
            tr = seas < S
            vs = max(s for s in set(seas) if s < S)      # last training season = validation
            fit, val = seas < vs, seas == vs
            if not te.any():
                continue
            if fit.sum() < 1500:                          # one training season only: validate on its last 30%
                ix = np.flatnonzero(tr)
                cut = ix[int(0.7 * len(ix))]
                fit, val = tr & (np.arange(len(seas)) < cut), tr & (np.arange(len(seas)) >= cut)
            if kind == "logit":
                base = ll_rows(_soft(o[val]), y[val]).mean() if uses_mkt else math.inf
                best, bl2 = base, math.inf
                for l2 in (L2_GRID if uses_mkt else [1.0, 30.0, 300.0]):
                    m = ResidualLogit(l2).fit(X[fit], o[fit], y[fit])
                    v = ll_rows(m.predict(X[val], o[val]), y[val]).mean()
                    if v < best:
                        best, bl2 = v, l2
                out[te] = ResidualLogit(bl2).fit(X[tr], o[tr], y[tr]).predict(X[te], o[te])
                ch[S] = "market price unchanged" if math.isinf(bl2) else f"l2={bl2:g}"
            else:
                out[te], n = _boost(kind, X[fit], o[fit], y[fit], X[val], o[val], y[val], X[tr], o[tr], y[tr],
                                    X[te], o[te], K)
                ch[S] = "market price unchanged" if (n == 0 and uses_mkt) else f"{n} trees"
        preds[name] = out
        info[name] = {"choice_by_season": ch, "seconds": round(time.time() - t0, 1)}
        log(f"  {market} {name}: {ch} ({info[name]['seconds']} s)")
    # nested choice of the family: for S use the residual model that was best on earlier test seasons (market first)
    fam = ["market"] + [n for n in preds if n.startswith("market") and n != "market"]
    nested, nch = np.full(P.shape, np.nan), {}
    for i, S in enumerate(seasons):
        te = seas == S
        prior = np.isin(seas, seasons[:i])
        pick = "market" if not prior.any() else min(fam, key=lambda n: ll_rows(preds[n][prior], y[prior]).mean())
        nested[te], nch[S] = preds[pick][te], pick
    preds["nested_choice"] = nested
    info["nested_choice"] = {"choice_by_season": nch}
    return preds, info


# ------------------------------------------------------------------------------------------------ evaluation
def _metrics(P, y) -> dict:
    Y = np.eye(P.shape[1])[y]
    return {"log_loss": float(ll_rows(P, y).mean()), "brier": float(((P - Y) ** 2).sum(1).mean()),
            "accuracy_top_pick": float((P.argmax(1) == y).mean()),
            "ece": float(np.mean([expected_calibration_error(P[:, k], Y[:, k]) for k in range(P.shape[1])]))}


def evaluate(d, y, P_mkt, C, preds, info, seasons: list[str] | None = None) -> dict:
    seasons = seasons or TEST_SEASONS
    te = np.isin(d["season"].to_numpy(), seasons)
    wk = weeks(d["date"])[te]
    yt = y[te]
    base = ll_rows(P_mkt[te], yt)
    models, pv = {}, {}
    for n, P in preds.items():
        r = {**_metrics(P[te], yt), **info.get(n, {})}
        if n != "market":
            r["vs_market"] = paired(ll_rows(P[te], yt), base, wk)
            if n.startswith("market") or n == "nested_choice":
                pv[n] = r["vs_market"]["p_better"]
        r["by_season"] = {S: round(float(ll_rows(P[d["season"].to_numpy() == S], y[d["season"].to_numpy() == S]).mean()), 4)
                          for S in seasons if (d["season"] == S).any()}
        models[n] = r
    h = holm(pv)
    for n in pv:
        models[n]["better_than_market_after_holm"] = h[n]
    clos = {**_metrics(C[te], yt), "vs_market": paired(ll_rows(C[te], yt), base, wk),
            "note": "closing consensus; known only at kick-off, benchmark only"}
    return {"n": int(te.sum()), "models": models, "closing": clos,
            "holm_tests": len(pv), "any_model_beats_market": bool(any(h.values()))}


def per_league(d, y, P_mkt, P, min_n: int = 300, seasons: list[str] | None = None) -> dict:
    seasons = seasons or TEST_SEASONS
    seas = d["season"].to_numpy()
    out, pv = {}, {}
    for lg in sorted(d["league"].unique()):
        ix = np.flatnonzero((d["league"].to_numpy() == lg) & np.isin(seas, seasons))
        if not len(ix):
            continue
        r = paired(ll_rows(P[ix], y[ix]), ll_rows(P_mkt[ix], y[ix]), weeks(d["date"].iloc[ix]))
        r.update(model=float(ll_rows(P[ix], y[ix]).mean()), market=float(ll_rows(P_mkt[ix], y[ix]).mean()))
        out[lg] = r
        if len(ix) >= min_n:
            pv[lg] = r["p_better"]
    h = holm(pv)
    for lg in out:
        out[lg]["better_after_holm"] = h.get(lg, None)
    return out


def bet_table(rows: pd.DataFrame, wk_col: str = "wk") -> dict:
    """rows: odds, won, p (decision probability), clv, wk. Flat 1 unit."""
    n = len(rows)
    if n == 0:
        return {"bets": 0}
    pnl = np.where(rows["won"], rows["odds"] - 1.0, -1.0)
    cum = np.cumsum(pnl)
    dd = float((np.maximum.accumulate(np.concatenate([[0.0], cum])) - np.concatenate([[0.0], cum])).max())
    out = {"bets": int(n), "win_rate": float(rows["won"].mean()), "expected_win_rate": float(rows["p"].mean()),
           "avg_odds": float(rows["odds"].mean()), "yield": float(pnl.mean()), "profit_units": float(pnl.sum()),
           "max_drawdown_units": dd, "roi_on_100_units": float(pnl.sum() / 100.0),
           "profit_factor": float(pnl[pnl > 0].sum() / -pnl[pnl < 0].sum()) if (pnl < 0).any() else None,
           "mean_ev_claimed": float((rows["p"] * rows["odds"] - 1).mean())}
    clv = rows["clv"].to_numpy(dtype=float)
    ok = np.isfinite(clv)
    if n >= 20:
        w = rows[wk_col].to_numpy()
        m = block_bootstrap_means(pnl, w, n_boot=N_BOOT, seed=3)
        out["yield_ci95"] = [float(v) for v in np.percentile(m, [2.5, 97.5])]
        out["p_yield_le_0"] = float((np.sum(m - m.mean() >= pnl.mean()) + 1) / (len(m) + 1))
        if ok.sum() >= 20:
            c = block_bootstrap_means(clv[ok], w[ok], n_boot=N_BOOT, seed=4)
            out["clv"], out["clv_ci95"] = float(clv[ok].mean()), [float(v) for v in np.percentile(c, [2.5, 97.5])]
            out["clv_n"], out["clv_positive_share"] = int(ok.sum()), float((clv[ok] > 0).mean())
    return out


def segments(d, y, P_mkt, P, C, book: str, market: str, seasons: list[str] | None = None) -> dict:
    """Phase 3: every selection of the test seasons, split by odds band, favourite/underdog, side, season and the size
    of the model-market difference. Win rate next to the expected win rate; nothing is filtered out."""
    sel = ("1", "x", "2") if market == "1x2" else ("o", "u")
    te = np.isin(d["season"].to_numpy(), seasons or TEST_SEASONS)
    O = d[[f"o_{book}_{s}" for s in sel]].to_numpy(dtype=float)
    wk = weeks(d["date"])
    parts = []
    for k, s in enumerate(sel):
        ok = te & np.isfinite(O[:, k])
        parts.append(pd.DataFrame({"odds": O[ok, k], "won": y[ok] == k, "p": P[ok, k], "pm": P_mkt[ok, k],
                                   "clv": O[ok, k] * C[ok, k] - 1, "wk": wk[ok], "side": s,
                                   "season": d["season"].to_numpy()[ok], "league": d["league"].to_numpy()[ok],
                                   "fav": P_mkt[ok, k] >= P_mkt[ok].max(1) - 1e-12}))
    a = pd.concat(parts, ignore_index=True)
    a["edge"] = a["p"] - a["pm"]

    def calib(g):
        eps = 1e-12
        b = lambda p: float(-np.mean(np.where(g["won"], np.log(np.clip(p, eps, 1)), np.log(np.clip(1 - p, eps, 1)))))
        return {"selections": int(len(g)), "win_rate": float(g["won"].mean()), "model_p": float(g["p"].mean()),
                "market_p": float(g["pm"].mean()), "log_loss_model": b(g["p"]), "log_loss_market": b(g["pm"]),
                "brier_model": float(((g["won"] - g["p"]) ** 2).mean()),
                "brier_market": float(((g["won"] - g["pm"]) ** 2).mean()),
                "flat_yield_all_selections": float(np.where(g["won"], g["odds"] - 1, -1).mean())}

    out = {"odds_band": {f"{lo:g}-{hi:g}" if hi < 100 else f"{lo:g}+": calib(a[(a.odds >= lo) & (a.odds < hi)])
                         for lo, hi in BANDS if ((a.odds >= lo) & (a.odds < hi)).any()},
           "favourite": calib(a[a.fav]), "not_favourite": calib(a[~a.fav]),
           "side": {s: calib(g) for s, g in a.groupby("side")},
           "season": {s: calib(g) for s, g in a.groupby("season")},
           "model_minus_market": {}}
    for lo, hi in ((-1, -.03), (-.03, -.01), (-.01, .01), (.01, .03), (.03, 1)):
        g = a[(a.edge >= lo) & (a.edge < hi)]
        if len(g):
            out["model_minus_market"][f"{lo:+.2f}..{hi:+.2f}"] = calib(g)
    a["ev"] = a["p"] * a["odds"] - 1
    b = a[a.ev >= 0.03].sort_values("wk")
    out["value_bets_ev3pct"] = {"overall": bet_table(b),
                                "odds_band": {f"{lo:g}-{hi:g}" if hi < 100 else f"{lo:g}+":
                                              bet_table(b[(b.odds >= lo) & (b.odds < hi)]) for lo, hi in BANDS},
                                "season": {s: bet_table(g) for s, g in b.groupby("season")},
                                "league": {s: bet_table(g) for s, g in b.groupby("league")}}
    return out


# ------------------------------------------------------------------------------------------------ soft book vs consensus
def soft_book_study(d: pd.DataFrame, thresholds=(0.0, 0.02, 0.05), max_ev: float = 0.15) -> dict:
    """For every retail bookmaker B: fair probability = mean of the de-vigged pre-match prices of the OTHER
    bookmakers (retail and Pinnacle), at least 3 of them. Bet 1 unit on every selection where odds_B * p - 1 >= t, one per
    match (highest EV). Above max_ev the price is treated as a data error and skipped, as production does.
    CLV against the de-vigged closing market average. All seasons are out of sample: nothing is fitted."""
    sel = ("1", "x", "2")
    F = {b: rd.fair(d, b) for b in list(rd.BOOKS) + ["pinnacle"]}
    C = rd.fair(d, "avg", closing=True)
    y, wk, seas = d["y"].to_numpy(), weeks(d["date"]), d["season"].to_numpy()
    fin = d["hg"].notna().to_numpy()
    out: dict = {"by_book": {}, "pooled": {}}
    pool = {t: [] for t in thresholds}
    pv = {}
    for b in rd.BOOKS:
        O = d[[f"o_{b}_{s}" for s in sel]].to_numpy(dtype=float)
        stack = np.stack([F[x] for x in F if x != b])
        cnt = np.isfinite(stack[:, :, 0]).sum(0)
        with np.errstate(invalid="ignore"):
            R = np.nansum(stack, 0) / np.maximum(cnt, 1)[:, None]
        ok = fin & (cnt >= 3) & np.isfinite(O).all(1) & np.isfinite(C[:, 0])
        margin = (1 / O[ok]).sum(1) - 1 if ok.any() else np.array([])
        if ok.sum() < 500:
            out["by_book"][b] = {"matches": int(ok.sum()), "note": "not enough matches with 3 other bookmakers"}
            continue
        ev = np.where(ok[:, None], O * R - 1, -np.inf)
        ev = np.where(ev > max_ev, -np.inf, ev)
        k = ev.argmax(1)
        i = np.arange(len(d))
        r = {"matches": int(ok.sum()), "seasons": sorted(set(seas[ok])), "margin": float(margin.mean()), "thresholds": {}}
        for t in thresholds:
            m = ev[i, k] >= t
            q = pd.DataFrame({"odds": O[i, k][m], "won": (y == k)[m], "p": R[i, k][m], "clv": O[i, k][m] * C[i, k][m] - 1,
                              "wk": wk[m], "season": seas[m], "league": d["league"].to_numpy()[m], "book": b,
                              "date": d["date"].to_numpy()[m]}).sort_values("date")
            tab = bet_table(q)
            tab["by_season"] = {s: bet_table(g) for s, g in q.groupby("season")}
            r["thresholds"][f"{t:g}"] = tab
            if tab["bets"] >= 100:
                pv[f"{b}|{t:g}"] = tab["p_yield_le_0"]
            pool[t].append(q)
        out["by_book"][b] = r
    h = holm(pv)
    out["holm"] = {"tests": len(pv), "significant": sorted(k for k, v in h.items() if v),
                   "p_values": {k: round(v, 4) for k, v in sorted(pv.items(), key=lambda z: z[1])}}
    for t in thresholds:
        q = pd.concat(pool[t]).sort_values("date") if pool[t] else pd.DataFrame()
        if len(q):
            out["pooled"][f"{t:g}"] = {**bet_table(q), "by_season": {s: bet_table(g) for s, g in q.groupby("season")},
                                       "odds_band": {f"{lo:g}-{hi:g}" if hi < 100 else f"{lo:g}+":
                                                     bet_table(q[(q.odds >= lo) & (q.odds < hi)]) for lo, hi in BANDS}}
    out["note"] = ("bets of different bookmakers on the same match are not independent; intervals use weekly blocks. "
                   "Prices of one row are collected at about the same time by the source, not at the same second.")
    return out


def real_xg_study(d: pd.DataFrame) -> dict:
    """2026/27 only: do ratings from real xG beat ratings from shots on target? First 40% of the season trains the
    residual weight, the rest is evaluated. One part-season: an indication, not evidence."""
    s = d[(d["season"] == "2627") & d["hxg"].notna()].copy()
    if len(s) < 800:
        return {"n": int(len(s)), "note": "not enough matches with xG"}
    R = rd.OnlineRatings(0.06)
    f = []
    for _, day in s.groupby("date", sort=True):
        rows = day.to_dict("records")
        for r in rows:
            a, b = R.expect(r["home"], r["away"], r["league"])
            f.append((a - b, (a + b) / 2) if np.isfinite(a) else (0.2, 0.3))
        for r in rows:
            R.update(r["home"], r["away"], r["league"], "2627", r["hxg"], r["axg"], 1.4)
    s["xg_sup"], s["xg_tot"] = np.array(f).T
    P = rd.fair(s, "avg")
    ok = np.isfinite(P[:, 0]) & s["pxg_sup"].notna().to_numpy() & s["hg"].notna().to_numpy()
    s, P = s[ok].reset_index(drop=True), P[ok]
    y, off = s["y"].to_numpy(), np.log(P)
    cut = int(0.4 * len(s))
    tr, te = np.arange(len(s)) < cut, np.arange(len(s)) >= cut
    wk = weeks(s["date"])[te]
    out = {"n_train": int(tr.sum()), "n_test": int(te.sum()), "period": [str(s["date"].min().date()), str(s["date"].max().date())]}
    for n, cols in {"market+real_xg": ["xg_sup", "xg_tot"], "market+pseudo_xg": ["pxg_sup", "pxg_tot"]}.items():
        X = s[cols].to_numpy()
        Q = ResidualLogit(300.0).fit(X[tr], off[tr], y[tr]).predict(X[te], off[te])
        out[n] = paired(ll_rows(Q, y[te]), ll_rows(P[te], y[te]), wk)
    return out


def run(d: pd.DataFrame | None = None, rates: pd.DataFrame | None = None, log=print) -> dict:
    t0 = time.time()
    if d is None:
        d = rd.add_features(rd.load_wide())
    fp = rd.dataset_fingerprint(d)
    log(f"data set: {len(d)} matches, fingerprint {fp[:12]} ({time.time() - t0:.0f} s)")
    full = d
    d = attach_dc(d, rates)
    ts = test_seasons_of(d)
    if not ts:
        raise ValueError("the study needs at least three seasons of results")
    rep = {"dataset_sha256": fp, "matches": int(len(d)), "leagues": sorted(d["league"].unique()),
           "period": [str(d["date"].min().date()), str(d["date"].max().date())],
           "feature_version": rd.FEATURE_VERSION, "test_seasons": ts,
           "boosters": dict(zip(("used", "not_installed"), available_boosters())),
           "dixon_coles_rates": "dc_h" in d, "markets": {}}
    for mk in ("1x2", "ou25"):
        f, y, P, C = market_frame(d, mk)
        preds, info = walk_forward(f, y, P, mk, log, ts)
        r = evaluate(f, y, P, C, preds, info, ts)
        best = min((n for n in preds if n.startswith("market+")), key=lambda n: r["models"][n]["log_loss"])
        r["per_league_market+all"] = per_league(f, y, P, preds["market+all"], seasons=ts)
        r["per_league_team_model"] = per_league(f, y, P, preds["all_logit"], seasons=ts)
        r["segments_market+all"] = segments(f, y, P, preds["market+all"], C, "b365", mk, ts)
        r["segments_team_model"] = segments(f, y, P, preds["all_logit"], C, "b365", mk, ts)
        r["lowest_log_loss_residual_model"] = best
        rep["markets"][mk] = r
    rep["soft_book"] = soft_book_study(full)
    rep["real_xg"] = real_xg_study(full)
    rep["seconds"] = round(time.time() - t0, 1)
    return rep


def main(argv=None) -> int:
    from . import cache
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--rates", default="all22_1,all22_2,all22_3,all22_4", help="cached Dixon-Coles rates (football_lab)")
    a = ap.parse_args(argv)
    parts = [r for r in (cache.load(f"rates_{n}") for n in a.rates.split(",") if n) if r is not None]
    rep = run(rates=pd.concat(parts, ignore_index=True) if parts else None)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(rep, fh, indent=1, default=str)
    print(f"written {a.out} ({rep['seconds']} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
