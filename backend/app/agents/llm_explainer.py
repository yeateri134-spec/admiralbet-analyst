"""Optional AI summary of a computed explanation (Anthropic Claude). Off by default.

What it may do: rewrite the already-computed explanation of one prediction (odds, model estimate, EV, filters,
sources) as a short plain-language summary.

What it may not do, and how that is enforced here rather than only asked for in the prompt:
- It never produces or changes a probability, EV, stake or qualification. The structured explanation is computed
  first by the statistical engine; the summary is display text stored separately and read by nothing else.
- Numeric guard: every number in the reply must already appear in the explanation it was given. A reply with any
  other number (an invented percentage, odds, score, injury count ...) is discarded and the user is told why.
- Certainty guard: replies that describe a selection as sure, guaranteed or risk-free are discarded.
- Cost: one request per click, a daily cap (setting llm.max_calls_per_day), max_tokens and a timeout per request,
  one SDK retry; a successful summary is cached per prediction and explanation content, so reopening it is free.
- Privacy: only the explanation text is sent (match, market, odds, model numbers, source names). No account data,
  stakes, budget, bets or keys. The API key is read from the OS credential store, never from the frontend.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Callable

from ..core import secrets
from ..db import Database, utcnow
from .base import Contract

MODEL = "claude-opus-5-5"
MAX_TOKENS = 4000
TIMEOUT_S = 60.0
FALLBACK_BETA = "server-side-fallback-2026-07-01"

CONTRACT = Contract(
    name="llm_explainer", title="AI summary (optional)",
    role="On request only: rewrites one computed explanation as plain-language text. Text only; every number must "
         "come from the computed explanation or the reply is discarded. Off by default; daily call cap.",
    timeout_s=TIMEOUT_S, max_api_calls=1, uses_llm=True, sets_probabilities=False)

SENT_FIELDS = ("title", "points", "verdict", "rationale", "notes", "sources", "disclaimer")

SYSTEM = """You turn a sports-betting research explanation into a short summary for one reader.

Rules:
- Use only the facts and numbers in the explanation you are given. Do not add statistics, odds, probabilities,
  injuries, form, news or anything else you know or guess. If something is not in the explanation, leave it out.
- Copy numbers exactly as written in the explanation (same digits, same decimal places). Do not compute new
  numbers, round, convert or combine them.
- Never describe a selection as certain, safe, guaranteed, a lock or risk-free. These are estimates with
  uncertainty and the reader decides. Nothing is ever placed automatically.
