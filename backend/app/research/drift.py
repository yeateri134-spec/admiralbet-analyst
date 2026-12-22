"""Has the active football model become worse since it was trained?

The question is not whether the model lost some bets, but whether its predictions of NEW matches are worse than its own
out-of-sample test promised. Rule, fixed in advance:

  * new matches: played after the last match the model has seen, in the leagues it was tested on. Every one is predicted
    walk-forward (team strengths refitted weekly on earlier matches only) with the frozen, active model
  * measure: log loss of the model minus log loss of the Bet365 price of the same match (the gap to the market). The gap
    removes "this month was hard to predict for everyone"
  * reference: the same gap on the model's stored out-of-sample test
  * DEGRADED only when the 95% interval of (new gap - reference gap) lies above zero (weekly block bootstrap of both
    samples) on at least MIN_NEW matches. Below MIN_NEW the answer is INSUFFICIENT DATA
  * the inputs (goals per match, home wins, draws, margin, error of the market itself) are compared too, with a Holm
    correction. They explain a change; they do not decide it

A degraded model is not replaced. Its selections cannot qualify until it is retrained and has passed the usual test.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..backtesting.metrics import expected_calibration_error
from .football_lab import holm

MIN_NEW = 200
N_BOOT = 2000
RULE = ("degraded when the 95% interval of (gap to the market on new matches - gap in the stored test) lies above zero, on at "
        f"least {MIN_NEW} new matches")


def _weeks(d) -> np.ndarray:
    return pd.to_datetime(pd.Series(np.asarray(d))).dt.to_period("W").astype(str).to_numpy()


def _block_means(x: np.ndarray, wk: np.ndarray, rng, n_boot: int = N_BOOT) -> np.ndarray:
    s = pd.DataFrame({"x": x, "wk": wk}).groupby("wk")["x"].agg(["sum", "size"]).to_numpy()
    pick = rng.integers(0, len(s), (n_boot, len(s)))
    return s[pick, 0].sum(1) / s[pick, 1].sum(1)


def _market_ll(df: pd.DataFrame) -> pd.Series:
    """Log loss of the de-vigged Bet365 pre-match 1X2 price, NaN without a complete price or a result."""
    from .residual_data import devig
    P = devig(df[["bk_1", "bk_x", "bk_2"]].to_numpy(dtype=float))
    y = np.select([df["hg"] > df["ag"], df["hg"] == df["ag"]], [0, 1], 2)
    ll = -np.log(np.clip(P[np.arange(len(df)), y], 1e-12, 1))
    return pd.Series(np.where(df["hg"].notna(), ll, np.nan), index=df.index)


def reference_gaps(df: pd.DataFrame, oos_scores: dict) -> pd.DataFrame:
    """Per match of the stored test: model log loss minus market log loss."""
    from ..backtesting.football import match_key
    d = df.copy()
    d["key"] = [match_key(r) for r in d[["date", "league", "home", "away"]].to_dict("records")]
    d = d[d["key"].isin(oos_scores)]
    d["gap"] = [oos_scores[k]["ll"] for k in d["key"]] - _market_ll(d).to_numpy()
    return d.dropna(subset=["gap"])


def last_seen(oos_scores: dict | None) -> str | None:
    return max((v["date"] for v in oos_scores.values()), default=None) if oos_scores else None


def new_matches(df: pd.DataFrame, cutoff: str, leagues: list[str]) -> pd.DataFrame:
    return df[(df["date"] > pd.Timestamp(cutoff)) & df["league"].isin(leagues) & df["hg"].notna()]


def model_probs(rows: pd.DataFrame, artifact) -> np.ndarray:
    """1X2 of the active model for walk-forward rows, exactly as production combines its parts."""
    P = rows[["dc_h", "dc_d", "dc_a"]].to_numpy(dtype=float)
    if artifact.use_stacker and artifact.stacker is not None:
        P = np.asarray(artifact.stacker.predict(rows), dtype=float)
    if artifact.calibrator is not None:
        from ..backtesting.football import _apply_cal_1x2
        P = _apply_cal_1x2(artifact.calibrator, P)
    return P


def input_changes(new: pd.DataFrame, ref: pd.DataFrame) -> list[dict]:
    """Two-sample z-tests of what goes into the model, Holm-corrected."""
    def cols(d):
        ov = (1 / d[["bk_1", "bk_x", "bk_2"]].astype(float)).sum(axis=1, skipna=False) - 1
        return {"goals per match": d["hg"] + d["ag"], "share of home wins": (d["hg"] > d["ag"]).astype(float),
                "share of draws": (d["hg"] == d["ag"]).astype(float), "bookmaker margin": ov,
                "log loss of the market itself": _market_ll(d)}
    a, b, out, pv = cols(new), cols(ref), [], {}
    from scipy.stats import norm
    for k in a:
        x, z = a[k].dropna().to_numpy(float), b[k].dropna().to_numpy(float)
        if len(x) < 30 or len(z) < 30:
            continue
        se = float(np.sqrt(x.var(ddof=1) / len(x) + z.var(ddof=1) / len(z)))
        p = float(2 * norm.sf(abs(x.mean() - z.mean()) / se)) if se > 0 else 1.0
        out.append({"input": k, "new": float(x.mean()), "reference": float(z.mean()), "p": p})
        pv[k] = p
    h = holm(pv) if pv else {}
    return [{**r, "changed_after_holm": bool(h.get(r["input"]))} for r in out]


def run(df: pd.DataFrame, artifact, oos_scores: dict | None, *, rows: pd.DataFrame | None = None, seed: int = 17,
        log=print) -> dict:
    """df: production dataset (football). rows: walk-forward rows, computed when not given."""
    leagues = (artifact.metrics or {}).get("leagues") or sorted(df["league"].unique())
    cut = last_seen(oos_scores)
    base = {"rule": RULE, "model_version": artifact.version, "leagues": list(leagues), "last_match_seen": cut,
            "min_new_matches": MIN_NEW}
    if not cut:
        return {**base, "status": "NOT POSSIBLE", "reason": "the active version has no stored per-match test results; retrain it"}
    new = new_matches(df, cut, leagues)
    if len(new) < MIN_NEW:
        return {**base, "status": "INSUFFICIENT DATA", "n_new": int(len(new)),
                "reason": f"{len(new)} new matches since {cut}, at least {MIN_NEW} are needed"}
    if rows is None:
        from ..backtesting.football import generate_oos
        rows = generate_oos(df[df["league"].isin(leagues)], sorted(new["season"].unique()), 7, log,
                            goal_sot_beta=artifact.goal_sot_beta)
    rows = rows[rows["date"] > pd.Timestamp(cut)]
    P, y = model_probs(rows, artifact), rows["y1x2"].to_numpy()
    ll = -np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1))
    mk = _market_ll(rows).to_numpy()
    ok = np.isfinite(ll) & np.isfinite(mk)
    ref = reference_gaps(df, oos_scores)
    if ok.sum() < MIN_NEW or len(ref) < 1000:
        return {**base, "status": "INSUFFICIENT DATA", "n_new": int(ok.sum()), "n_reference": int(len(ref)),
                "reason": f"{int(ok.sum())} new and {len(ref)} test matches have a complete price"}
    g_new, g_ref = (ll - mk)[ok], ref["gap"].to_numpy()
    rng = np.random.default_rng(seed)
    diff = (_block_means(g_new, _weeks(rows["date"].to_numpy()[ok]), rng)
            - _block_means(g_ref, _weeks(ref["date"].to_numpy()), rng))
    lo, hi = (float(v) for v in np.percentile(diff, [2.5, 97.5]))
    Y = np.eye(3)[y[ok]]
    return {**base, "status": "DEGRADED" if lo > 0 else "OK", "n_new": int(ok.sum()), "n_reference": int(len(ref)),
            "period_new": [str(rows["date"].min().date()), str(rows["date"].max().date())],
            "period_reference": [str(ref["date"].min().date()), str(ref["date"].max().date())],
            "model_log_loss": float(ll[ok].mean()), "market_log_loss": float(mk[ok].mean()),
            "gap_new": float(g_new.mean()), "gap_reference": float(g_ref.mean()),
            "gap_change": float(g_new.mean() - g_ref.mean()), "gap_change_ci95": [lo, hi],
            "calibration": {"ece": float(np.mean([expected_calibration_error(P[ok][:, k], Y[:, k]) for k in range(3)])),
                            "expected_home_wins": float(P[ok][:, 0].mean()), "home_wins": float(Y[:, 0].mean())},
            "per_league": {lg: {"n": int(m.sum()), "gap": float((ll - mk)[ok][m].mean())}
                           for lg in sorted(set(rows["league"])) if (m := (rows["league"].to_numpy()[ok] == lg)).any()},
            "inputs": input_changes(new, ref)}
