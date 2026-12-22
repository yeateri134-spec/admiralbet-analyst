"""API keys for data providers.

Storage order: OS credential store (Windows Credential Manager / macOS Keychain / Secret Service) through
`keyring`; environment variable fallback (read-only). Values are never returned by the API, never written to
the database, logs or frontend bundle. Bookmaker passwords are not accepted at all.
"""
from __future__ import annotations

import os

SERVICE = "AdmiralBetAnalyst"
# name -> (environment variable, description)
KNOWN = {
    "api_football": ("API_FOOTBALL_KEY", "API-Football (api-sports.io) key: fixtures, injuries, lineups"),
    "the_odds_api": ("THE_ODDS_API_KEY", "The Odds API key: odds from international bookmakers (no AdmiralBet)"),
    "oddspapi": ("ODDSPAPI_KEY", "OddsPapi key: automatic AdmiralBet Serbia prices (free plan available)"),
    "anthropic": ("ANTHROPIC_API_KEY", "Optional LLM for research summaries (never used for probabilities)"),
}
FORBIDDEN_WORDS = ("password", "admiralbet_login", "bookmaker")


def _keyring():
    try:
        import keyring
        from keyring.backends import fail
        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:  # noqa: BLE001
        return None


def store_available() -> bool:
    return _keyring() is not None


def get_secret(name: str) -> str | None:
    from .logging_setup import register_secret
    if name not in KNOWN:
        return None
    kr = _keyring()
    if kr is not None:
        try:
            v = kr.get_password(SERVICE, name)
            if v:
                register_secret(v)          # masked in every log line from now on
                return v
        except Exception:  # noqa: BLE001
            pass
    v = os.environ.get(KNOWN[name][0]) or None
    register_secret(v)
    return v


def set_secret(name: str, value: str) -> None:
    if name not in KNOWN or any(w in name.lower() for w in FORBIDDEN_WORDS):
        raise ValueError("unknown or forbidden secret name")
    value = value.strip()
    if not value or len(value) > 512:
        raise ValueError("invalid value")
    kr = _keyring()
    if kr is None:
        raise RuntimeError("No secure credential store available on this system; set the environment variable "
                           f"{KNOWN[name][0]} instead.")
    from .logging_setup import register_secret
    register_secret(value)
    kr.set_password(SERVICE, name, value)


def delete_secret(name: str) -> None:
    kr = _keyring()
    if kr is not None and name in KNOWN:
        try:
            kr.delete_password(SERVICE, name)
        except Exception:  # noqa: BLE001
            pass


def status() -> list[dict]:
    kr = _keyring()
    out = []
    for name, (env, desc) in KNOWN.items():
        in_store = False
        if kr is not None:
            try:
                in_store = bool(kr.get_password(SERVICE, name))
            except Exception:  # noqa: BLE001
                in_store = False
        out.append({"name": name, "description": desc, "configured": in_store or bool(os.environ.get(env)),
                    "source": "credential_store" if in_store else ("environment" if os.environ.get(env) else None),
                    "env_var": env})
    return out
