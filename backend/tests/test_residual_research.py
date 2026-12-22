"""Market-residual research (Elite Quant Engine, phases 2 and 3). All matches here are SIMULATED: they test the
method (no look-ahead, "no adjustment" returns the market, corrections for many tests), not any result."""
import math

import numpy as np
import pandas as pd
import pytest

from app.research import residual_data as rd
from app.research import residual_lab as rl


def _sim(n_teams=20, seasons=("2122", "2223", "2324", "2425"), seed=1, edge_book=None):
    """Double round robin per season with latent strengths; prices are the true probabilities plus margin/noise."""
    rng = np.random.default_rng(seed)
    st = rng.normal(0, 0.35, n_teams)
    rows = []
    for s in seasons:
        y0 = 2000 + int(s[:2])
        day0 = pd.Timestamp(f"{y0}-08-01")
        fx = [(h, a) for h in range(n_teams) for a in range(n_teams) if h != a]
        rng.shuffle(fx)
        for i, (h, a) in enumerate(fx):
            lh, la = math.exp(0.3 + st[h] - st[a]), math.exp(0.05 + st[a] - st[h])
            hg, ag = rng.poisson(lh), rng.poisson(la)
            ph = np.exp(-lh) * lh ** np.arange(11) / np.array([math.factorial(k) for k in range(11)])
            pa = np.exp(-la) * la ** np.arange(11) / np.array([math.factorial(k) for k in range(11)])
            M = np.outer(ph, pa)
            p = np.array([np.tril(M, -1).sum(), np.trace(M), np.triu(M, 1).sum()])
            p /= p.sum()
            over = 1 - sum(M[x, y] for x in range(3) for y in range(3) if x + y < 3)
            r = {"league": "E0", "season": s, "date": day0 + pd.Timedelta(days=i // 5), "home": f"T{h}", "away": f"T{a}",
                 "hg": float(hg), "ag": float(ag), "hst": float(hg + rng.poisson(3)), "ast": float(ag + rng.poisson(3)),
                 "hc": float(rng.poisson(5)), "ac": float(rng.poisson(5)), "hxg": np.nan, "axg": np.nan}
            r["hs"], r["as"] = r["hst"] + rng.poisson(6), r["ast"] + rng.poisson(6)
            for b in [*rd.BOOKS, *rd.SHARP, *rd.AGG]:
                for pre in ("o", "c"):
                    q = p * np.exp(rng.normal(0, 0.01, 3))
                    for k, sel in enumerate(("1", "x", "2")):
                        r[f"{pre}_{b}_{sel}"] = 1 / (q[k] * 1.05)
            for b in rd.OU_STEMS:
                for pre in ("o", "c"):
                    r[f"{pre}_{b}_o"], r[f"{pre}_{b}_u"] = 1 / (over * 1.05), 1 / ((1 - over) * 1.05)
            rows.append(r)
    d = pd.DataFrame(rows).sort_values(["date", "league", "home"]).reset_index(drop=True)
    if edge_book:                      # this bookmaker pays 8% above the fair price on every home win
        d[f"o_{edge_book}_1"] = d["o_avg_1"] * 1.05 * 1.08
    return d


@pytest.fixture(scope="module")
def sim():
    return rd.add_features(_sim())


def test_power_devig_matches_production_and_needs_a_complete_market():
    from app.value_detection.fair import fair_prices
    o = np.array([[2.1, 3.4, 3.6], [1.3, 5.5, 11.0], [2.0, np.nan, 3.0]])
    P = rd.devig(o)
    assert np.allclose(P[:2].sum(1), 1) and np.isnan(P[2]).all()
    prod = fair_prices({("1X2", None): {"1": 2.1, "X": 3.4, "2": 3.6}}, "power")
    assert abs(prod[("1X2", "1", None)].prob - P[0, 0]) < 1e-6


def test_features_never_use_the_same_day_or_later(sim):
    """Changing every result from a date on must not change any feature of matches up to and including that date."""
    raw = _sim()
    cut = raw["date"].iloc[len(raw) // 2]
    alt = raw.copy()
    late = alt["date"] >= cut
    for c in ("hg", "ag", "hst", "ast", "hs", "as", "hc", "ac"):
        alt.loc[late, c] = 9.0
    f2 = rd.add_features(alt)
    cols = [c for g in rd.FEATURE_GROUPS.values() for c in g]
    upto = sim["date"] <= cut
    assert np.allclose(sim.loc[upto, cols].to_numpy(), f2.loc[upto, cols].to_numpy(), equal_nan=True)
    after = sim["date"] > cut
    assert not np.allclose(sim.loc[after, cols].to_numpy(), f2.loc[after, cols].to_numpy(), equal_nan=True)


def test_pseudo_xg_coefficients_come_from_the_warm_up_season_only(sim):
    raw = _sim()
    alt = raw.copy()
    alt.loc[alt["season"] != rd.WARMUP_SEASON, ["hg", "ag"]] = 7.0
    assert rd.pseudo_xg_coef(raw) == rd.pseudo_xg_coef(alt)


def test_infinite_ridge_returns_the_market_exactly():
    rng = np.random.default_rng(0)
    P = rng.dirichlet([3, 2, 2], 400)
    y = np.array([rng.choice(3, p=p) for p in P])
    X = rng.normal(size=(400, 4))
    m = rl.ResidualLogit(math.inf).fit(X, np.log(P), y)
    assert np.allclose(m.predict(X, np.log(P)), P)
    # a finite penalty shrinks towards the market
    w, s = rl.ResidualLogit(1e6).fit(X, np.log(P), y), rl.ResidualLogit(1.0).fit(X, np.log(P), y)
    assert np.abs(w.predict(X, np.log(P)) - P).max() < np.abs(s.predict(X, np.log(P)) - P).max()


def test_walk_forward_never_fits_on_the_test_season(monkeypatch, sim):
    monkeypatch.setattr(rl, "available_boosters", lambda: ([], ["xgb", "lgbm", "catboost"]))
    monkeypatch.setattr(rl, "TEST_SEASONS", ["2324", "2425"])
    d, y, P, C = rl.market_frame(sim, "1x2")
    full, info = rl.walk_forward(d, y, P, "1x2", log=lambda *_: None)
    # flipping the results of the last season must leave every prediction for both test seasons unchanged
    y2 = y.copy()
    last = (d["season"] == "2425").to_numpy()
    y2[last] = 2 - y2[last]
    alt, _ = rl.walk_forward(d, y2, P, "1x2", log=lambda *_: None)
    te = d["season"].isin(["2324", "2425"]).to_numpy()
    for n in full:
        assert np.allclose(full[n][te], alt[n][te]), n
    rep = rl.evaluate(d, y, P, C, full, info)
    assert rep["models"]["market"]["log_loss"] < rep["models"]["elo_logit"]["log_loss"]   # market = truth here
    assert rep["any_model_beats_market"] is False
    assert set(rep["models"]["nested_choice"]["choice_by_season"]) == {"2324", "2425"}
    assert rep["models"]["nested_choice"]["choice_by_season"]["2324"] == "market"         # nothing earlier to judge on


def test_soft_book_study_finds_a_planted_price_error_and_nothing_else():
    d = rd.add_features(_sim(edge_book="b365"))
    rep = rl.soft_book_study(d)
    b = rep["by_book"]["b365"]["thresholds"]["0.02"]
    assert b["bets"] > 500 and b["clv"] > 0.04
    assert rep["by_book"]["bwin"]["thresholds"]["0.02"]["bets"] == 0      # 5% margin, 1% noise: no value anywhere
    assert all(k.startswith("b365|") for k in rep["holm"]["significant"])


def test_bet_table_is_honest_about_small_or_lossless_samples():
    r = pd.DataFrame({"odds": [2.0, 3.0], "won": [True, True], "p": [.5, .4], "clv": [0.0, 0.1], "wk": ["a", "b"]})
    t = rl.bet_table(r)
    assert t["profit_factor"] is None and "yield_ci95" not in t
    assert rl.bet_table(r.iloc[:0]) == {"bets": 0}


def test_loader_keeps_prices_and_results_of_a_row_together(tmp_path):
    from app.data_collection.sports_data.football_data_uk import FootballDataUK
    src = FootballDataUK.__new__(FootballDataUK)
    src.dir = tmp_path
    (tmp_path / "E0_2425.csv").write_text(
        "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HS,AS,HST,AST,HC,AC,B365H,B365D,B365A,AvgH,AvgD,AvgA,AvgCH,AvgCD,AvgCA\n"
        "E0,17/08/2024,15:00,B,C,1,0,H,9,8,3,2,5,4,2.1,3.3,3.5,2.0,3.2,3.4,1.9,3.3,3.6\n"
        ",,,,,,,,,,,,,,,,,,,,,,\n"
        "E0,16/08/2024,20:00,A,D,0,2,A,7,9,2,5,3,6,3.1,3.2,2.3,3.0,3.1,2.2,3.2,3.2,2.1\n")
    d = rd.load_wide(src=src)
    assert list(d["home"]) == ["A", "B"]
    a = d.iloc[0]
    assert (a["o_b365_1"], a["c_avg_2"], a["hg"], a["ag"]) == (3.1, 2.1, 0, 2)
    assert len(rd.dataset_fingerprint(d)) == 64
