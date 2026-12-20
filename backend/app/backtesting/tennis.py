"""Walk-forward backtest for the tennis surface-Elo model.

Elo is updated sequentially, so every recorded probability is pre-match by
construction. Calibration and model-vs-market blend weights for year Y are
learned on years < Y. Bets are priced at Bet365 odds; CLV/benchmark uses
de-vigged Pinnacle odds as published by tennis-data.co.uk.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import DEFAULT_SETTINGS
from ..probability_engine.calibration import MarketCalibrator
from ..probability_engine.tennis.model import VERSION, adjust_best_of, run_elo
from ..value_detection.devig import fair_probabilities
from ..value_detection.engine import SUSPICIOUS_EDGE
from .metrics import (betting_summary, blend_evidence, brier_binary, calibration_report, log_loss_binary, optimal_blend_weight)


def _devig_pair(a, b):
    if pd.isna(a) or pd.isna(b) or a <= 1 or b <= 1:
        return np.nan
    return fair_probabilities([a, b])[0]


def run_tennis_backtest(matches: pd.DataFrame, eval_years: list[int], settings: dict | None = None,
                        min_matches: int = 20, log=print) -> dict:
    settings = {**DEFAULT_SETTINGS, **(settings or {})}
    _, rec = run_elo(matches, record=True)
    df = matches.sort_values("date").join(rec)
    df = df[~df["comment"].astype(str).str.lower().str.startswith(("walkover", "w/o"))]
    df["year"] = df["date"].dt.year
    df["p_model"] = [adjust_best_of(p, int(b)) for p, b in zip(df["p_winner_bo3"], df["best_of"])]
    df["p_overall"] = [adjust_best_of(p, int(b)) for p, b in zip(df["p_overall"], df["best_of"])]
    for c in ("bk_w", "bk_l", "pin_w", "pin_l"):
        if c not in df.columns:
            df[c] = np.nan          # source without odds (e.g. Sackmann): no market comparison possible
    df["p_bk"] = [_devig_pair(a, b) for a, b in zip(df["bk_w"], df["bk_l"])]
    df["p_pin"] = [_devig_pair(a, b) for a, b in zip(df["pin_w"], df["pin_l"])]
    df["experienced"] = (df["n_w"] >= min_matches) & (df["n_l"] >= min_matches)

    # orientation-free evaluation: each match contributes (p, 1) for the winner side;
    # for calibration we include both sides.
    def both_sides(d: pd.DataFrame, col: str):
        p = np.concatenate([d[col].to_numpy(), 1 - d[col].to_numpy()])
        y = np.concatenate([np.ones(len(d)), np.zeros(len(d))])
        return p, y

    eval_parts, bets, cal_info = [], [], {}
    for Y in sorted(eval_years):
        train = df[(df["year"] < Y) & df["experienced"]]
        test = df[(df["year"] == Y) & df["experienced"]].copy()
        if len(train) < 1000 or test.empty:
            log(f"  {Y}: insufficient prior data ({len(train)}), skipped")
            continue
        ptr, ytr = both_sides(train, "p_model")
        cal = MarketCalibrator(min_samples=500).fit(
            [{"market": "ML", "selection": "1", "line": None, "p": p, "y": y} for p, y in zip(ptr, ytr)])
        c = cal.calibrators.get(("ML", "1", None))
        test["p_cal"] = np.asarray(c.predict(test["p_model"].to_numpy())).ravel() if c else test["p_model"]
        trm = train.dropna(subset=["p_bk"])
        pm_tr, y_tr = both_sides(trm, "p_model")
        pk_tr, _ = both_sides(trm, "p_bk")
        w = optimal_blend_weight(pm_tr, pk_tr, y_tr)["w"] if len(trm) > 1000 else None
        cal_info[Y] = {"blend_w": w, "train_n": int(len(train))}
        eval_parts.append(test)
        if w is None:
            continue
        for r in test.itertuples():
            if pd.isna(r.p_bk):
                continue
            # evaluate both players; at most one bet per match
            best = None
            for side, pm, pf, odds, pclose, won in (
                    ("winner", r.p_cal, r.p_bk, r.bk_w, r.p_pin, True),
                    ("loser", 1 - r.p_cal, 1 - r.p_bk, r.bk_l, (1 - r.p_pin) if not pd.isna(r.p_pin) else np.nan, False)):
                if pd.isna(odds) or odds <= 1:
                    continue
                padj = w * pm + (1 - w) * pf
                ev = padj * odds - 1
                if (pm * odds - 1 <= 0 or ev < settings["filter.min_ev"] or padj - pf < settings["filter.min_edge"]
                        or not (settings["filter.min_odds"] <= odds <= settings["filter.max_odds"])
                        or pm - pf > SUSPICIOUS_EDGE):
                    continue
                b = {"date": str(r.date.date()), "year": Y, "tour": r.tour, "surface": r.surface, "odds": float(odds),
                     "p": float(padj), "ev": float(ev), "won": won, "stake": 1.0,
                     "clv": None if pd.isna(pclose) else float(odds * pclose - 1)}
                if best is None or b["ev"] > best["ev"]:
                    best = b
            if best:
                bets.append(best)
        log(f"  {Y}: evaluated {len(test)} matches, blend weight {w}")

    ev = pd.concat(eval_parts) if eval_parts else pd.DataFrame()
    if ev.empty:
        return {"sport": "tennis", "error": "Not enough data for the requested evaluation years."}
    ones = np.ones(len(ev))
    scores = {
        "surface_elo": {"log_loss": log_loss_binary(ev["p_model"], ones), "brier": brier_binary(ev["p_model"], ones)},
        "surface_elo_calibrated": {"log_loss": log_loss_binary(ev["p_cal"], ones),
                                   "brier": brier_binary(ev["p_cal"], ones)},
        "overall_elo_only": {"log_loss": log_loss_binary(ev["p_overall"], ones),
                             "brier": brier_binary(ev["p_overall"], ones)},
        "n": int(len(ev)),
    }
    em = ev.dropna(subset=["p_bk", "p_pin"])
    om = np.ones(len(em))
    market = {"bet365": {"log_loss": log_loss_binary(em["p_bk"], om)},
              "pinnacle": {"log_loss": log_loss_binary(em["p_pin"], om)},
              "surface_elo_same_rows": {"log_loss": log_loss_binary(em["p_cal"], om)}, "n": int(len(em))}
    pc, yc = both_sides(ev, "p_cal")
    use_cal = scores["surface_elo_calibrated"]["log_loss"] < scores["surface_elo"]["log_loss"] - 0.002
    col = "p_cal" if use_cal else "p_model"
    emk = ev.dropna(subset=["p_bk"])
    pm_all, y_all = both_sides(emk, col)
    pk_all, _ = both_sides(emk, "p_bk")
    evidence = {}
    if len(emk) >= 100:
        ob = blend_evidence(pm_all, pk_all, y_all, dates=np.repeat(emk["date"].to_numpy(), 2))
        evidence = {"ML": {"n": int(len(emk)), "optimal_blend_weight": ob["w"], **ob}}
    final_cal = None
    if use_cal:
        p_all, y_all2 = both_sides(df[df["experienced"]], "p_model")
        final_cal = MarketCalibrator(min_samples=500).fit(
            [{"market": "ML", "selection": s, "line": None, "p": float(p if s == "1" else 1 - p),
              "y": int(y if s == "1" else 1 - y)} for p, y in zip(p_all, y_all2) for s in ("1", "2")])
    return {
        "sport": "tennis", "model_version": VERSION + ("+cal" if use_cal else ""), "eval_years": sorted(eval_years),
        "model_comparison": scores, "market_baselines": market, "calibration": calibration_report(pc, yc),
        "use_calibration": use_cal, "evidence": evidence, "per_year": cal_info,
        "betting": {"overall": betting_summary(bets),
                    "by_year": {Y: betting_summary([b for b in bets if b["year"] == Y]) for Y in sorted(eval_years)},
                    "by_surface": {s: betting_summary([b for b in bets if b["surface"] == s])
                                   for s in ("Hard", "Clay", "Grass")},
                    "staking": "flat 1 unit at Bet365 odds"},
        "bets_sample": bets[-200:], "_calibrator": final_cal,
        "leakage_controls": ["Elo probabilities recorded before each day's results are applied",
                             "Calibrator and blend weight for year Y fitted on years < Y",
                             f"Only matches where both players had >= {min_matches} prior matches"],
    }
