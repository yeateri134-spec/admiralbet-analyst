"""Static configuration (environment) and defaults for user-editable settings.

Secrets (API keys) are only ever read from the environment, never stored in code
or in the database. The system is read-only towards bookmakers: there is no code
path that places bets, deposits or withdraws money.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]


def _env_path(name: str, default: Path) -> Path:
    v = os.environ.get(name)
    return Path(v) if v else default


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path = field(default_factory=lambda: _env_path("ABA_DATA_DIR", ROOT_DIR / "data"))
    db_path: Path = field(default_factory=lambda: _env_path("ABA_DB_PATH", ROOT_DIR / "data" / "analyst.sqlite3"))
    frontend_dist: Path = field(default_factory=lambda: _env_path("ABA_FRONTEND_DIST", ROOT_DIR / "frontend" / "dist"))
    http_user_agent: str = os.environ.get(
        "ABA_USER_AGENT", "AdmiralBetAnalyst/0.1 (personal research tool; read-only)"
    )
    # Minimum seconds between requests to the same host (politeness / rate limit).
    http_min_interval_s: float = float(os.environ.get("ABA_HTTP_MIN_INTERVAL", "2.0"))
    http_timeout_s: float = float(os.environ.get("ABA_HTTP_TIMEOUT", "25"))
    # Optional third-party sources, configured through env only.
    balldontlie_api_key: str | None = os.environ.get("BALLDONTLIE_API_KEY")

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"


CONFIG = AppConfig()

# User-editable settings (persisted in the `settings` table). These are defaults.
DEFAULT_SETTINGS: dict = {
    # --- risk management -------------------------------------------------
    "risk.max_budget": 0.0,            # total money the user allows the system to plan with (0 = not set)
    "risk.max_stake_pct": 2.0,         # max % of budget on one ticket
    "risk.daily_loss_limit": 0.0,      # 0 = not set; warning + suggestions stop when reached
    "risk.kelly_fraction": 0.25,       # fractional Kelly for stake *suggestions*
    "risk.system_stopped": False,      # kill switch
    # --- value filter ----------------------------------------------------
    "filter.min_ev": 0.03,             # minimum EV after uncertainty shrinkage
    "filter.min_edge": 0.02,           # adjusted prob - fair market prob
    "filter.min_data_quality": 60,     # 0-100
    "filter.min_confidence": 55,       # 0-100
    "filter.min_odds": 1.30,
    "filter.max_odds": 5.00,
    "filter.max_odds_drift_pct": 8.0,  # skip if odds moved against model this much since first seen
    # How much weight the model gets vs. the de-vigged market when the model has
    # NOT yet proven itself on out-of-sample data (Bayesian-style shrinkage).
    "filter.prior_model_weight": 0.35,
    # Recommendations require out-of-sample evidence for the market (spec: test before recommending).
    "filter.require_backtest": True,
    # --- tickets ---------------------------------------------------------
    "tickets.conservative_max_legs": 2,
    "tickets.balanced_max_legs": 3,
    "tickets.higher_risk_max_legs": 4,
    "tickets.max_tickets_per_event": 2,   # one event may appear in at most this many tickets (all profiles)
    # --- sources ---------------------------------------------------------
    "sources.admiralbet_web_enabled": False,   # must be explicitly enabled after checking ToS
    "sources.admiralbet_base_url": "https://www.admiralbet.rs",
    "sources.football_leagues": ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"],
    "sources.football_seasons_back": 4,
    "sources.tennis_years_back": 4,
    "automation.refresh_minutes": 0,   # 0 = periodic refresh disabled
    # --- agents and external providers -------------------------------------
    "agents.max_api_calls_per_run": 20,        # hard cap on external calls in one analysis run (all providers)
    "agents.max_run_seconds": 900,             # wall-clock budget for one run
    "providers.the_odds_api.enabled": False,   # reference odds of other bookmakers (needs an API key)
    "providers.the_odds_api.sport_keys": [],   # chosen from the provider's own sport list (Data Providers page)
    "providers.the_odds_api.regions": "eu",
    "providers.the_odds_api.markets": "h2h,totals",
    "providers.the_odds_api.max_calls_per_run": 4,
    "providers.the_odds_api.min_refresh_minutes": 60,   # reuse stored reference odds younger than this
    "providers.api_football.enabled": False,   # injury reports (needs an API key)
    "providers.api_football.max_calls_per_run": 8,
    # --- final decision: these checks can only make a selection MORE conservative ----------
    "decision.max_odds_age_hours": 24.0,       # AdmiralBet price older than this -> manual re-check, not qualified
    "decision.max_dataset_age_days": 21,       # statistical data older than this -> not qualified
    "decision.require_value_vs_reference": True,   # must also be +EV against the other bookmakers' consensus
    "decision.max_reference_disagreement": 0.10,   # model vs consensus gap above this -> likely missing info
    "decision.injury_review_min_missing": 2,   # this many reported absences on a relevant team -> manual review
    # --- optional AI summaries (text only; never used for probabilities) -------------
    "llm.enabled": False,                      # off until the user turns it on and adds an Anthropic key
    "llm.max_calls_per_day": 10,               # hard daily cap on requests to the Anthropic API
    "llm.language": "en",                      # en | sr
    # --- desktop -----------------------------------------------------------
    "update.repo": "yeateri134-spec/admiralbet-analyst",   # GitHub repo checked on "Check for updates" (manual only)
}
