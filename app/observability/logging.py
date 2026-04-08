from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable

from .context import get_request_id


class RequestIdFilter(logging.Filter):
    """Attach the current request_id to every log record."""

    def filter(
        self, record: logging.LogRecord
    ) -> bool:  # noqa: D401 - interface method
        # Injects the current context’s request_id into every LogRecord.
        # The JSON formatter then emits it, enabling log correlation
        # without every log call having to add it manually.
        record.request_id = get_request_id()
        return True


class JsonFormatter(logging.Formatter):
    """Render log records as JSON with minimal, structured fields."""

    # Class-level list of standard LogRecord attributes to exclude from extras
    # so we don't duplicate core fields in the structured payload.
    DEFAULT_FIELDS: Iterable[str] = (
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
    )

    def format(self, record: logging.LogRecord) -> str:  # noqa: D401 - interface method
        # record.getMessage() applies %-style formatting using record.args (the log call's arguments).
        message = record.getMessage()
        # payload is the structured JSON base with standard fields.
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
            "request_id": getattr(record, "request_id", None),
        }

        # extra collects non-standard attributes added via logger.info(..., extra=...).
        extra = {
            key: value
            for key, value in record.__dict__.items()
            if key not in self.DEFAULT_FIELDS and not key.startswith("_")
        }
        for key, value in extra.items():
            try:
                # Ensure extra fields are JSON-serializable; fall back to str() if not.
                json.dumps(value)
                payload[key] = value
            except TypeError:
                payload[key] = str(value)

        if record.exc_info:
            # record.exc_info includes exception details for stack traces.
            payload["exc_info"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logger for JSON structured output."""

    root = logging.getLogger()
    if getattr(root, "_json_logging_configured", False):
        return
    # getattr(root, "_json_logging_configured", False) looks up the attribute _json_logging_configured on the root logger object. If it exists, it returns its value; if it doesn’t, it returns the default False. This is used as an idempotency guard so the function can be called multiple times without stacking handlers.

    # StreamHandler with JsonFormatter and RequestIdFilter for structured output.
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestIdFilter())

    # Root logger propagation ensures all child loggers flow through this handler.
    root.handlers = [handler]
    root.setLevel(
        level
    )  # sets the logging threshold on the root logger. Only log records at that level or higher will be processed. For example, INFO allows INFO/WARNING/ERROR/CRITICAL through; DEBUG allows everything; WARNING drops INFO/DEBUG.
    root._json_logging_configured = True
