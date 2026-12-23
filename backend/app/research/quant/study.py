"""Pre-registered football study of 0.5.0 (hypotheses H1-H9 in FOOTBALL_QUANT_AUDIT.md).

Protocol, fixed before any result was seen
  * discovery: test seasons 2014/15-2020/21, never used by earlier studies. Confirmation: 2021/22-2026/27 (H8, which needs
    closing averages: discovery 2021/22-2022/23, confirmation from 2023/24)
  * season S is predicted by models fitted on seasons before S; regularisation and number of trees come from the last training
    season. Boosted trees and forests train on at most the last TREE_SEASONS seasons
  * "better than the market" needs both: Holm-corrected p < 0.05 in discovery and again in confirmation
  * paired per-match differences, weekly block bootstrap; the closing price is a benchmark and a CLV reference, never an input
  * every tested variant is in the output

Parts can run at the same time:  python -m app.research.quant.study --part nomarket_1x2 --features <pickle> --out <json>
"""
from __future__ import annotations

import argparse
import json
import math
import time

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar

from ...probability_engine.calibration import expected_calibration_error
from ...probability_engine.football import score_distribution as sd
from .. import residual_data as rd
from .. import residual_lab as rl
from ..football_lab import holm
from . import context, ratings

DISCOVERY = ["1415", "1516", "1617", "1718", "1819", "1920", "2021"]
CONFIRMATION = ["2122", "2223", "2324", "2425", "2526", "2627"]
MOVE_DISCOVERY, MOVE_CONFIRMATION = ["2122", "2223"], ["2324", "2425", "2526", "2627"]
TREE_SEASONS = 5
ALPHA = 0.05
N_BOOT = 1000

GROUPS = {
    "elo_basic": ["elo_basic"], "elo_margin": ["elo_margin"], "elo_venue": ["elo_venue"], "elo_perf": ["elo_perf"],
    "elo_all": ratings.ELO + ["sos_h", "sos_a"],
    "goals": ["goals_sup", "goals_tot"],
    "form": [f"{c}_{s}" for c in ("form_att", "form_def") for s in "ha"],
    "xg": ["pxg_sup", "pxg_tot", "has_shots"] + [f"{c}_{s}" for c in ("xform_att", "xform_def") for s in "ha"],
    "shots": ["sot_sup", "sot_tot", "shots_sup", "shots_tot", "corners_sup", "corners_tot", "has_shots"],
    "schedule": ["rest_h", "rest_a", "m14_h", "m14_a", "new_h", "new_a", "played_h"],
}
TEAM = ["elo_all", "goals", "form", "xg", "shots", "schedule"]


def cols(groups: list[str]) -> list[str]:
    return list(dict.fromkeys(c for g in groups for c in GROUPS[g]))


# ------------------------------------------------------------------------------------------------ helpers
class SoftLogit(rl.ResidualLogit):
    """ResidualLogit whose target can be a probability vector (the closing price) instead of a result."""

    def fit(self, X, off, Y):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.hstack([np.ones((len(X), 1)), (X - self.mu) / self.sd])
        K, m = off.shape[1], Z.shape[1]
        self.B = np.zeros((m, K))
        if math.isinf(self.l2):
            return self

        def f(b):
            B = np.zeros((m, K))
            B[:, 1:] = b.reshape(m, K - 1)
            s = off + Z @ B
            s = s - s.max(1, keepdims=True)
            lp = s - np.log(np.exp(s).sum(1, keepdims=True))
            return -(Y * lp).sum() + 0.5 * self.l2 * (b @ b), (Z.T @ (np.exp(lp) - Y))[:, 1:].ravel() + self.l2 * b
        self.B[:, 1:] = minimize(f, np.zeros(m * (K - 1)), jac=True, method="L-BFGS-B", options={"maxiter": 300}).x.reshape(m, K - 1)
        return self


def frame(d: pd.DataFrame, market: str) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    """Rows with a complete pre-match market and every feature: identical rows for all compared models."""
    twice = d.columns[d.columns.duplicated()]
    if len(twice):                                   # a clash once dropped 57% of the rows without an error
        raise ValueError(f"duplicate feature columns: {sorted(set(twice))}")
    P, C = rd.fair(d, "avg", market), rd.fair(d, "avg", market, closing=True)
    ok = np.isfinite(P[:, 0]) & d[cols(TEAM)].notna().all(axis=1).to_numpy() & d["hg"].notna().to_numpy()
    y = (d["y"] if market == "1x2" else d["y_ou"]).to_numpy()
    return d[ok].reset_index(drop=True), y[ok], P[ok], C[ok]


