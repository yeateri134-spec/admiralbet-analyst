"""M11: which de-vig method turns bookmaker prices into the best fair probabilities?

Compares the multiplicative, additive, power and Shin methods on historical outcomes (football-data.co.uk
prices, local files only). Every method is scored on the SAME matches; the per-match difference in log loss
against the current production default (power) gets a weekly block-bootstrap 95% interval (matches of the
same week are not independent).

Pre-registered decision rule (fixed in code before the study was run, see DECISION_RULE):
* primary data: Bet365 pre-match prices (closest to a soft book's pre-match price such as AdmiralBet's),
  1X2 market; secondary: the same book's O/U 2.5 market;
* the production default changes from power to method M only if M has the lowest 1X2 log loss AND the 95%
  interval of (M - power) on 1X2 lies entirely below 0 AND M is not significantly worse on O/U 2.5
  (lower bound of the O/U interval <= 0);
* the additive method can give probabilities <= 0 on long odds; it is never a production candidate because
  it would need clipping, which changes the method. Its failures are counted and reported.
Pinnacle and closing prices are reported for context; they do not decide.

Usage (from backend/):  python -m app.research.devig_study [--out FILE]
The result is stored in the research_studies table (append-only) when run through store_study().
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from ..backtesting.metrics import paired_difference
from ..value_detection.devig import RESEARCH_METHODS, fair_matrix

DEFAULT = "power"
PRODUCTION_CANDIDATES = ("power", "shin", "multiplicative")
PRIMARY_BOOK = "bet365_prematch"
BOOKS = {
    "bet365_prematch": ("bk_1", "bk_x", "bk_2", "bk_o25", "bk_u25"),
    "bet365_closing": ("bkc_1", "bkc_x", "bkc_2", "bkc_o25", "bkc_u25"),
    "pinnacle_prematch": ("pin_1", "pin_x", "pin_2", "pin_o25", "pin_u25"),
    "pinnacle_closing": ("pinc_1", "pinc_x", "pinc_2", "pinc_o25", "pinc_u25"),
    "market_average_prematch": ("avg_1", "avg_x", "avg_2", "avg_o25", "avg_u25"),
}
DECISION_RULE = ("Change the default from power to method M only if, on Bet365 pre-match 1X2 prices, M has the "
                 "lowest log loss and the weekly block-bootstrap 95% CI of (M - power) is entirely below 0, and M "
                 "is not significantly worse on Bet365 pre-match O/U 2.5 (CI lower bound <= 0). Additive is "
                 "research only (needs clipping on long odds).")
BANDS = (0.0, 0.1, 0.2, 0.35, 0.5, 0.65, 0.8, 1.0)
MIN_ROWS = 500


def _weeks(dates) -> np.ndarray:
    return pd.to_datetime(pd.Series(dates)).dt.to_period("W").astype(str).to_numpy()


def _market_frame(df: pd.DataFrame, cols: tuple[str, ...], y: np.ndarray) -> dict:
    """Fair probabilities of one book/market for every method, on rows where every method is valid."""
    O = df[list(cols)].to_numpy(dtype=float)
    probs, used = {}, {}
    for m in RESEARCH_METHODS:
        probs[m], used[m] = fair_matrix(O, m)
    valid_price = np.all(np.isfinite(O), axis=1) & np.all(O > 1.0, axis=1)
    all_ok = valid_price & np.all([np.isfinite(probs[m]).all(axis=1) for m in RESEARCH_METHODS], axis=0)
    return {"O": O, "probs": probs, "used": used, "valid_price": valid_price, "rows": all_ok, "y": y}


def _row_logloss(P: np.ndarray, y: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1.0))


def _row_brier(P: np.ndarray, y: np.ndarray) -> np.ndarray:
    Y = np.zeros_like(P)
    Y[np.arange(len(y)), y] = 1
    return ((P - Y) ** 2).sum(axis=1)


def _bands(P: np.ndarray, y: np.ndarray) -> list[dict]:
    """Calibration by probability band, pooled over outcomes: where do the methods differ (long shots vs
    favourites)?"""
    Y = np.zeros_like(P)
    Y[np.arange(len(y)), y] = 1
    p, o = P.ravel(), Y.ravel()
    out = []
    for lo, hi in zip(BANDS[:-1], BANDS[1:]):
        sel = (p >= lo) & (p < hi) if hi < 1 else (p >= lo)
        if sel.sum() < 30:
            continue
        out.append({"band": f"{lo:.2f}-{hi:.2f}", "n": int(sel.sum()), "mean_predicted": float(p[sel].mean()),
                    "observed": float(o[sel].mean()), "observed_minus_predicted": float(o[sel].mean() - p[sel].mean())})
    return out


def evaluate_market(df: pd.DataFrame, cols: tuple[str, ...], y: np.ndarray, weeks: np.ndarray) -> dict:
    f = _market_frame(df, cols, y)
    rows = f["rows"]
    out = {"n_priced": int(f["valid_price"].sum()), "n_evaluated": int(rows.sum())}
    if rows.sum() < MIN_ROWS:
        out["status"] = f"insufficient data ({int(rows.sum())} rows < {MIN_ROWS})"
        return out
    yy, wk = y[rows], weeks[rows]
    margin = (1.0 / f["O"][rows]).sum(axis=1) - 1.0
    out["mean_margin"] = float(margin.mean())
    out["additive_failures"] = int((f["used"]["additive"][f["valid_price"]] == "failed").sum())
    out["fallbacks"] = {m: {str(k): int(v) for k, v in zip(*np.unique(f["used"][m][rows], return_counts=True))}
                        for m in ("power", "shin")}
    ll = {m: _row_logloss(f["probs"][m][rows], yy) for m in RESEARCH_METHODS}
    br = {m: _row_brier(f["probs"][m][rows], yy) for m in RESEARCH_METHODS}
    out["methods"] = {}
    for m in RESEARCH_METHODS:
        entry = {"log_loss": float(ll[m].mean()), "brier": float(br[m].mean()),
                 "calibration_by_band": _bands(f["probs"][m][rows], yy)}
        if m != DEFAULT:
            entry["vs_power_log_loss"] = paired_difference(ll[m] - ll[DEFAULT], wk)
            entry["vs_power_brier"] = paired_difference(br[m] - br[DEFAULT], wk)
        out["methods"][m] = entry
    out["best_log_loss"] = min(RESEARCH_METHODS, key=lambda m: out["methods"][m]["log_loss"])
    out["status"] = "ok"
    return out


def decide(results: dict) -> dict:
    """Applies DECISION_RULE to the study result. Returns the recommended default and why."""
    prim = results["books"].get(PRIMARY_BOOK, {})
    x12, ou = prim.get("1X2", {}), prim.get("OU2.5", {})
    if x12.get("status") != "ok":
        return {"default": DEFAULT, "change": False, "reason": "primary data missing: default unchanged"}
    cands = [m for m in PRODUCTION_CANDIDATES if m in x12["methods"]]
    best = min(cands, key=lambda m: x12["methods"][m]["log_loss"])
    if best == DEFAULT:
        return {"default": DEFAULT, "change": False,
                "reason": "power already has the lowest 1X2 log loss among production methods"}
    d = x12["methods"][best]["vs_power_log_loss"]
    if not d["ci95"][1] < 0:
        return {"default": DEFAULT, "change": False,
                "reason": f"{best} has a lower 1X2 log loss than power by {-d['mean']:.6f}, but the 95% CI "
                          f"[{d['ci95'][0]:+.6f}, {d['ci95'][1]:+.6f}] includes 0: not significant, default unchanged"}
    if ou.get("status") == "ok":
        d2 = ou["methods"][best]["vs_power_log_loss"]
        if d2["ci95"][0] > 0:
            return {"default": DEFAULT, "change": False,
                    "reason": f"{best} is better on 1X2 but significantly worse on O/U 2.5: default unchanged"}
    return {"default": best, "change": True,
            "reason": f"{best} beats power on 1X2 (mean {d['mean']:+.6f}, 95% CI [{d['ci95'][0]:+.6f}, "
                      f"{d['ci95'][1]:+.6f}]) and is not significantly worse on O/U 2.5"}


def gate_effect(rates: pd.DataFrame | None, n_boot: int = 300) -> dict:
    """How the choice of de-vig method moves the model-vs-market blend weight (the evidence gate), using the
    cached walk-forward Dixon-Coles predictions (research cache `rates_main8`)."""
    if rates is None or rates.empty:
        from . import cache
        return {"status": f"not run: research cache rates_main8 {cache.status('rates_main8')} "
                          "(rebuild: python -m app.research.football_lab rates --name main8)"}
    from ..backtesting.metrics import blend_evidence
    from ..probability_engine.football.dixon_coles import markets_from_matrix, score_matrix
    r = rates.dropna(subset=["lam_g", "mu_g"]).copy()
    pm = np.array([[mk[("1X2", s, None)] for s in ("1", "X", "2")]
                   for mk in (markets_from_matrix(score_matrix(a, b, c))
                              for a, b, c in zip(r["lam_g"], r["mu_g"], r["rho"]))])
    O = r[["bk_1", "bk_x", "bk_2"]].to_numpy(dtype=float)
    y = r["y1x2"].to_numpy(dtype=int)
    out = {"model": "Dixon-Coles goals model, walk-forward (8 main leagues)", "market": "Bet365 pre-match 1X2"}
    for m in PRODUCTION_CANDIDATES:
        P, _ = fair_matrix(O, m)
        ok = np.isfinite(P).all(axis=1)
        be = blend_evidence(pm[ok], P[ok], y[ok], dates=r["date"].to_numpy()[ok], n_boot=n_boot)
        out[m] = {"n": int(ok.sum()), "w": be["w"], "w_ci95": be.get("w_ci95"), "significant": be.get("significant"),
                  "logloss_market": be["logloss_market"], "logloss_model": be["logloss_model"]}
    return out


def run(df: pd.DataFrame, rates: pd.DataFrame | None = None, log=print) -> dict:
    df = df.dropna(subset=["hg", "ag"]).copy()
    y1x2 = np.select([df["hg"] > df["ag"], df["hg"] == df["ag"]], [0, 1], 2).astype(int)
    you = np.where(df["hg"] + df["ag"] > 2.5, 0, 1).astype(int)       # column 0 = over, 1 = under
    weeks = _weeks(df["date"])
    res = {"study": "devig", "decision_rule": DECISION_RULE, "data": {
        "source": "football-data.co.uk (local files)", "matches": int(len(df)),
        "leagues": sorted(df["league"].dropna().unique().tolist()),
        "from": str(df["date"].min().date()), "to": str(df["date"].max().date())}, "books": {}}
    for book, cols in BOOKS.items():
        if not all(c in df.columns for c in cols):
            continue
        log(f"  de-vig study: {book}")
        res["books"][book] = {"1X2": evaluate_market(df, cols[:3], y1x2, weeks),
                              "OU2.5": evaluate_market(df, cols[3:], you, weeks)}
    res["decision"] = decide(res)
    res["gate_effect"] = gate_effect(rates)
    return res


def main() -> None:
    from ..pipeline.context import load_datasets
    from . import cache
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    res = run(load_datasets()["football"], cache.load("rates_main8"))
    txt = json.dumps(res, indent=1, default=str)
    if a.out:
        with open(a.out, "w") as f:
            f.write(txt)
    print(json.dumps({"decision": res["decision"], "gate_effect": res["gate_effect"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