- If the verdict says the selection is not recommended, explain the stated reasons; do not argue for it.
- 4 to 7 short sentences, plain text, no headings, no lists, no markdown."""

LANG = {"en": "Write in English.", "sr": "Write in Serbian (Latin script)."}

FORBIDDEN = re.compile(
    r"\b(guarantee\w*|risk[- ]free|sure (bet|thing|win)|can'?t lose|cannot lose|lock of the|certain win|"
    r"garantovan\w*|zagarantovan\w*|bez rizika|siguran dobitak|sigurna opklada|sigurica|siguran tiket|"
    r"ne mo(ž|z)e (da )?izgubi\w*)", re.IGNORECASE)
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _norm(tok: str) -> str:
    """Canonical form of a number token: decimal comma -> point, thousands separators kept as written."""
    return tok.replace(",", ".")


def numbers_in(text: str) -> set[str]:
    return {_norm(t) for t in NUMBER.findall(text)}


def check_reply(reply: str, source_text: str) -> list[str]:
    """Problems that make the reply unusable (empty list = acceptable)."""
    problems = []
    allowed = numbers_in(source_text)
    extra = sorted(n for n in numbers_in(reply) if n not in allowed)
    if extra:
        problems.append("numbers not present in the computed explanation: " + ", ".join(extra[:8]))
    m = FORBIDDEN.search(reply)
    if m:
        problems.append(f"describes the selection as certain ('{m.group(0)}')")
    if not reply.strip():
        problems.append("empty reply")
    return problems


def explanation_text(expl: dict) -> str:
    """The exact text that is sent and against which the reply is checked."""
    parts = [f"Title: {expl.get('title', '')}"]
    parts += [f"- {p}" for p in expl.get("points") or []]
    parts.append(f"Verdict: {expl.get('verdict', '')}")
    if expl.get("rationale"):
        parts.append(f"Rationale: {expl['rationale']}")
    parts += [f"Note: {n}" for n in expl.get("notes") or []]
    parts += [f"Source: {s}" for s in expl.get("sources") or []]
    parts.append(f"Disclaimer: {expl.get('disclaimer', '')}")
    return "\n".join(parts)


def _today_calls(db: Database) -> int:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    r = db.one("SELECT COUNT(*) n FROM llm_calls WHERE called_api=1 AND substr(created_at,1,10)=?", (day,))
    return int(r["n"]) if r else 0


def status(db: Database) -> dict:
    s = db.get_settings()
    return {"enabled": bool(s["llm.enabled"]), "key_configured": bool(secrets.get_secret("anthropic")),
            "model": MODEL, "calls_today": _today_calls(db), "max_calls_per_day": int(s["llm.max_calls_per_day"]),
            "language": s["llm.language"] if s["llm.language"] in LANG else "en",
            "sent": "Only the computed explanation of the prediction you open: match, market, odds, model and "
                    "market estimates, EV, filter reasons and source names. No account data, stakes, bets or keys.",
            "guards": ["Every number in the summary must appear in the computed explanation, otherwise it is "
                       "discarded.", "Summaries that call a selection certain, guaranteed or risk-free are "
                       "discarded.", "The summary is display text only; it never changes a probability, EV, "
                       "stake or recommendation."]}


def _log(db: Database, pid: int, digest: str, called: bool, st: str, text: str | None = None,
         error: str | None = None, usage: dict | None = None, model: str | None = None) -> None:
    db.insert("llm_calls", dict(created_at=utcnow(), purpose="explain", ref_id=pid, input_hash=digest,
                                called_api=1 if called else 0, status=st, model=model, text=text, error=error,
                                usage_json=json.dumps(usage) if usage else None))


def default_client_factory(api_key: str):
    import anthropic
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_S, max_retries=1)


def summarize(db: Database, pid: int, expl: dict,
              client_factory: Callable[[str], Any] = default_client_factory) -> dict:
    """Return {status, text?, reason?, cached, calls_today, max_calls_per_day}. Never raises for API problems."""
    st = status(db)
    base = {"model": MODEL, "max_calls_per_day": st["max_calls_per_day"]}
    src = explanation_text({k: expl.get(k) for k in SENT_FIELDS})
    digest = hashlib.sha256(f"{MODEL}|{st['language']}|{src}".encode()).hexdigest()

    def out(status_: str, **kw) -> dict:
        return {**base, "status": status_, "calls_today": _today_calls(db), **kw}

    if not st["enabled"]:
        return out("disabled", reason="AI summaries are off. Turn them on in Settings.")
    key = secrets.get_secret("anthropic")
    if not key:
        return out("not_configured", reason="No Anthropic API key. Add one on the Data Providers page.")
    hit = db.one("SELECT text FROM llm_calls WHERE purpose='explain' AND ref_id=? AND input_hash=? AND status='ok' "
                 "ORDER BY id DESC LIMIT 1", (pid, digest))
    if hit:
        return out("ok", text=hit["text"], cached=True)
    if st["calls_today"] >= st["max_calls_per_day"]:
        return out("limit", reason=f"Daily limit reached ({st['calls_today']}/{st['max_calls_per_day']} requests). "
                                   "Raise llm.max_calls_per_day in Settings or try tomorrow.")

    import anthropic
    try:
        client = client_factory(key)
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA], fallbacks="default",
            output_config={"effort": "low"},
            system=SYSTEM + "\n" + LANG[st["language"]],
            messages=[{"role": "user", "content": "Explanation:\n" + src}],
        )
    except anthropic.AuthenticationError:
        _log(db, pid, digest, True, "error", error="authentication")
        return out("error", reason="The Anthropic API rejected the key. Check it on the Data Providers page.")
    except anthropic.PermissionDeniedError:
        _log(db, pid, digest, True, "error", error="permission")
        return out("error", reason="The Anthropic API key lacks permission for this model.")
    except anthropic.RateLimitError:
        _log(db, pid, digest, True, "error", error="rate_limited")
        return out("error", reason="Anthropic rate limit reached. Try again later.")
    except anthropic.APIStatusError as e:
        _log(db, pid, digest, True, "error", error=f"http_{e.status_code}")
        return out("error", reason=f"Anthropic API error ({e.status_code}).")
    except anthropic.APIConnectionError:
        _log(db, pid, digest, True, "error", error="connection")
        return out("error", reason="Could not reach the Anthropic API (network or timeout).")

    usage = {"input_tokens": getattr(resp.usage, "input_tokens", None),
             "output_tokens": getattr(resp.usage, "output_tokens", None)}
    served_by = getattr(resp, "model", MODEL)
    if resp.stop_reason == "refusal":
        _log(db, pid, digest, True, "refused", usage=usage, model=served_by)
        return out("refused", reason="The model declined to summarise this explanation.")
    if resp.stop_reason == "max_tokens":
        _log(db, pid, digest, True, "truncated", usage=usage, model=served_by)
        return out("error", reason="The summary was cut off and was discarded.")
    text = "\n".join(b.text for b in resp.content if getattr(b, "type", None) == "text").strip()
    problems = check_reply(text, src)
    if problems:
        _log(db, pid, digest, True, "guard_failed", text=text, error="; ".join(problems), usage=usage,
             model=served_by)
        return out("withheld", reason="The AI summary was discarded: " + "; ".join(problems) + ". Use the "
                                      "computed explanation above.")
    _log(db, pid, digest, True, "ok", text=text, usage=usage, model=served_by)
    return out("ok", text=text, cached=False, served_by=served_by)
