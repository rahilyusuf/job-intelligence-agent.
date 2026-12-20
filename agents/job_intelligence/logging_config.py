"""Application logging shared by the agent and its lookup path."""

import json
import logging
import os
from datetime import UTC, datetime
from threading import Lock
from time import perf_counter_ns

logger = logging.getLogger("job_intelligence.application")

_SERVICE = "job-intelligence-agent"
_HANDLER_NAME = "job-intelligence-application"
_SETUP_LOCK = Lock()
_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}
_METADATA = (
    "tool",
    "operation",
    "status",
    "outcome",
    "duration_ms",
    "row_count",
    "error_code",
    "exception_type",
)
_SAFE_EXCEPTION_TYPES = (
    FileNotFoundError,
    OSError,
    PermissionError,
    RuntimeError,
    TimeoutError,
    TypeError,
    ValueError,
)


class _ApplicationFormatter(logging.Formatter):
    def __init__(self, output_format: str) -> None:
        super().__init__()
        self.output_format = output_format

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, UTC).isoformat(
            timespec="milliseconds"
        )
        metadata = {
            key: record.__dict__[key] for key in _METADATA if key in record.__dict__
        }
        if self.output_format == "json":
            return json.dumps(
                {
                    "timestamp": timestamp,
                    "severity": record.levelname,
                    "service": _SERVICE,
                    "event": record.msg,
                    **metadata,
                }
            )
        fields = [timestamp, record.levelname, _SERVICE, record.msg]
        fields.extend(f"{key}={value}" for key, value in metadata.items())
        return " ".join(fields)


def configure_logging() -> None:
    """Install the application handler once, after ADK loads the environment."""
    with _SETUP_LOCK:
        if any(handler.name == _HANDLER_NAME for handler in logger.handlers):
            return

        environment = os.getenv("APP_ENV", "development").strip().lower()
        default_format = "json" if environment == "production" else "console"
        output_format = os.getenv("LOG_FORMAT", default_format).strip().lower()
        if output_format not in ("console", "json"):
            output_format = default_format
        level = os.getenv("LOG_LEVEL", "INFO").strip().upper()

        handler = logging.StreamHandler()
        handler.set_name(_HANDLER_NAME)
        handler.setFormatter(_ApplicationFormatter(output_format))
        logger.setLevel(_LEVELS.get(level, logging.INFO))
        logger.propagate = False
        logger.addHandler(handler)


def elapsed_ms(start_ns: int) -> float:
    return round((perf_counter_ns() - start_ns) / 1_000_000, 3)


def safe_exception_type(error: Exception) -> str:
    for error_type in _SAFE_EXCEPTION_TYPES:
        if type(error) is error_type:
            return error_type.__name__
    return "Exception"
