"""Football research lab: walk-forward rate generation + experiments on identical out-of-sample rows.

Usage (from backend/):
  python -m app.research.football_lab rates  --name main8  [--leagues E0,E1,...] [--newcomer]
  python -m app.research.football_lab report --name main8
  python -m app.research.football_lab leagues --name lower --market bk     (per-league study, Holm-corrected)

`rates` refits, every week and using only earlier matches, two Dixon-Coles models per league:
goals (hg/ag) and shots on target (hst/ast). It stores the expected-goal rates per match, so any
blend of the two can be evaluated later without refitting. Nothing here changes production code.
"""
from __future__ import annotations

import argparse
import json
import math

import numpy as np
import pandas as pd

from ..backtesting.football import _devig_cols
from ..backtesting.metrics import log_loss_multi
from ..data_collection.sports_data.football_data_uk import FootballDataUK
from ..probability_engine.football.dixon_coles import fit_dixon_coles, markets_from_matrix, score_matrix
from ..probability_engine.football.features import build_features
from . import cache

MAIN8 = ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"]


def generate_rates(matches: pd.DataFrame, test_seasons: list[str], step_days: int = 7,
                   newcomer: bool = False, xi: float = 0.0019, ridge: float = 2.0, with_sot: bool = True,
                   log=print) -> pd.DataFrame:
    feats, _ = build_features(matches)
    out = []
    step = pd.Timedelta(days=step_days)
    for league, g in feats.groupby("league"):
        lg = matches[matches["league"] == league]
        has_sot = with_sot and "hst" in lg and lg["hst"].notna().mean() > 0.8
        test = g[g["season"].isin(test_seasons)].sort_values("date")
        if test.empty:
            continue
        t, end, prev_g, prev_s = test["date"].min(), test["date"].max(), None, None
        while t <= end:
            wnd = test[(test["date"] >= t) & (test["date"] < t + step)]
            if len(wnd):
                fg = fit_dixon_coles(lg, t, xi=xi, ridge=ridge, init=prev_g, newcomer_prior=newcomer)
                fs = None
                if has_sot:
                    fs = fit_dixon_coles(lg, t, xi=xi, ridge=ridge, init=prev_s, newcomer_prior=newcomer,
                                         goal_cols=("hst", "ast"))
                if fg is not None:
                    prev_g = fg
                    prev_s = fs or prev_s
                    hist = lg[(lg["date"] < t) & (lg["date"] >= t - pd.Timedelta(days=365))]
                    conv = (float((hist["hg"] + hist["ag"]).sum() / max((hist["hst"] + hist["ast"]).sum(), 1))
                            if has_sot else np.nan)
                    for idx, r in wnd.iterrows():
                        eg = fg.expected_goals(r["home"], r["away"])
                        if eg is None:
                            continue
                        es = fs.expected_goals(r["home"], r["away"]) if fs is not None else None
                        out.append({"idx": idx, "lam_g": eg[0], "mu_g": eg[1], "rho": fg.rho,
                                    "lam_s": es[0] if es else np.nan, "mu_s": es[1] if es else np.nan,
                                    "conv": conv,
                                    "tw_min": min(fg.team_weight.get(r["home"], 0), fg.team_weight.get(r["away"], 0))})
            t += step
        log(f"  {league}: done ({sum(1 for _ in out)} rows so far)")
    o = pd.DataFrame(out).set_index("idx")
    res = feats.loc[o.index].join(o).dropna(subset=["hg", "ag"])
    res["y1x2"] = np.select([res["hg"] > res["ag"], res["hg"] == res["ag"]], [0, 1], 2)
    res["yo25"] = ((res["hg"] + res["ag"]) > 2.5).astype(int)
    for prefix, cols in (("bk", ["bk_1", "bk_x", "bk_2"]), ("bkc", ["bkc_1", "bkc_x", "bkc_2"]),
                         ("pinc", ["pinc_1", "pinc_x", "pinc_2"]), ("avg", ["avg_1", "avg_x", "avg_2"])):
        P = _devig_cols(res, cols)
        res[f"m{prefix}_h"], res[f"m{prefix}_d"], res[f"m{prefix}_a"] = P[:, 0], P[:, 1], P[:, 2]
    for prefix, cols in (("bk", ["bk_o25", "bk_u25"]), ("bkc", ["bkc_o25", "bkc_u25"])):
        res[f"m{prefix}_o25"] = _devig_cols(res, cols)[:, 0]
    return res.sort_values("date")


