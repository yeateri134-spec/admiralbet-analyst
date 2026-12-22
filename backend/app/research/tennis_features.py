"""Tennis research: does anything known before a match improve on the surface Elo?

Groups tested: ranking, recent form, opponent strength, serve and return (adjusted for the opponent and the surface),
break points, fatigue, rest, match format, and retirement in the last match (the only trace of availability this
source has; it holds no injury or withdrawal reports). Everything is computed in one chronological pass: all matches of
a day get their features before any match of that day changes a rating.

What this study cannot say: whether tennis can beat the market. The source has no odds, so a better model here is still
not a reason to recommend a bet. Match dates are approximated from the tournament start and the round, which blurs the
fatigue and rest features. Data: Jeff Sackmann / Tennis Abstract, CC BY-NC-SA 4.0 (non-commercial)."""
from __future__ import annotations

import hashlib
import math
from collections import defaultdict, deque

import numpy as np
import pandas as pd

from ..probability_engine.tennis.model import TennisState, adjust_best_of
from .football_lab import holm, paired_delta

FEATURE_VERSION = "tennis-features-v1"
WARMUP_UNTIL, FIRST_TEST = 2013, 2019         # ratings only before 2013; test seasons from 2019
MIN_MATCHES = 20
L2_GRID = [500.0, 50.0, 5.0, 0.5]
BENCHMARK = "elo_recalibrated"             # every variant rescales the Elo, so the gain of a group is measured from here
GROUPS = {
    "ranking": ["rank"],
    "form": ["form_short", "form_long"],
    "opponents": ["opp_strength", "surface_exp"],
    "serve_return": ["serve", "ret"],
    "break_points": ["bp_saved", "bp_won"],
    "fatigue_rest": ["points_4d", "matches_14d", "rest", "layoff"],
    "retired_last": ["retired_last"],
    "format": ["logit_bo5"],
}
ALL = [f for g in GROUPS.values() for f in g]


