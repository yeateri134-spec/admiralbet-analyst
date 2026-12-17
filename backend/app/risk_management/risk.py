"""Responsible risk controls.

* The user sets the maximum budget; nothing is suggested until it is set.
* Stake suggestions = fractional Kelly, capped by max % per ticket and by the
  remaining daily-loss allowance. The staking bankroll is min(budget,
  budget + realised P&L): it shrinks after losses and is NEVER increased to
  chase them (no Martingale, no loss recovery).
* Kill switch stops all recommendations.
* The system never places bets, deposits or withdraws. User-recorded bets are
  only bookkeeping for limits and P&L.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..db import Database, utcnow


class RiskManager:
    def __init__(self, db: Database):
        self.db = db

    def status(self) -> dict:
        s = self.db.get_settings()
        budget = float(s["risk.max_budget"])
        bets = self.db.query("SELECT * FROM user_bets")
        realised = sum(b["pnl"] or 0.0 for b in bets if b["status"] in ("won", "lost", "void"))
        open_exposure = sum(b["stake"] for b in bets if b["status"] == "open")
        today = datetime.now(timezone.utc).date().isoformat()
        today_pnl = sum(b["pnl"] or 0.0 for b in bets if b["status"] in ("won", "lost") and b["created_at"][:10] == today)
        staking_bankroll = max(0.0, min(budget, budget + realised)) - open_exposure
        warnings = []
        daily_limit = float(s["risk.daily_loss_limit"])
        limit_reached = daily_limit > 0 and -today_pnl >= daily_limit
        if budget <= 0:
            warnings.append("Maximum budget is not set - stake suggestions are disabled (Settings > Risk).")
        if limit_reached:
            warnings.append(f"Daily loss limit reached ({-today_pnl:.2f} >= {daily_limit:.2f}). "
                            "No more suggestions today.")
        if budget > 0 and realised <= -budget:
            warnings.append("Entire budget lost. The system will not suggest further stakes.")
        if s["risk.system_stopped"]:
            warnings.append("System stopped by user (kill switch).")
        return {"budget": budget, "realised_pnl": round(realised, 2), "open_exposure": round(open_exposure, 2),
                "today_pnl": round(today_pnl, 2), "staking_bankroll": round(max(staking_bankroll, 0.0), 2),
                "daily_loss_limit": daily_limit, "daily_limit_reached": limit_reached,
                "system_stopped": bool(s["risk.system_stopped"]), "warnings": warnings,
                "can_suggest": budget > 0 and not limit_reached and not s["risk.system_stopped"]
                and staking_bankroll > 0}

    def suggest_stake(self, kelly_fraction_of_bankroll: float) -> float | None:
        st = self.status()
        if not st["can_suggest"]:
            return None
        s = self.db.get_settings()
        cap = st["budget"] * float(s["risk.max_stake_pct"]) / 100.0
        stake = min(st["staking_bankroll"] * max(kelly_fraction_of_bankroll, 0.0), cap, st["staking_bankroll"])
        if st["daily_loss_limit"] > 0:
            stake = min(stake, st["daily_loss_limit"] + st["today_pnl"])
        return round(max(stake, 0.0), 2)

    def set_stopped(self, stopped: bool) -> dict:
        self.db.set_settings({"risk.system_stopped": bool(stopped)})
        self.db.add_alert("warning" if stopped else "info", "kill_switch",
                          "System STOPPED by user." if stopped else "System re-enabled by user.")
        return self.status()

    def record_user_bet(self, ticket_id: int | None, stake: float, total_odds: float) -> int:
        """Bookkeeping only: the user tells us they placed a ticket manually."""
        if stake <= 0 or total_odds <= 1:
            raise ValueError("stake must be > 0 and odds > 1")
        return self.db.insert("user_bets", dict(ticket_id=ticket_id, created_at=utcnow(), stake=stake,
                                                total_odds=total_odds, status="open"))

    def settle_user_bet(self, bet_id: int, status: str) -> None:
        b = self.db.one("SELECT * FROM user_bets WHERE id=?", (bet_id,))
        if not b:
            raise KeyError(bet_id)
        pnl = {"won": b["stake"] * (b["total_odds"] - 1), "lost": -b["stake"], "void": 0.0}[status]
        self.db.execute("UPDATE user_bets SET status=?, pnl=? WHERE id=?", (status, pnl, bet_id))