def probs_from_rates(df: pd.DataFrame, beta: float = 0.0) -> pd.DataFrame:
    """beta = weight of the shots-on-target model in log expected goals (0 = goals-only Dixon-Coles)."""
    out = np.zeros((len(df), 4))
    lg_, mg_, ls, ms, cv, rho = (df[c].to_numpy(dtype=float) for c in ("lam_g", "mu_g", "lam_s", "mu_s", "conv", "rho"))
    for i in range(len(df)):
        lam, mu = lg_[i], mg_[i]
        if beta > 0 and np.isfinite(ls[i]) and np.isfinite(cv[i]):
            lam = math.exp((1 - beta) * math.log(lam) + beta * math.log(cv[i] * ls[i]))
            mu = math.exp((1 - beta) * math.log(mu) + beta * math.log(cv[i] * ms[i]))
        p = markets_from_matrix(score_matrix(lam, mu, rho[i]))
        out[i] = [p[("1X2", "1", None)], p[("1X2", "X", None)], p[("1X2", "2", None)], p[("OU", "O", 2.5)]]
    return pd.DataFrame(out, index=df.index, columns=["p_h", "p_d", "p_a", "p_o25"])


# ---------------------------------------------------------------- evaluation helpers
def match_logloss(P: np.ndarray, y: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1))


def paired_delta(ll_new: np.ndarray, ll_base: np.ndarray, dates: pd.Series, n_boot: int = 2000,
                 seed: int = 1) -> dict:
    """Mean per-match log-loss difference (new - base) with a weekly block-bootstrap 95% CI.
    Negative = the new model is better."""
    d = ll_new - ll_base
    wk = pd.to_datetime(dates).dt.to_period("W").astype(str).to_numpy()
    blocks = pd.Series(d).groupby(wk).agg(["sum", "count"])
    s, c = blocks["sum"].to_numpy(), blocks["count"].to_numpy()
    rng = np.random.default_rng(seed)
    bs = []
    for _ in range(n_boot):
        i = rng.integers(0, len(s), len(s))
        bs.append(s[i].sum() / c[i].sum())
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return {"delta": float(d.mean()), "ci95": [float(lo), float(hi)], "n": int(len(d)),
            "significant_improvement": bool(hi < 0), "significant_worse": bool(lo > 0),
            # one-sided bootstrap p-value for "new is better" (used for multiple-testing correction)
            "p_improve": float(np.mean(np.asarray(bs) >= 0))}


def logpool_test(P_model: np.ndarray, P_mkt: np.ndarray, y: np.ndarray, seasons: np.ndarray,
                 dates: pd.Series, min_train: int = 1000) -> dict:
    """Does the model carry information the market price lacks?

    For each season S, fit a multinomial logistic regression of the result on log(market) and
    log(model) probabilities using seasons < S only, predict season S, and compare its log loss
    with the de-vigged market on the same rows (paired, block bootstrap)."""
    from sklearn.linear_model import LogisticRegression
    Xm = np.log(np.clip(P_mkt, 1e-6, 1))
    Xb = np.log(np.clip(P_model, 1e-6, 1))
    X = np.hstack([Xm, Xb])
    pred = np.full(P_mkt.shape, np.nan)
    coefs = {}
    for S in sorted(set(seasons))[1:]:
        tr, te = seasons < S, seasons == S
        if tr.sum() < min_train:
            continue
        m = LogisticRegression(max_iter=1000, alpha=0.5).fit(X[tr], y[tr])
        pred[te] = m.predict_proba(X[te])
        coefs[S] = np.round(m.coef_, 3).tolist()
    ok = ~np.isnan(pred[:, 0])
    if ok.sum() == 0:
        return {"error": "not enough seasons"}
    res = paired_delta(match_logloss(pred[ok], y[ok]), match_logloss(P_mkt[ok], y[ok]), dates[ok])
    return {**res, "coef_by_season[market h,d,a | model h,d,a]": coefs}


