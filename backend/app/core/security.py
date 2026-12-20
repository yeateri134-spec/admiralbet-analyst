"""Local API protection.

The backend only listens on 127.0.0.1, but that is not enough: any web page open in the user's browser can
send requests to localhost (CSRF) and DNS-rebinding can make a foreign host name resolve to 127.0.0.1.

Defences (all requests under /api, except /api/health):
1. Host allow-list: the Host header must be a loopback name (blocks DNS rebinding).
2. Cross-site writes are refused: a non-GET request whose Origin (or Sec-Fetch-Site) shows another site is 403.
3. Desktop mode: when ABA_API_TOKEN is set (the desktop shell generates a random token per launch), every
   request must carry it in the X-ABA-Token header. The token never appears in URLs or logs.
"""
from __future__ import annotations

import hmac
import os
from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
TOKEN_HEADER = "x-aba-token"
OPEN_PATHS = {"/api/health"}


def api_token() -> str | None:
    t = os.environ.get("ABA_API_TOKEN")
    return t if t else None


def _host_name(host_header: str) -> str:
    h = host_header.strip().lower()
    if h.startswith("["):
        return h.split("]")[0] + "]"
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def check_request(method: str, path: str, headers: dict) -> tuple[bool, str]:
    """Pure function (unit-testable). headers: lower-case names."""
    if not path.startswith("/api"):
        return True, ""
    host = _host_name(headers.get("host", ""))
    if host not in LOOPBACK:
        return False, "host not allowed"
    if path in OPEN_PATHS:
        return True, ""
    if method.upper() not in SAFE_METHODS:
        if headers.get("sec-fetch-site", "") in ("cross-site", "same-site"):
            return False, "cross-site request refused"
        origin = headers.get("origin")
        if origin and origin != "null":
            o = urlparse(origin)
            if (o.hostname or "") not in LOOPBACK and o.hostname not in ("tauri.localhost",):
                return False, "foreign origin refused"
    token = api_token()
    if token is not None:
        given = headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(given.encode(), token.encode()):
            return False, "missing or invalid API token"
    return True, ""


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        ok, why = check_request(request.method, request.url.path,
                                {k.lower(): v for k, v in request.headers.items()})
        if not ok:
            return JSONResponse({"detail": f"forbidden: {why}"}, status_code=403)
        return await call_next(request)