class _Player:
    __slots__ = ("serve", "ret", "bps", "bpw", "fs", "fl", "opp", "n_stats", "days", "last", "retired", "surf")

    def __init__(self):
        self.serve = self.ret = self.bps = self.bpw = self.fs = self.fl = 0.0
        self.opp, self.n_stats, self.last, self.retired = None, 0, None, False
        self.days: deque = deque(maxlen=40)            # (date, points played)
        self.surf: deque = deque(maxlen=120)           # (date, surface)


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def build(df: pd.DataFrame) -> pd.DataFrame:
    """One row per match, features as winner minus loser. The fits have no intercept and are the same for
    both orientations of a match, so only the difference between the players carries information."""
    df = df.sort_values(["date", "match_num"], kind="stable").reset_index(drop=True)
    st = TennisState(surface_weight=0.5, k_num=250.0, k_off=5.0, k_exp=0.4)
    pl: dict = defaultdict(_Player)
    mu: dict = defaultdict(lambda: [0.60 * 2000, 2000.0])      # serve points won per tour and surface
    out = []

    def one(p: _Player, name, surface, date) -> dict:
        d4 = sum(n for d, n in p.days if 0 < (date - d).days <= 4)
        d14 = sum(1 for d, _ in p.days if 0 < (date - d).days <= 14)
        gap = min((date - p.last).days, 365) if p.last is not None else 365
        return {"form_short": p.fs, "form_long": p.fl, "opp_strength": (p.opp or 1500.0) / 100.0,
                "surface_exp": math.log1p(sum(1 for d, s in p.surf if s == surface and (date - d).days <= 365)),
                "serve": p.serve if p.n_stats >= 5 else None, "ret": p.ret if p.n_stats >= 5 else None,
                "bp_saved": p.bps if p.n_stats >= 5 else None, "bp_won": p.bpw if p.n_stats >= 5 else None,
                "points_4d": d4 / 100.0, "matches_14d": float(d14), "rest": math.log1p(gap), "layoff": float(gap > 60),
                "retired_last": float(p.retired and gap <= 60)}

    for date, day in df.groupby("date", sort=True):
        rows = day.to_dict("records")
        for r in rows:
            w, lo, s = r["winner"], r["loser"], r["surface"]
            p3, _, _ = st.prob(w, lo, s)
            p = adjust_best_of(p3, int(r["best_of"]))
            a, b = one(pl[w], w, s, date), one(pl[lo], lo, s, date)
            f = {k: (0.0 if a[k] is None or b[k] is None else a[k] - b[k]) for k in a}
            f["rank"] = math.log(r["lrank"] if r["lrank"] == r["lrank"] else 2000) - math.log(
                r["wrank"] if r["wrank"] == r["wrank"] else 2000)
            z = float(_logit(p))
            f.update(logit=z, logit_bo5=z if int(r["best_of"]) == 5 else 0.0, p_elo=p, p3=p3,
                     n_w=st.n_overall[w], n_l=st.n_overall[lo])
            out.append(f)
        for r, f in zip(rows, out[-len(rows):]):
            c = str(r["comment"]).lower()
            if c.startswith("walkover"):
                continue
            w, lo, s = r["winner"], r["loser"], r["surface"]
            pw, pb = pl[w], pl[lo]
            rw, rl = st.overall[w], st.overall[lo]
            for q, won, e, opp in ((pw, 1.0, f["p3"], rl), (pb, 0.0, 1 - f["p3"], rw)):
                q.fs += 0.25 * ((won - e) - q.fs)
                q.fl += 0.07 * ((won - e) - q.fl)
                q.opp = opp if q.opp is None else q.opp + 0.1 * (opp - q.opp)
            sv, lv = r.get("w_svpt"), r.get("l_svpt")
            pts = (sv if sv == sv and sv else 0) + (lv if lv == lv and lv else 0)
            if pts >= 40 and sv and lv:
                m = mu[(r["tour"], s)]
                base = m[0] / m[1]
                ow, ol = ((r["w_1stWon"] or 0) + (r["w_2ndWon"] or 0)) / sv, ((r["l_1stWon"] or 0) + (r["l_2ndWon"] or 0)) / lv
                if ow == ow and ol == ol:
                    ew, el = base + pw.serve - pb.ret, base + pb.serve - pw.ret
                    k = 0.08
                    pw.serve += k * (ow - ew)
                    pb.ret -= k * (ow - ew)
                    pb.serve += k * (ol - el)
                    pw.ret -= k * (ol - el)
                    m[0] += ow * sv + ol * lv
                    m[1] += sv + lv
                    for srv, rcv, won_pct, fc, sd in ((pw, pb, ow, r.get("w_bpFaced"), r.get("w_bpSaved")),
                                                      (pb, pw, ol, r.get("l_bpFaced"), r.get("l_bpSaved"))):
                        if fc == fc and sd == sd and fc:
                            extra = sd / fc - won_pct              # better or worse than on ordinary serve points
                            wt = 0.05 * min(fc, 10) / 5
                            srv.bps += wt * (extra - srv.bps)
                            rcv.bpw += wt * (-extra - rcv.bpw)
                    pw.n_stats += 1
                    pb.n_stats += 1
            for q in (pw, pb):
                q.days.append((date, pts or 130))
                q.surf.append((date, s))
                q.last = date
            pw.retired, pb.retired = False, c.startswith("retired")
            st.update(w, lo, s, date, k_mult=0.5 if c.startswith(("retired", "disqualified")) else 1.0)
    X = pd.DataFrame(out)
    keep = df[["date", "tour", "surface", "best_of", "comment"]]
    X = pd.concat([keep, X], axis=1)
    X["year"] = X["date"].dt.year
    ok = (~X["comment"].str.lower().str.startswith("walkover")) & (X["n_w"] >= MIN_MATCHES) & (X["n_l"] >= MIN_MATCHES)
    return X[ok & (X["year"] >= WARMUP_UNTIL)].reset_index(drop=True)


