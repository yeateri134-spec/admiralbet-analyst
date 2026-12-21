"""Local API protection.

The backend only listens on 127.0.0.1, but that is not enough: any web page open in the user's browser can
send requests to localhost (CSRF) and DNS-rebinding can make a foreign host name resolve to 127.0.0.1.

Defences (all requests under /api, except /api/health):
1. Host allow-list: the Host header must be a loopback name (blocks DNS rebinding).
2. Cross-site writes are refused: a non-GET request whose Origin (or Sec-Fetch-Site) shows another site is 403.
3. Desktop mode: when ABA_API_TOKEN is set (the desktop shell generates a random token per launch), every
   request must carry it in the X-ABA-Token header. The token never appears in URLs or logs.

Every response (UI, API, errors) also carries security headers, see SecurityHeadersMiddleware:
a Content-Security-Policy that only allows the app's own scripts, styles, images and API (no inline script,
no eval, no third-party origin, no framing), plus nosniff, no-referrer and a restrictive permissions policy.
"""
from __future__ import annotations

import hmac
import os
from urllib.parse import urlparse

from starlette.datastructures import MutableHeaders
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
    """Pure function (unit-testable). headers: lower-case names.

    The Host allow-list applies to every path (audit phase 7: before, static files and FastAPI's schema pages were
    served to any Host, so a DNS-rebinding page could read them). The Origin checks and the token apply to /api
    only: the webview loads the dashboard's files by navigation, which cannot carry a custom header."""
    host = _host_name(headers.get("host", ""))
    if host not in LOOPBACK:
        return False, "host not allowed"
    if not path.startswith("/api"):
        return True, ""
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


# ---------------------------------------------------------------- response security headers
# The dashboard is a Vite build: one module script, one stylesheet, images from the same origin; it talks only to
# its own /api. React sets inline styles through the CSSOM, which CSP does not restrict, so 'unsafe-inline' is not
# needed for styles either. Nothing is loaded from another origin (no CDN, no web fonts, no analytics).
CSP_DIRECTIVES = [
    ("default-src", "'self'"),
    ("script-src", "'self'"),
    ("style-src", "'self'"),
    ("img-src", "'self'"),
    ("font-src", "'self'"),
    ("connect-src", "'self'"),
    ("object-src", "'none'"),
    ("base-uri", "'none'"),
    ("form-action", "'self'"),
    ("frame-ancestors", "'none'"),
]
# In the desktop app the Tauri bridge (notifications, "open folder") talks to the shell over its IPC endpoint.
# Only allowed when the shell started us (ABA_API_TOKEN set); a normal browser never gets it.
TAURI_IPC = "ipc: http://ipc.localhost"


def content_security_policy(desktop: bool | None = None) -> str:
    desktop = (api_token() is not None) if desktop is None else desktop
    parts = []
    for name, value in CSP_DIRECTIVES:
        if name == "connect-src" and desktop:
            value = f"{value} {TAURI_IPC}"
        parts.append(f"{name} {value}")
    return "; ".join(parts)


def security_headers(desktop: bool | None = None) -> dict[str, str]:
    return {
        "Content-Security-Policy": content_security_policy(desktop),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    }


class SecurityHeadersMiddleware:
    """Pure ASGI middleware (does not buffer streamed responses such as file downloads)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        extra = security_headers()

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for k, v in extra.items():
                    if k not in headers:
                        headers[k] = v
                if scope.get("path", "").startswith("/api"):
                    # API answers are user data: never cache them on disk
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)
