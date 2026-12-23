"""Structured JSON logging.

Every record is one JSON object per line on stdout, carrying at minimum
``timestamp`` (UTC ISO-8601), ``level``, ``logger`` and ``message``.  When a
request is in flight the ``request_id`` context variable (set by the
observability middleware in ``app.main``) is attached automatically, so logs
from any layer can be correlated with the ``X-Request-ID`` response header.

Alert-ready signals: pass ``alert=True`` (or use :meth:`StructuredLogger.alert`)
for conditions an on-call alert should fire on -- unhandled exceptions, 5xx
responses, dependency outages.  Alert records carry ``"alert": true`` plus a
stable machine-readable ``event`` name so log-based alerts can match on
``alert == true`` instead of scraping message text.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

# Correlation id for the request currently being handled (if any).
request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "request_id", default=None
)

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def sanitize_request_id(value: Optional[str]) -> str:
    """Return a safe request id: keep a well-formed inbound one, else mint one.

    Inbound ``X-Request-ID`` values are attacker-controlled; anything outside a
    conservative charset/length is replaced so it cannot inject newlines or
    oversized blobs into JSON logs / response headers.
    """
    if value and _REQUEST_ID_RE.match(value.strip()):
        return value.strip()
    return uuid.uuid4().hex


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class JsonFormatter(logging.Formatter):
    """Render stdlib log records (uvicorn, SQLAlchemy, app code) as JSON lines."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": _utc_now_iso(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        rid = request_id_var.get()
        if rid:
            payload["request_id"] = rid
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = "".join(traceback.format_exception(*record.exc_info))
            payload["alert"] = True
            payload.setdefault("event", "unhandled_exception")
        return json.dumps(payload, default=str)


_configured = False


def configure_logging(level: int = logging.INFO) -> None:
    """Install the JSON formatter on the root logger exactly once."""
    global _configured
    if _configured:
        return
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except Exception:
        pass
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    handler._is_json_handler = True  # type: ignore[attr-defined]
    if not any(getattr(h, "_is_json_handler", False) for h in root.handlers):
        root.addHandler(handler)
    root.setLevel(level)
    _configured = True


class StructuredLogger:
    """Thin JSON logger; keyword arguments become top-level JSON fields."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.logger = logging.getLogger(name)
        self.logger.setLevel(logging.INFO)
        # Records bubble to the root JSON handler installed by configure_logging.
        # If that has not run (library/test use), attach our own JSON handler so
        # output is still structured -- marked so it is never added twice.
        if not any(getattr(h, "_is_json_handler", False) for h in self.logger.handlers):
            if not _configured:
                handler = logging.StreamHandler(sys.stdout)
                handler.setFormatter(JsonFormatter())
                handler._is_json_handler = True  # type: ignore[attr-defined]
                self.logger.addHandler(handler)
                self.logger.propagate = False

    def _emit(self, level: int, message: str, exc_info: Any = None, **kwargs: Any) -> None:
        fields: dict[str, Any] = dict(kwargs)
        if fields.get("request_id") is None:
            rid = request_id_var.get()
            if rid:
                fields["request_id"] = rid
            else:
                fields.pop("request_id", None)
        # Drop None-valued optional ids to keep lines compact.
        fields = {k: v for k, v in fields.items() if v is not None}
        self.logger.log(level, message, exc_info=exc_info,
                        extra={"structured_fields": fields})

    def debug(self, message: str, **kwargs: Any) -> None:
        self._emit(logging.DEBUG, message, **kwargs)

    def info(self, message: str, **kwargs: Any) -> None:
        self._emit(logging.INFO, message, **kwargs)

    def warning(self, message: str, **kwargs: Any) -> None:
        self._emit(logging.WARNING, message, **kwargs)

    def error(self, message: str, **kwargs: Any) -> None:
        self._emit(logging.ERROR, message, **kwargs)

    def alert(self, event: str, message: str, **kwargs: Any) -> None:
        """Emit an alert-ready ERROR record: ``alert=true`` + stable ``event``."""
        kwargs.setdefault("alert", True)
        kwargs.setdefault("event", event)
        self._emit(logging.ERROR, message, **kwargs)

    def exception(self, event: str, message: str, **kwargs: Any) -> None:
        """Alert record with the active exception's traceback attached."""
        kwargs.setdefault("alert", True)
        kwargs.setdefault("event", event)
        self._emit(logging.ERROR, message, exc_info=sys.exc_info(), **kwargs)
