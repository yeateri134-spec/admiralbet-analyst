"""Structured (JSON lines) rotating log files in <data_dir>/logs. Secrets are never logged."""
from __future__ import annotations

import json
import logging
import logging.handlers
import re
from datetime import datetime, timezone

from ..config import CONFIG

_SECRET_RX = re.compile(r"(?i)(token|api[_-]?key|password|secret)(\"?\s*[:=]\s*\"?)([^\s\",&]+)")
# Values of secrets in use (provider keys read through core.secrets, the desktop's per-launch API token). Any
# occurrence is masked in log messages AND tracebacks, whatever text surrounds it (a URL, a header dump...).
_SECRET_VALUES: set[str] = set()


def register_secret(value: str | None) -> None:
    if value and len(value) >= 8:
        _SECRET_VALUES.add(value)


def redact(text: str) -> str:
    for v in sorted(_SECRET_VALUES, key=len, reverse=True):
        if v in text:
            text = text.replace(v, "***")
    return _SECRET_RX.sub(lambda m: m.group(1) + m.group(2) + "***", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": record.levelname,
               "logger": record.name, "msg": redact(record.getMessage())}
        if record.exc_info:
            out["exc"] = redact(self.formatException(record.exc_info))[-4000:]
        return json.dumps(out, ensure_ascii=False)


_configured = False


def setup_logging(level: int = logging.INFO) -> None:
    global _configured
    if _configured:
        return
    import os
    register_secret(os.environ.get("ABA_API_TOKEN"))
    CONFIG.log_dir.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(CONFIG.log_dir / "backend.jsonl", maxBytes=5_000_000, backupCount=5,
                                             encoding="utf-8")
    h.setFormatter(JsonFormatter())
    root = logging.getLogger("aba")
    root.setLevel(level)
    root.addHandler(h)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"aba.{name}")


def tail(n: int = 200) -> list[dict]:
    p = CONFIG.log_dir / "backend.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            out.append({"msg": ln})
    return out
