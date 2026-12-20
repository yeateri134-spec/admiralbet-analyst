"""Runs the agent pipeline once, in order. No agent can schedule another agent: there is no loop.

For every step: inputs are checked against the contract, the agent runs in a worker thread with a timeout
(cooperative cancellation via ctx.check()), outputs are checked against the contract, and the invariants
below are verified. Every step is persisted (agent_steps) so the UI can show live progress.

Invariants checked after every step:
- probabilities and odds of priced selections change only in agents whose contract sets probabilities;
- a selection can become qualified only in such an agent (every other agent can only demote).
Violations fail the step and the previous values are restored.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from datetime import datetime, timezone

from ..db import Database, utcnow
from ..pipeline.training import to_jsonable
from ..ticket_builder.builder import NO_BET_MESSAGE
from .base import Agent, AgentContext, AgentSkip, Budget, Cancelled, StepResult
from .pipeline import PIPELINE

PROB_FIELDS = ("model_prob", "adjusted_prob", "ev", "odds", "fair_market_prob")


def _snapshot(state: dict) -> dict:
    return {id(c): (tuple(getattr(c, f) for f in PROB_FIELDS), c.qualified) for c in state.get("candidates", [])}


def _check_invariants(agent: Agent, state: dict, before: dict) -> str | None:
    problems = []
    for c in state.get("candidates", []):
        if id(c) not in before:
            continue
        probs, qual = before[id(c)]
        if not agent.contract.sets_probabilities:
            if tuple(getattr(c, f) for f in PROB_FIELDS) != probs:
                problems.append(f"changed probabilities of {c.event_label} {c.selection_label}")
                for f, v in zip(PROB_FIELDS, probs):
                    setattr(c, f, v)
            if c.qualified and not qual:
                problems.append(f"qualified {c.event_label} {c.selection_label}")
                c.qualified = False
    return ("contract violation: " + "; ".join(problems[:3])) if problems else None


class Orchestrator:
    def __init__(self, db: Database, agents: list[Agent] | None = None):
        self.db = db
        self.agents = list(agents) if agents is not None else list(PIPELINE)
        names = [a.contract.name for a in self.agents]
        if len(set(names)) != len(names):
            raise ValueError("duplicate agent names")

    def run(self, hours_ahead: int = 72, trigger: str = "manual", log=print) -> dict:
        db, settings = self.db, self.db.get_settings()
        budget = Budget(int(settings["agents.max_api_calls_per_run"]), 0, float(settings["agents.max_run_seconds"]))
        analysis_run_id = db.insert("analysis_runs", dict(started_at=utcnow(), status="running"))
        run_id = db.insert("agent_runs", dict(started_at=utcnow(), status="running", trigger=trigger,
                                              budget_json=json.dumps(budget.describe()),
                                              analysis_run_id=analysis_run_id))
        step_ids = {a.contract.name: db.insert("agent_steps", dict(run_id=run_id, agent=a.contract.name, seq=i,
                                                                   status="pending"))
                    for i, a in enumerate(self.agents)}
        lines: list[str] = []

        def L(msg: str) -> None:
            lines.append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}")
            log(msg)

        state: dict = {"hours_ahead": hours_ahead, "analysis_run_id": analysis_run_id, "agent_run_id": run_id}
        aborted: str | None = None
        for a in self.agents:
            c, sid = a.contract, step_ids[a.contract.name]
            if aborted:
                self._finish(sid, StepResult("skipped", summary={"reason": "run stopped earlier"}), 0, 0)
                continue
            missing = [k for k in c.requires if k not in state]
            if missing or budget.remaining_s() <= 0:
                why = f"missing input: {', '.join(missing)}" if missing else "run time budget exhausted"
                self._finish(sid, StepResult("skipped", summary={"reason": why}), 0, 0)
                L(f"{c.title}: skipped ({why})")
                if c.critical:
                    aborted = f"{c.title} could not run ({why})"
                continue
            db.execute("UPDATE agent_steps SET status='running', started_at=? WHERE id=?", (utcnow(), sid))
            before = _snapshot(state)
            res, ms, calls = self._execute(a, state, settings, budget, L)
            if res.status in ("ok", "warning"):
                miss = [k for k in c.provides if k not in res.output]
                extra = [k for k in res.output if k not in c.provides]
                if miss or extra:
                    res = StepResult("failed", error=f"contract violation: missing {miss} undeclared {extra}")
            if res.status in ("ok", "warning", "skipped"):
                state.update({k: v for k, v in res.output.items() if k in c.provides})
            violation = _check_invariants(a, state, before)
            if violation:
                res = StepResult("failed", error=violation)
            self._finish(sid, res, ms, calls)
            L(f"{c.title}: {res.status}" + (f" ({res.error})" if res.error else "")
              + (f" ({res.summary.get('reason')})" if res.status == "skipped" and res.summary.get("reason") else ""))
            if res.status in ("failed", "timeout") and c.critical:
                aborted = res.error or f"{c.title} {res.status}"
        summary = state.get("summary")
        if aborted or summary is None:
            summary = {"run_id": analysis_run_id, "error": aborted or "the report step did not complete",
                       "no_bet": True, "message": NO_BET_MESSAGE}
        summary["agent_run_id"] = run_id
        ok = not aborted and "error" not in summary
        db.execute("UPDATE analysis_runs SET finished_at=?, status=?, summary_json=?, log=? WHERE id=?",
                   (utcnow(), "ok" if ok else "failed", json.dumps(to_jsonable(summary)), "\n".join(lines),
                    analysis_run_id))
        db.execute("UPDATE agent_runs SET finished_at=?, status=?, usage_json=?, decision_json=? WHERE id=?",
                   (utcnow(), "done" if ok else "failed", json.dumps(budget.usage()),
                    json.dumps(to_jsonable(state.get("decision") or {"no_bet": True, "reason": summary.get("error")})),
                    run_id))
        return summary

    def _execute(self, a: Agent, state: dict, settings: dict, budget: Budget, L) -> tuple[StepResult, int, int]:
        ctx = AgentContext(self.db, settings, budget, state, a.contract, L)
        box: dict = {}

        def target():
            try:
                box["res"] = a.fn(ctx)
            except AgentSkip as e:
                box["res"] = StepResult("skipped", summary={"reason": str(e)})
            except Cancelled as e:
                box["res"] = StepResult("timeout", error=str(e))
            except Exception as e:  # noqa: BLE001 - one failing agent must not crash the run
                box["res"] = StepResult("failed", error=f"{type(e).__name__}: {e}")
                L(traceback.format_exc()[-1500:])

        t0 = time.perf_counter()
        th = threading.Thread(target=target, daemon=True, name=f"agent-{a.contract.name}")
        th.start()
        limit = max(0.05, min(a.contract.timeout_s, budget.remaining_s()))
        th.join(limit)
        if th.is_alive():
            ctx.cancel.set()
            th.join(5.0)
            res = StepResult("timeout", error=f"exceeded {limit:.1f}s; output discarded")
        else:
            res = box.get("res")
            if not isinstance(res, StepResult):
                res = StepResult("failed", error="agent returned no valid result")
        return res, round((time.perf_counter() - t0) * 1000), ctx.meter.used

    def _finish(self, sid: int, res: StepResult, ms: int, calls: int) -> None:
        self.db.execute("UPDATE agent_steps SET status=?, finished_at=?, duration_ms=?, output_json=?, "
                        "warnings_json=?, error=?, api_calls=? WHERE id=?",
                        (res.status, utcnow(), ms, json.dumps(to_jsonable(res.summary)), json.dumps(res.warnings),
                         res.error, calls, sid))


def contracts() -> list[dict]:
    return [a.contract.describe() for a in PIPELINE]


def run_detail(db: Database, run_id: int) -> dict | None:
    r = db.one("SELECT * FROM agent_runs WHERE id=?", (run_id,))
    if not r:
        return None
    steps = db.query("SELECT * FROM agent_steps WHERE run_id=? ORDER BY seq", (run_id,))
    titles = {a.contract.name: a.contract.title for a in PIPELINE}
    for s in steps:
        s["title"] = titles.get(s["agent"], s["agent"])
        s["output"] = json.loads(s.pop("output_json") or "null")
        s["warnings"] = json.loads(s.pop("warnings_json") or "[]")
    for k in ("budget_json", "usage_json", "decision_json"):
        r[k[:-5]] = json.loads(r.pop(k) or "null")
    done = sum(s["status"] not in ("pending", "running") for s in steps)
    r["progress"] = {"done": done, "total": len(steps),
                     "current": next((s["title"] for s in steps if s["status"] == "running"), None)}
    r["steps"] = steps
    return r
