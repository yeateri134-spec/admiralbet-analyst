"""H10: does a flat bet at one bookmaker make money when its price is above the fair price of the rest of the market?

The rule was written down in FOOTBALL_QUANT_AUDIT.md, section 9, before this file was run. Nothing is fitted: every number is
a count of what would have happened. Each retail bookmaker stands in for "the only shop the user has".

python -m app.research.quant.price_rule --features ../data/research/quant_features.pkl --out ../data/research/price_rule.json"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from .. import residual_data as rd
from .. import residual_lab as rl

PHASES = {"discovery": ["1213", "1314", "1415", "1516", "1617", "1718", "1819"],
          "confirmation": ["1920", "2021", "2122", "2223", "2324", "2425", "2526", "2627"]}
VARIANTS = {"A": "average of at least 3 other bookmakers", "B": "Pinnacle", "C": "both, the lower probability"}
APP_MAX_ODDS = 5.0       # exploratory, added after the first look: the limit the app uses for its selections
PRIMARY, THRESHOLDS, MAX_EV, MIN_OTHERS = 0.02, (0.0, 0.02, 0.05), 0.15, 3
SEL = ("1", "x", "2")


def references(F: dict[str, np.ndarray], book: str) -> dict[str, np.ndarray]:
    """Fair probabilities without the bookmaker that is being checked. NaN where the reference does not exist."""
    stack = np.stack([v for b, v in F.items() if b != book])
    n = np.isfinite(stack[:, :, 0]).sum(0)
    A = np.where((n >= MIN_OTHERS)[:, None], np.nansum(stack, 0) / np.maximum(n, 1)[:, None], np.nan)
    B = F["pinnacle"]
    return {"A": A, "B": B, "C": np.minimum(A, B)}


def picks(O: np.ndarray, R: np.ndarray, threshold: float, max_odds: float = np.inf) -> tuple[np.ndarray, np.ndarray]:
    """(row numbers, selection) of the best selection per match with threshold <= EV <= MAX_EV."""
    ok = np.isfinite(O).all(1) & np.isfinite(R).all(1)
    ev = np.where(ok[:, None], O * np.where(ok[:, None], R, 0.0) - 1, -np.inf)
    ev = np.where((ev > MAX_EV) | ~(O <= max_odds), -np.inf, ev)
    k = ev.argmax(1)
    i = np.flatnonzero(ev[np.arange(len(O)), k] >= threshold)
    return i, k[i]


def collect(d: pd.DataFrame, threshold: float, max_odds: float = np.inf) -> dict[str, pd.DataFrame]:
    d = d[d["hg"].notna()].reset_index(drop=True)
    F = {b: rd.fair(d, b) for b in [*rd.BOOKS, "pinnacle"]}
    pin, avg = rd.fair(d, "pinnacle", closing=True), rd.fair(d, "avg", closing=True)
    y, wk, seas, date = d["y"].to_numpy(dtype=int), rl.weeks(d["date"]), d["season"].to_numpy(), d["date"].to_numpy()
    out: dict[str, list] = {v: [] for v in VARIANTS}
    for b in rd.BOOKS:
        O = d[[f"o_{b}_{s}" for s in SEL]].to_numpy(dtype=float)
        for v, R in references(F, b).items():
            i, k = picks(O, R, threshold, max_odds)
            out[v].append(pd.DataFrame({"odds": O[i, k], "won": y[i] == k, "p": R[i, k], "clv": O[i, k] * pin[i, k] - 1,
                                        "clv_avg": O[i, k] * avg[i, k] - 1, "wk": wk[i], "season": seas[i], "date": date[i],
                                        "league": d["league"].to_numpy()[i], "book": b, "match": i, "sel": k}))
    return {v: pd.concat(x).sort_values(["date", "match"], kind="stable").reset_index(drop=True) for v, x in out.items()}


def brief(q: pd.DataFrame) -> dict:
    pnl = np.where(q["won"], q["odds"] - 1.0, -1.0)
    return {"bets": len(q), "yield": float(pnl.mean()) if len(q) else None, "clv": float(q["clv"].mean()) if q["clv"].notna().any() else None}


def slippage(q: pd.DataFrame, cut: float) -> dict:
    return {k: v for k, v in rl.bet_table(q.assign(odds=q["odds"] * (1 - cut))).items() if k in ("yield", "yield_ci95")}


def run(d: pd.DataFrame) -> dict:
    out: dict = {"hypothesis": "H10", "variants": VARIANTS, "phases": PHASES, "primary_threshold": PRIMARY, "max_ev": MAX_EV,
                 "dataset_sha256": rd.dataset_fingerprint(d), "result": {}}
    for t in THRESHOLDS:
        bets = collect(d, t)
        out["result"][f"{t:g}"] = {v: {ph: rl.bet_table(q[q["season"].isin(ss)]) for ph, ss in PHASES.items()} for v, q in bets.items()}
        if t != PRIMARY:
            continue
        out["proof"] = {ph: rl.holm({v: out["result"][f"{t:g}"][v][ph].get("p_yield_le_0", 1.0) for v in VARIANTS}) for ph in PHASES}
        out["detail"] = {}
        for v, q in bets.items():
            band = pd.cut(q["odds"], [1, 1.8, 2.5, 4, 7, 1000], labels=["under 1.8", "1.8-2.5", "2.5-4", "4-7", "over 7"])
            out["detail"][v] = {"season": {s: brief(g) for s, g in q.groupby("season")}, "book": {b: brief(g) for b, g in q.groupby("book")},
                                "odds": {str(b): brief(g) for b, g in q.groupby(band, observed=True)},
                                "worse_price": {f"{c:.0%}": {ph: slippage(q[q["season"].isin(ss)], c) for ph, ss in PHASES.items()} for c in (0.01, 0.02)}}
    out["exploratory_max_odds"] = {"max_odds": APP_MAX_ODDS, "note": "defined after the first look at the results: not a proof", "result": {
        v: {ph: rl.bet_table(q[q["season"].isin(ss)]) for ph, ss in PHASES.items()} for v, q in collect(d, PRIMARY, APP_MAX_ODDS).items()}}
    out["confirmed"] = [v for v in VARIANTS if all(out["proof"][ph][v] for ph in PHASES)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    r = run(pd.read_pickle(a.features))
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1)
    print(json.dumps({"confirmed": r["confirmed"], "proof": r["proof"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
