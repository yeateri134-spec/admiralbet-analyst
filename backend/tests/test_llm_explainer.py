"""Optional AI summary: guards, cost cap, cache and failure handling, with a fake client (no network, no key)."""
from types import SimpleNamespace

import anthropic
import pytest

from app.agents import llm_explainer as le
from app.db import Database

EXPL = {"id": 7, "title": "Arsenal - Chelsea: Home win",
        "points": ["AdmiralBet offers Home win at 2.10, which implies 47.6%.",
                   "The football model (m1) estimates 52.0%; blended with the market ... the final estimate is 49.1%.",
                   "Estimated EV at these odds: +3.1% per unit staked (an estimate with uncertainty)."],
        "verdict": "Not recommended because: no validated out-of-sample evidence for this market",
        "rationale": None, "notes": [], "sources": ["AdmiralBet odds: manual_import (last captured 2026-12-20)"],
        "disclaimer": "Estimates, not certainties."}


class FakeClient:
    def __init__(self, text="", stop_reason="end_turn", exc=None):
        self.calls = []
        self.text, self.stop_reason, self.exc = text, stop_reason, exc
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return SimpleNamespace(stop_reason=self.stop_reason, model=kw["model"],
                               content=[SimpleNamespace(type="thinking", thinking=""),
                                        SimpleNamespace(type="text", text=self.text)],
                               usage=SimpleNamespace(input_tokens=500, output_tokens=120))


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = Database(tmp_path / "l.sqlite3")
    d.set_settings({"llm.enabled": True, "llm.max_calls_per_day": 3})
    monkeypatch.setattr(le.secrets, "get_secret", lambda name: "test-key" if name == "anthropic" else None)
    return d


GOOD = ("AdmiralBet prices the home win at 2.10, an implied 47.6%. The model estimate after blending is 49.1%, "
        "so the estimated EV is +3.1%, but there is no validated evidence for this market, so it is not recommended.")


def test_off_by_default_and_needs_a_key(tmp_path, monkeypatch):
    d = Database(tmp_path / "x.sqlite3")
    fake = FakeClient(GOOD)
    assert le.summarize(d, 7, EXPL, lambda k: fake)["status"] == "disabled"
    d.set_settings({"llm.enabled": True})
    monkeypatch.setattr(le.secrets, "get_secret", lambda name: None)
    assert le.summarize(d, 7, EXPL, lambda k: fake)["status"] == "not_configured"
    assert fake.calls == []


def test_accepted_summary_is_cached_and_request_is_bounded(db):
    fake = FakeClient(GOOD)
    r = le.summarize(db, 7, EXPL, lambda k: fake)
    assert r["status"] == "ok" and r["text"] == GOOD and r["cached"] is False
    kw = fake.calls[0]
    assert kw["model"] == le.MODEL and kw["max_tokens"] == le.MAX_TOKENS and kw["fallbacks"] == "default"
    assert "47.6%" in kw["messages"][0]["content"] and "temperature" not in kw
    # opening it again costs nothing
    r2 = le.summarize(db, 7, EXPL, lambda k: fake)
    assert r2["status"] == "ok" and r2["cached"] is True and len(fake.calls) == 1
    assert r2["calls_today"] == 1


def test_invented_number_is_withheld(db):
    fake = FakeClient(GOOD + " Chelsea have lost 4 of their last 5 away games.")
    r = le.summarize(db, 7, EXPL, lambda k: fake)
    assert r["status"] == "withheld" and "text" not in r
    assert "4" in r["reason"] and "5" in r["reason"]
    row = db.one("SELECT status, called_api FROM llm_calls")
    assert row == {"status": "guard_failed", "called_api": 1}


def test_rounded_or_converted_numbers_are_withheld(db):
    r = le.summarize(db, 7, EXPL, lambda k: FakeClient("The model gives about 49% and fair odds of 2.04."))
    assert r["status"] == "withheld"


def test_certainty_language_is_withheld(db):
    for txt in ("At 2.10 this is a guaranteed win.", "Ovo je siguran dobitak na 2.10.", "Basically risk-free."):
        assert le.summarize(db, 7, EXPL, lambda k: FakeClient(txt))["status"] == "withheld", txt


def test_serbian_decimal_comma_matches(db):
    db.set_settings({"llm.language": "sr"})
    fake = FakeClient("AdmiralBet nudi 2,10, što implicira 47,6%. Procena modela je 49,1%; nije preporučeno.")
    r = le.summarize(db, 7, EXPL, lambda k: fake)
    assert r["status"] == "ok"
    assert "Serbian" in fake.calls[0]["system"]


def test_daily_cap(db):
    for i in range(3):
        assert le.summarize(db, 100 + i, EXPL, lambda k: FakeClient(GOOD))["status"] == "ok"
    fake = FakeClient(GOOD)
    r = le.summarize(db, 200, EXPL, lambda k: fake)
    assert r["status"] == "limit" and fake.calls == []


def test_refusal_truncation_and_network_errors_are_reported(db):
    assert le.summarize(db, 1, EXPL, lambda k: FakeClient(GOOD, stop_reason="refusal"))["status"] == "refused"
    assert le.summarize(db, 2, EXPL, lambda k: FakeClient(GOOD, stop_reason="max_tokens"))["status"] == "error"
    import httpx2
    exc = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    r = le.summarize(db, 3, EXPL, lambda k: FakeClient(exc=exc))
    assert r["status"] == "error" and "reach" in r["reason"]


def test_contract_is_text_only():
    assert le.CONTRACT.uses_llm and not le.CONTRACT.sets_probabilities