def holm(pvals: dict, alpha: float = 0.05) -> dict:
    """Holm-Bonferroni: returns {key: rejected at alpha} controlling the family-wise error rate."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, out, stop = len(items), {}, False
    for i, (k, p) in enumerate(items):
        ok = (not stop) and p <= alpha / (m - i)
        stop = stop or not ok
        out[k] = bool(ok)
    return out


def league_study(df: pd.DataFrame, market: str = "bk", beta: float = 0.5, min_ev: float = 0.03) -> dict:
    """Per-league test of whether the model adds information to the market, with Holm correction.

    market: column prefix of de-vigged probabilities ('bk' = Bet365 pre-match, 'pinc' = Pinnacle closing,
    'bkc' = Bet365 closing). beta is fixed (tuned on the main leagues), nothing is tuned here.
    Betting simulation: flat 1u on the best selection per match with model EV >= min_ev at the
    corresponding odds (pre-match if available, else the same closing price - optimistic)."""
    cols = [f"m{market}_h", f"m{market}_d", f"m{market}_a"]
    d = df.dropna(subset=cols)
    d = d[d["season"] != sorted(df["season"].unique())[0]]          # first season = model warm-up
    P = probs_from_rates(d, beta)[["p_h", "p_d", "p_a"]].to_numpy()
    M = d[cols].to_numpy()
    y = d["y1x2"].to_numpy()
    odds_cols = {"bk": ["bk_1", "bk_x", "bk_2"], "pinc": ["pinc_1", "pinc_x", "pinc_2"],
                 "bkc": ["bkc_1", "bkc_x", "bkc_2"]}[market]
    O = d[odds_cols].to_numpy(dtype=float)
    res, p_info, p_yield = {}, {}, {}
    for lg in sorted(d["league"].unique()):
        ix = np.flatnonzero(d["league"].to_numpy() == lg)
        dates = d["date"].iloc[ix].reset_index(drop=True)
        r = {"n": int(len(ix)),
             "model_ll": float(match_logloss(P[ix], y[ix]).mean()),
             "market_ll": float(match_logloss(M[ix], y[ix]).mean()),
             "model_vs_market": paired_delta(match_logloss(P[ix], y[ix]), match_logloss(M[ix], y[ix]), dates)}
        lp = logpool_test(P[ix], M[ix], y[ix], d["season"].to_numpy()[ix], dates, min_train=500)
        r["logpool_vs_market"] = {k: v for k, v in lp.items() if not k.startswith("coef")}
        if "p_improve" in lp:
            p_info[lg] = lp["p_improve"]
        ev = P[ix] * O[ix] - 1
        ev = np.where(np.isfinite(ev), ev, -np.inf)
        k = ev.argmax(1)
        sel = ev[np.arange(len(ix)), k] >= min_ev
        if sel.sum() >= 30:
            pnl = np.where(k[sel] == y[ix][sel], O[ix][sel, k[sel]] - 1, -1.0)
            rng = np.random.default_rng(3)
            bs = [pnl[rng.integers(0, len(pnl), len(pnl))].mean() for _ in range(2000)]
            r["value_sim"] = {"bets": int(sel.sum()), "yield": float(pnl.mean()),
                              "ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]}
            p_yield[lg] = float(np.mean(np.asarray(bs) <= 0))
        res[lg] = r
    h_info, h_yield = holm(p_info), holm(p_yield)
    for lg in res:
        res[lg]["holm_info_significant"] = h_info.get(lg)
        res[lg]["holm_yield_significant"] = h_yield.get(lg)
    pooled = logpool_test(P, M, y, d["season"].to_numpy(), d["date"].reset_index(drop=True))
    return {"market": market, "beta": beta, "n": int(len(d)), "per_league": res,
            "pooled_logpool_vs_market": {k: v for k, v in pooled.items() if not k.startswith("coef")},
            "n_leagues_info_significant_after_holm": int(sum(h_info.values())),
            "n_leagues_yield_significant_after_holm": int(sum(h_yield.values()))}


def _report(name: str) -> dict:
    df = cache.load(f"rates_{name}")
    if df is None:
        raise SystemExit(f"no cached rates '{name}' - run `rates` first")
    return evaluate(df)


def evaluate(df: pd.DataFrame, betas=(0.0, 0.25, 0.5, 0.75), tune_season: str | None = None) -> dict:
    """Compare goal/SoT blends on identical rows. beta is chosen on `tune_season` only
    (default: the earliest season) and reported on the remaining seasons."""
    seasons = sorted(df["season"].unique())
    tune_season = tune_season or seasons[0]
    ev = df[(df["season"] != tune_season)].dropna(subset=["mbk_h"])
    tu = df[df["season"] == tune_season].dropna(subset=["mbk_h"])
    y_ev, y_tu = ev["y1x2"].to_numpy(), tu["y1x2"].to_numpy()
    tune = {}
    for b in betas:
        P = probs_from_rates(tu, b)[["p_h", "p_d", "p_a"]].to_numpy()
        tune[b] = log_loss_multi(P, y_tu)
    beta_star = min(tune, key=tune.get)
    base = probs_from_rates(ev, 0.0)
    best = probs_from_rates(ev, beta_star)
    Pm = ev[["mbk_h", "mbk_d", "mbk_a"]].to_numpy()
    ll_base, ll_best, ll_mkt = (match_logloss(P, y_ev) for P in
                                (base[["p_h", "p_d", "p_a"]].to_numpy(), best[["p_h", "p_d", "p_a"]].to_numpy(), Pm))
    out = {"tune_season": tune_season, "tune_logloss_by_beta": tune, "beta_star": beta_star,
           "eval_rows": int(len(ev)),
           "logloss": {"dc_goals": float(ll_base.mean()), f"dc_goals_sot_beta{beta_star}": float(ll_best.mean()),
                       "bet365_prematch": float(ll_mkt.mean())},
           "delta_best_vs_goals": paired_delta(ll_best, ll_base, ev["date"]),
           "delta_best_vs_market": paired_delta(ll_best, ll_mkt, ev["date"]),
           "logpool_best_plus_market": logpool_test(best[["p_h", "p_d", "p_a"]].to_numpy(), Pm, y_ev,
                                                    ev["season"].to_numpy(), ev["date"])}
    # per league
    per = {}
    for lg, g in ev.groupby("league"):
        Pg = best.loc[g.index, ["p_h", "p_d", "p_a"]].to_numpy()
        yg = g["y1x2"].to_numpy()
        per[lg] = {"n": int(len(g)), "model": round(float(match_logloss(Pg, yg).mean()), 4),
                   "market": round(float(match_logloss(g[["mbk_h", "mbk_d", "mbk_a"]].to_numpy(), yg).mean()), 4)}
    out["per_league"] = per
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rates")
    r.add_argument("--name", required=True)
    r.add_argument("--leagues", default=",".join(MAIN8))
    r.add_argument("--seasons", default="2223,2324,2425,2526,2627")
    r.add_argument("--newcomer", action="store_true")
    r.add_argument("--xi", type=float, default=0.0019)
    r.add_argument("--ridge", type=float, default=2.0)
    r.add_argument("--extra", action="store_true", help="use the extra-league files (closing odds only)")
    rp = sub.add_parser("report")
    rp.add_argument("--name", required=True)
    ls_ = sub.add_parser("leagues", help="per-league model-vs-market study with Holm correction")
    ls_.add_argument("--name", required=True)
    ls_.add_argument("--market", default="bk", choices=["bk", "pinc", "bkc"])
    a = ap.parse_args(argv)
    if a.cmd == "rates":
        src = FootballDataUK()
        fb = src.load_extra(a.leagues.split(",")) if a.extra else src.load(leagues=a.leagues.split(","))
        df = generate_rates(fb, a.seasons.split(","), newcomer=a.newcomer, xi=a.xi, ridge=a.ridge)
        cache.save(f"rates_{a.name}", df)
        print(f"saved rates_{a.name}: {len(df)} rows")
    elif a.cmd == "leagues":
        df = cache.load(f"rates_{a.name}")
        if df is None:
            raise SystemExit(f"no cached rates '{a.name}' - run `rates` first")
        print(json.dumps(league_study(df, a.market), indent=1, default=str))
    else:
        print(json.dumps(_report(a.name), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
