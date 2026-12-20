"""Production football model: Dixon-Coles + Elo/form stacking + calibration.

Components (each must earn its place in the backtest, see backtesting/football.py):
  * Dixon-Coles score matrix  -> all goal markets (1X2, DC, O/U, BTTS)
  * optional 1X2 stacker (multinomial logistic regression or XGBoost) that
    combines DC probabilities with Elo and recent shots/goals form. It is only
    used when the walk-forward backtest shows lower out-of-sample log loss
    than Dixon-Coles alone.
  * optional per-market calibrator fitted on out-of-sample predictions.
"""
from __future__ import annotations

import math
import pickle
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ...domain import ModelPrediction
from ..calibration import MarketCalibrator
from ..elo import expected_score
from .dixon_coles import (SOT_BETA, DixonColesFit, blend_rates, fit_dixon_coles, markets_from_matrix, score_matrix,
                          sot_conversion)
from .features import FeatureState, build_features

BASE_VERSION = "football-dc"

STACK_FEATURES = ["l_dc_h", "l_dc_d", "l_dc_a", "elo_diff_s", "sot_diff", "gd_diff", "rest_diff"]


def stack_matrix(rows: pd.DataFrame) -> np.ndarray:
    X = pd.DataFrame(index=rows.index)
    X["l_dc_h"] = np.log(rows["dc_h"].clip(1e-4))
    X["l_dc_d"] = np.log(rows["dc_d"].clip(1e-4))
    X["l_dc_a"] = np.log(rows["dc_a"].clip(1e-4))
    X["elo_diff_s"] = rows["elo_diff"] / 400.0
    X["sot_diff"] = (rows["sot_h"] - rows["sota_h"]) - (rows["sot_a"] - rows["sota_a"])
    X["gd_diff"] = (rows["gf_h"] - rows["ga_h"]) - (rows["gf_a"] - rows["ga_a"])
    X["rest_diff"] = (rows["rest_h"].clip(upper=14) - rows["rest_a"].clip(upper=14))
    return X[STACK_FEATURES].fillna(0.0).to_numpy()


class Stacker:
    """1X2 stacker. kind: 'lr' (multinomial logistic) or 'xgb'."""

    def __init__(self, kind: str = "lr"):
        self.kind = kind
        self.model = None

    def fit(self, rows: pd.DataFrame, y: np.ndarray) -> "Stacker":
        X = stack_matrix(rows)
        if self.kind == "lr":
            self.model = make_pipeline(StandardScaler(), LogisticRegression(alpha=2.0, max_iter=500))
        else:
            from xgboost import XGBClassifier
            self.model = XGBClassifier(n_estimators=200, max_depth=3, learning_rate=0.03,
                                       subsample=0.8, colsample_bytree=0.8, min_child_weight=20,
                                       reg_lambda=5.0, objective="multi:softprob", num_class=3,
                                       eval_metric="mlogloss", n_jobs=2, verbosity=0)
        self.model.fit(X, y)
        return self

    def predict(self, rows: pd.DataFrame) -> np.ndarray:
        """Returns (n,3) array of [home, draw, away] probabilities."""
        return self.model.predict_proba(stack_matrix(rows))


