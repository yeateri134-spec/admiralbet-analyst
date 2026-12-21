"""Loads datasets and active models (cached between runs)."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import pandas as pd

from ..config import CONFIG
from ..data_collection.sports_data.football_data_uk import FootballDataUK
from ..data_collection.sports_data.tennis_data_uk import TennisDataUK
from ..data_collection.sports_data.tennis_sackmann import TennisSackmann
from ..db import Database
from ..learning.registry import ArtifactIntegrityError, active_version, load_artifact

log_ = logging.getLogger("aba.context")

_lock = threading.Lock()
_cache: dict = {}


def basketball_games_path() -> Path:
    return CONFIG.raw_dir / "basketball" / "games.csv"


def load_datasets(force: bool = False) -> dict:
    with _lock:
        if _cache.get("datasets") is not None and not force:
            return _cache["datasets"]
        fb = FootballDataUK().load()
        tn = TennisDataUK().load()
        if tn.empty:
            # tennis-data.co.uk (has odds) is blocked from some networks; fall back to the Sackmann
            # results archive (no odds -> model-only evaluation, recommendations stay unvalidated)
            tn = TennisSackmann().load()
        bp = basketball_games_path()
        bb = pd.read_csv(bp, parse_dates=["date"]) if bp.exists() else pd.DataFrame()
        _cache["datasets"] = {"football": fb, "tennis": tn, "basketball": bb}
        return _cache["datasets"]


def dataset_status() -> dict:
    d = load_datasets()
    out = {}
    for sport, df in d.items():
        if df is None or df.empty:
            out[sport] = {"rows": 0, "status": "no data"}
        else:
            out[sport] = {"rows": int(len(df)), "from": str(df["date"].min().date()), "to": str(df["date"].max().date())}
            if "league" in df:
                out[sport]["leagues"] = sorted(df["league"].dropna().unique().tolist())
    return out


def active_artifacts(db: Database) -> dict:
    out = {}
    for sport in ("football", "tennis", "basketball"):
        v = active_version(db, sport)
        if not v:
            out[sport] = None
            continue
        expected = v.get("artifact_sha256")
        try:
            art = load_artifact(sport, v["version"], expected)
            integrity = "ok" if expected else "unverified (legacy)"
        except ArtifactIntegrityError as e:
            # fail closed: a model file that is not the registered one is never unpickled -> no model -> NO BET
            log_.error(str(e))
            art, integrity = None, "checksum mismatch"
        out[sport] = {"version": v["version"], "artifact": art, "integrity": integrity}
    return out


def invalidate() -> None:
    with _lock:
        _cache.clear()