def split(seas: np.ndarray, S: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(fit, validation, train) masks: validation is the last training season."""
    tr = seas < S
    v = max(seas[tr])
    return seas < v, seas == v, tr


def wf_logit(X, off, y, seas, tests, uses_market: bool, grid=None) -> tuple[np.ndarray, dict]:
    out, ch = np.full(off.shape, np.nan), {}
    grid = grid or (rl.L2_GRID if uses_market else [1.0, 30.0, 300.0])
    for S in tests:
        te = seas == S
        if not te.any():
            continue
        fit, val, tr = split(seas, S)
        best, bl2 = (rl.ll_rows(rl._soft(off[val]), y[val]).mean(), math.inf) if uses_market else (math.inf, grid[0])
        for l2 in grid:
            v = rl.ll_rows(rl.ResidualLogit(l2).fit(X[fit], off[fit], y[fit]).predict(X[val], off[val]), y[val]).mean()
            if v < best:
                best, bl2 = v, l2
        out[te] = rl.ResidualLogit(bl2).fit(X[tr], off[tr], y[tr]).predict(X[te], off[te])
        ch[S] = "market price unchanged" if math.isinf(bl2) else f"l2={bl2:g}"
    return out, ch


def wf_trees(kind, X, off, y, seas, tests, uses_market: bool) -> tuple[np.ndarray, dict]:
    out, ch = np.full(off.shape, np.nan), {}
    order = sorted(set(seas))
    for S in tests:
        te = seas == S
        if not te.any():
            continue
        fit, val, tr = split(seas, S)
        keep = np.isin(seas, order[max(0, order.index(S) - TREE_SEASONS): order.index(S)])
        fit, tr = fit & keep, tr & keep
        if kind == "forest":
            from sklearn.ensemble import RandomForestClassifier
            m = RandomForestClassifier(300, min_samples_leaf=100, max_features="sqrt", n_jobs=2, random_state=7).fit(X[tr], y[tr])
            out[te], ch[S] = m.predict_proba(X[te]), "300 trees, leaf 100"
        else:
            out[te], n = rl._boost(kind, X[fit], off[fit], y[fit], X[val], off[val], y[val], X[tr], off[tr], y[tr], X[te], off[te],
                                   off.shape[1])
            ch[S] = "market price unchanged" if (n == 0 and uses_market) else f"{n} trees"
    return out, ch


def score(P, y, m) -> dict:
    return {k: v for k, v in rl._metrics(P[m], y[m]).items()}


def compare(preds: dict, info: dict, y, seas, dates, ref: str, phases: dict, family: list[str]) -> dict:
    """Metrics of every model in both phases and the paired difference to `ref`; Holm over `family` per phase."""
    wk, out = rl.weeks(dates), {"reference": ref, "models": {n: {"choices": info.get(n)} for n in preds}, "phases": {}}
    for ph, ss in phases.items():
        m = np.isin(seas, ss) & np.all([np.isfinite(P[:, 0]) for P in preds.values()], axis=0)
        base, pv = rl.ll_rows(preds[ref][m], y[m]), {}
        for n, P in preds.items():
            r = score(P, y, m)
            if n != ref:
                r["vs_ref"] = rl.paired(rl.ll_rows(P[m], y[m]), base, wk[m], N_BOOT)
                if n in family:
                    pv[n] = r["vs_ref"]["p_better"]
            out["models"][n][ph] = r
        h = holm(pv)
        for n in pv:
            out["models"][n][ph]["better_after_holm"] = h[n]
        out["phases"][ph] = {"n": int(m.sum()), "seasons": [s for s in ss if (seas[m] == s).any()], "tests": len(pv),
                             "better_after_holm": sorted(n for n in h if h[n])}
    a, b = list(phases)[:2]
    out["proven"] = sorted(set(out["phases"][a]["better_after_holm"]) & set(out["phases"][b]["better_after_holm"]))
    return out


def dc_table(rates: pd.DataFrame, beta: float) -> pd.DataFrame:
    """Static Dixon-Coles rates (weekly refits, football_lab), optionally blended with the shots-on-target model."""
    lam, mu = rates["lam_g"].to_numpy(), rates["mu_g"].to_numpy()
    if beta:
        cv = rates["conv"].to_numpy()
        ls, ms = cv * rates["lam_s"].to_numpy(), cv * rates["mu_s"].to_numpy()
        ok = np.isfinite(ls) & np.isfinite(ms)
        lam = np.where(ok, lam ** (1 - beta) * np.where(ok, ls, 1) ** beta, lam)
        mu = np.where(ok, mu ** (1 - beta) * np.where(ok, ms, 1) ** beta, mu)
    r = rates[["date", "league", "home", "away"]].copy()
    r["lam"], r["mu"], r["rho"] = lam, mu, rates["rho"].to_numpy()
    return r.drop_duplicates(["date", "league", "home", "away"])


def attach_static(d: pd.DataFrame, rates: pd.DataFrame) -> pd.DataFrame:
    for name, beta in (("dc", 0.0), ("dcs", 0.5)):
        t = dc_table(rates, beta).rename(columns={"lam": f"{name}_lam", "mu": f"{name}_mu", "rho": f"{name}_rho"})
        d = d.merge(t, on=["date", "league", "home", "away"], how="left")
    return d


def to_market(M: np.ndarray, market: str) -> np.ndarray:
    if market == "1x2":
        return sd.p_1x2(M)
    o = sd.p_over(M, 2.5)
    return np.stack([o, 1 - o], 1)


def fit_rho(lam, mu, hg, ag) -> float:
    ix = np.arange(len(lam)) if len(lam) <= 20000 else np.random.default_rng(1).choice(len(lam), 20000, replace=False)
    f = lambda r: -np.log(sd.p_exact(sd.score_matrices(lam[ix], mu[ix], "dixon_coles", r), hg[ix], ag[ix])).mean()
    return float(minimize_scalar(f, bounds=(-0.2, 0.1), method="bounded", options={"xatol": 1e-3}).x)


# ------------------------------------------------------------------------------------------------ dynamic goal model (H1)
ATT = ["goals", "sot", "pxg"]


def dynamic_design(f: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Inputs of the expected-goals regression for the home side and for the away side."""
    lh = {s: (f[f"{s}_tot"] + f[f"{s}_sup"] / 2).to_numpy() for s in ATT}
    la = {s: (f[f"{s}_tot"] - f[f"{s}_sup"] / 2).to_numpy() for s in ATT}
    e = f[["elo_margin", "elo_perf"]].to_numpy()
    form = lambda a, b: f[[f"form_att_{a}", f"xform_att_{a}", f"form_def_{b}", f"xform_def_{b}"]].to_numpy()
    hs = f[["has_shots"]].to_numpy()
    H = np.hstack([np.stack([lh[s] for s in ATT], 1), e, form("h", "a"), hs, np.ones((len(f), 1))])
    A = np.hstack([np.stack([la[s] for s in ATT], 1), -e, form("a", "h"), hs, np.zeros((len(f), 1))])
    return H, A


def poisson_rates(X: np.ndarray, m: dict) -> np.ndarray:
    return np.exp((X - np.asarray(m["mean"])) / np.asarray(m["sd"]) @ np.asarray(m["coef"]) + m["intercept"])


def fit_dynamic(H, A, hg, ag) -> dict:
    """Ridge Poisson regression of the goals of both sides, and the low-score correction for its expected goals."""
    from sklearn.linear_model import PoissonRegressor
    X, g = np.vstack([H, A]), np.concatenate([hg, ag])
    m, s = X.mean(0), X.std(0) + 1e-9
    r = PoissonRegressor(alpha=1e-3, max_iter=500).fit((X - m) / s, g)
    out = {"mean": m.tolist(), "sd": s.tolist(), "coef": r.coef_.tolist(), "intercept": float(r.intercept_)}
    return {**out, "rho": fit_rho(poisson_rates(H, out), poisson_rates(A, out), hg, ag)}


def dynamic_rates(f: pd.DataFrame, tests: list[str], plus: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """Expected goals from the online attack/defence ratings. plus=False: the goal ratings themselves. plus=True: a ridge
    Poisson regression of goals on the goal, shots-on-target and pseudo-xG ratings, Elo and opponent-adjusted form, refitted
    per season on earlier seasons. The home advantage is learned online per league inside the ratings."""
    seas = f["season"].to_numpy()
    hg, ag = f["hg"].to_numpy(dtype=float), f["ag"].to_numpy(dtype=float)
    lam = np.exp((f["goals_tot"] + f["goals_sup"] / 2).to_numpy()) * rd.SCALES["goals"]
    mu = np.exp((f["goals_tot"] - f["goals_sup"] / 2).to_numpy()) * rd.SCALES["goals"]
    rho, info = np.full(len(f), np.nan), {}
    if plus:
        H, A = dynamic_design(f)
        lam, mu = np.full(len(f), np.nan), np.full(len(f), np.nan)
    for S in tests:
        te, tr = seas == S, seas < S
        if not te.any():
            continue
        if plus:
            m = fit_dynamic(H[tr], A[tr], hg[tr], ag[tr])
            lam[te], mu[te], rho[te] = poisson_rates(H[te], m), poisson_rates(A[te], m), m["rho"]
        else:
            rho[te] = fit_rho(lam[tr], mu[tr], hg[tr], ag[tr])
        info[S] = f"rho={rho[te][0]:+.3f}"
    return lam, mu, rho, info


# ------------------------------------------------------------------------------------------------ parts
def part_nomarket(d: pd.DataFrame, market: str, log=print) -> dict:
    """H1-H3: models that never see a price. Reference: the static Dixon-Coles model."""
    f, y, P, C = frame(d, market)
    ok = f["dc_lam"].notna().to_numpy()
    seas, tests = f["season"].to_numpy(), DISCOVERY + CONFIRMATION
    zero, preds, info = np.zeros_like(P), {}, {}
    for n in ("dc", "dcs"):
        M = sd.score_matrices(f[f"{n}_lam"].fillna(1.0), f[f"{n}_mu"].fillna(1.0), "dixon_coles", f[f"{n}_rho"].fillna(0.0))
        q = to_market(M, market)
        q[~ok] = np.nan
        preds["dixon_coles" if n == "dc" else "dixon_coles_shots"] = q
    for n, plus in (("dynamic_dixon_coles", False), ("dynamic_dixon_coles_plus", True)):
        lam, mu, rho, info[n] = dynamic_rates(f, tests, plus)
        g = np.isfinite(lam) & np.isfinite(rho)
        q = np.full(P.shape, np.nan)
        q[g] = to_market(sd.score_matrices(lam[g], mu[g], "dixon_coles", rho[g]), market)
        preds[n] = q
        log(n)
    for g in ("elo_basic", "elo_margin", "elo_venue", "elo_perf", "elo_all"):
        preds[g], info[g] = wf_logit(f[cols([g])].to_numpy(), zero, y, seas, tests, False)
    dyn = preds["dynamic_dixon_coles_plus"]
    L = np.log(np.clip(np.where(np.isfinite(dyn), dyn, 1 / dyn.shape[1]), 1e-4, 1))
    X = np.hstack([f[cols(TEAM)].to_numpy(), L[:, 1:] - L[:, :1]])
    preds["logistic_regression"], info["logistic_regression"] = wf_logit(f[cols(TEAM)].to_numpy(), zero, y, seas, tests, False)
    have, missing = rl.available_boosters()
    for k in have + ["forest"]:
        t = time.time()
        # the two first training seasons have no dynamic model probabilities (flat values), the trees see that as missing information
        preds[k], info[k] = wf_trees(k, X, zero, y, seas, tests, False)
        log(f"{k} {time.time() - t:.0f} s")
    base = ["dynamic_dixon_coles_plus", "logistic_regression", *have, "forest"]
    G = np.stack([np.log(np.clip(preds[b], 1e-9, 1)) for b in base])
    preds["blend_mean"] = rl._soft(np.where(np.isfinite(G).all(0), G.mean(0), 0.0))
    preds["stacking"], info["stacking"] = stack(G, y, seas, tests, preds["blend_mean"])
    fam = [n for n in preds if n != "dixon_coles"]
    r = compare(preds, info, y, seas, f["date"], "dixon_coles", {"discovery": DISCOVERY, "confirmation": CONFIRMATION}, fam)
    # the same models against the market (not a test: they are expected to lose)
    wk = rl.weeks(f["date"])
    for ph, ss in (("discovery", DISCOVERY), ("confirmation", CONFIRMATION)):
        m = np.isin(seas, ss) & np.all([np.isfinite(Q[:, 0]) for Q in preds.values()], axis=0)
        r["phases"][ph]["market"] = score(P, y, m)
        for n, Q in preds.items():
            r["models"][n][ph]["vs_market"] = rl.paired(rl.ll_rows(Q[m], y[m]), rl.ll_rows(P[m], y[m]), wk[m], N_BOOT)
    # H2: Elo variants against the simple Elo. H3: both ensembles against the single model that is best in the same phase
    # (picked with hindsight, which makes the test harder for the ensembles). Holm within each family and phase.
    ens = ["blend_mean", "stacking"]
    r["elo_vs_basic"], r["ensemble_vs_best_single"] = {}, {}
    for ph, ss in (("discovery", DISCOVERY), ("confirmation", CONFIRMATION)):
        m = np.isin(seas, ss) & np.all([np.isfinite(Q[:, 0]) for Q in preds.values()], axis=0)
        L = {n: rl.ll_rows(Q[m], y[m]) for n, Q in preds.items()}
        best = min((n for n in L if n not in ens), key=lambda n: L[n].mean())
        for key, ref, names in (("elo_vs_basic", "elo_basic", ["elo_margin", "elo_venue", "elo_perf", "elo_all"]),
                                ("ensemble_vs_best_single", best, ens)):
            t = {n: rl.paired(L[n], L[ref], wk[m], N_BOOT) for n in names}
            h = holm({n: v["p_better"] for n, v in t.items()})
            r[key][ph] = {"reference": ref, "models": {n: {**t[n], "better_after_holm": h[n]} for n in names}}
    r["not_installed"] = missing
    return r


def stack_weights(G: np.ndarray, y: np.ndarray) -> np.ndarray:
    """G: (models, matches, outcomes) log probabilities, all out-of-sample."""
    n, ix = len(G), np.arange(len(y))

    def f(w):
        s = np.tensordot(w, G, 1)
        s = s - s.max(1, keepdims=True)
        p = np.exp(s) / np.exp(s).sum(1, keepdims=True)
        g = np.array([-(G[k][ix, y] - (p * G[k]).sum(1)).mean() for k in range(n)])
        return -np.log(p[ix, y]).mean() + 1e-3 * ((w - 1 / n) ** 2).sum(), g + 2e-3 * (w - 1 / n)
    return minimize(f, np.full(n, 1 / n), jac=True, bounds=[(0, 2)] * n, method="L-BFGS-B").x


def stack(G: np.ndarray, y, seas, tests, fallback) -> tuple[np.ndarray, dict]:
    """Weights of the base models' log probabilities, fitted on out-of-sample predictions of EARLIER test seasons only.
    Non-negative weights; the first test season uses the plain mean."""
    out, ch = fallback.copy(), {}
    for i, S in enumerate(tests):
        tr, te = np.isin(seas, tests[:i]) & np.isfinite(G).all((0, 2)), seas == S
        if i == 0 or not te.any():
            ch[S] = "mean"
            continue
        w = stack_weights(G[:, tr], y[tr])
        out[te] = rl._soft(np.tensordot(w, G[:, te], 1))
        ch[S] = [round(float(x), 2) for x in w]
    return out, ch


MARKET_AWARE = {"market+elo": ["elo_all"], "market+form": ["goals", "form"], "market+xg": ["xg"], "market+shots": ["shots"],
                "market+schedule": ["schedule"], "market+all": TEAM}


def part_market(d: pd.DataFrame, market: str, log=print) -> dict:
    """H9 and the market-aware candidates of the directive. Reference: the market price itself."""
    f, y, P, C = frame(d, market)
    seas, tests = f["season"].to_numpy(), DISCOVERY + CONFIRMATION
    off = np.log(np.clip(P, 1e-9, 1))
    preds, info = {"market": P}, {}
    preds["market_recalibrated"], info["market_recalibrated"] = wf_logit(off[:, 1:] - off[:, :1], off, y, seas, tests, True)
    for n, g in MARKET_AWARE.items():
        preds[n], info[n] = wf_logit(f[cols(g)].to_numpy(), off, y, seas, tests, True)
        log(n)
    X = np.hstack([f[cols(TEAM)].to_numpy(), off[:, 1:] - off[:, :1]])
    preds["market+all+recalibrated"], info["market+all+recalibrated"] = wf_logit(X, off, y, seas, tests, True)
    for k in rl.available_boosters()[0]:
        preds[f"market+all_{k}"], info[f"market+all_{k}"] = wf_trees(k, X, off, y, seas, tests, True)
        log(k)
    r = compare(preds, info, y, seas, f["date"], "market", {"discovery": DISCOVERY, "confirmation": CONFIRMATION},
                [n for n in preds if n != "market"])
    m = np.isin(seas, CONFIRMATION) & np.isfinite(C[:, 0])
    r["closing"] = {**score(C, y, m), "vs_ref": rl.paired(rl.ll_rows(C[m], y[m]), rl.ll_rows(P[m], y[m]), rl.weeks(f["date"])[m])}
    # what a proven recalibration would be worth in money: flat bets at the average price with positive expected value
    r["money"] = {}
    sel = ("1", "x", "2") if market == "1x2" else ("o", "u")
    O = f[[f"o_avg_{s}" for s in sel]].to_numpy(dtype=float)
    for n in ("market_recalibrated", "market+all"):
        r["money"][n] = {ph: bets(preds[n], O, y, C, f, np.isin(seas, ss), 0.0) for ph, ss in
                         (("discovery", DISCOVERY), ("confirmation", CONFIRMATION))}
    return r


def bets(Q, O, y, C, f, mask, t: float, max_ev: float = 0.15) -> dict:
    ev = np.where(np.isfinite(O) & np.isfinite(Q), O * Q - 1, -np.inf)
    ev = np.where(ev > max_ev, -np.inf, ev)
    k, i = ev.argmax(1), np.arange(len(f))
    m = mask & (ev[i, k] >= t) & np.isfinite(ev[i, k])
    q = pd.DataFrame({"odds": O[i, k][m], "won": (y == k)[m], "p": Q[i, k][m], "clv": O[i, k][m] * C[i, k][m] - 1,
                      "wk": rl.weeks(f["date"])[m], "date": f["date"].to_numpy()[m]}).sort_values("date")
    return rl.bet_table(q)


def part_distribution(d: pd.DataFrame, log=print) -> dict:
    """H4: which count distribution describes the scores best, for the same expected goals. H5: expected goals implied by the
    market against those of the team model, in markets without a reference price."""
    f, y, P, C = frame(d, "1x2")
    ou = rd.fair(f, "avg", "ou25")
    ok = np.isfinite(ou[:, 0])                       # seasons without static rates stay: they are training data
    f, P, ou = f[ok].reset_index(drop=True), P[ok], ou[ok]
    seas, tests = f["season"].to_numpy(), DISCOVERY + CONFIRMATION
    hg, ag = f["hg"].to_numpy(dtype=int), f["ag"].to_numpy(dtype=int)
    im = sd.implied_rates(P, ou[:, 0], rho=-0.05)
    im3 = sd.implied_rates(P, ou[:, 0], rho=None)
    dyn = dynamic_rates(f, tests, True)
    src = {"team": (dyn[0], dyn[1]), "implied": (im[0], im[1])}
    par: dict = {}
    n = len(f)
    targets = {"exact_score": None, "btts": (hg > 0) & (ag > 0), "over_1_5": hg + ag > 1.5, "over_2_5": hg + ag > 2.5,
               "over_3_5": hg + ag > 3.5}
    ll: dict = {}
    probs: dict = {}

    def add(name, M, m):
        pe = sd.p_exact(M, hg[m], ag[m])
        q = {"btts": sd.p_btts(M), **{f"over_{str(x).replace('.', '_')}": sd.p_over(M, x) for x in (1.5, 2.5, 3.5)}}
        a = ll.setdefault(name, {t: np.full(n, np.nan) for t in targets})
        a["exact_score"][m] = -np.log(np.clip(pe, 1e-12, 1))
        for t, p in q.items():
            w = targets[t][m]
            probs.setdefault((name, t), np.full(n, np.nan))[m] = p
            a[t][m] = -np.log(np.clip(np.where(w, p, 1 - p), 1e-12, 1))

    grid = {"poisson": [0.0], "dixon_coles": [-0.12, -0.09, -0.06, -0.03, 0.0], "bivariate": [0.0, 0.04, 0.08, 0.12, 0.18],
            "negbin": [0.0, 0.02, 0.04, 0.07, 0.1]}
    for sname, (lam, mu) in src.items():
        for S in tests:
            te = seas == S
            tr = (seas < S) & np.isfinite(lam)
            if not te.any():
                continue
            if not tr.any():                              # team model: no earlier out-of-sample rates in its first season
                tr = None
            for kind, g in grid.items():
                if tr is None:
                    p = g[len(g) // 2]
                else:
                    ix = np.flatnonzero(tr)
                    ix = ix if len(ix) <= 15000 else np.random.default_rng(2).choice(ix, 15000, replace=False)
                    s = [-np.log(np.clip(sd.p_exact(sd.score_matrices(lam[ix], mu[ix], kind, q), hg[ix], ag[ix]), 1e-12, 1)).mean()
                         for q in g]
                    p = g[int(np.argmin(s))]
                par.setdefault(f"{sname}_{kind}", {})[S] = p
                if sname == "implied" and kind == "dixon_coles":
                    # rates re-solved for the chosen rho, so 1X2 and over 2.5 stay equal to the market
                    r2 = sd.implied_rates(P[te], ou[te, 0], rho=p)
                    add(f"{sname}_{kind}", sd.score_matrices(r2[0], r2[1], kind, p), te)
                else:
                    add(f"{sname}_{kind}", sd.score_matrices(lam[te], mu[te], kind, p), te)
        log(sname)
    te = np.isin(seas, tests)
    add("implied_free_rho", sd.score_matrices(im3[0][te], im3[1][te], "dixon_coles", im3[2][te]), te)
    st = te & f["dcs_lam"].notna().to_numpy()
    add("static_dixon_coles", sd.score_matrices(f["dcs_lam"][st], f["dcs_mu"][st], "dixon_coles", f["dcs_rho"][st]), st)
    wk = rl.weeks(f["date"])
    out = {"parameters": par, "implied_error_max": float(np.nanmax(im[3])), "targets": {}, "n": n}
    for t in targets:
        r = {}
        for ph, ss in (("discovery", DISCOVERY), ("confirmation", CONFIRMATION)):
            m = np.isin(seas, ss) & np.all([np.isfinite(ll[a][t]) for a in ll], axis=0)
            base = ll["static_dixon_coles"][t][m]
            pv, tab = {}, {}
            for a in ll:
                tab[a] = {"log_loss": float(ll[a][t][m].mean())}
                if t != "exact_score":
                    q, w = probs[(a, t)][m], targets[t][m].astype(float)
                    tab[a].update(brier=float(((q - w) ** 2).mean()), ece=expected_calibration_error(q, w),
                                  mean_prob=float(q.mean()), observed=float(w.mean()))
                if a != "static_dixon_coles":
                    tab[a]["vs_static"] = rl.paired(ll[a][t][m], base, wk[m], N_BOOT)
                    pv[a] = tab[a]["vs_static"]["p_better"]
                if a.startswith("implied") and a != "implied_dixon_coles":
                    tab[a]["vs_implied_dixon_coles"] = rl.paired(ll[a][t][m], ll["implied_dixon_coles"][t][m], wk[m], N_BOOT)
                if a.startswith("team") and a != "team_dixon_coles":
                    tab[a]["vs_team_dixon_coles"] = rl.paired(ll[a][t][m], ll["team_dixon_coles"][t][m], wk[m], N_BOOT)
            h = holm(pv)
            for a in pv:
                tab[a]["better_after_holm"] = h[a]
            r[ph] = {"n": int(m.sum()), "models": tab}
        out["targets"][t] = r
    return out


CONTEXT = {"market+squad_value": ["val"], "market+missing_regulars": ["missing"],
           "market+schedule_all_competitions": ["rest_all", "all7", "all14", "all30", "europe_before", "europe_after"],
           "market+new_manager": ["new_manager"], "market+all_context": context.PRE}


def part_context(d: pd.DataFrame, market: str = "1x2", log=print) -> dict:
    """H6 (known before the match) and H7 (the announced line-up, known about an hour before). 11 first tiers."""
    names = [f"{c}_{s}" for c in context.PRE + context.LINEUP for s in "ha"]
    d = d[d[names].notna().all(axis=1)].reset_index(drop=True)
    f, y, P, C = frame(d, market)
    seas, tests = f["season"].to_numpy(), DISCOVERY + CONFIRMATION
    off = np.log(np.clip(P, 1e-9, 1))
    both = lambda cs: f[[f"{c}_{s}" for c in cs for s in "ha"]].to_numpy()
    preds, info = {"market": P}, {}
    for n, cs in CONTEXT.items():
        preds[n], info[n] = wf_logit(both(cs), off, y, seas, tests, True)
    r = compare(preds, info, y, seas, f["date"], "market", {"discovery": DISCOVERY, "confirmation": CONFIRMATION},
                [n for n in preds if n != "market"])
    # value of the context without a price: added to the team model
    zero = np.zeros_like(P)
    T = f[cols(TEAM)].to_numpy()
    p2, i2 = {}, {}
    p2["team"], i2["team"] = wf_logit(T, zero, y, seas, tests, False)
    p2["team+context"], i2["team+context"] = wf_logit(np.hstack([T, both(context.PRE)]), zero, y, seas, tests, False)
    p2["team+context+lineup"], i2["team+context+lineup"] = wf_logit(np.hstack([T, both(context.PRE + context.LINEUP)]), zero, y, seas,
                                                                    tests, False)
    r["without_market"] = compare(p2, i2, y, seas, f["date"], "team", {"discovery": DISCOVERY, "confirmation": CONFIRMATION},
                                  ["team+context", "team+context+lineup"])
    # H7: the line-up against the price before the match (it was not known then) and against the closing price
    r["lineup"] = {}
    q, _ = wf_logit(both(context.LINEUP), off, y, seas, tests, True)
    r["lineup"]["vs_price_before_match"] = compare({"market": P, "market+lineup": q}, {}, y, seas, f["date"], "market",
                                                   {"discovery": DISCOVERY, "confirmation": CONFIRMATION}, ["market+lineup"])
    has = np.isfinite(C[:, 0])
    g, yc, Cc = f[has].reset_index(drop=True), y[has], C[has]
    oc, sc = np.log(np.clip(Cc, 1e-9, 1)), g["season"].to_numpy()
    ct = [s for s in sorted(set(sc))[2:]]
    q, _ = wf_logit(g[["lu_h", "lu_a"]].to_numpy(), oc, yc, sc, ct, True)
    m = np.isin(sc, ct)
    r["lineup"]["vs_closing_price"] = {"n": int(m.sum()), "seasons": ct,
                                       **rl.paired(rl.ll_rows(q[m], yc[m]), rl.ll_rows(Cc[m], yc[m]), rl.weeks(g["date"])[m], N_BOOT)}
    r["leagues"] = sorted(f["league"].unique())
    return r


# ------------------------------------------------------------------------------------------------ movement of the price (H8)
PIN_UNRELIABLE = pd.Timestamp("2025-07-23")        # stated by the source: Pinnacle prices are stale from this day


def book_features(f: pd.DataFrame, P: np.ndarray) -> np.ndarray:
    """What the other prices of the same moment say: difference of each bookmaker's fair price to the consensus, spread of the
    prices, and the handicap market's view of the goal difference."""
    out, lp = [], np.log(np.clip(P, 1e-9, 1))
    for b in ("pinnacle", "exchange", "b365", "bwin", "williamhill", "betvictor"):
        q = rd.fair(f, b)
        if b == "pinnacle":
            q[(f["date"] >= PIN_UNRELIABLE).to_numpy()] = np.nan
        x = np.log(np.clip(q, 1e-9, 1)) - lp
        has = np.isfinite(x[:, 0])
        out += [np.clip(np.where(has, x[:, 1] - x[:, 0], 0.0), -.3, .3), np.clip(np.where(has, x[:, 2] - x[:, 0], 0.0), -.3, .3), has.astype(float)]
    for s in ("1", "x", "2"):
        out.append(np.nan_to_num(np.log(f[f"o_max_{s}"].to_numpy(dtype=float) / f[f"o_avg_{s}"].to_numpy(dtype=float))).clip(0, .4))
    ou = rd.fair(f, "avg", "ou25")
    im = sd.implied_rates(P, np.where(np.isfinite(ou[:, 0]), ou[:, 0], 0.5), rho=-0.05)
    ah = rd.devig(f[["ah_home", "ah_away"]].to_numpy(dtype=float))
    ok = np.isfinite(ah[:, 0]) & np.isfinite(f["ah_line"].to_numpy(dtype=float))
    # expected goal difference in the handicap market: minus the line, moved by the price (about 1.6 goals per unit of probability)
    sup = np.where(ok, -f["ah_line"].to_numpy(dtype=float) + 1.6 * (np.nan_to_num(ah[:, 0], nan=.5) - .5), im[0] - im[1])
    out += [np.clip(sup - (im[0] - im[1]), -1, 1), ok.astype(float)]
    return np.stack(out, 1)


def part_movement(d: pd.DataFrame, log=print) -> dict:
    """H8: how much of the move from the price before the match to the closing price can be predicted, and is it worth money
    at the prices of single bookmakers (each one standing in for AdmiralBet)?"""
    f, y, P, C = frame(d, "1x2")
    ok = np.isfinite(C[:, 0])
    f, y, P, C = f[ok].reset_index(drop=True), y[ok], P[ok], C[ok]
    seas, tests = f["season"].to_numpy(), MOVE_DISCOVERY + MOVE_CONFIRMATION
    off, wk = np.log(np.clip(P, 1e-9, 1)), rl.weeks(f["date"])
    T = f[cols(TEAM)].to_numpy()
    B = book_features(f, P)
    X = {"team": T, "books": B, "team+books": np.hstack([T, B]), "recalibration": off[:, 1:] - off[:, :1]}
    kl = lambda Q: (C * (np.log(C) - np.log(np.clip(Q, 1e-12, 1)))).sum(1)
    phases = {"discovery": MOVE_DISCOVERY, "confirmation": MOVE_CONFIRMATION}
    out = {"n": len(f), "phases": phases, "movement": {}, "result": {}, "money": {}}
    preds = {}
    for n, x in X.items():
        Q = np.full(P.shape, np.nan)
        for S in tests:
            fit, val, tr = split(seas, S)
            te = seas == S
            if not te.any():
                continue
            if not fit.any():                     # only one training season
                fit = tr
            best = min((10.0, 100.0, 1000.0), key=lambda l2: float(
                (-(C[val] * np.log(np.clip(SoftLogit(l2).fit(x[fit], off[fit], C[fit]).predict(x[val], off[val]), 1e-12, 1))).sum(1)).mean()))
            Q[te] = SoftLogit(best).fit(x[tr], off[tr], C[tr]).predict(x[te], off[te])
        preds[n] = Q
        out["movement"][n] = {}
        for ph, ss in phases.items():
            m = np.isin(seas, ss)
            a, b = kl(Q)[m], kl(P)[m]
            out["movement"][n][ph] = {"share_explained": float(1 - a.mean() / b.mean()), **rl.paired(a, b, wk[m], N_BOOT)}
        log(n)
    out["result"] = compare({"market": P, **preds}, {}, y, seas, f["date"], "market", phases, list(preds))
    # money: every retail bookmaker as the only shop, one bet per match, consensus rule against consensus + predicted movement
    sel = ("1", "x", "2")
    for rule, Q in (("consensus", P), ("predicted_closing", preds["team+books"]), ("predicted_closing_books_only", preds["books"])):
        out["money"][rule] = {}
        for t in (0.0, 0.02, 0.05):
            for ph, ss in phases.items():
                pool = []
                for b in rd.BOOKS:
                    O = f[[f"o_{b}_{s}" for s in sel]].to_numpy(dtype=float)
                    ev = np.where(np.isfinite(O) & np.isfinite(Q), O * Q - 1, -np.inf)
                    ev = np.where(ev > 0.15, -np.inf, ev)
                    k, i = ev.argmax(1), np.arange(len(f))
                    m = np.isin(seas, ss) & np.isfinite(ev[i, k]) & (ev[i, k] >= t)
                    pool.append(pd.DataFrame({"odds": O[i, k][m], "won": (y == k)[m], "p": Q[i, k][m], "clv": O[i, k][m] * C[i, k][m] - 1,
                                              "wk": wk[m], "date": f["date"].to_numpy()[m], "book": b}))
                q = pd.concat(pool).sort_values("date")
                r = rl.bet_table(q)
                r["by_book"] = {b: {"bets": int(len(g)), "yield": float(np.where(g["won"], g["odds"] - 1, -1).mean()),
                                    "clv": float(g["clv"].mean())} for b, g in q.groupby("book")}
                out["money"][rule].setdefault(f"{t:g}", {})[ph] = r
    out["money_note"] = ("Bets of different bookmakers on the same match are not independent; intervals use weekly blocks. Primary test, "
                         "chosen in advance: predicted closing price, EV of at least 2%, all bookmakers together. The rule "
                         "predicted_closing_books_only was added after the first look at the results: exploratory.")
    return out


PARTS = {"nomarket_1x2": lambda d, l: part_nomarket(d, "1x2", l), "nomarket_ou25": lambda d, l: part_nomarket(d, "ou25", l),
         "market_1x2": lambda d, l: part_market(d, "1x2", l), "market_ou25": lambda d, l: part_market(d, "ou25", l),
         "distribution": part_distribution, "context": lambda d, l: part_context(d, "1x2", l), "movement": part_movement}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", required=True, choices=sorted(PARTS))
    ap.add_argument("--features", required=True, help="pickle written by app.research.quant.build")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    t0 = time.time()
    d = pd.read_pickle(a.features)
    r = PARTS[a.part](d, lambda *x: print(f"[{time.time() - t0:.0f} s]", *x, flush=True))
    r["meta"] = {"part": a.part, "dataset_sha256": rd.dataset_fingerprint(d), "matches": int(len(d)), "features": ratings.VERSION,
                 "period": [str(d["date"].min().date()), str(d["date"].max().date())], "bootstrap": N_BOOT,
                 "seconds": round(time.time() - t0, 1)}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(r, fh, indent=1, default=str)
    print(f"written {a.out} ({r['meta']['seconds']} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
