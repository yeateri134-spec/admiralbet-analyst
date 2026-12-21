"""Agent contracts, budgets and the per-step context.

Rules enforced here (not just documented):
- A contract that uses an LLM can never be allowed to set probabilities (constructor refuses it).
- Every agent declares the state keys it requires and provides; the orchestrator checks both.
- External calls go through a CallMeter: per-agent cap, inside the run's global cap.
- Every agent has a timeout; the run has a wall-clock budget; cancellation is cooperative (ctx.check()).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..db import Database
from ..providers.base import CallMeter


class AgentSkip(Exception):
    """The agent cannot or need not run (missing configuration, nothing to analyse). Not a failure."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Contract:
    name: str
    title: str
    role: str
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    timeout_s: float = 120.0
    max_api_calls: int = 0
    uses_llm: bool = False
    sets_probabilities: bool = False
    critical: bool = False          # a failure stops the run (fail safe: no tickets)

    def __post_init__(self):
        if self.uses_llm and self.sets_probabilities:
            raise ValueError(f"{self.name}: an LLM agent may never set probabilities")
        if self.timeout_s <= 0:
            raise ValueError("timeout must be positive")

    def describe(self) -> dict:
        return {k: getattr(self, k) for k in ("name", "title", "role", "requires", "optional", "provides", "timeout_s",
                                               "max_api_calls", "uses_llm", "sets_probabilities", "critical")}


@dataclass
class StepResult:
    status: str = "ok"                       # ok | warning | skipped | failed | timeout | cancelled
    output: dict = field(default_factory=dict)     # values for the contract's 'provides' keys
    summary: dict = field(default_factory=dict)    # small JSON summary shown in the UI
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


class Budget:
    def __init__(self, max_api_calls: int, max_llm_calls: int, max_seconds: float):
        self.meter = CallMeter(limit=max(0, int(max_api_calls)))
        self.max_llm_calls = max(0, int(max_llm_calls))
        self.llm_calls = 0
        self.max_seconds = float(max_seconds)
        self.started = time.monotonic()

    def remaining_s(self) -> float:
        return self.max_seconds - (time.monotonic() - self.started)

    def take_llm(self) -> None:
        if self.llm_calls >= self.max_llm_calls:
            raise Cancelled(f"LLM call budget exhausted ({self.llm_calls}/{self.max_llm_calls})")
        self.llm_calls += 1

    def describe(self) -> dict:
        return {"max_api_calls": self.meter.limit, "max_llm_calls": self.max_llm_calls,
                "max_seconds": self.max_seconds}

    def usage(self) -> dict:
        return {"api_calls": self.meter.used, "api_calls_by_provider": dict(self.meter.by_provider),
                "llm_calls": self.llm_calls, "seconds": round(time.monotonic() - self.started, 1)}


class GuardedDB:
    """The database as an agent sees it. Once the step is stopped (timeout, user stop, kill switch) every call
    raises Cancelled, so a worker thread that outlives its step cannot write anything afterwards. A statement
    that is already running when the step is stopped completes (SQLite statements are not interruptible here)."""

    def __init__(self, db: Database, cancel: threading.Event):
        self._db, self._cancel = db, cancel

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._db, name)
        if not callable(attr):
            return attr
        cancel = self._cancel

        def guarded(*a, **kw):
            if cancel.is_set():
                raise Cancelled("step was stopped: database access refused")
            return attr(*a, **kw)
        return guarded


class AgentContext:
    def __init__(self, db: Database, settings: dict, budget: Budget, state: dict, contract: Contract,
                 log: Callable[[str], None]):
        self.cancel = threading.Event()
        self.db = GuardedDB(db, self.cancel)
        self.settings, self.budget, self.state, self.contract = settings, budget, state, contract
        self._log = log
        self.meter = budget.meter.child(contract.max_api_calls)

    def log(self, msg: str) -> None:
        self._log(f"[{self.contract.name}] {msg}")

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("step cancelled")
        if self.budget.remaining_s() <= 0:
            raise Cancelled("run time budget exhausted")

    def get(self, key: str) -> Any:
        if key not in self.contract.requires:
            raise KeyError(f"{self.contract.name} did not declare '{key}' as a required input")
        return self.state[key]

    def opt(self, key: str, default: Any = None) -> Any:
        if key not in self.contract.optional:
            raise KeyError(f"{self.contract.name} did not declare '{key}' as an optional input")
        return self.state.get(key, default)


@dataclass(frozen=True)
class Agent:
    contract: Contract
    fn: Callable[[AgentContext], StepResult]