@dataclass
class FootballArtifact:
    """Everything learned offline (by the training/backtest job)."""
    version: str = BASE_VERSION + "-v1"
    use_stacker: str | None = None          # None | 'lr' | 'xgb'
    stacker: Stacker | None = None
    calibrator: MarketCalibrator | None = None
    # Evidence from out-of-sample testing used to weight model vs market.
    evidence: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    # Weight of the shots-on-target model in O/U and BTTS expected goals (0 = goals only).
    # Artifacts trained before this field existed load with 0.0 so their calibrators stay consistent.
    goal_sot_beta: float = SOT_BETA

    def __setstate__(self, state):
        state.setdefault("goal_sot_beta", 0.0)
        self.__dict__.update(state)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)

    @staticmethod
    def load(path: Path) -> "FootballArtifact | None":
        if not path.exists():
            return None
        with open(path, "rb") as f:
            return pickle.load(f)


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def data_quality_from(tw_min: float, rest_h, rest_a, has_shots: bool, has_xg: bool = False,
                      has_lineups: bool = False) -> tuple[float, dict]:
    """0-100. Components are returned so the UI can show *why*.
    tw_min = smaller of the two teams' effective (time-decayed) match counts in the model fit."""
    history = 60.0 * min(1.0, tw_min / 30.0)
    rests = [r for r in (rest_h, rest_a) if not _nan(r)]
    stale = max(rests) if len(rests) == 2 else 999
    recency = 15.0 if stale <= 21 else 10.0 if stale <= 45 else 5.0 if stale <= 90 else 0.0
    comp = {"history": round(history, 1), "recency": recency, "shots": 10.0 if has_shots else 0.0,
            "xg": 10.0 if has_xg else 0.0, "lineups_injuries": 5.0 if has_lineups else 0.0}
    return round(sum(comp.values()), 1), comp


def confidence_from(tw_min: float, elo_h: float, elo_a: float, p1x2, n_form: int,
                    home_adv_elo: float = 65.0) -> tuple[float, dict]:
    """0-100: sample size, agreement between independent components (Elo vs Dixon-Coles), form depth."""
    sample = min(1.0, tw_min / 30.0)
    e_elo = expected_score(elo_h + home_adv_elo, elo_a)
    e_dc = p1x2[0] + 0.5 * p1x2[1]
    disagreement = abs(e_elo - e_dc)
    agreement = max(0.0, 1.0 - disagreement / 0.15)
    form = min(1.0, n_form / 6.0)
    score = 100.0 * (0.45 * sample + 0.35 * agreement + 0.20 * form)
    return round(score, 1), {"sample": round(sample, 2), "elo_dc_disagreement": round(disagreement, 3),
                             "agreement": round(agreement, 2), "form_matches": n_form}