def _ll(p) -> np.ndarray:
    return -np.log(np.clip(np.asarray(p, float), 1e-12, 1))


def _fit(X: np.ndarray, l2: float) -> np.ndarray:
    """Logistic regression on differences, without intercept (Newton steps). Swapping the two players of a match flips the
    sign of its row and of its outcome, so the likelihood is the same in both orientations."""
    sd = X.std(axis=0)
    sd[sd == 0] = 1.0
    Z, w = X / sd, np.zeros(X.shape[1])
    for _ in range(50):
        q = _sig(-Z @ w)
        step = np.linalg.solve((Z * (q * (1 - q))[:, None]).T @ Z + l2 * np.eye(len(w)), Z.T @ q - l2 * w)
        w += step
        if np.abs(step).max() < 1e-9:
            break
    return w / sd


def _sig(z):
    return 1 / (1 + np.exp(-z))


def walk_forward(d: pd.DataFrame, cols: list[str], years: list[int]) -> tuple[np.ndarray, dict]:
    """Year Y is predicted from years before Y. The L2 strength comes from the last training year, never from Y."""
    X, yr = d[cols].to_numpy(float), d["year"].to_numpy()
    p, chosen = np.full(len(d), np.nan), {}
    for Y in years:
        tr, va, te = yr < Y - 1, yr == Y - 1, yr == Y
        loss = {l2: _ll(_sig(X[va] @ _fit(X[tr], l2))).mean() for l2 in L2_GRID}
        best = min(loss, key=loss.get)
        p[te] = _sig(X[te] @ _fit(X[yr < Y], best))
        chosen[int(Y)] = best
    return p, chosen


def walk_forward_xgb(d: pd.DataFrame, cols: list[str], years: list[int]) -> tuple[np.ndarray, dict]:
    """Boosted trees on top of the Elo logit, which is first rescaled on the training years. Predictions are averaged over both orientations of the match."""
    import xgboost as xgb
    ctx = np.column_stack([(d["tour"] == "wta"), (d["best_of"] == 5), (d["surface"] == "Clay"), (d["surface"] == "Grass")]).astype(float)
    X, z, yr = d[cols].to_numpy(float), d["logit"].to_numpy(float), d["year"].to_numpy()
    par = {"max_depth": 3, "eta": 0.05, "subsample": 0.8, "colsample_bytree": 0.8, "min_child_weight": 50, "lambda": 5.0,
           "objective": "binary:logistic", "eval_metric": "logloss", "nthread": 2, "seed": 1}

    def both(m, scale):
        zs = scale * z
        return xgb.DMatrix(np.vstack([np.hstack([X[m], ctx[m]]), np.hstack([-X[m], ctx[m]])]),
                           label=np.r_[np.ones(m.sum()), np.zeros(m.sum())], base_margin=np.r_[zs[m], -zs[m]])
    p, chosen = np.full(len(d), np.nan), {}
    for Y in years:
        te = yr == Y
        s0, s1 = (float(_fit(z[m][:, None], 0.5)[0]) for m in (yr < Y - 1, yr < Y))
        b = xgb.train(par, both(yr < Y - 1, s0), 400, evals=[(both(yr == Y - 1, s0), "v")], early_stopping_rounds=30,
                      verbose_eval=False)
        n = max(1, b.best_iteration + 1)
        q = xgb.train(par, both(yr < Y, s1), n).predict(both(te, s1))
        k = int(te.sum())
        p[te] = (q[:k] + 1 - q[k:]) / 2
        chosen[int(Y)] = n
    return p, chosen


def _ece(p: np.ndarray, bins: int = 10) -> float:
    q = np.r_[p, 1 - p]
    y = np.r_[np.ones(len(p)), np.zeros(len(p))]
    i = np.minimum((q * bins).astype(int), bins - 1)
    return float(sum(abs(q[i == b].mean() - y[i == b].mean()) * (i == b).mean() for b in range(bins) if (i == b).any()))


