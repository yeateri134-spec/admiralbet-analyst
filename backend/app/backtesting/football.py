"""Walk-forward backtest + model selection + training for football.

Leakage controls
* Dixon-Coles is refitted every `step_days` using only matches BEFORE the window.
* Elo/form features are computed day by day from earlier days only.
* The 1X2 stackers, calibrators and model-vs-market blend weights used to
  evaluate season S are trained only on out-of-sample predictions from seasons
  before S (nested walk-forward). The first test season is warm-up only.
* Model selection (Dixon-Coles / calibrated / stacker) and the O/U calibration
  choice are ALSO nested: the model used for season S is chosen on evaluated
  seasons before S only (the first evaluated season uses Dixon-Coles). Reported
  performance, betting simulation and production evidence use these nested
  probabilities. The model chosen on all seasons is only used for the production
  artifact, whose honest performance estimate is the nested one.
* The betting simulation applies the production policy: the blend weight for
  season S comes with a weekly block-bootstrap 95% interval from earlier seasons;
  a market is bet only if that interval excludes 0, and every bet must keep a
  positive EV at the lower bound of the weight.
* Bets are priced at Bet365 pre-match odds (the closest historical proxy for
  "AdmiralBet odds at prediction time" - AdmiralBet history is not public).
  Closing Line Value uses de-vigged Pinnacle closing odds.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..config import DEFAULT_SETTINGS
from ..probability_engine.calibration import MarketCalibrator
from ..probability_engine.football.dixon_coles import (SOT_BETA, blend_rates, fit_dixon_coles, markets_from_matrix,
                                                       score_matrix, sot_conversion)
from ..probability_engine.football.features import build_features
from ..probability_engine.football.model import (BASE_VERSION, FootballArtifact, Stacker, confidence_from,
                                                 data_quality_from)
from ..value_detection.devig import fair_probabilities
from ..value_detection.engine import SUSPICIOUS_EDGE
from .metrics import (betting_summary, blend_evidence, brier_binary, brier_multi, calibration_report, log_loss_binary,
                      log_loss_multi)

SEL_1X2 = ["1", "X", "2"]


def _devig_cols(df: pd.DataFrame, cols: list[str]) -> np.ndarray:
    out = np.full((len(df), len(cols)), np.nan)
    if not all(c in df.columns for c in cols):
        return out
    vals = df[cols].to_numpy(dtype=float)
    for i, row in enumerate(vals):
        if np.all(np.isfinite(row)) and np.all(row > 1.0):
            out[i] = fair_probabilities(list(row))
    return out


def generate_oos(matches: pd.DataFrame, test_seasons: list[str], step_days: int = 7, log=print,
                 goal_sot_beta: float = SOT_BETA) -> pd.DataFrame:
    """Out-of-sample Dixon-Coles predictions for every match of the test seasons.
    O/U and BTTS use the goals+shots-on-target blend exactly as production does (goal_sot_beta)."""
    feats, _ = build_features(matches)
    out = []
    step = pd.Timedelta(days=step_days)
    for league, g in feats.groupby("league"):
        lg = matches[matches["league"] == league]
        test = g[g["season"].isin(test_seasons)].sort_values("date")
        if test.empty:
            continue
        t, end, prev, prev_s = test["date"].min(), test["date"].max(), None, None
        n_fits = 0
        while t <= end:
            wnd = test[(test["date"] >= t) & (test["date"] < t + step)]
            if len(wnd):
                fit = fit_dixon_coles(lg, t, init=prev)
                n_fits += 1
                conv = sot_conversion(lg, t) if goal_sot_beta > 0 else None
                sfit = (fit_dixon_coles(lg, t, init=prev_s, goal_cols=("hst", "ast"))
                        if conv is not None and fit is not None else None)
                prev_s = sfit or prev_s
                if fit is not None:
                    prev = fit
                    for idx, r in wnd.iterrows():
                        m = fit.score_matrix(r["home"], r["away"])
                        if m is None:
                            continue
                        p = markets_from_matrix(m)
                        pg = p
                        es = sfit.expected_goals(r["home"], r["away"]) if sfit is not None else None
                        if es is not None:
                            lam_b, mu_b = blend_rates(*fit.expected_goals(r["home"], r["away"]), *es, conv,
                                                      goal_sot_beta)
                            pg = markets_from_matrix(score_matrix(lam_b, mu_b, fit.rho))
                        out.append({"idx": idx, "dc_h": p[("1X2", "1", None)], "dc_d": p[("1X2", "X", None)],
                                    "dc_a": p[("1X2", "2", None)], "dc_o25": pg[("OU", "O", 2.5)],
                                    "dc_btts": pg[("BTTS", "Y", None)], "dc_o25_goals_only": p[("OU", "O", 2.5)],
                                    "tw_min": min(fit.team_weight.get(r["home"], 0), fit.team_weight.get(r["away"], 0))})
            t += step
        log(f"  {league}: {n_fits} walk-forward refits")
    o = pd.DataFrame(out).set_index("idx")
    res = feats.loc[o.index].join(o)
    res = res.dropna(subset=["hg", "ag"])
    res["y1x2"] = np.select([res["hg"] > res["ag"], res["hg"] == res["ag"]], [0, 1], 2)
    res["yo25"] = ((res["hg"] + res["ag"]) > 2.5).astype(int)
    res["ybtts"] = ((res["hg"] > 0) & (res["ag"] > 0)).astype(int)
    # market probabilities
    for prefix, cols in (("bk", ["bk_1", "bk_x", "bk_2"]), ("pinc", ["pinc_1", "pinc_x", "pinc_2"]),
                         ("bkc", ["bkc_1", "bkc_x", "bkc_2"])):
        P = _devig_cols(res, cols)
        res[f"m{prefix}_h"], res[f"m{prefix}_d"], res[f"m{prefix}_a"] = P[:, 0], P[:, 1], P[:, 2]
    for prefix, cols in (("bk", ["bk_o25", "bk_u25"]), ("pinc", ["pinc_o25", "pinc_u25"]),
                         ("bkc", ["bkc_o25", "bkc_u25"])):
        P = _devig_cols(res, cols)
        res[f"m{prefix}_o25"] = P[:, 0]
    # Closing line: Pinnacle closing where the source has it, else Bet365 closing (football-data.co.uk
    # stopped publishing Pinnacle odds during 2025/26). Which one was used is recorded per row.
    has_pin = ~np.isnan(res["mpinc_h"].to_numpy(dtype=float))
    res["close_src"] = np.where(has_pin, "pinnacle", np.where(np.isnan(res["mbkc_h"].to_numpy(dtype=float)), "", "bet365"))
    for c in ("h", "d", "a", "o25"):
        res[f"mclose_{c}"] = res[f"mpinc_{c}"].where(res[f"mpinc_{c}"].notna(), res[f"mbkc_{c}"])
    # confidence / data quality exactly as in production
    has_shots = "hst" in res and res["hst"].notna().mean() > 0.8
    conf, dq = [], []
    for r in res.itertuples():
        c, _ = confidence_from(r.tw_min, r.elo_h, r.elo_a, (r.dc_h, r.dc_d, r.dc_a),
                               int(min(r.form_matches_h, r.form_matches_a)))
        q, _ = data_quality_from(r.tw_min, r.rest_h, r.rest_a, bool(has_shots and not math.isnan(r.sot_h)))
        conf.append(c)
        dq.append(q)
    res["confidence"], res["data_quality"] = conf, dq
    return res.sort_values("date")


def _cal_records_1x2(P: np.ndarray, y: np.ndarray) -> list[dict]:
    recs = []
    for k, s in enumerate(SEL_1X2):
        recs += [{"market": "1X2", "selection": s, "line": None, "p": float(P[i, k]), "y": int(y[i] == k)}
                 for i in range(len(y))]
    return recs


def _apply_cal_1x2(cal: MarketCalibrator, P: np.ndarray) -> np.ndarray:
    out = np.empty_like(P)
    for i in range(len(P)):
        d = cal.apply({("1X2", s, None): float(P[i, k]) for k, s in enumerate(SEL_1X2)})
        out[i] = [d[("1X2", s, None)] for s in SEL_1X2]
    return out


def _apply_cal_bin(cal: MarketCalibrator, market: str, sel: str, line, p: np.ndarray) -> np.ndarray:
    c = cal.calibrators.get((market, sel, line))
    return np.asarray(c.predict(p)).ravel() if c is not None else p


@dataclass
class FootballBacktestResult:
    report: dict
    artifact: FootballArtifact
    oos: pd.DataFrame
    oos_scores: dict | None = None      # match key -> {"ll": log loss, "date"} of the nested 1X2 probabilities


SELECTION_MARGIN = 0.002      # a more complex model must beat the simpler choice by this much log loss
MIN_SELECTION_ROWS = 300
SEASON_BOOT = 200             # bootstrap resamples for each season's blend weight


def match_key(r) -> str:
    return f"{pd.Timestamp(r['date']).date()}|{r['league']}|{r['home']}|{r['away']}"


def _select(scores: dict, order: list[str]) -> str:
    chosen = "dc"
    for k in order:
        if scores[k] < scores[chosen] - SELECTION_MARGIN:
            chosen = k
    return chosen


def run_football_backtest(matches: pd.DataFrame, test_seasons: list[str], settings: dict | None = None,
                          step_days: int = 7, kinds: tuple = ("lr", "xgb"), log=print) -> FootballBacktestResult:
    settings = {**DEFAULT_SETTINGS, **(settings or {})}
    test_seasons = sorted(test_seasons)
    log(f"Generating walk-forward Dixon-Coles predictions for seasons {test_seasons} ...")
    oos = generate_oos(matches, test_seasons, step_days, log)
    eval_seasons = test_seasons[1:]
    if not eval_seasons:
        raise ValueError("Need at least two test seasons (first is warm-up for stacking/calibration).")

    preds: dict[str, list] = {k: [] for k in ["dc", "dc_cal", "elo_lr", *kinds]}
    ou_preds: dict[str, list] = {"dc": [], "dc_cal": []}
    blend_w_by_season: dict = {}
    eval_parts = []
    for S in eval_seasons:
        train = oos[oos["season"] < S]
        test = oos[oos["season"] == S].copy()
        if len(train) < 300 or test.empty:
            log(f"  season {S}: not enough prior OOS rows ({len(train)}), skipped")
            continue
        ytr = train["y1x2"].to_numpy()
        P_dc_tr = train[["dc_h", "dc_d", "dc_a"]].to_numpy()
        P_dc = test[["dc_h", "dc_d", "dc_a"]].to_numpy()
        cal = MarketCalibrator(min_samples=300).fit(
            _cal_records_1x2(P_dc_tr, ytr)
            + [{"market": "OU", "selection": "O", "line": 2.5, "p": p, "y": y}
               for p, y in zip(train["dc_o25"], train["yo25"])])
        cand = {"dc": P_dc, "dc_cal": _apply_cal_1x2(cal, P_dc)}
        from sklearn.linear_model import LogisticRegression
        lr_elo = LogisticRegression(max_iter=300).fit((train[["elo_diff"]] / 400).to_numpy(), ytr)
        cand["elo_lr"] = lr_elo.predict_proba((test[["elo_diff"]] / 400).to_numpy())
        for kind in kinds:
            st = Stacker(kind).fit(train, ytr)
            # calibrate stacker on its own nested OOS predictions? Not available for the first eval season;
            # stackers are probabilistic models already fitted with log loss, so used uncalibrated here.
            cand[kind] = st.predict(test)
        for k, P in cand.items():
            for i, idx in enumerate(test.index):
                preds[k].append((idx, *P[i]))
        o_dc = test["dc_o25"].to_numpy()
        o_cal = _apply_cal_bin(cal, "OU", "O", 2.5, o_dc)
        for i, idx in enumerate(test.index):
            ou_preds["dc"].append((idx, o_dc[i]))
            ou_preds["dc_cal"].append((idx, o_cal[i]))
        blend_w_by_season[S] = {"calibrator": cal}
        eval_parts.append(test)
        log(f"  season {S}: trained on {len(train)} prior OOS matches, evaluated {len(test)}")

    ev = pd.concat(eval_parts)
    y = ev["y1x2"].to_numpy()

    def frame(k):
        d = pd.DataFrame(preds[k], columns=["idx", "h", "d", "a"]).set_index("idx")
        return d.loc[ev.index].to_numpy()

    model_scores = {}
    for k in preds:
        P = frame(k)
        model_scores[k] = {"log_loss": log_loss_multi(P, y), "brier": brier_multi(P, y), "n": int(len(y))}
    mk = ev.dropna(subset=["mbk_h", "mclose_h"])
    ym = mk["y1x2"].to_numpy()
    market_scores = {
        "bet365_prematch": {"log_loss": log_loss_multi(mk[["mbk_h", "mbk_d", "mbk_a"]].to_numpy(), ym),
                            "brier": brier_multi(mk[["mbk_h", "mbk_d", "mbk_a"]].to_numpy(), ym), "n": len(mk)},
        "closing_line": {"log_loss": log_loss_multi(mk[["mclose_h", "mclose_d", "mclose_a"]].to_numpy(), ym),
                         "brier": brier_multi(mk[["mclose_h", "mclose_d", "mclose_a"]].to_numpy(), ym), "n": len(mk),
                         "source_rows": {k: int(v) for k, v in mk["close_src"].value_counts().items()}},
    }
    # same-rows comparison for the models too
    pos = ev.index.get_indexer(mk.index)
    for k in preds:
        model_scores[k]["log_loss_on_market_rows"] = log_loss_multi(frame(k)[pos], ym)

    # --- model selection ----------------------------------------------------------------------------------
    # Production choice (all evaluated seasons): simplest model unless a more complex one is better by a margin.
    order = ["dc_cal", *kinds]
    frames = {k: frame(k) for k in preds}
    chosen = _select({k: model_scores[k]["log_loss"] for k in model_scores}, order)
    # Nested choice for every evaluated season S: decided on evaluated seasons < S only.
    eval_done = [S for S in eval_seasons if S in blend_w_by_season]
    season_arr = ev["season"].to_numpy()
    ev_idx = {S: np.flatnonzero(season_arr == S) for S in eval_done}

    def prior_rows(S):
        parts = [ev_idx[T] for T in eval_done if T < S]
        return np.concatenate(parts) if parts else np.array([], int)

    ou_cal = pd.DataFrame(ou_preds["dc_cal"], columns=["idx", "p"]).set_index("idx").loc[ev.index, "p"].to_numpy()
    ou_raw = pd.DataFrame(ou_preds["dc"], columns=["idx", "p"]).set_index("idx").loc[ev.index, "p"].to_numpy()
    yo = ev["yo25"].to_numpy()
    nested_choice, nested_ou_cal = {}, {}
    P_ch = np.empty_like(frames["dc"])
    ou = np.empty_like(ou_raw)
    for S in eval_done:
        pr = prior_rows(S)
        if len(pr) >= MIN_SELECTION_ROWS:
            nested_choice[S] = _select({k: log_loss_multi(frames[k][pr], y[pr]) for k in ["dc", *order]}, order)
            nested_ou_cal[S] = bool(log_loss_binary(ou_cal[pr], yo[pr]) < log_loss_binary(ou_raw[pr], yo[pr])
                                    - SELECTION_MARGIN)
        else:
            nested_choice[S], nested_ou_cal[S] = "dc", False
        P_ch[ev_idx[S]] = frames[nested_choice[S]][ev_idx[S]]
        ou[ev_idx[S]] = (ou_cal if nested_ou_cal[S] else ou_raw)[ev_idx[S]]
    model_scores["nested_selection"] = {
        "log_loss": log_loss_multi(P_ch, y), "brier": brier_multi(P_ch, y), "n": int(len(y)),
        "log_loss_on_market_rows": log_loss_multi(P_ch[pos], ym), "by_season": nested_choice,
        "note": "model for season S chosen on evaluated seasons < S only; this is the honest estimate"}
    log(f"1X2 model selection: production {chosen} (all-season log loss {model_scores[chosen]['log_loss']:.4f}); "
        f"nested {nested_choice} -> honest log loss {model_scores['nested_selection']['log_loss']:.4f}; "
        f"bet365 {market_scores['bet365_prematch']['log_loss']:.4f}")
    ou_use_cal = log_loss_binary(ou_cal, yo) < log_loss_binary(ou_raw, yo) - SELECTION_MARGIN   # production only
    mko = ev["mbk_o25"].notna().to_numpy()
    ou_scores = {"dc": {"log_loss": log_loss_binary(ou_raw, yo), "brier": brier_binary(ou_raw, yo)},
                 "dc_cal": {"log_loss": log_loss_binary(ou_cal, yo), "brier": brier_binary(ou_cal, yo)},
                 "nested": {"log_loss": log_loss_binary(ou, yo), "brier": brier_binary(ou, yo),
                            "calibrated_by_season": nested_ou_cal},
                 "chosen": "dc_cal" if ou_use_cal else "dc",
                 "bet365_prematch": {"log_loss": log_loss_binary(ev.loc[mko, "mbk_o25"], yo[mko])} if mko.any() else None}
    btts_scores = {"dc": {"log_loss": log_loss_binary(ev["dc_btts"], ev["ybtts"]),
                          "brier": brier_binary(ev["dc_btts"], ev["ybtts"])},
                   "note": "No historical BTTS odds in source: cannot compare with market -> BTTS not validated."}

    # --- model-vs-market blend weights for each season's betting simulation -----------------------------
    # Production policy: w with a weekly block-bootstrap interval from seasons before S; w = 0 unless the
    # interval excludes 0; the lower bound feeds the conservative-EV gate. The probabilities are those of the
    # model used in season S (nested choice), on earlier seasons where they are out-of-sample.
    for S in eval_done:
        pr = prior_rows(S)
        bw, src = {}, {}
        ch = nested_choice[S]
        if ch == "dc" or len(pr) < MIN_SELECTION_ROWS:
            tr = oos[oos["season"] < S].dropna(subset=["mbk_h"])
            Pm, Pk, yy, dd = (tr[["dc_h", "dc_d", "dc_a"]].to_numpy(), tr[["mbk_h", "mbk_d", "mbk_a"]].to_numpy(),
                              tr["y1x2"].to_numpy(), tr["date"])
            src["1X2"] = "dixon_coles_oos"
        else:
            sub = ev.iloc[pr]
            ok = sub["mbk_h"].notna().to_numpy()
            Pm, Pk, yy, dd = (frames[ch][pr][ok], sub[["mbk_h", "mbk_d", "mbk_a"]].to_numpy()[ok],
                              sub["y1x2"].to_numpy()[ok], sub["date"][ok])
            src["1X2"] = f"{ch}_oos"
        if len(yy) > MIN_SELECTION_ROWS:
            bw["1X2"] = _season_weight(blend_evidence(Pm, Pk, yy, dates=dd, n_boot=SEASON_BOOT))
        if nested_ou_cal[S] and len(pr) >= MIN_SELECTION_ROWS:
            sub = ev.iloc[pr]
            ok = sub["mbk_o25"].notna().to_numpy()
            po, pk, yy, dd = ou_cal[pr][ok], sub["mbk_o25"].to_numpy()[ok], sub["yo25"].to_numpy()[ok], sub["date"][ok]
        else:
            tr = oos[oos["season"] < S].dropna(subset=["mbk_o25"])
            po, pk, yy, dd = tr["dc_o25"].to_numpy(), tr["mbk_o25"].to_numpy(), tr["yo25"].to_numpy(), tr["date"]
        if len(yy) > MIN_SELECTION_ROWS:
            bw["OU:2.5"] = _season_weight(blend_evidence(po, pk, yy, dates=dd, n_boot=SEASON_BOOT))
        blend_w_by_season[S]["weights"], blend_w_by_season[S]["source"] = bw, src

    calib = {"1X2_home": calibration_report(P_ch[:, 0], (y == 0).astype(int)),
             "1X2_draw": calibration_report(P_ch[:, 1], (y == 1).astype(int)),
             "1X2_away": calibration_report(P_ch[:, 2], (y == 2).astype(int)),
             "OU2.5_over": calibration_report(ou, yo)}

    # --- betting simulation (flat 1 unit, production policy) -------------------------------------------------
    bets = []
    min_ev, min_edge = settings["filter.min_ev"], settings["filter.min_edge"]
    lo, hi = settings["filter.min_odds"], settings["filter.max_odds"]
    for i, (idx, r) in enumerate(ev.iterrows()):
        bw = blend_w_by_season.get(r["season"], {}).get("weights", {})
        if r["confidence"] < settings["filter.min_confidence"] or r["data_quality"] < settings["filter.min_data_quality"]:
            continue
        cands = []
        if "1X2" in bw and not np.isnan(r["mbk_h"]):
            for k, s in enumerate(SEL_1X2):
                cands.append(("1X2", s, None, P_ch[i, k], r[["mbk_h", "mbk_d", "mbk_a"]].iloc[k],
                              r[["bk_1", "bk_x", "bk_2"]].iloc[k], r[["mclose_h", "mclose_d", "mclose_a"]].iloc[k],
                              int(r["y1x2"] == k), bw["1X2"]))
        if "OU:2.5" in bw and not np.isnan(r["mbk_o25"]):
            cands.append(("OU", "O", 2.5, ou[i], r["mbk_o25"], r["bk_o25"], r.get("mclose_o25"), int(r["yo25"]),
                          bw["OU:2.5"]))
            cands.append(("OU", "U", 2.5, 1 - ou[i], 1 - r["mbk_o25"], r["bk_u25"],
                          None if pd.isna(r.get("mclose_o25")) else 1 - r["mclose_o25"], 1 - int(r["yo25"]),
                          bw["OU:2.5"]))
        best = None
        for (m, s, line, pm, pf, odds, pclose, won, wt) in cands:
            if not (isinstance(odds, float) and odds > 1) or np.isnan(pf) or not wt["significant"]:
                continue
            weff = wt["w"] * r["confidence"] / 100
            wlo = wt["w_lo"] * r["confidence"] / 100
            padj = weff * pm + (1 - weff) * pf
            pcons = wlo * pm + (1 - wlo) * pf
            evv = padj * odds - 1
            if (pm * odds - 1 <= 0 or evv < min_ev or padj - pf < min_edge or not (lo <= odds <= hi)
                    or pm - pf > SUSPICIOUS_EDGE or pcons * odds - 1 <= 0 or weff < 0.05):
                continue
            clv = None if pclose is None or (isinstance(pclose, float) and np.isnan(pclose)) else odds * pclose - 1
            c = {"date": str(r["date"].date()), "league": r["league"], "season": r["season"],
                 "event": f"{r['home']} - {r['away']}", "market": m, "selection": s, "line": line,
                 "odds": float(odds), "p": float(padj), "ev": float(evv), "won": bool(won), "stake": 1.0,
                 "clv": clv}
            if best is None or c["ev"] > best["ev"]:
                best = c      # one bet per match (outcomes of one match are correlated)
        if best:
            bets.append(best)

    weights_report = {S: {m: {k: v for k, v in wt.items()} for m, wt in blend_w_by_season[S].get("weights", {}).items()}
                      for S in eval_done}
    summary = betting_summary(bets)
    by_season = {S: betting_summary([b for b in bets if b["season"] == S]) for S in eval_seasons}
    by_market = {m: betting_summary([b for b in bets if b["market"] == m]) for m in ("1X2", "OU")}
    by_league = {lg: betting_summary([b for b in bets if b["league"] == lg]) for lg in sorted(ev["league"].unique())}

    # --- evidence for production (all OOS eval rows) --------------------------------------------------------
    evidence = {}
    e1 = ev.dropna(subset=["mbk_h"])
    pos1 = ev.index.get_indexer(e1.index)
    if len(e1):
        Y = np.eye(3)[e1["y1x2"].to_numpy()]
        ob = blend_evidence(P_ch[pos1], e1[["mbk_h", "mbk_d", "mbk_a"]].to_numpy(), e1["y1x2"].to_numpy(),
                            dates=e1["date"])
        evidence["1X2"] = {"n": int(len(e1)), "optimal_blend_weight": ob["w"], **ob}
        # double chance = sums of 1X2 probabilities; validated against de-vigged market sums
        pdc = np.stack([P_ch[pos1, 0] + P_ch[pos1, 1], P_ch[pos1, 1] + P_ch[pos1, 2], P_ch[pos1, 0] + P_ch[pos1, 2]], 1)
        mk3 = e1[["mbk_h", "mbk_d", "mbk_a"]].to_numpy()
        mdc = np.stack([mk3[:, 0] + mk3[:, 1], mk3[:, 1] + mk3[:, 2], mk3[:, 0] + mk3[:, 2]], 1)
        ydc = np.stack([Y[:, 0] + Y[:, 1], Y[:, 1] + Y[:, 2], Y[:, 0] + Y[:, 2]], 1)
        od = blend_evidence(pdc.ravel(), mdc.ravel(), ydc.ravel().astype(int), dates=np.repeat(e1["date"].to_numpy(), 3))
        evidence["DC"] = {"n": int(len(e1)), "optimal_blend_weight": od["w"], **od,
                          "note": "validated via 1X2 sums vs de-vigged market sums; no historical DC odds"}
    if mko.any():
        oo = blend_evidence(ou[mko], ev.loc[mko, "mbk_o25"].to_numpy(), yo[mko], dates=ev.loc[mko, "date"])
        evidence["OU:2.5"] = {"n": int(mko.sum()), "optimal_blend_weight": oo["w"], **oo}

    # --- final artifact: trained on everything out-of-sample ----------------------------------------------
    all_y = oos["y1x2"].to_numpy()
    stacker = Stacker(chosen).fit(oos, all_y) if chosen in kinds else None
    # calibrators only for markets where calibration improved out-of-sample log loss
    cal_recs = _cal_records_1x2(oos[["dc_h", "dc_d", "dc_a"]].to_numpy(), all_y) if chosen == "dc_cal" else []
    if ou_use_cal:
        cal_recs += [{"market": "OU", "selection": s, "line": 2.5, "p": float(p if s == "O" else 1 - p),
                      "y": int(yv if s == "O" else 1 - yv)}
                     for p, yv in zip(oos["dc_o25"], oos["yo25"]) for s in ("O", "U")]
    final_cal = MarketCalibrator(min_samples=300).fit(cal_recs) if cal_recs else None
    version = f"{BASE_VERSION}-{chosen}-{pd.Timestamp.now(tz='UTC').strftime('%Y%m%d%H%M')}"
    artifact = FootballArtifact(version=version, use_stacker=chosen if chosen in kinds else None, stacker=stacker,
                                calibrator=final_cal, evidence=evidence,
                                metrics={"1x2_log_loss": model_scores["nested_selection"]["log_loss"],
                                         "1x2_log_loss_production_choice_all_seasons": model_scores[chosen]["log_loss"],
                                         "n_eval": int(len(y)), "eval_seasons": eval_seasons,
                                         "leagues": sorted(ev["league"].unique().tolist())})
    report = {
        "sport": "football", "model_version": version, "test_seasons": test_seasons, "eval_seasons": eval_seasons,
        "leagues": sorted(ev["league"].unique().tolist()), "n_eval_matches": int(len(ev)),
        "model_comparison_1x2": model_scores, "market_baselines_1x2": market_scores, "chosen_1x2_model": chosen,
        "over_under_2_5": ou_scores, "btts": btts_scores, "calibration": calib, "evidence": evidence,
        "betting": {"overall": summary, "by_season": by_season, "by_market": by_market, "by_league": by_league,
                    "staking": "flat 1 unit, at Bet365 pre-match odds (AdmiralBet history not available)",
                    "rules": {k: settings[k] for k in settings if k.startswith("filter.")},
                    "policy": "production policy: per-season blend weight with a weekly block-bootstrap 95% CI from "
                              "earlier seasons; no bets in a market unless the CI excludes 0; EV must stay positive "
                              "at the lower bound of the weight",
                    "season_weights": weights_report},
        "bets_sample": bets[-200:],
        "leakage_controls": [
            "Dixon-Coles refitted weekly on matches strictly before each window",
            "Elo/form features computed from earlier days only",
            "Calibrators, stackers and blend weights for season S trained only on seasons < S",
            "Model and calibration choice for season S made on evaluated seasons < S only (nested selection)",
            "Betting simulation uses the production validation gate (bootstrap CI of the blend weight)",
            "First test season used as warm-up only (not in reported metrics)",
            "Odds used for betting are pre-match; closing odds used only for CLV measurement"],
    }
    report["chosen_1x2_model_nested"] = nested_choice
    ll_i = -np.log(np.clip(P_ch[np.arange(len(y)), y], 1e-12, 1.0))
    oos_scores = {match_key(r): {"ll": float(l), "date": str(pd.Timestamp(r["date"]).date())}
                  for (_, r), l in zip(ev[["date", "league", "home", "away"]].iterrows(), ll_i)}
    return FootballBacktestResult(report=report, artifact=artifact, oos=oos, oos_scores=oos_scores)


def _season_weight(be: dict) -> dict:
    lo, hi = be.get("w_ci95", [0.0, 0.0])
    sig = bool(be.get("significant"))
    return {"w": float(be["w"]) if sig else 0.0, "w_point": float(be["w"]), "w_lo": float(lo) if sig else 0.0,
            "w_ci95": [float(lo), float(hi)], "significant": sig}