class FootballModel:
    sport = "football"

    def __init__(self, matches: pd.DataFrame, artifact: FootballArtifact | None = None):
        self.matches = matches
        self.artifact = artifact or FootballArtifact()
        self.fits: dict[str, DixonColesFit] = {}
        self.sot_fits: dict[str, tuple[DixonColesFit, float]] = {}
        self.state: FeatureState | None = None
        self.as_of: pd.Timestamp | None = None
        self.has_shots = bool("hst" in matches and matches["hst"].notna().mean() > 0.8)

    @property
    def version(self) -> str:
        return self.artifact.version

    def prepare(self, as_of: pd.Timestamp) -> None:
        self.as_of = as_of
        hist = self.matches[self.matches["date"] < as_of]
        self.fits, self.sot_fits = {}, {}
        beta = self.artifact.goal_sot_beta
        for league, g in hist.groupby("league"):
            fit = fit_dixon_coles(g, as_of)
            if fit is not None:
                self.fits[league] = fit
            if beta > 0 and fit is not None:
                conv = sot_conversion(g, as_of)
                gs = g.dropna(subset=["hst", "ast"]) if conv is not None else None
                sfit = fit_dixon_coles(gs, as_of, goal_cols=("hst", "ast")) if gs is not None and len(gs) else None
                if sfit is not None:
                    self.sot_fits[league] = (sfit, conv)
        _, self.state = build_features(hist)

    def predict(self, league: str, home: str, away: str, kickoff: pd.Timestamp) -> ModelPrediction | None:
        dc = self.fits.get(league)
        if dc is None or self.state is None:
            return None
        m = dc.score_matrix(home, away)
        if m is None:
            return None
        probs = markets_from_matrix(m)
        goal_model = "dixon_coles_goals"
        sot = self.sot_fits.get(league)
        if sot is not None and self.artifact.goal_sot_beta > 0:
            es = sot[0].expected_goals(home, away)
            if es is not None:
                lam_b, mu_b = blend_rates(*dc.expected_goals(home, away), *es, sot[1], self.artifact.goal_sot_beta)
                pb = markets_from_matrix(score_matrix(lam_b, mu_b, dc.rho))
                for k, v in pb.items():
                    if k[0] in ("OU", "BTTS"):
                        probs[k] = v
                goal_model = f"dixon_coles_goals+sot_blend(beta={self.artifact.goal_sot_beta})"
        feats = self.state.snapshot(home, away, kickoff)
        dc_1x2 = (probs[("1X2", "1", None)], probs[("1X2", "X", None)], probs[("1X2", "2", None)])
        warnings: list[str] = []
        final_1x2 = dc_1x2
        if self.artifact.use_stacker and self.artifact.stacker is not None:
            row = pd.DataFrame([{**feats, "dc_h": dc_1x2[0], "dc_d": dc_1x2[1], "dc_a": dc_1x2[2]}])
            ph, pd_, pa = self.artifact.stacker.predict(row)[0]
            final_1x2 = (float(ph), float(pd_), float(pa))
        probs[("1X2", "1", None)], probs[("1X2", "X", None)], probs[("1X2", "2", None)] = final_1x2
        h, d, a = final_1x2
        probs[("DC", "1X", None)], probs[("DC", "X2", None)], probs[("DC", "12", None)] = h + d, d + a, h + a
        if self.artifact.calibrator is not None:
            probs = self.artifact.calibrator.apply(probs)
        elif self.artifact.metrics:
            warnings.append("Calibration not applied: it did not improve out-of-sample log loss in the backtest.")
        else:
            warnings.append("No trained artifact yet: run the football backtest/training job first.")

        tw_min = min(dc.team_weight.get(home, 0.0), dc.team_weight.get(away, 0.0))
        dq, dq_comp = data_quality_from(tw_min, feats["rest_h"], feats["rest_a"],
                                        self.has_shots and not _nan(feats.get("sot_h")))
        conf, conf_comp = confidence_from(tw_min, feats["elo_h"], feats["elo_a"], dc_1x2,
                                          min(feats.get("form_matches_h", 0), feats.get("form_matches_a", 0)))
        if not dq_comp["xg"]:
            warnings.append("xG not available from configured sources - not modelled.")
        if not dq_comp["lineups_injuries"]:
            warnings.append("Line-ups/injuries/suspensions not available - not modelled; check manually.")
        lam, mu = dc.expected_goals(home, away)
        details = {
            "expected_goals": {"home": round(lam, 2), "away": round(mu, 2)},
            "dixon_coles_1x2": [round(x, 4) for x in dc_1x2],
            "final_1x2": [round(x, 4) for x in final_1x2],
            "elo": {"home": round(feats["elo_h"]), "away": round(feats["elo_a"])},
            "form_last6": {k: (None if (isinstance(v, float) and math.isnan(v)) else round(v, 2))
                           for k, v in feats.items() if k in ("gf_h", "ga_h", "gf_a", "ga_a", "sot_h", "sota_h",
                                                             "sot_a", "sota_a", "ppg_h", "ppg_a")},
            "rest_days": {"home": feats["rest_h"], "away": feats["rest_a"]},
            "data_quality_components": dq_comp,
            "confidence_components": conf_comp,
            "dc_fit": {"as_of": str(dc.as_of.date()), "n_matches": dc.n_matches, "home_adv": round(dc.home, 3),
                       "rho": round(dc.rho, 3)},
            "goal_markets_model": goal_model,
            "components": ["dixon_coles"] + ([f"stacker_{self.artifact.use_stacker}"] if self.artifact.use_stacker else [])
                          + (["calibrated"] if self.artifact.calibrator else []),
        }
        return ModelPrediction(sport="football", model_version=self.version, probs=probs, confidence=conf,
                               data_quality=dq, details=details, warnings=warnings)
