"""Ticket Intelligence 2.0 (0.5.2): the dependence between matches on different days, no assumed independence, two independent
calculations of the joint probability, the limits for any dependence and the evidence score.
All matches, prices and probabilities are SIMULATED: the tests prove the rules, not an edge."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from app.probability_engine.monte_carlo import bankroll_paths, ticket_win_probability
from app.research import correlation_study as C
from app.ticket_builder import quality
from app.ticket_builder.builder import (PROFILES, RESEARCH, _corr_matrix, build_research_tickets, build_tickets, evaluate_combo, pair_dependence,
                                        probability_bounds)
from test_phase3_research import _correlated_matches
from test_phase4_value_tickets import S, cand, study, tickets
from test_ticket_intelligence import unproven, with_market

NEAR, FAR = "2026-12-25T15:00:00+00:00", "2027-01-08T15:00:00+00:00"          # 4 and 18 days after the first match


# --------------------------------------------------------------------------------------------- the study
def test_sums_over_different_days_equal_the_direct_calculation():
    r = C.residuals(_correlated_matches(0.0, n_days=30, leagues=3, per_league=4))
    day = pd.to_datetime(r["date"]).to_numpy()
    gap = (day[None, :] - day[:, None]).astype("timedelta64[D]").astype(int)
    near = (gap >= 1) & (gap <= C.NEAR_DAYS)
    lg = r["league"].to_numpy()
    same = lg[None, :] == lg[:, None]
    shared = np.zeros_like(near)
    for a in ("home", "away"):
        for b in ("home", "away"):
            shared |= r[a].to_numpy()[:, None] == r[b].to_numpy()[None, :]
    a, b = C._near_days(r, True), C._shared_team(r)
    h, o = r["z_H"].to_numpy(), r["z_O25"].to_numpy()
    for mask, got in ((near & same & ~shared, C._minus(a, b)), (near & ~same, C._minus(C._near_days(r, False), a)), (near & same & shared, b)):
        assert mask.sum() > 50 and got["pairs"].sum() == 2 * mask.sum()
        assert got["H|O25"].sum() == pytest.approx(((np.outer(h, o) + np.outer(o, h)) * mask).sum())
        assert got["H|H"].sum() == pytest.approx(2 * (np.outer(h, h) * mask).sum())


def test_a_dependence_that_lasts_for_weeks_is_found_between_different_days():
    d = _correlated_matches(0.0, n_days=420, leagues=2, per_league=6)
    rng = np.random.default_rng(3)
    block = (d["date"] - d["date"].min()).dt.days // 28                       # one hidden factor per league and four weeks
    first = (d["league"] == sorted(d["league"].unique())[0]).to_numpy()       # patterns of the two leagues cancel out: ++--, +--+
    up = np.where(first, block % 4 < 2, (block + 1) % 4 < 2)
    flip = rng.random(len(d)) < 0.35
    d.loc[flip & up, ["hg", "ag"]] = [2, 0]                                   # more home wins in one period, fewer in the other
    d.loc[flip & ~up, ["hg", "ag"]] = [0, 2]
    res = C.run(d, log=lambda *_: None)
    same, cross = (res["relations"][k]["H|H"] for k in ("same_league_near_days", "cross_league_near_days"))
    assert same["ci95"][0] > 0.005 and cross["ci95"][0] <= 0.01 and same["phi"] > 3 * abs(cross["phi"])
    assert "measurably related" in res["headline"]
    assert set(res["relations"]) == set(C.RELATIONS) and "shared_team_near_days" in res["information_only"]


# --------------------------------------------------------------------------------------------- no assumed independence
def test_nothing_is_combined_without_a_measurement_in_any_mode():
    pool = [cand(1, "E0"), cand(2, "SP1"), cand(3, "I1", start=NEAR), cand(4, "E0", start=NEAR)]
    assert not [t for t in tickets(build_tickets(pool, S)) if len(t.legs) > 1]
    a, b = with_market(unproven(1), 0.50), with_market(unproven(2, league="SP1", hours=50), 0.50)
    assert all(len(t.legs) == 1 for t in build_research_tickets([a, b], S, None)["tickets"]["research"])
    assert any(len(t.legs) == 2 for t in build_research_tickets([a, b], S, study())["tickets"]["research"])


def test_unmeasured_kinds_and_distant_matches_are_refused_even_with_a_study():
    a = cand(1)
    far = pair_dependence(a, cand(2, "SP1", start=FAR), study())
    assert not far["ok"] and far["relation"] == "far_apart" and "More than 7 days" in far["note"]
    for market, sel, line in (("OU", "O", 3.5), ("BTTS", "Y", None)):
        d = pair_dependence(a, replace(cand(3, "SP1"), market=market, selection=sel, line=line), study())
        assert not d["ok"] and d["basis"] == "unmeasured" and "not in the study" in d["note"]
    assert pair_dependence(a, replace(cand(4, "SP1"), market="DC", selection="1X"), study())["ok"]            # exact opposite of a measured one


def test_a_dependence_can_only_lower_the_ticket_and_the_range_shows_both_ends():
    a, b = cand(1), cand(2, "SP1", start=NEAR)
    t = next(t for t in tickets(build_tickets([a, b], S, correlation=study(-0.01, 0.03)), 2))
    lo, hi = t.analysis["dependence_range"]
    naive = t.analysis["product_if_independent"]
    assert lo == pytest.approx(t.est_prob, abs=2e-4) and lo < naive < hi                   # the lower end is used, the upper only shown
    s = math.sqrt(0.62 * 0.38) ** 2
    assert lo == pytest.approx(0.62 ** 2 - 0.01 * s, abs=2e-4) and hi == pytest.approx(0.62 ** 2 + 0.03 * s, abs=2e-4)


def test_limits_hold_for_every_dependence():
    for probs in ([0.62, 0.55], [0.7, 0.8, 0.9], [0.3, 0.3]):
        lo, hi = probability_bounds(probs)
        for rho in (-0.45, 0.0, 0.5, 0.95):
            k = len(probs)
            p = ticket_win_probability(probs, np.full((k, k), rho) + (1 - rho) * np.eye(k))["p_all"]
            assert lo - 1e-6 <= p <= hi + 1e-6


# --------------------------------------------------------------------------------------------- two calculations, the simulation
def test_integration_and_simulation_agree_on_a_ticket():
    legs = [cand(1), cand(2, "SP1"), cand(3, "I1", start=NEAR)]
    dep = {frozenset((a.event_id, b.event_id)): pair_dependence(a, b, study(-0.04, 0.0)) for i, a in enumerate(legs) for b in legs[i + 1:]}
    corr, deps = _corr_matrix(legs, dep), list(dep.values())
    x = quality.analyse(legs, evaluate_combo(legs, corr), deps, corr, 0.01, False)
    assert x["method"] == "gaussian-copula-genz" and x["simulation_check"]["agrees"] and x["correlation_effect"] < 0
    wrong = quality.analyse(legs, {**evaluate_combo(legs, corr), "p": 0.30}, deps, corr, 0.01, False)
    assert not wrong["simulation_check"]["agrees"]                                         # a wrong number would be noticed


def test_losses_that_come_together_make_a_bad_series_worse():
    bets = [(0.02, 2.0, 0.5)] * 100
    free, tied = bankroll_paths(bets, 1.0, 6000, 3), bankroll_paths(bets, 1.0, 6000, 3, block=10, rho=0.3)
    assert tied["max_drawdown_p95"] > free["max_drawdown_p95"] * 1.2 and tied["final_p5"] < free["final_p5"]
    assert tied["expected_final"] == pytest.approx(free["expected_final"], abs=0.03)       # only the spread changes, not the average
    s = quality.simulate([0.5], [2.0])["series"]
    assert s["stress"]["max_drawdown_p95"] > s["max_drawdown_p95"] and "not measured" in s["note"]


# --------------------------------------------------------------------------------------------- evidence score
def legs_with(price="VERIFIED", **market):
    m = {"reference_prob": 0.60, "ev_vs_reference": 0.14, "reference_books": 5, "reference_fair_odds": 1.67, "reference_age_hours": 1.0,
         "model_minus_reference": 0.02, **market}
    return [replace(cand(i, lg), validation_status="validated", details={"evidence_n": 5000, "market": m, "price": {"status": price}})
            for i, lg in ((1, "E0"), (2, "SP1"))]


def score(legs, deps=None, paper=True):
    e = evaluate_combo(legs)
    return quality.quality_score(legs, e, deps or [{"basis": "measured", "note": "m"}], paper)


def part(q, key):
    return next(x["score"] for x in q["components"] if x["key"] == key)


def test_the_score_has_the_seven_required_parts():
    assert set(quality.TITLES.values()) == {"Model validation", "Data reliability", "Market disagreement", "Conservative EV", "Correlation risk",
                                            "Sample size", "Strategy validation"}


def test_a_price_that_is_not_current_or_not_real_has_no_reliability():
    assert part(score(legs_with()), "data") == 90 and part(score(legs_with("MANUAL")), "data") == 75
    for st in ("STALE", "SIMULATED", "UNVERIFIED"):
        q = score(legs_with(st))
        assert part(q, "data") == 0 and q["verdict"].startswith("EVIDENCE INCOMPLETE") and "data reliability" in q["verdict"]


def test_market_disagreement_needs_a_fresh_consensus_that_sees_value():
    assert part(score(legs_with()), "disagreement") == 80                                  # 2 points from the consensus
    assert part(score(legs_with(model_minus_reference=0.12)), "disagreement") == 0
    for bad in ({"reference_prob": None}, {"reference_age_hours": None}, {"reference_age_hours": 30.0}, {"ev_vs_reference": -0.01}):
        assert part(score(legs_with(**bad)), "disagreement") == 0


def test_unmeasured_dependence_is_never_shown_as_low():
    legs = legs_with()
    q = score(legs, [{"basis": "unmeasured", "note": "x"}])
    assert part(q, "correlation") == 0
    e = evaluate_combo(legs)
    assert quality.correlation_risk(legs, e, [{"basis": "unmeasured"}]) == quality.correlation_risk(legs, e, []) == "not measured"
    assert quality.correlation_risk(legs, e, [{"basis": "measured"}]) == "low"
    assert quality.correlation_risk(legs, {**e, "p": e["p"] * 0.96}, [{"basis": "measured"}]) == "medium"
    assert quality.correlation_risk(legs, {**e, "p": e["p"] * 0.90}, [{"basis": "measured"}]) == "high"


def test_a_leg_carries_every_required_number_and_the_old_limits_are_unchanged():
    a, b = legs_with()
    t = tickets(build_tickets([a, b], S, correlation=study()), 2)[0]
    for leg in t.legs:
        assert {"model_prob", "fair_odds", "odds", "ev", "ev_conservative", "data_quality", "prob_interval", "odds_movement_pct", "for", "against"} <= set(leg)
        assert leg["price"]["status"] == "VERIFIED" and leg["reference"]["prob"] == 0.60 and leg["reference"]["fresh"]
    assert t.analysis["quality"]["verdict"] and t.dependence[0]["phi_ci95"] == [-0.01, 0.01]
    p = {k: (v.max_legs, v.min_leg_prob, v.min_ticket_prob, v.max_total_odds, v.min_pessimistic_ev, v.min_confidence, v.min_data_quality)
         for k, v in {**PROFILES, **RESEARCH}.items()}
    assert p == {"conservative": (2, 0.55, 0.40, 3.5, 0.0, 65, 70), "balanced": (3, 0.42, 0.18, 8.0, 0.0, 58, 62), "research": (3, 0.42, 0.18, 8.0, -1.0, 58, 62)}