def fingerprint(df: pd.DataFrame) -> str:
    cols = ["date", "tour", "winner", "loser", "surface", "best_of", "score", "w_svpt", "l_svpt"]
    return hashlib.sha256(df[[c for c in cols if c in df]].to_csv(index=False).encode()).hexdigest()


def run(df: pd.DataFrame, log=print) -> dict:
    d = build(df)
    years = [int(y) for y in sorted(d["year"].unique()) if y >= FIRST_TEST]
    if not years or not (d["year"] < FIRST_TEST - 1).any():
        raise RuntimeError("the study needs tennis results from 2010 on (Settings, Data & Models)")
    log(f"features for {len(d):,} matches; test years {years[0]} to {years[-1]}")
    te = d["year"].isin(years).to_numpy()
    preds = {"surface_elo": d["p_elo"].to_numpy()}
    chosen = {}
    sets = {"elo_recalibrated": ["logit"], **{f"elo+{g}": ["logit", *c] for g, c in GROUPS.items()}, "elo+all": ["logit", *ALL],
            "ranking_only": ["rank"]}
    for name, cols in sets.items():
        preds[name], chosen[name] = walk_forward(d, cols, years)
    try:
        preds["elo+all_xgb"], chosen["elo+all_xgb"] = walk_forward_xgb(d, ["logit", *[c for c in ALL if c != "logit_bo5"]], years)
    except ImportError:
        log("xgboost is not installed: the boosted variant was not run")
    T = d[te]
    raw, base = _ll(preds["surface_elo"][te]), _ll(preds[BENCHMARK][te])
    models, pv = {}, {}
    for n, p in preds.items():
        q = p[te]
        models[n] = {"log_loss": float(_ll(q).mean()), "brier": float(((1 - q) ** 2).mean()), "ece": _ece(q),
                     "accuracy_top_pick": float((q > 0.5).mean() + 0.5 * (q == 0.5).mean())}
        if n != "surface_elo":
            v = paired_delta(_ll(q), raw if n == BENCHMARK else base, T["date"])
            models[n]["vs_benchmark"] = {"benchmark": "surface_elo" if n == BENCHMARK else BENCHMARK, "delta": v["delta"], "ci95": v["ci95"], "p_better": v["p_improve"]}
            pv[n] = v["p_improve"]
    for n, ok in holm(pv).items():
        models[n]["better_after_holm"] = ok
    best = min((n for n in models), key=lambda n: models[n]["log_loss"])
    seg = {}
    for col in ("tour", "surface", "year", "best_of"):
        for k, i in T.groupby(col).indices.items():
            if len(i) >= 300:
                v = paired_delta(_ll(preds["elo+all"][te][i]), base[i], T["date"].iloc[i], n_boot=500)
                seg.setdefault(col, {})[str(k)] = {"n": int(len(i)), "elo": float(base[i].mean()),
                                                   "delta": v["delta"], "ci95": v["ci95"]}
    fin = _fit(d.loc[d["year"] < years[-1], ["logit", *ALL]].to_numpy(float), 5.0)
    sd = d[["logit", *ALL]].std().to_numpy()
    return {"matches": int(len(df)), "evaluated": int(te.sum()), "test_years": years,
            "period": [str(df["date"].min().date()), str(df["date"].max().date())], "dataset_sha256": fingerprint(df),
            "holm_tests": len(pv), "benchmark": BENCHMARK, "models": models, "lowest_log_loss": best, "chosen": chosen,
            "segments_elo+all": seg,
            "effect_per_sd": {c: round(float(a * b), 4) for c, a, b in zip(["logit", *ALL], fin, sd)},
            "market_comparison": None,
            "note": "This source has no odds. A better forecast here does not show that a bookmaker's price can be beaten, so "
                    "tennis gives no recommendations."}
