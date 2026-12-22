"""Tennis feature study: no information from the future, no information about who won, honest conclusions. SIMULATED data."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.research import lab, tennis_features as tf


def _data(n_days=2300, players=40, seed=3) -> pd.DataFrame:
    """Simulated results: the serve strength is visible only in the serve statistics of earlier matches."""
    rng = np.random.default_rng(seed)
    skill, rows = rng.normal(0, 1, players), []
    for i in range(n_days):
        order = rng.permutation(players)[:8]
        for k in range(4):
            a, b = order[2 * k], order[2 * k + 1]
            if rng.random() > 1 / (1 + np.exp(-(skill[a] - skill[b]))):
                a, b = b, a
            wp, lp = 0.62 + 0.03 * skill[a] - 0.02 * skill[b], 0.62 + 0.03 * skill[b] - 0.02 * skill[a]
            w, lo = rng.binomial(80, np.clip(wp, .3, .9)), rng.binomial(80, np.clip(lp, .3, .9))
            rows.append({"date": pd.Timestamp("2015-01-01") + pd.Timedelta(days=2 * i), "tour": "atp", "surface": ["Hard", "Clay"][i % 2],
                         "best_of": 3, "winner": f"P{a}", "loser": f"P{b}", "wrank": 50.0, "lrank": 50.0, "comment": "Completed",
                         "score": "6-4 6-4", "match_num": k, "w_svpt": 80, "l_svpt": 80, "w_1stWon": w, "w_2ndWon": 0, "l_1stWon": lo,
                         "l_2ndWon": 0, "w_bpFaced": 5, "w_bpSaved": 3, "l_bpFaced": 6, "l_bpSaved": 3})
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def data():
    return _data()


COLS = ["logit", *tf.ALL]


def test_features_do_not_change_when_the_future_changes(data):
    cut = data["date"].iloc[len(data) // 2]
    other = data.copy()
    m = other["date"] >= cut                      # every result and statistic from the cut on is different
    other.loc[m, ["winner", "loser"]] = other.loc[m, ["loser", "winner"]].to_numpy()
    other.loc[m, ["w_1stWon", "l_1stWon"]] = 10
    a, b = tf.build(data), tf.build(other)
    pa, pb = a[a["date"] < cut], b[b["date"] < cut]
    assert len(pa) > 500
    pd.testing.assert_frame_equal(pa[COLS], pb[COLS])
    # on the cut day itself the ratings are still the old ones: swapping the winner only flips the sign
    da, db = a[a["date"] == cut], b[b["date"] == cut]
    assert len(da) and np.allclose(da[COLS].to_numpy(), -db[COLS].to_numpy())


def test_the_fit_is_the_same_whoever_is_listed_first():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(400, 3)) + [0.4, 0, -0.2]
    w = tf._fit(X, 5.0)
    q = tf._sig(-X @ w)                           # gradient at the optimum, on the standardised scale
    sd = X.std(axis=0)
    assert np.allclose((X / sd).T @ q - 5.0 * w * sd, 0, atol=1e-6)
    assert np.allclose(tf._sig(X @ w) + tf._sig(-X @ w), 1)


def test_study_reports_every_variant_and_never_claims_a_market_edge(data):
    r = tf.run(data, log=lambda *_: None)
    assert set(r["models"]) >= {"surface_elo", "elo_recalibrated", "elo+all", "ranking_only", *(f"elo+{g}" for g in tf.GROUPS)}
    assert r["holm_tests"] == len(r["models"]) - 1 and r["market_comparison"] is None
    assert r["models"]["ranking_only"]["accuracy_top_pick"] == pytest.approx(0.5)      # equal ranks carry nothing
    assert r["models"]["ranking_only"]["better_after_holm"] is False
    assert {n: m["vs_benchmark"]["benchmark"] for n, m in r["models"].items() if "vs_benchmark" in m} == {
        n: "surface_elo" if n == "elo_recalibrated" else "elo_recalibrated" for n in r["models"] if n != "surface_elo"}
    assert all(x["log_loss"] > 0 for x in r["models"].values())
    r["meta"] = {}
    h = lab.headline("tennis_features", r)
    assert "Not compared with odds" in h
    assert "no recommendations" in lab.condense("tennis_features", r)["note"]


def test_old_data_only_is_refused(data):
    with pytest.raises(RuntimeError, match="2010"):
        tf.run(data[data["date"] < "2017-01-01"], log=lambda *_: None)
