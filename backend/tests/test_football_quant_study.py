"""Football quant study 0.5.0. All matches and players here are SIMULATED: the tests check the method (no look-ahead, no use
of the test season, both phases and money needed to pass the history, old seasons never enough for MARKET-VALIDATED), not any result. The last tests read the
published result file, which was computed from real matches."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.research.quant import context, publish, ratings, study
from test_residual_research import _sim

RAW = ("hg", "ag", "hst", "ast", "hs", "as", "hc", "ac")


@pytest.fixture(scope="module")
def raw():
    return _sim(n_teams=12, seasons=("2122", "2223", "2324"))


@pytest.fixture(scope="module")
def data(raw):
    return ratings.prepare(raw)


# ------------------------------------------------------------------------------------------------ ratings and features
def test_no_rating_or_form_value_uses_the_same_day_or_later(raw, data):
    cut = raw["date"].iloc[len(raw) // 2]
    alt = raw.copy()
    for c in RAW:
        alt.loc[alt["date"] >= cut, c] = 9.0
    other = ratings.prepare(alt)
    cols = [c for c in study.cols(study.TEAM) if c in data]
    upto = (data["date"] <= cut).to_numpy()
    assert len(cols) > 20 and upto.sum() > 100
    pd.testing.assert_frame_equal(data.loc[upto, cols], other.loc[upto, cols])
    assert not np.allclose(data.loc[~upto, "elo_basic"], other.loc[~upto, "elo_basic"])     # later rows do react


def test_elo_parts():
    assert [ratings.margin_multiplier(g) for g in (0, 1, -1, 2, 3)] == [1.0, 1.0, 1.0, 1.5, 1.75]
    assert abs(ratings.performance(1.3, 1.3) - 0.5) < 1e-3 and ratings.performance(2.5, 0.5) > 0.85
    e = ratings.Elo(30.0)
    before = e.diff("A", "B", "L")
    e.update("A", "B", "L", "2122", 1.0, 1.0)
    assert e.diff("A", "B", "L") > before and abs(e.r["A"] + e.r["B"] - 3000) < 1e-9        # points only change hands


def test_a_feature_name_clash_stops_the_study(data):
    """Two columns with one name once dropped 57% of the matches without an error."""
    bad = pd.concat([data, data[["elo_all" if "elo_all" in data else "elo_basic"]]], axis=1)
    with pytest.raises(ValueError, match="duplicate feature columns"):
        study.frame(bad, "1x2")


# ------------------------------------------------------------------------------------------------ walk-forward and verdicts
def test_the_test_season_never_reaches_the_fit(data):
    f, y, P, C = study.frame(data, "1x2")
    seas, X, off = f["season"].to_numpy(), f[study.cols(["elo_all"])].to_numpy(), np.log(P)
    fit, val, tr = study.split(seas, "2324")
    assert set(seas[fit]) == {"2122"} and set(seas[val]) == {"2223"} and set(seas[tr]) == {"2122", "2223"}
    a, _ = study.wf_logit(X, off, y, seas, ["2324"], True)
    y2 = y.copy()
    y2[seas == "2324"] = 0                                                # other results in the test season
    b, _ = study.wf_logit(X, off, y2, seas, ["2324"], True)
    np.testing.assert_array_equal(a, b)
    assert np.isnan(a[seas != "2324"]).all() and np.allclose(a[seas == "2324"].sum(1), 1)


def test_better_needs_both_phases(data):
    f, y, P, C = study.frame(data, "1x2")
    seas = f["season"].to_numpy()
    truth = np.eye(3)[y] * 0.3 + P * 0.7                                  # knows the result: better wherever it is used
    once = np.where((seas == "2223")[:, None], truth, P)
    r = study.compare({"market": P, "always": truth, "once": once}, {}, y, seas, f["date"], "market",
                      {"discovery": ["2223"], "confirmation": ["2324"]}, ["always", "once"])
    assert r["phases"]["discovery"]["better_after_holm"] == ["always", "once"] and r["proven"] == ["always"]


def test_simulated_bets_respect_threshold_and_price_error_limit(data):
    f, y, P, C = study.frame(data, "1x2")
    O = np.full(P.shape, np.nan)
    O[0, 0], O[1, 0], O[2, 0] = 1.05 / P[0, 0], 1.01 / P[1, 0], 1.40 / P[2, 0]     # 5% value, 1% value, a price error
    b = study.bets(P, O, y, C, f, np.ones(len(f), dtype=bool), 0.02)
    assert b["bets"] == 1


@pytest.mark.parametrize("ll,yield_low,expected", [(True, 0.01, True), (True, -0.01, False), (False, 0.01, False)])
def test_passing_the_history_needs_the_forecast_and_the_money_and_is_never_market_validated(ll, yield_low, expected):
    d = {"delta": -0.001, "ci95": [-0.002, -0.0001], "p_better": 0.001}
    m = {p: {"log_loss": 1.0, "brier": 0.6, "ece": 0.01, "vs_ref": d, "vs_market": d, "better_after_holm": ll} for p in publish.PH}
    cash = {"confirmation": {"clv_ci95": [0.01, 0.02], "yield_ci95": [yield_low, 0.1]}}
    empty = {"models": {}, "money": {}}
    parts = {"nomarket_1x2": empty, "nomarket_ou25": empty, "market_ou25": empty, "context": empty,
             "market_1x2": {"models": {"market+elo": m}, "money": {"market+elo": cash}},
             "movement": {"result": {"models": {}}, "money": {k: {"0.02": None} for k in ("predicted_closing",
                                                                                         "predicted_closing_books_only")}}}
    r = publish.registry(parts)
    assert [x["history_passed"] for x in r] == [expected] and r[0]["validation"] == "NOT MARKET-VALIDATED"


# ------------------------------------------------------------------------------------------------ squads, line-ups, schedule
def _club_tables(n=14):
    day = lambda k: pd.Timestamp("2024-08-01") + pd.Timedelta(days=7 * k)
    games = pd.DataFrame([{"game_id": k, "competition_id": "GB1", "season": 2024, "date": day(k), "home_club_id": 1, "away_club_id": 2,
                           "home_club_goals": 1, "away_club_goals": 0, "home_club_manager_name": "A" if k < 9 else "B",
                           "away_club_manager_name": "C"} for k in range(n)])
    lu = pd.DataFrame([{"game_id": k, "club_id": c, "player_id": c * 100 + j, "type": "starting_lineup" if j < 11 else "substitutes"}
                       for k in range(n) for c in (1, 2) for j in range(16)])
    val = pd.DataFrame([{"player_id": c * 100 + j, "date": pd.Timestamp("2024-07-01"), "market_value_in_eur": 1e6 * (j + 1)}
                        for c in (1, 2) for j in range(16)])
    return {"games": games, "lineups": lu, "valuations": val,
            "transfers": pd.DataFrame({"player_id": pd.Series(dtype=int), "transfer_date": pd.Series(dtype="datetime64[ns]"),
                                       "to_club_id": pd.Series(dtype=int)})}


def test_squad_context_uses_only_what_was_known_before_the_match_day():
    t = _club_tables()
    base = context.club_context(t).set_index(["game_id", "club"])
    k = 10
    late = {n: x.copy() for n, x in t.items()}
    late["lineups"].loc[(late["lineups"]["game_id"] >= k) & (late["lineups"]["club_id"] == 1), "type"] = "substitutes"
    late["valuations"] = pd.concat([t["valuations"], t["valuations"].assign(date=t["games"]["date"][k], market_value_in_eur=9e9)]
                                   ).sort_values("date")                    # published on the match day itself
    other = context.club_context(late).set_index(["game_id", "club"])
    before = [i for i in base.index if i[0] <= k]
    pd.testing.assert_frame_equal(base.loc[before, context.PRE], other.loc[before, context.PRE])
    assert np.isfinite(base.loc[(k, 1), "val"]) and base.loc[(k, 1), "rest_all"] == 7
    assert base.loc[(8, 1), "new_manager"] == 0 and base.loc[(10, 1), "new_manager"] == 1
    assert "lu" not in context.PRE                                          # the line-up is never mixed with pre-match knowledge


# ------------------------------------------------------------------------------------------------ the published result
def test_published_registry_is_complete_and_claims_nothing_unproven():
    d = json.loads((Path(publish.OUT)).read_text(encoding="utf-8"))
    assert [h["id"] for h in d["hypotheses"]] == [f"H{i}" for i in range(1, 10)] and all(h["evidence"] for h in d["hypotheses"])
    assert set(d["phases"]["discovery"]["seasons"]).isdisjoint(d["phases"]["confirmation"]["seasons"])
    for r in d["registry"]:
        assert r["status"] in ("ACTIVE", "CANDIDATE", "RETIRED") and r["validation"] in ("MARKET-VALIDATED", "NOT MARKET-VALIDATED")
        for ph in publish.PH:
            v = r["phases"][ph]
            assert v["log_loss"] and v["brier"] and v["ece"] is not None
            assert v["vs_market"] or v["reference"] == "market price"       # every model has a comparison with the market
            if not r["uses_market_price"]:
                assert v["vs_market"]["delta"] > 0                          # worse than the market, and the app says so
    s = d["summary"]
    assert s["models_tested"] == len(d["registry"]) and s["market_validated"] == 0 and s["proven_profit"] is False
    for r in d["registry"]:
        if r["model"] in s["better_forecast_than_market"]:
            assert all(r["phases"][p]["vs_ref"]["delta"] < 0 for p in publish.PH)
