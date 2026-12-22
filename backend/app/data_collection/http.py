"""Polite, read-only HTTP client.

* honours robots.txt (a disallowed path is never fetched)
* per-host minimum interval between requests (rate limit)
* identifies itself with a clear User-Agent
* never sends credentials, never tries to get around CAPTCHAs, logins or
  blocks: on 401/403/429 or a CAPTCHA-looking page it stops and reports
  `SourceBlocked` instead of retrying.
* file cache with max-age so repeated runs don't hammer sources
"""
from __future__ import annotations

import hashlib
import threading
import time
import urllib.robotparser
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

from ..config import CONFIG


class SourceError(Exception):
    pass


class SourceBlocked(SourceError):
    """The source refused us (robots.txt, 401/403/429, CAPTCHA). We do not work around it."""


class PoliteHttp:
    def __init__(self, user_agent: str | None = None, min_interval_s: float | None = None,
                 timeout_s: float | None = None, cache_dir: Path | None = None, respect_robots: bool = True):
        self.ua = user_agent or CONFIG.http_user_agent
        self.min_interval = CONFIG.http_min_interval_s if min_interval_s is None else min_interval_s
        self.timeout = timeout_s or CONFIG.http_timeout_s
        self.cache_dir = cache_dir or CONFIG.cache_dir / "http"
        self.respect_robots = respect_robots
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.ua, "Accept": "*/*"})

    # -- robots ---------------------------------------------------------------
    def robots_allows(self, url: str) -> tuple[bool, str]:
        if not self.respect_robots:
            return True, "robots.txt check disabled"
        u = urlparse(url)
        base = f"{u.scheme}://{u.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(base + "/robots.txt", timeout=self.timeout)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                    self._robots[base] = rp
                elif r.status_code in (401, 403):
                    self._robots[base] = None   # treat as disallow-all
                else:
                    rp.parse([])               # no robots.txt -> allowed
                    self._robots[base] = rp
            except requests.RequestException as e:
                raise SourceError(f"Cannot reach {base}: {e}") from e
        rp = self._robots[base]
        if rp is None:
            return False, "robots.txt is access-restricted (401/403)"
        ok = rp.can_fetch(self.ua, url)
        return ok, "allowed by robots.txt" if ok else "disallowed by robots.txt"

    # -- fetching -------------------------------------------------------------
    def _wait(self, host: str) -> None:
        with self._lock:
            last = self._last.get(host, 0.0)
            delta = time.monotonic() - last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last[host] = time.monotonic()

    def _cache_path(self, url: str, params: dict | None) -> Path:
        key = hashlib.sha256((url + repr(sorted((params or {}).items()))).encode()).hexdigest()[:32]
        return self.cache_dir / key

    def get(self, url: str, params: dict | None = None, max_age_s: float = 0, headers: dict | None = None) -> bytes:
        cp = self._cache_path(url, params)
        if max_age_s > 0 and cp.exists() and time.time() - cp.stat().st_mtime < max_age_s:
            return cp.read_bytes()
        ok, why = self.robots_allows(url)
        if not ok:
            raise SourceBlocked(f"{url}: {why}")
        host = urlparse(url).netloc
        self._wait(host)
        try:
            r = self.session.get(url, params=params, timeout=self.timeout, headers=headers)
        except requests.RequestException as e:
            raise SourceError(f"{url}: {e}") from e
        if r.status_code in (401, 403, 429):
            raise SourceBlocked(f"{url}: HTTP {r.status_code} - source refused access; not retrying.")
        if r.status_code >= 400:
            raise SourceError(f"{url}: HTTP {r.status_code}")
        body = r.content
        low = body[:4000].lower()
        if b"captcha" in low or b"cf-challenge" in low or b"are you a robot" in low:
            raise SourceBlocked(f"{url}: CAPTCHA/bot challenge returned - not circumventing.")
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_bytes(body)
        cp.with_suffix(".modified").write_text(r.headers.get("Last-Modified") or "", encoding="ascii", errors="ignore")
        return body

    def last_modified(self, url: str, params: dict | None = None) -> datetime | None:
        """When the publisher last changed the copy in the cache (its Last-Modified header), None when unknown."""
        f = self._cache_path(url, params).with_suffix(".modified")
        try:
            return parsedate_to_datetime(f.read_text(encoding="ascii")).astimezone(timezone.utc)
        except (OSError, TypeError, ValueError):
            return None
