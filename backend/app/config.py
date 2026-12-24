"""Static configuration (environment) and defaults for user-editable settings.

Secrets (API keys) are only ever read from the environment, never stored in code
or in the database. The system is read-only towards bookmakers: there is no code
path that places bets, deposits or withdraws money.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
APP_VERSION = "0.5.4"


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
    # exposure caps on stake SUGGESTIONS across the new tickets AND the open proposals of earlier runs (% of
    # bankroll); the per-event cap is risk.max_stake_pct. A cap below the narrower one is raised to it
    # (per-event <= league <= day <= open).
    "risk.max_league_exposure_pct": 4.0,   # summed suggestions on tickets with a leg from one league
    "risk.max_daily_exposure_pct": 6.0,    # summed suggestions on tickets whose first leg is on one match day
    "risk.max_open_exposure_pct": 10.0,    # summed suggestions on all open tickets, over all days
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
    # De-vig method for AdmiralBet prices. The backtest evidence was computed with "power"; the method
    # actually used is stored with every selection.
    "filter.devig_method": "power",
    # Recommendations ALWAYS require significant out-of-sample evidence for the market; this is not a
    # setting (the former "filter.require_backtest" switch was removed: it allowed unvalidated bets).
    # --- settlement / CLV ----------------------------------------------------
    # A closing price counts only if AdmiralBet still showed it this close to kick-off (minutes);
    # otherwise CLV is not computed for the bet (no stale "closing" line).
    "settlement.max_closing_gap_minutes": 90,
    # Second paper strategy: AdmiralBet price above the other bookmakers' consensus. Paper only, own statistics.
    "paper.consensus_strategy": True,
    # --- tickets ---------------------------------------------------------
    "tickets.conservative_max_legs": 2,
    "tickets.balanced_max_legs": 3,
    "tickets.research_max_legs": 3,       # experimental mode: measured only, no stake
    "tickets.max_tickets_per_event": 2,   # one event may appear in at most this many tickets (all profiles)
    "tickets.max_legs_per_league": 2,     # legs from one league in one ticket (concentration control)
    # --- sources ---------------------------------------------------------
    "sources.admiralbet_web_enabled": False,   # cannot be turned on: the site's terms do not allow automated tools
    "sources.admiralbet_base_url": "https://www.admiralbet.rs",
    "sources.football_leagues": ["E0", "E1", "SP1", "D1", "I1", "F1", "N1", "P1"],
    "sources.football_seasons_back": 4,
    "sources.tennis_years_back": 4,
    "automation.refresh_minutes": 240,      # analysis; runs only when prices, matches or data changed. 0 = off
    # --- automation (audit phase 5): every job ends with prepared tickets at most; it never places a bet -----
    "automation.paused": False,             # True = no scheduled job starts (manual runs still allowed)
    "automation.settlement_hours": 6,       # results + settlement; 0 = off. Downloads only when something is due
    "automation.fixtures_hours": 6,         # upcoming matches + other bookmakers' prices (public file); 0 = off
    "automation.feed_hours": 8,             # AdmiralBet prices, only after the contract test passed; 0 = off
    "automation.odds_watch_minutes": 15,    # local checks: closing capture, odds moves, value changes; 0 = off
    "automation.health_hours": 24,          # provider checks (only enabled providers with a key); 0 = off
    "automation.daily_report": True,        # one report per local day
    "automation.report_hour": 8,            # local hour (Europe/Belgrade) of the daily report
    "automation.research_days": 7,          # drift check and market study, only when there are new matches; 0 = off
    "automation.candidate_days": 30,        # trains a candidate model for comparison, never activates it; 0 = off
    "automation.holdout": True,             # weekly collection for the locked test on future matches (research/holdout)
    "automation.background": False,         # Windows: also run while the app is closed (Task Scheduler). Off until the user turns it on
    "automation.background_minutes": 30,    # how often Windows starts a background run
    "automation.max_api_calls_per_day": 100,   # cap on external calls by scheduled jobs per local day (0: none)
    "notifications.desktop": True,          # show notifications as desktop pop-ups (desktop app only)
    "notifications.min_level": "warning",   # lowest level shown as a pop-up: info | warning | critical
    # --- agents and external providers -------------------------------------
    "agents.max_api_calls_per_run": 20,        # hard cap on external calls in one analysis run (all providers)
    "agents.max_run_seconds": 900,             # wall-clock budget for one run
    "providers.the_odds_api.enabled": False,   # reference odds of other bookmakers (needs an API key)
    "providers.the_odds_api.sport_keys": [],   # chosen from the provider's own sport list (Data Providers page)
    "providers.the_odds_api.regions": "eu",
    "providers.the_odds_api.markets": "h2h,totals",
    "providers.the_odds_api.max_calls_per_run": 4,
    "providers.the_odds_api.min_refresh_minutes": 60,   # reuse stored reference odds younger than this
    "providers.oddspapi.enabled": False,       # AdmiralBet prices (own key + passed contract test)
    "providers.oddspapi.monthly_requests": 250,   # requests the app may use per month (the free plan's quota)
    "providers.oddspapi.reserve_requests": 30,    # kept for closing prices of matches with an open paper bet
    "providers.oddspapi.max_calls_per_run": 12,
    "providers.oddspapi.reference_bookmakers": [],   # other bookmakers read together with AdmiralBet (extra requests)
    "providers.oddspapi.tournament_ids": [],      # manual league mapping, e.g. "E0=17", if a league is not recognised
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
    "update.auto_check": True,                 # desktop: look for a new version at start and every 6 hours; installing needs a click
    "update.repo": "yeateri134-spec/admiralbet-analyst",   # release page used where the app cannot update itself (browser, Linux)
}


# Removed settings: ignored when still stored in an older database (see core.migrations._m5).
REMOVED_SETTINGS = {"filter.require_backtest", "tickets.higher_risk_max_legs"}

# Allowed ranges for numeric settings (inclusive). Values outside are refused with a message: the risk
# settings in particular must not be able to switch the safety rails off.
SETTING_BOUNDS: dict[str, tuple[float, float]] = {
    "risk.max_budget": (0.0, 10_000_000.0),
    "risk.max_stake_pct": (0.0, 10.0),
    "risk.daily_loss_limit": (0.0, 10_000_000.0),
    "risk.kelly_fraction": (0.0, 0.5),
    "risk.max_league_exposure_pct": (0.0, 20.0),
    "risk.max_daily_exposure_pct": (0.0, 30.0),
    "risk.max_open_exposure_pct": (0.0, 50.0),
    "filter.min_ev": (0.01, 0.5),
    "filter.min_edge": (0.01, 0.5),
    "filter.min_data_quality": (40, 100),
    "filter.min_confidence": (40, 100),
    "filter.min_odds": (1.01, 10.0),
    "filter.max_odds": (1.05, 20.0),
    "filter.max_odds_drift_pct": (1.0, 50.0),
    "filter.prior_model_weight": (0.0, 0.5),
    "settlement.max_closing_gap_minutes": (5, 360),
    "tickets.conservative_max_legs": (1, 3),
    "tickets.balanced_max_legs": (1, 4),
    "tickets.research_max_legs": (1, 4),
    "tickets.max_tickets_per_event": (1, 5),
    "tickets.max_legs_per_league": (1, 6),
    "sources.football_seasons_back": (1, 30),
    "sources.tennis_years_back": (1, 30),
    "automation.refresh_minutes": (0, 1440),
    "automation.settlement_hours": (0, 48),
    "automation.odds_watch_minutes": (0, 1440),
    "automation.fixtures_hours": (0, 72),
    "automation.feed_hours": (0, 72),
    "automation.health_hours": (0, 168),
    "automation.report_hour": (0, 23),
    "automation.research_days": (0, 90),
    "automation.candidate_days": (0, 365),
    "automation.background_minutes": (15, 720),
    "automation.max_api_calls_per_day": (0, 5000),
    "agents.max_api_calls_per_run": (0, 200),
    "agents.max_run_seconds": (60, 7200),
    "providers.the_odds_api.max_calls_per_run": (0, 50),
    "providers.the_odds_api.min_refresh_minutes": (5, 1440),
    "providers.oddspapi.monthly_requests": (0, 1_000_000),
    "providers.oddspapi.reserve_requests": (0, 1000),
    "providers.oddspapi.max_calls_per_run": (1, 100),
    "providers.api_football.max_calls_per_run": (0, 50),
    "decision.max_odds_age_hours": (0.1, 72.0),
    "decision.max_dataset_age_days": (1, 365),
    "decision.max_reference_disagreement": (0.01, 0.5),
    "decision.injury_review_min_missing": (1, 11),
    "llm.max_calls_per_day": (0, 200),
}
SETTING_CHOICES: dict[str, tuple[str, ...]] = {
    "filter.devig_method": ("power", "shin", "multiplicative"),
    "llm.language": ("en", "sr"),
    "notifications.min_level": ("info", "warning", "critical"),
    "providers.the_odds_api.regions": ("eu", "uk", "us", "us2", "au", "eu,uk", "uk,eu"),
}
SETTING_LIST_PATTERNS: dict[str, tuple[str, str]] = {
    "providers.oddspapi.tournament_ids": (r"[A-Z0-9]{2,4}=\d{1,9}", "entries like E0=17"),
    "providers.oddspapi.reference_bookmakers": (r"(?!.*admiral)[a-z0-9.+_-]{2,40}",
                                                "bookmaker names as OddsPapi writes them (not AdmiralBet)"),
}
MIN_AUTOMATION_MINUTES = 15
MIN_ODDS_WATCH_MINUTES = 5


class SettingsError(ValueError):
    pass


def validate_settings(values: dict, current: dict | None = None) -> dict:
    """Type-checks, range-checks and cross-checks settings. Returns the cleaned values or raises
    SettingsError. Used by the database layer, so every path (API, CLI, agents) is covered."""
    clean: dict = {}
    for k, v in values.items():
        if k not in DEFAULT_SETTINGS:
            raise SettingsError(f"unknown setting {k}")
        d = DEFAULT_SETTINGS[k]
        if isinstance(d, bool):
            if not isinstance(v, bool):
                raise SettingsError(f"{k} must be true or false")
            clean[k] = v
        elif isinstance(d, (int, float)):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise SettingsError(f"invalid number for {k}")
            if v != v or v in (float("inf"), float("-inf")):
                raise SettingsError(f"invalid number for {k}")
            v = float(v) if isinstance(d, float) else int(round(float(v)))
            lo, hi = SETTING_BOUNDS.get(k, (0, float("inf")))
            if not (lo <= v <= hi):
                raise SettingsError(f"{k} must be between {lo:g} and {hi:g}")
            clean[k] = v
        elif isinstance(d, list):
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                raise SettingsError(f"{k} must be a list of strings")
            pat = SETTING_LIST_PATTERNS.get(k)
            if pat and (len(v) > 30 or not all(re.fullmatch(pat[0], x) for x in v)):
                raise SettingsError(f"{k} must contain {pat[1]}")
            clean[k] = v
        elif isinstance(d, str):
            if not isinstance(v, str):
                raise SettingsError(f"{k} must be text")
            if k in SETTING_CHOICES and v not in SETTING_CHOICES[k]:
                raise SettingsError(f"{k} must be one of {', '.join(SETTING_CHOICES[k])}")
            clean[k] = v
        else:
            clean[k] = v
    merged = dict(current or DEFAULT_SETTINGS)
    merged.update(clean)
    if merged["filter.min_odds"] >= merged["filter.max_odds"]:
        raise SettingsError("filter.min_odds must be below filter.max_odds")
    rm = merged["automation.refresh_minutes"]
    if 0 < rm < MIN_AUTOMATION_MINUTES:
        raise SettingsError(f"automation.refresh_minutes must be 0 (off) or at least {MIN_AUTOMATION_MINUTES}")
    ow = merged["automation.odds_watch_minutes"]
    if 0 < ow < MIN_ODDS_WATCH_MINUTES:
        raise SettingsError(f"automation.odds_watch_minutes must be 0 (off) or at least {MIN_ODDS_WATCH_MINUTES}")
    if merged["tickets.conservative_max_legs"] > merged["tickets.balanced_max_legs"]:
        raise SettingsError("ticket leg limits must satisfy conservative <= balanced")
    if clean.get("sources.admiralbet_web_enabled"):
        raise SettingsError("reading the AdmiralBet site automatically is not allowed by its terms (checked in December "
                            "2026), so this source stays off. Use the OddsPapi connector or manual import")
    url = merged["sources.admiralbet_base_url"]
    if not (isinstance(url, str) and url.startswith("https://")):
        raise SettingsError("sources.admiralbet_base_url must be an https:// address")
    return clean
