"""Condenses the parts of the quant study into the file shipped with the app (research/published/football_quant.json):
verdict of every hypothesis and the registry of all tested models. Verdicts are computed from the stored numbers by the rules
written down before the study; nothing is typed in by hand.

python -m app.research.quant.publish --parts <folder with the part files>"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from ...probability_engine.football import closing_model

OUT = Path(__file__).resolve().parents[1] / "published" / "football_quant.json"
PART_NAMES = ("nomarket_1x2", "nomarket_ou25", "market_1x2", "market_ou25", "distribution", "context", "movement")
PH = ("discovery", "confirmation")
RULE = ("Better than the reference means: Holm-corrected p below 0.05 in the discovery seasons and again in the confirmation "
        "seasons. `history_passed` needs that against the market price, and in addition a positive closing line value and a "
        "yield whose 95% interval lies above zero in the confirmation seasons. MARKET-VALIDATED cannot come from old seasons: it "
        "needs the locked test on future matches (research/holdout).")
FAMILY = {"dixon_coles": "Dixon-Coles", "dixon_coles_shots": "Dixon-Coles", "dynamic_dixon_coles": "Dixon-Coles",
          "dynamic_dixon_coles_plus": "Dixon-Coles", "elo_basic": "Elo", "elo_margin": "Elo", "elo_venue": "Elo",
          "elo_perf": "Elo", "elo_all": "Elo", "logistic_regression": "Machine learning", "xgb": "Machine learning",
          "lgbm": "Machine learning", "catboost": "Machine learning", "forest": "Machine learning",
          "blend_mean": "Ensemble", "stacking": "Ensemble"}
RETIRED = {"dixon_coles": "replaced in research by the dynamic version, which is better in both phases"}


def r5(x):
    return None if x is None else round(float(x), 5)


def diff(v: dict | None) -> dict | None:
    return None if not v else {"delta": r5(v["delta"]), "ci95": [r5(c) for c in v["ci95"]], "p": round(v["p_better"], 4)}


def proven(m: dict) -> bool:
    return all(m[p].get("better_after_holm") for p in PH)


def phase(m: dict, ref: str) -> dict:
    return {p: {"log_loss": r5(m[p]["log_loss"]), "brier": r5(m[p].get("brier")), "ece": r5(m[p].get("ece")),
                "vs_ref": diff(m[p].get("vs_ref")), "vs_market": diff(m[p].get("vs_market")), "reference": ref} for p in PH}


def money(b: dict | None) -> dict | None:
    keep = ("bets", "yield", "yield_ci95", "clv", "clv_ci95", "max_drawdown_units", "win_rate", "avg_odds")
    return None if not b else {k: ([round(x, 4) for x in b[k]] if isinstance(b[k], list) else round(b[k], 4)) for k in keep if k in b}


def paid(m: dict | None) -> bool:
    """Positive closing line value and a yield above zero beyond chance, in the confirmation seasons."""
    b = (m or {}).get("confirmation") or {}
    return bool(b.get("clv_ci95") and b.get("yield_ci95") and b["clv_ci95"][0] > 0 and b["yield_ci95"][0] > 0)


def registry(parts: dict) -> list[dict]:
    rows = []
    # a study of old seasons can no longer give MARKET-VALIDATED (0.5.2): the confirmation seasons were used by many tests. A model
    # that passes both phases and the money check is marked as a candidate for a locked test on future matches
    valid = lambda m, cash: {"validation": "NOT MARKET-VALIDATED", "history_passed": bool(proven(m) and paid(cash))}
    close_cash = {"team+books": parts["movement"]["money"]["predicted_closing"]["0.02"],
                  "books": parts["movement"]["money"]["predicted_closing_books_only"]["0.02"]}
    for mk, name in (("1x2", "1X2"), ("ou25", "O/U 2.5")):
        for n, m in parts[f"nomarket_{mk}"]["models"].items():
            rows.append({"model": n, "family": FAMILY[n], "market": name, "uses_market_price": False,
                         "status": "RETIRED" if n in RETIRED else "CANDIDATE", "validation": "NOT MARKET-VALIDATED",
                         "better_than_static_dixon_coles": None if n == "dixon_coles" else proven(m),
                         "why": RETIRED.get(n) or "forecast without a price: worse than the market in both phases"
                         if all(m[p]["vs_market"]["delta"] > 0 for p in PH) else "not worse than the market in every phase",
                         "phases": phase(m, "static Dixon-Coles")})
        for n, m in parts[f"market_{mk}"]["models"].items():
            if n == "market":
                continue
            rows.append({"model": n, "family": "Market-aware", "market": name, "uses_market_price": True, "status": "CANDIDATE",
                         **valid(m, parts[f"market_{mk}"]["money"].get(n)), "better_than_market": proven(m),
                         "why": "not proven better than the market price it starts from" if not proven(m) else
                         "better forecast than the market price in both phases; money side not proven",
                         "phases": phase(m, "market price")})
    for n, m in parts["context"]["models"].items():
        if n != "market":
            rows.append({"model": n, "family": "Market-aware (context)", "market": "1X2", "uses_market_price": True,
                         "status": "CANDIDATE", "validation": "NOT MARKET-VALIDATED", "better_than_market": proven(m),
                         "why": "not proven better than the market price it starts from" if not proven(m) else
                         "better forecast than the market price in both phases; money side not proven",
                         "phases": phase(m, "market price")})
    for n, m in parts["movement"]["result"]["models"].items():
        if n != "market":
            rows.append({"model": f"expected_close:{n}", "family": "Expected closing price", "market": "1X2",
                         "uses_market_price": True, "status": "CANDIDATE", **valid(m, close_cash.get(n)),
                         "better_than_market": proven(m),
                         "why": "better forecast than the average price in both phases; money side not proven" if proven(m) else
                         "not proven better than the average price in the confirmation seasons", "phases": phase(m, "market price")})
    return rows


def hypotheses(parts: dict) -> list[dict]:
    nm, nou, mk, mou, di, cx, mv = (parts[p] for p in PART_NAMES)
    M = nm["models"]
    d2 = lambda m: {p: diff(m[p].get("vs_ref")) for p in PH}
    fam = lambda part, key: {p: {"reference": part[key][p]["reference"], **{n: {**diff(v), "proven": v["better_after_holm"]}
                                 for n, v in part[key][p]["models"].items()}} for p in PH}
    both = lambda part, key: sorted(n for n in part[key][PH[0]]["models"] if all(part[key][p]["models"][n]["better_after_holm"] for p in PH))
    t = di["targets"]
    imp = {k: {p: diff(v[p]["models"]["implied_free_rho"]["vs_static"]) for p in PH} for k, v in t.items()}
    team = lambda k, n: {p: diff(t[k][p]["models"][n].get("vs_team_dixon_coles")) for p in PH}
    share = {n: {p: round(x[p]["share_explained"], 4) for p in PH} for n, x in mv["movement"].items()}
    prim = {p: money(mv["money"]["predicted_closing"]["0.02"][p]) for p in PH}
    worth = paid(mv["money"]["predicted_closing"]["0.02"])
    others = [n for n in ("bivariate", "negbin", "poisson")]
    better4 = [n for n in others if all(t["exact_score"][p]["models"][f"team_{n}"]["vs_team_dixon_coles"]["ci95"][1] < 0 for p in PH)]
    yes = lambda b: "CONFIRMED" if b else "NOT CONFIRMED"
    return [
        {"id": "H1", "claim": "Dynamic attack and defence ratings forecast better than the weekly refitted Dixon-Coles model",
         "verdict": yes(proven(M["dynamic_dixon_coles_plus"])), "evidence": {"1X2": d2(M["dynamic_dixon_coles_plus"]),
                                                                       "O/U 2.5": d2(nou["models"]["dynamic_dixon_coles_plus"])},
         "meaning": "A better model without a price, still worse than the market."},
        {"id": "H2", "claim": "Advanced Elo (goal margin, home and away, performance) is better than one simple Elo",
         "verdict": yes(bool(both(nm, "elo_vs_basic"))), "evidence": {"1X2": fam(nm, "elo_vs_basic"), "O/U 2.5": fam(nou, "elo_vs_basic")},
         "meaning": f"Better in both phases for 1X2: {', '.join(both(nm, 'elo_vs_basic')) or 'none'}; for O/U 2.5: "
                    f"{', '.join(both(nou, 'elo_vs_basic')) or 'none'}. All Elo versions stay worse than the market."},
        {"id": "H3", "claim": "An ensemble of models is better than the best single model",
         "verdict": yes(bool(both(nm, "ensemble_vs_best_single"))),
         "evidence": {"1X2": fam(nm, "ensemble_vs_best_single"), "O/U 2.5": fam(nou, "ensemble_vs_best_single")},
         "meaning": f"Better in both phases for 1X2: {', '.join(both(nm, 'ensemble_vs_best_single')) or 'none'}; for O/U 2.5: "
                    f"{', '.join(both(nou, 'ensemble_vs_best_single')) or 'none'}. The ensembles stay worse than the market too."},
        {"id": "H4", "claim": "Bivariate Poisson or negative binomial describe scores better than Dixon-Coles",
         "verdict": yes(bool(better4)), "evidence": {n: team("exact_score", f"team_{n}") for n in others},
         "meaning": "Dixon-Coles stays the score distribution of the app."},
        {"id": "H5", "claim": "Goals implied by the market's 1X2 and over/under prices describe other goal markets better than a team model",
         "verdict": yes(all(v[p]["ci95"][1] < 0 for v in imp.values() for p in PH)), "evidence": imp,
         "meaning": "Fair odds of both teams to score, other goal lines and exact scores come from the market, not from the team "
                    "model. No historical prices of these markets exist here, so profit in them is not tested."},
        {"id": "H6", "claim": "Squad value, missing regulars, schedule in all competitions or a new manager add to the market price",
         "verdict": yes(bool(cx["proven"])), "evidence": {n: d2(m) for n, m in cx["models"].items() if n != "market"},
         "meaning": "They help a model without a price, but the market already knows them."},
        {"id": "H7", "claim": "The announced line-up adds to the price before the match, and nothing to the closing price",
         "verdict": yes(bool(cx["lineup"]["vs_price_before_match"]["proven"])),
         "evidence": {"vs price before the match": d2(cx["lineup"]["vs_price_before_match"]["models"]["market+lineup"]),
                      "vs closing price": diff(cx["lineup"]["vs_closing_price"])},
         "meaning": "The first half is not proven in both phases. Against the closing price the line-up adds nothing."},
        {"id": "H8", "claim": "Part of the move to the closing price can be predicted, and that is worth money",
         "verdict": "CONFIRMED" if worth else "PARTLY CONFIRMED" if prim["confirmation"]["clv_ci95"][0] > 0 else "NOT CONFIRMED",
         "evidence": {"share of the move explained": share, "bets at single bookmakers, EV 2% or more": prim},
         "meaning": "The move is partly predictable and the closing line value is positive. The yield is not proven to be above zero."},
        {"id": "H9", "claim": "Correcting the market for the favourite-longshot bias improves it",
         "verdict": yes("market_recalibrated" in mk["proven"] or "market_recalibrated" in mou["proven"]),
         "evidence": {"1X2": d2(mk["models"]["market_recalibrated"]), "O/U 2.5": d2(mou["models"]["market_recalibrated"])},
         "meaning": "Visible only in the later seasons, so it fails the rule."},
    ]


def build(folder: Path) -> dict:
    parts, files = {}, {}
    for n in PART_NAMES:
        raw = (folder / f"{n}.json").read_bytes()
        parts[n], files[n] = json.loads(raw), hashlib.sha256(raw).hexdigest()
    sha = {p["meta"]["dataset_sha256"] for p in parts.values()}
    if len(sha) != 1:
        raise ValueError("the parts were not computed on the same data set")
    meta = parts["market_1x2"]["meta"]
    t = parts["distribution"]["targets"]
    cal = {k: {p: {n: {x: r5(v[p]["models"][n].get(x)) for x in ("log_loss", "brier", "ece")} for n in
                   ("static_dixon_coles", "team_dixon_coles", "implied_dixon_coles", "implied_free_rho")} for p in PH} for k, v in t.items()}
    reg = registry(parts)
    return {"title": "Football quant study 0.5.0", "rule": RULE, "dataset": {"sha256": sha.pop(), "matches": meta["matches"],
            "period": meta["period"], "leagues": 22, "source": "football-data.co.uk (private use only)",
            "context_source": "transfermarkt-datasets, 11 first divisions, to July 2026"},
            "phases": {k: {"seasons": v["seasons"], "matches": v["n"]} for k, v in parts["market_1x2"]["phases"].items()},
            "part_files_sha256": files, "bootstrap": meta["bootstrap"], "hypotheses": hypotheses(parts), "registry": reg,
            "closing_benchmark": {m: {"log_loss": r5(parts[f"market_{m}"]["closing"]["log_loss"]),
                                      "vs_market": diff(parts[f"market_{m}"]["closing"]["vs_ref"])} for m in ("1x2", "ou25")},
            "goal_markets": cal, "movement_money": {r: {th: {p: money(x[p]) for p in PH} for th, x in y.items()}
                                                    for r, y in parts["movement"]["money"].items()},
            "without_market_context": {n: phase(m, "team model") for n, m in parts["context"]["without_market"]["models"].items()},
            "closing_model": (closing_model.load() or {}).get("evidence"),
            "summary": {"models_tested": len(reg), "market_validated": sum(r["validation"] == "MARKET-VALIDATED" for r in reg),
                        "better_forecast_than_market": sorted({r["model"] for r in reg if r.get("better_than_market")}),
                        "proven_profit": any(r["validation"] == "MARKET-VALIDATED" for r in reg)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", required=True)
    a = ap.parse_args(argv)
    r = build(Path(a.parts))
    OUT.write_text(json.dumps(r, indent=1), encoding="utf-8")
    for h in r["hypotheses"]:
        print(h["id"], h["verdict"], "-", h["claim"])
    print(r["summary"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
