"""M2: are the outcomes of DIFFERENT matches played on the same day correlated?

A ticket wins only if every leg wins. If leg outcomes are positively correlated the product of their
probabilities understates the joint probability; if negatively, it overstates it. This study measures the
correlation of outcome residuals between pairs of matches played on the same day, separately for
* same_league_same_day  (common factors: weather, referee instructions, the round's context), and
* cross_league_same_day (different leagues, same date).

Residual of a selection s in match i: z = (y - p) / sqrt(p (1 - p)), with y the outcome (1/0) and p the
de-vigged CLOSING market probability (Pinnacle closing, else Bet365 closing; power method). The statistic for a
pair of selection types (a, b) is the mean of z_a(i) * z_b(j) over all ordered pairs of different matches i, j in
the relation: a residual correlation ("phi"). Its 95% interval comes from a weekly block bootstrap (all pairs
of a week are resampled together).

Selection types: H (home win), D (draw), A (away win), O25 / U25 (over / under 2.5 goals). U25 = -O25 exactly.
Other markets are NOT measured; the ticket builder treats them as "no evidence".

Usage (from backend/):  python -m app.research.correlation_study [--out FILE]
"""
from __future__ import annotations

import argparse
import itertools
import json

import numpy as np
import pandas as pd

from ..value_detection.devig import fair_matrix

TYPES = ("H", "D", "A", "O25")
ALL_TYPES = ("H", "D", "A", "O25", "U25")
RELATIONS = ("same_league_same_day", "cross_league_same_day")
METHOD = "power"
N_BOOT = 2000
MIN_PAIRS = 1000


def selection_type(market: str, selection: str, line) -> str | None:
    """Maps a selection to a measured residual type (None = not measured)."""
    if market == "1X2":
        return {"1": "H", "X": "D", "2": "A"}.get(selection)
    if market == "OU" and line is not None and abs(float(line) - 2.5) < 1e-9:
        return {"O": "O25", "U": "U25"}.get(selection)
    return None


