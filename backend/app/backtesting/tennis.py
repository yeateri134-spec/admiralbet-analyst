"""Walk-forward backtest for the tennis surface-Elo model.

Elo is updated sequentially, so every recorded probability is pre-match by
construction. Calibration and model-vs-market blend weights for year Y are
learned on years < Y. Whether year Y uses the calibrated probabilities is also
decided on earlier evaluated years only (nested; the first evaluated year uses
raw Elo). The betting simulation applies the production gate: the blend weight
must have a bootstrap 95% interval above zero (weekly blocks, years < Y) and the
EV must stay positive at its lower bound.

Bets are priced at Bet365 odds. The benchmark uses de-vigged Pinnacle odds as
published by tennis-data.co.uk; the source does not document them as closing
odds, so the report calls the figure "edge_vs_pinnacle" (odds x de-vigged
Pinnacle price - 1): a same-source market benchmark, never closing-line value.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import DEFAULT_SETTINGS
from ..probability_engine.calibration import MarketCalibrator
from ..probability_engine.tennis.model import VERSION, adjust_best_of, run_elo
from ..value_detection.devig import fair_probabilities
from ..value_detection.engine import SUSPICIOUS_EDGE
from .metrics import betting_summary, blend_evidence, brier_binary, calibration_report, log_loss_binary

BENCH = "edge_vs_pinnacle"   # not "clv": the Pinnacle price is not documented as closing
SELECTION_MARGIN = 0.002
MIN_EVIDENCE_N = 500
SEASON_BOOT = 200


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
    done: list[pd.DataFrame] = []           # evaluated years so far (for nested calibration choice)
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
        # nested choice: calibrate year Y only if calibration helped on EARLIER evaluated years
        prev = pd.concat(done) if done else pd.DataFrame()
        ones_prev = np.ones(len(prev))
        use_cal_y = bool(len(prev) >= 500 and log_loss_binary(prev["p_cal"], ones_prev)
                         < log_loss_binary(prev["p_model"], ones_prev) - SELECTION_MARGIN)
        test["p_nested"] = test["p_cal"] if use_cal_y else test["p_model"]
        # blend weight from years < Y with the production gate (weekly block bootstrap)
        col_tr = "p_nested" if len(prev) >= 1000 else "p_model"
        trm = (prev if len(prev) >= 1000 else train).dropna(subset=["p_bk"])
        wt = None
        if len(trm) > 1000:
            pm_tr, y_tr = both_sides(trm, col_tr)
            pk_tr, _ = both_sides(trm, "p_bk")
            be = blend_evidence(pm_tr, pk_tr, y_tr, dates=np.repeat(trm["date"].to_numpy(), 2), n_boot=SEASON_BOOT)
            sig = bool(be.get("significant"))
            lo_w, hi_w = be.get("w_ci95", [0.0, 0.0])
            wt = {"w": float(be["w"]) if sig else 0.0, "w_point": float(be["w"]), "w_lo": float(lo_w) if sig else 0.0,
                  "w_ci95": [float(lo_w), float(hi_w)], "significant": sig, "source": col_tr}
        cal_info[Y] = {"blend": wt, "train_n": int(len(train)), "calibrated": use_cal_y}
        eval_parts.append(test)
        done.append(test)
        if wt is None or not wt["significant"]:
            log(f"  {Y}: evaluated {len(test)} matches, blend weight not significant -> no bets")
            continue
        w, wlo = wt["w"], wt["w_lo"]
        for r in test.itertuples():
            if pd.isna(r.p_bk):
                continue
            # evaluate both players; at most one bet per match
            best = None
            for side, pm, pf, odds, pclose, won in (
                    ("winner", r.p_nested, r.p_bk, r.bk_w, r.p_pin, True),
                    ("loser", 1 - r.p_nested, 1 - r.p_bk, r.bk_l, (1 - r.p_pin) if not pd.isna(r.p_pin) else np.nan,
                     False)):
                if pd.isna(odds) or odds <= 1:
                    continue
                padj = w * pm + (1 - w) * pf
                pcons = wlo * pm + (1 - wlo) * pf
                ev = padj * odds - 1
                if (pm * odds - 1 <= 0 or ev < settings["filter.min_ev"] or padj - pf < settings["filter.min_edge"]
                        or not (settings["filter.min_odds"] <= odds <= settings["filter.max_odds"])
                        or pm - pf > SUSPICIOUS_EDGE or pcons * odds - 1 <= 0 or w < 0.05):
                    continue
                b = {"date": str(r.date.date()), "year": Y, "tour": r.tour, "surface": r.surface, "odds": float(odds),
                     "p": float(padj), "ev": float(ev), "won": won, "stake": 1.0,
                     "edge_vs_pinnacle": None if pd.isna(pclose) else float(odds * pclose - 1)}
                if best is None or b["ev"] > best["ev"]:
                    best = b
            if best:
                bets.append(best)
        log(f"  {Y}: evaluated {len(test)} matches, blend weight {w:.2f} (lower bound {wlo:.2f})")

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
    scores["nested"] = {"log_loss": log_loss_binary(ev["p_nested"], ones), "brier": brier_binary(ev["p_nested"], ones),
                        "calibrated_by_year": {Y: v["calibrated"] for Y, v in cal_info.items()},
                        "note": "calibration choice for year Y made on earlier evaluated years only (honest estimate)"}
    market["surface_elo_nested_same_rows"] = {"log_loss": log_loss_binary(em["p_nested"], om)}
    pc, yc = both_sides(ev, "p_nested")
    # production choice (all evaluated years) for the artifact only
    use_cal = scores["surface_elo_calibrated"]["log_loss"] < scores["surface_elo"]["log_loss"] - SELECTION_MARGIN
    emk = ev.dropna(subset=["p_bk"])
    pm_all, y_all = both_sides(emk, "p_nested")
    pk_all, _ = both_sides(emk, "p_bk")
    evidence = {}
    if len(emk) >= MIN_EVIDENCE_N:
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
        "betting": {"overall": betting_summary(bets, benchmark_key=BENCH),
                    "by_year": {Y: betting_summary([b for b in bets if b["year"] == Y], benchmark_key=BENCH)
                                for Y in sorted(eval_years)},
                    "by_surface": {s: betting_summary([b for b in bets if b["surface"] == s], benchmark_key=BENCH)
                                   for s in ("Hard", "Clay", "Grass")},
                    "staking": "flat 1 unit at Bet365 odds",
                    "policy": "production gate: blend weight with bootstrap CI above 0 (years < Y), EV positive at "
                              "the lower bound",
                    "benchmark_key": BENCH,
                    "benchmark_definition": "edge_vs_pinnacle = odds x de-vigged Pinnacle price published by "
                                            "tennis-data.co.uk - 1; the source does not document it as a closing "
                                            "price, so this is a same-source market benchmark, not CLV"},
        "bets_sample": bets[-200:], "_calibrator": final_cal,
        "_oos_scores": {f"{pd.Timestamp(r.date).date()}|{r.tour}|{r.winner}|{r.loser}":
                        {"ll": float(-np.log(np.clip(r.p_nested, 1e-12, 1.0))), "date": str(pd.Timestamp(r.date).date())}
                        for r in ev.itertuples()},
        "leakage_controls": ["Elo probabilities recorded before each day's results are applied",
                             "Calibrator and blend weight for year Y fitted on years < Y",
                             "Calibration choice for year Y made on earlier evaluated years (nested)",
                             f"Only matches where both players had >= {min_matches} prior matches"],
    }
