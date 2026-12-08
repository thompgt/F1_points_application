"""One logging setup for the whole app.

Every logger (ours, uvicorn's, libraries') goes through a single handler on
the root logger, so each event is written once and in one format:

* ``LOG_FORMAT=json`` -- one JSON object per line. Cloud Run / Cloud Logging
  reads ``severity`` and ``message`` from it and keeps the other keys as
  searchable fields. The default when ``ENVIRONMENT=production``.
* ``LOG_FORMAT=text`` -- the readable form for a terminal. The default
  everywhere else.

The current request's id is added to every record automatically, so a log
call made deep inside a request handler can be tied back to the request
without passing the id around. Pass structured fields with ``extra=``:

    logger.info("AI call finished", extra={"model": model, "duration_ms": 812})
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
from datetime import datetime, timezone

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# Attributes every LogRecord has; anything else on a record came from extra=.
# color_message is uvicorn's ANSI-coloured copy of the message.
_STANDARD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message", "asctime", "request_id", "color_message",
}


def _extra_fields(record: logging.LogRecord) -> dict:
    return {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS and not k.startswith("_")}


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
            **_extra_fields(record),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


class TextFormatter(logging.Formatter):
    def __init__(self):
        super().__init__("%(asctime)s %(levelname)-7s %(name)s [%(request_id)s] %(message)s", "%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        fields = _extra_fields(record)
        if fields:
            # Keep extras on the first line, before any traceback.
            first, _, rest = line.partition("\n")
            first += "  " + " ".join(f"{k}={v}" for k, v in fields.items())
            line = first + ("\n" + rest if rest else "")
        return line


def configure_logging() -> None:
    """Route all logging through one handler. Safe to call more than once."""
    production = os.getenv("ENVIRONMENT", "development").lower() == "production"
    fmt = os.getenv("LOG_FORMAT", "json" if production else "text").lower()
    level = os.getenv("LOG_LEVEL", "INFO").upper()

    handler = logging.StreamHandler()  # stderr; Cloud Run collects both streams
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    handler.addFilter(_RequestIdFilter())
    handler._f1_app_handler = True

    # Replace our own earlier handler and the console handler the MCP library
    # puts on the root logger (which printed every line a second time). Leave
    # any other handler alone: a host or test runner may have added it.
    root = logging.getLogger()
    root.handlers[:] = [
        h for h in root.handlers
        if not getattr(h, "_f1_app_handler", False) and type(h).__name__ != "RichHandler"
    ] + [handler]
    root.setLevel(level)

    # Libraries that install their own handlers would print each event twice;
    # send them through the root handler instead. uvicorn.access is silenced
    # because the request middleware already logs one richer line per request.
    for name in ("uvicorn", "uvicorn.error", "fastmcp", "mcp"):
        lib = logging.getLogger(name)
        lib.handlers.clear()
        lib.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
