"""Experiments A-E: planted signals are found, noise is not, and no feature sees the future."""
import numpy as np
import pandas as pd
import pytest

from app.research import residual_data as rd
from app.research import residual_lab as rl
from app.research.quant import experiments as X
from app.research.quant import lineup_features as L

SEASONS = ["1213", "1314", "1415", "1516", "1617", "1718", "1819", "1920", "2021", "2122", "2223", "2324", "2425", "2526", "2627"]


def market(n_per_season: int, strength: float, seed: int = 0):
    """Matches whose result depends on the price and, by `strength`, on a feature that the price does not contain."""
    rng = np.random.default_rng(seed)
    n = n_per_season * len(SEASONS)
    seas = np.repeat(SEASONS, n_per_season)
    off = np.log(rng.dirichlet([6, 3.5, 4], n))
    f = rng.normal(size=n)
    P = rl._soft(off + np.stack([strength * f, np.zeros(n), -strength * f], 1))
    y = (rng.random((n, 1)) > P.cumsum(1)[:, :2]).sum(1)
    days = pd.Timestamp("2012-08-01") + pd.to_timedelta(np.repeat(np.arange(len(SEASONS)) * 365, n_per_season)
                                                        + np.tile(np.arange(n_per_season) * 280 // n_per_season, len(SEASONS)), unit="D")
    return pd.DataFrame({"season": seas, "date": days, "hg": 1.0}), np.exp(off), f[:, None], y


def test_planted_signal_is_a_candidate_and_noise_is_not():
    d, P, f, y = market(1500, 0.12)
    rows = [{"market": "1x2", **X.run("real", f, P, y, d, X.PHASES)},
            {"market": "1x2", **X.run("noise", X.shuffled(f, d, 3), P, y, d, X.PHASES)}]
    s = X.judge(rows, ["discovery", "confirmation"])
    assert s["candidates"] == ["real (1x2)"] and s["tests"] == {"discovery": 2, "confirmation": 2}
    assert rows[1]["verdict"] == "not proven"
    assert rows[0]["phases"]["confirmation"]["delta"] < 0 and rows[0]["phases"]["confirmation"]["direction"][1] < 0


def test_noise_looks_useful_only_on_its_own_data():
    d, P, f, y = market(1200, 0.0)
    r = X.run("noise", np.hstack([f, X.shuffled(f, d, 1), X.shuffled(f, d, 2)]), P, y, d, X.PHASES)
    assert r["training_illusion"]["own_data"] < 0 < r["training_illusion"]["next_phase"]


def test_one_phase_is_never_enough_and_controls_do_not_count():
    a = {"n": 5000, "p": 0.0001}
    rows = [{"feature": "a", "market": "1x2", "phases": {"discovery": {"n": 0}, "confirmation": dict(a)}},
            {"feature": "b", "market": "1x2", "phases": {"discovery": dict(a), "confirmation": {"n": 5000, "p": 0.4}}},
            {"feature": "c", "market": "1x2", "control": "positive", "phases": {"discovery": dict(a), "confirmation": dict(a)}}]
    s = X.judge(rows, ["discovery", "confirmation"])
    assert s["candidates"] == [] and [r.get("verdict") for r in rows] == ["one phase only", "not proven", None]
    assert s["tests"] == {"discovery": 1, "confirmation": 2}


def test_a_season_is_predicted_only_from_earlier_seasons():
    d, P, f, y = market(300, 0.3)
    seas, off = d["season"].to_numpy(), np.log(P)
    a, _ = X.walk_forward(f, off, y, seas, ["1920"])
    later = seas > "1920"
    y2, f2 = y.copy(), f.copy()
    y2[later], f2[later] = 0, 99.0
    y2[seas == "1920"] = 2
    b, _ = X.walk_forward(f2, off, y2, seas, ["1920"])
    m = seas == "1920"
    assert np.allclose(a[m], b[m]) and np.isnan(a[~m]).all()


def test_tilt_has_no_intercept_and_matches_the_reference_optimiser():
    d, P, f, y = market(300, 0.2)
    y0 = np.zeros_like(y)                                    # every match won by the home side: only an intercept could follow
    assert np.abs(X.Tilt(1.0).fit(np.random.default_rng(1).normal(size=f.shape), np.log(P), y0).predict(np.zeros_like(f), np.log(P)) - P).max() < 0.2
    t = X.Tilt(5.0).fit(f, np.log(P), y)
    from scipy.optimize import minimize
    z = (f - t.mu) / t.sd
    obj = lambda b: rl.ll_rows(rl._soft(np.log(P) + z @ np.array([[0, b[0], b[1]]])), y).sum() + 2.5 * (b @ b)
    assert np.allclose(minimize(obj, [0, 0], tol=1e-10).x, t.b[0], atol=1e-3)


def test_detectable_difference_agrees_with_simulation():
    n, rng, D = 4000, np.random.default_rng(4), X.detectable(4000, 0.05)
    b = np.sqrt(8 * D)                                       # two outcomes at 50%: an improvement of b*b/8 per match
    x = rng.choice([-1.0, 1.0], (3000, n))
    p = 1 / (1 + np.exp(-b * x))
    d = np.where(rng.random(p.shape) < p, np.log(2 * p), np.log(2 * (1 - p)))
    z = d.mean(1) / (d.std(1) / np.sqrt(n))
    assert (z > 1.645).mean() == pytest.approx(0.8, abs=0.05)
    assert X.detectable(0, 0.05) is None


def table(seed=0) -> pd.DataFrame:
    rng, rows = np.random.default_rng(seed), []
    for y, s in enumerate(["1213", "1314", "1415"]):
        upper, lower = [f"U{i}" for i in range(8)], [f"L{i}" for i in range(8)]
        if y >= 1:
            upper[0], lower[0] = "L0", "U0"
        for lg, teams in (("E0", upper), ("E1", lower)):
            day = pd.Timestamp(f"{2012 + y}-08-01")
            for r in range(24):
                t = list(rng.permutation(teams))
                for h, a in zip(t[::2], t[1::2]):
                    hs, as_ = rng.integers(5, 20, 2)
                    rows.append({"league": lg, "season": s, "date": day + pd.Timedelta(days=7 * r), "home": h, "away": a, "hs": hs, "as": as_,
                                 "hst": hs // 3, "ast": as_ // 3, "hc": 5, "ac": 4, "hg": rng.poisson(1.5), "ag": rng.poisson(1.2)})
    d = pd.DataFrame(rows).astype({c: float for c in ("hs", "as", "hst", "ast", "hc", "ac", "hg", "ag")})
    from app.research.quant import ratings
    d = ratings.prepare(d.sort_values(["date", "league", "home"]).reset_index(drop=True), coef=(0.3, 0.02))
    for c in ("new_manager",):
        d[f"{c}_h"] = d[f"{c}_a"] = 0.0
    return d


def test_features_a_and_b_do_not_see_the_day_of_the_match():
    d = table()
    day = sorted(d["date"].unique())[50]
    from app.research.quant import ratings
    raw = d[["league", "season", "date", "home", "away", "hs", "as", "hst", "ast", "hc", "ac", "hg", "ag"]].copy()
    raw.loc[raw["date"] >= day, ["hg", "ag", "hst", "ast"]] = [7.0, 0.0, 9.0, 0.0]
    e = ratings.prepare(raw, coef=(0.3, 0.02))
    e["new_manager_h"] = e["new_manager_a"] = 0.0
    m = (d["date"] <= day).to_numpy()
    for fn in (X.features_a, X.features_b):
        a, b = fn(d), fn(e)
        for n in a:
            assert np.allclose(a[n][m], b[n][m], equal_nan=True), n
            assert np.isfinite(a[n]).any(), n
    p = X.rating_parts(d)
    ha = d["goals_sup"] - ((p["att_h"] + p["dfn_a"]) - (p["att_a"] + p["dfn_h"]))
    assert ha.groupby([d["league"], d["date"]]).std().max() < 1e-9           # what is left is the home advantage of the league


def test_transitions():
    d = table()
    t = X.transitions(d)
    s = d["season"] == "1314"
    up, down = d["home"].eq("L0") & s & d["league"].eq("E0"), d["home"].eq("U0") & s & d["league"].eq("E1")
    early = d["played_h"] < 10
    assert t.loc[up & early, "promo_h"].eq(1).all() and t.loc[down & early, "releg_h"].eq(1).all()
    assert t.loc[~early, ["promo_h", "releg_h"]].eq(0).all().all() and t[d["season"] == "1213"].sum().sum() == 0
    assert t.loc[s & ~up & ~down, ["promo_h", "releg_h"]].eq(0).all().all()


def test_shuffled_keeps_the_values_of_a_season():
    d, _, f, _ = market(50, 0)
    f[3] = np.nan
    g = X.shuffled(f, d, 1)
    assert np.isnan(g[3]) and not np.allclose(g[4:50], f[4:50])
    assert np.allclose(np.sort(g[4:50, 0]), np.sort(np.r_[f[:3, 0], f[4:50, 0]])[np.isin(np.sort(np.r_[f[:3, 0], f[4:50, 0]]), g[4:50, 0])])


# ------------------------------------------------------------------------------------------------ line-ups
def club_data(n=16):
    """One league match a week between club 1 and club 2; players 100-117 and 200-217, 0 is the goalkeeper."""
    games = pd.DataFrame({"game_id": range(n), "competition_id": "GB1", "season": 2020, "date": pd.date_range("2020-08-01", periods=n, freq="7D"),
                          "home_club_id": 1, "away_club_id": 2, "home_club_goals": 1, "away_club_goals": 0})
    lu = pd.DataFrame([(g, c * 100 + p, c, "starting_lineup" if p < 11 else "substitutes") for g in range(n) for c in (1, 2) for p in range(18)],
                      columns=["game_id", "player_id", "club_id", "type"])
    val = pd.DataFrame([(c * 100 + p, pd.Timestamp("2020-01-01"), 1e6 * (1 + p)) for c in (1, 2) for p in range(18)],
                       columns=["player_id", "date", "market_value_in_eur"])
    tr = pd.DataFrame({"player_id": pd.Series(dtype=int), "transfer_date": pd.Series(dtype="datetime64[ns]"), "to_club_id": pd.Series(dtype=int)})
    acts = pd.DataFrame([(g, c * 100 + 10, c, False, 1) for g in range(n) for c in (1, 2)], columns=["game_id", "player_id", "player_club_id", "off", "ga"])
    return {"games": games, "lineups": lu, "valuations": val, "transfers": tr}, (acts, {(g, c * 100 + p) for g in range(n) for c in (1, 2) for p in (0, 11)})


def swap(lu, g, out, into):
    m = lu["game_id"].eq(g)
    lu.loc[m & lu["player_id"].eq(out), "type"], lu.loc[m & lu["player_id"].eq(into), "type"] = "substitutes", "starting_lineup"


def test_line_up_features():
    t, (acts, keepers) = club_data()
    swap(t["lineups"], 12, 100, 111)                     # the reserve goalkeeper starts match 12
    swap(t["lineups"], 13, 110, 112)                     # the only scorer is on the bench in match 13
    acts = pd.concat([acts, pd.DataFrame([(9, 105, 1, True, 0)], columns=acts.columns)])
    r = L.club_rows(t, (acts, keepers)).set_index(["club", "game_id"]).loc[1]
    assert r["gk_out"].dropna()[lambda s: s > 0].index.tolist() == [12]
    assert r["attack_out"].dropna()[lambda s: s > 0].index.tolist() == [13] and r.loc[13, "attack_out"] == 1
    assert r["suspended"].dropna()[lambda s: s > 0].index.tolist() == [10]        # the match after the sending-off, not the match itself
    assert r.loc[12, "rotation"] == pytest.approx(1 / 11) and r.loc[4].isna().all()


def test_features_known_before_the_match_ignore_the_match_itself():
    t, people = club_data()
    a = L.club_rows(t, people).set_index(["club", "game_id"])
    lu = t["lineups"]
    drop = lu["game_id"].ge(12) & lu["player_id"].isin([102, 103, 110])
    t["lineups"] = lu[~drop]
    for x in (102, 103, 110):
        t["lineups"] = pd.concat([t["lineups"], pd.DataFrame([(g, x + 500, 1, "starting_lineup") for g in range(12, 16)], columns=lu.columns)])
    people[0].loc[people[0]["game_id"] >= 12, "off"] = True
    b = L.club_rows(t, people).set_index(["club", "game_id"])
    upto = a.index.get_level_values(1) <= 12
    pd.testing.assert_frame_equal(a.loc[upto, L.PRE], b.loc[upto, L.PRE])
    assert not a.loc[(1, 13), L.PRE].equals(b.loc[(1, 13), L.PRE])
    assert b.loc[(1, 12), "attack_out"] == 1 and a.loc[(1, 12), "attack_out"] == 0


# ------------------------------------------------------------------------------------------------ published result
def test_published_result_matches_the_document_and_claims_nothing():
    import json
    from pathlib import Path

    from app.research.quant import experiments_doc as D
    res = json.loads(D.PUBLISHED.read_text(encoding="utf-8"))
    text = (Path(__file__).resolve().parents[2] / "QUANT_RESEARCH_A_E.md").read_text(encoding="utf-8")
    assert D.tables(res).strip() in text                       # the tables in the document are the stored numbers
    assert "GREŠKA" not in text
    for p, x in res["parts"].items():
        again = [json.loads(json.dumps(r)) for r in x["rows"]]
        assert X.judge(again, ["discovery", "confirmation"])["candidates"] == x["candidates"] == []
        assert [r.get("verdict") for r in again] == [r.get("verdict") for r in x["rows"]]
        assert any(r.get("control") == "negative" for r in x["rows"])
