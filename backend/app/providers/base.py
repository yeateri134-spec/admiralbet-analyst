"""Shared plumbing for external providers: call budgets, timeouts, health records."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import requests

from ..db import Database, utcnow


class ProviderError(Exception):
    """The provider could not deliver valid data. The message never contains credentials."""


class NotConfigured(ProviderError):
    pass


class QuotaExceeded(ProviderError):
    pass


@dataclass(frozen=True)
class ProviderInfo:
    key: str
    name: str
    kind: str
    docs: str
    verification: str              # what was verified about the API and how
    supports_admiralbet: bool      # does it carry AdmiralBet's own prices?
    requires_secret: str | None    # name in core.secrets, None if no key is needed
    implemented: bool
    notes: str = ""


@dataclass
class CallMeter:
    """Counts external calls against a cap. take() raises BEFORE a call that would exceed it."""
    limit: int
    used: int = 0
    by_provider: dict = field(default_factory=dict)
    parent: "CallMeter | None" = None

    def take(self, provider: str, n: int = 1) -> None:
        if self.used + n > self.limit:
            raise QuotaExceeded(f"external call budget exhausted ({self.used}/{self.limit})")
        if self.parent is not None:
            self.parent.take(provider, n)
        self.used += n
        self.by_provider[provider] = self.by_provider.get(provider, 0) + n

    def child(self, limit: int) -> "CallMeter":
        return CallMeter(limit=limit, parent=self)


def record_health(db: Database, provider: str, status: str, latency_ms: int | None = None,
                  message: str | None = None) -> None:
    db.insert("provider_health", dict(provider=provider, checked_at=utcnow(), status=status,
                                      latency_ms=latency_ms, message=(message or "")[:300]))


def latest_health(db: Database) -> dict[str, dict]:
    rows = db.query("SELECT h.* FROM provider_health h JOIN (SELECT provider, MAX(id) mid FROM provider_health "
                    "GROUP BY provider) m ON h.id = m.mid")
    return {r["provider"]: r for r in rows}


def get_json(db: Database, provider: str, url: str, *, params: dict | None = None, headers: dict | None = None,
             meter: CallMeter | None = None, timeout: float = 15.0) -> tuple[Any, dict]:
    """GET returning (json, lower-cased headers). Raises ProviderError with a credential-free message."""
    if meter is not None:
        meter.take(provider)
    t0 = time.perf_counter()
    try:
        r = requests.get(url, params=params, headers={"User-Agent": "AdmiralBetAnalyst/desktop", **(headers or {})},
                         timeout=timeout)
    except requests.RequestException as e:
        # str(e) can contain the full URL (and with it a query-string key): only the type is reported.
        record_health(db, provider, "down", None, type(e).__name__)
        raise ProviderError(f"{provider} unreachable ({type(e).__name__})") from None
    ms = round((time.perf_counter() - t0) * 1000)
    if r.status_code in (401, 403):
        record_health(db, provider, "blocked", ms, f"HTTP {r.status_code} (key refused or plan lacks access)")
        raise ProviderError(f"{provider} refused the request (HTTP {r.status_code}): check the API key / plan")
    if r.status_code == 429:
        record_health(db, provider, "degraded", ms, "HTTP 429 rate limit / quota")
        raise QuotaExceeded(f"{provider} quota or rate limit reached (HTTP 429)")
    if r.status_code != 200:
        record_health(db, provider, "degraded", ms, f"HTTP {r.status_code}")
        raise ProviderError(f"{provider} returned HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError:
        record_health(db, provider, "degraded", ms, "response is not JSON")
        raise ProviderError(f"{provider} returned a non-JSON response") from None
    record_health(db, provider, "ok", ms)
    return data, {k.lower(): v for k, v in r.headers.items()}
