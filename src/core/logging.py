from __future__ import annotations

import logging
import sys
from contextvars import ContextVar

from src.core.config import settings

trace_id_var: ContextVar[str] = ContextVar("trace_id", default="-")

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | trace_id=%(trace_id)s | %(message)s"


class TraceIdFilter(logging.Filter):
    """Inject the active request trace_id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = trace_id_var.get("-")
        return True


def setup_logging() -> logging.Logger:
    """Configure application-wide semi-structured stdout logging."""
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    handler.addFilter(TraceIdFilter())

    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    return logging.getLogger("express_delivery")


logger = setup_logging()
