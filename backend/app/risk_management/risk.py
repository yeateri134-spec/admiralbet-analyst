"""Responsible risk controls.

* The user sets the maximum budget; nothing is suggested until it is set.
* Stake suggestions = fractional Kelly, capped by max % per ticket and by the
  remaining daily-loss allowance. The staking bankroll is min(budget,
  budget + realised P&L): it shrinks after losses and is NEVER increased to
  chase them (no Martingale, no loss recovery).
* Kill switch stops all recommendations.
* The system never places bets, deposits or withdraws. User-recorded bets are
  only bookkeeping for limits and P&L.
* The daily loss limit counts bets by the local day (Europe/Belgrade) on which they were SETTLED.
* A settled bet cannot be settled again; a mistake is corrected with a stated reason, recorded in the
  append-only audit log.
* Stake suggestions are EXPERIMENTAL until the paper strategy passes the validation criteria.
"""
from __future__ import annotations

import math

from datetime import date, datetime, timedelta, timezone

from ..db import Database, utcnow

LOCAL_TZ_NAME = "Europe/Belgrade"


class AlreadySettled(Exception):
    pass


def _last_sunday(year: int, month: int) -> date:
    d = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return d - timedelta(days=(d.weekday() + 1) % 7)


def local_date(ts: str | datetime) -> date:
    """Calendar day in Europe/Belgrade. Uses the IANA database when present; otherwise the EU rule
    (CET, CEST from 01:00 UTC on the last Sunday of March to 01:00 UTC on the last Sunday of October)."""
    t = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return t.astimezone(ZoneInfo(LOCAL_TZ_NAME)).date()
    except Exception:
        u = t.astimezone(timezone.utc)
        start = datetime.combine(_last_sunday(u.year, 3), datetime.min.time(), timezone.utc) + timedelta(hours=1)
        end = datetime.combine(_last_sunday(u.year, 10), datetime.min.time(), timezone.utc) + timedelta(hours=1)
        return (u + timedelta(hours=2 if start <= u < end else 1)).date()


class RiskManager:
    def __init__(self, db: Database):
        self.db = db

    def status(self) -> dict:
        s = self.db.get_settings()
        budget = float(s["risk.max_budget"])
        bets = self.db.query("SELECT * FROM user_bets")
        realised = sum(b["pnl"] or 0.0 for b in bets if b["status"] in ("won", "lost", "void"))
        open_exposure = sum(b["stake"] for b in bets if b["status"] == "open")
        today = local_date(datetime.now(timezone.utc))
        # a loss belongs to the day it was settled (legacy rows without settled_at fall back to created_at)
        today_pnl = sum(b["pnl"] or 0.0 for b in bets if b["status"] in ("won", "lost")
                        and local_date(b["settled_at"] or b["created_at"]) == today)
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
        from ..learning.paper import strategy_validated
        validated = strategy_validated(self.db)
        return {"track": "REAL (bets the user recorded as placed)",
                "budget": budget, "realised_pnl": round(realised, 2), "open_exposure": round(open_exposure, 2),
                "day_basis": f"settlement day, {LOCAL_TZ_NAME}",
                "stake_label": None if validated else
                "EXPERIMENTAL \u00b7 model not validated: stake suggestions are a simulation, not advice",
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

    @staticmethod
    def _payout_odds(b: dict, status: str, payout_odds: float | None) -> float | None:
        """Odds the bet actually paid at. A won ticket with a void (push) leg pays the product of the other legs'
        odds (audit L3), which the user enters from the bookmaker's settlement; it can never exceed the odds
        recorded when the bet was placed."""
        if status != "won":
            if payout_odds is not None:
                raise ValueError("payout odds apply only to a won bet")
            return None
        if payout_odds is None:
            return float(b["total_odds"])
        po = float(payout_odds)
        if not math.isfinite(po) or po <= 1.0 or po > float(b["total_odds"]) + 1e-9:
            raise ValueError(f"payout odds must be > 1 and <= the recorded odds {b['total_odds']}")
        return po

    @staticmethod
    def _pnl(b: dict, status: str, payout_odds: float | None = None) -> float:
        if status == "won":
            return b["stake"] * ((payout_odds or b["total_odds"]) - 1)
        return {"lost": -b["stake"], "void": 0.0}[status]

    def settle_user_bet(self, bet_id: int, status: str, payout_odds: float | None = None) -> None:
        """Settles an OPEN bet once. Raises AlreadySettled for a settled bet (use correct_user_bet).
        payout_odds: for a won ticket with a void leg, the reduced odds it paid at (default: recorded odds)."""
        if status not in ("won", "lost", "void"):
            raise ValueError("status must be won|lost|void")
        b = self.db.one("SELECT * FROM user_bets WHERE id=?", (bet_id,))
        if not b:
            raise KeyError(bet_id)
        if b["status"] != "open":
            raise AlreadySettled(f"bet {bet_id} is already settled as {b['status']}")
        po = self._payout_odds(b, status, payout_odds)
        cur = self.db.execute("UPDATE user_bets SET status=?, pnl=?, payout_odds=?, settled_at=? "
                              "WHERE id=? AND status='open'",
                              (status, self._pnl(b, status, po), po, utcnow(), bet_id))
        if cur.rowcount != 1:
            raise AlreadySettled(f"bet {bet_id} is already settled")

    def correct_user_bet(self, bet_id: int, status: str, reason: str, payout_odds: float | None = None) -> dict:
        """Corrects the result of a settled bet. Needs a reason; the change is written to the audit log.
        The settlement day is kept (the correction fixes a record, it does not move the loss to another day)."""
        from ..core.audit import audit
        if status not in ("won", "lost", "void"):
            raise ValueError("status must be won|lost|void")
        if not reason or len(reason.strip()) < 5:
            raise ValueError("a correction needs a reason (at least 5 characters)")
        b = self.db.one("SELECT * FROM user_bets WHERE id=?", (bet_id,))
        if not b:
            raise KeyError(bet_id)
        if b["status"] == "open":
            raise ValueError("bet is open: settle it instead of correcting it")
        po = self._payout_odds(b, status, payout_odds)
        if b["status"] == status and (b.get("payout_odds") or None) == po:
            raise ValueError(f"bet is already {status}")
        pnl = self._pnl(b, status, po)
        self.db.execute("UPDATE user_bets SET status=?, pnl=?, payout_odds=?, settled_at=COALESCE(settled_at, ?) "
                        "WHERE id=?", (status, pnl, po, utcnow(), bet_id))
        audit(self.db, "user_bet.correct", {"bet_id": bet_id,
                                            "from": {"status": b["status"], "pnl": b["pnl"],
                                                     "payout_odds": b.get("payout_odds")},
                                            "to": {"status": status, "pnl": pnl, "payout_odds": po}},
              reason=reason.strip())
        return self.status()