def _closing_probs(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """1X2 and over-2.5 fair probabilities from closing prices, Pinnacle first, then Bet365."""
    P = np.full((len(df), 3), np.nan)
    po = np.full(len(df), np.nan)
    src = np.full(len(df), "", dtype=object)
    for name, c1, co in (("pinnacle_closing", ("pinc_1", "pinc_x", "pinc_2"), ("pinc_o25", "pinc_u25")),
                         ("bet365_closing", ("bkc_1", "bkc_x", "bkc_2"), ("bkc_o25", "bkc_u25"))):
        if not all(c in df.columns for c in c1 + co):
            continue
        Q, _ = fair_matrix(df[list(c1)].to_numpy(float), METHOD)
        R, _ = fair_matrix(df[list(co)].to_numpy(float), METHOD)
        take = ~np.isfinite(P).all(axis=1) & np.isfinite(Q).all(axis=1) & np.isfinite(R).all(axis=1)
        P[take], po[take], src[take] = Q[take], R[take, 0], name
    return P, po, src


def residuals(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["hg", "ag"]).copy()
    P, po, src = _closing_probs(df)
    ok = np.isfinite(P).all(axis=1) & np.isfinite(po)
    df, P, po, src = df[ok].copy(), P[ok], po[ok], src[ok]
    y = {"H": (df["hg"] > df["ag"]).to_numpy(float), "D": (df["hg"] == df["ag"]).to_numpy(float),
         "A": (df["hg"] < df["ag"]).to_numpy(float), "O25": ((df["hg"] + df["ag"]) > 2.5).to_numpy(float)}
    p = {"H": P[:, 0], "D": P[:, 1], "A": P[:, 2], "O25": po}
    for t in TYPES:
        df[f"z_{t}"] = (y[t] - p[t]) / np.sqrt(p[t] * (1 - p[t]))
    df["prob_source"] = src
    df["day"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["week"] = pd.to_datetime(df["date"]).dt.to_period("W").astype(str)
    return df


def _pair_sums(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Per group (keys) and per pair of types: sum over ordered pairs i != j of z_a(i) z_b(j), and the number
    of ordered pairs n(n-1). Returned per week so the bootstrap can resample weeks."""
    g = df.groupby(keys + ["week"]) if "week" not in keys else df.groupby(keys)
    agg = {f"S_{t}": (f"z_{t}", "sum") for t in TYPES}
    agg["n"] = ("z_H", "size")
    out = g.agg(**agg)
    for a, b in itertools.combinations_with_replacement(TYPES, 2):
        df[f"_p_{a}_{b}"] = df[f"z_{a}"] * df[f"z_{b}"]
    prods = g[[f"_p_{a}_{b}" for a, b in itertools.combinations_with_replacement(TYPES, 2)]].sum()
    out = out.join(prods)
    res = pd.DataFrame(index=out.index)
    res["pairs"] = out["n"] * (out["n"] - 1)
    for a, b in itertools.combinations_with_replacement(TYPES, 2):
        res[f"{a}|{b}"] = out[f"S_{a}"] * out[f"S_{b}"] - out[f"_p_{a}_{b}"]
    return res.reset_index()


def _estimate(week_sums: pd.DataFrame, cols: list[str], seed: int) -> dict:
    W = week_sums.groupby("week")[["pairs"] + cols].sum()
    W = W[W["pairs"] > 0]
    out = {}
    if W.empty:
        return {c: {"phi": None, "ci95": None, "n_pairs": 0} for c in cols}
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(W), (N_BOOT, len(W)))
    cnt = W["pairs"].to_numpy(float)
    den = cnt[pick].sum(axis=1)
    for c in cols:
        s = W[c].to_numpy(float)
        boot = s[pick].sum(axis=1) / den
        lo, hi = np.percentile(boot, [2.5, 97.5])
        n_pairs = int(cnt.sum() / 2)
        out[c] = {"phi": float(s.sum() / cnt.sum()), "ci95": [float(lo), float(hi)], "n_pairs": n_pairs,
                  "n_weeks": int(len(W)), "sufficient": n_pairs >= MIN_PAIRS}
    return out


def _with_under(table: dict) -> dict:
    """Adds pairs that involve U25 (U25 residual = -O25 residual) and both orders of every pair."""
    full = {}
    for key, v in table.items():
        a, b = key.split("|")
        full[f"{a}|{b}"] = full[f"{b}|{a}"] = v
    for a in ALL_TYPES:
        for b in ALL_TYPES:
            k = f"{a}|{b}"
            if k in full:
                continue
            sa, sb = (-1 if a == "U25" else 1), (-1 if b == "U25" else 1)
            base = full.get(f"{'O25' if a == 'U25' else a}|{'O25' if b == 'U25' else b}")
            if base is None or base["phi"] is None:
                continue
            sign = sa * sb
            lo, hi = sorted((sign * base["ci95"][0], sign * base["ci95"][1]))
            full[k] = {**base, "phi": sign * base["phi"], "ci95": [lo, hi], "derived_from": "O25 (U25 = -O25)"}
    return dict(sorted(full.items()))


def run(df: pd.DataFrame, sport: str = "football", log=print) -> dict:
    r = residuals(df)
    cols = [f"{a}|{b}" for a, b in itertools.combinations_with_replacement(TYPES, 2)]
    log(f"  correlation study: {len(r)} matches with closing prices")
    same = _pair_sums(r, ["day", "league"])
    allday = _pair_sums(r, ["day"])
    # cross-league = all same-day pairs minus same-league pairs (summed per week)
    s_w = same.groupby("week")[["pairs"] + cols].sum()
    a_w = allday.groupby("week")[["pairs"] + cols].sum()
    cross = (a_w - s_w.reindex(a_w.index, fill_value=0)).reset_index()
    rel = {"same_league_same_day": _with_under(_estimate(same, cols, seed=11)),
           "cross_league_same_day": _with_under(_estimate(cross, cols, seed=12))}
    zz = r[[f"z_{t}" for t in TYPES]].to_numpy()
    summary = {}
    for name, tab in rel.items():
        vals = [v for v in tab.values() if v["phi"] is not None]
        summary[name] = {"max_abs_phi": max(abs(v["phi"]) for v in vals) if vals else None,
                         "min_ci_low": min(v["ci95"][0] for v in vals) if vals else None,
                         "max_ci_high": max(v["ci95"][1] for v in vals) if vals else None,
                         "pairs_with_ci_excluding_zero": sorted({k for k, v in tab.items()
                                                                if v["ci95"][0] > 0 or v["ci95"][1] < 0})}
    return {"study": "correlation", "sport": sport,
            "probabilities": "de-vigged closing prices (Pinnacle closing, else Bet365 closing), power method",
            "statistic": "mean of standardised residual products over ordered pairs of different matches (phi)",
            "ci_method": "weekly block bootstrap", "n_boot": N_BOOT,
            "data": {"matches": int(len(r)), "leagues": sorted(r["league"].dropna().unique().tolist()),
                     "from": str(pd.to_datetime(r["date"]).min().date()),
                     "to": str(pd.to_datetime(r["date"]).max().date()),
                     "prob_source_counts": {str(k): int(v) for k, v in r["prob_source"].value_counts().items()},
                     "mean_z_squared": [float(x) for x in (zz ** 2).mean(axis=0)]},
            "types": list(ALL_TYPES), "relations": rel, "summary": summary,
            "use_in_tickets": ("For legs of different matches on the same day the ticket builder uses the LOWER "
                               "bound of the 95% interval, capped at 0 (never raises the joint probability), "
                               "converted to a Gaussian-copula correlation at the legs' probabilities. Same league "
                               "and day without a measured pair -> combination rejected.")}


def main() -> None:
    from ..pipeline.context import load_datasets
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    res = run(load_datasets()["football"])
    if a.out:
        with open(a.out, "w") as f:
            f.write(json.dumps(res, indent=1, default=str))
    print(json.dumps({"data": res["data"], "summary": res["summary"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
