"""Structured JSON logging.

We log JSON to stdout so the container's log driver (Datadog, Loki, CloudWatch)
can ingest events without a parser. Every log line carries the orchestrator
event_id when one is in scope, so you can reconstruct the full lifecycle of a
single issue → Devin session → PR from logs alone.
"""

from __future__ import annotations

import logging
import sys

from pythonjsonlogger import jsonlogger

from . import config


class _DropAccessPaths(logging.Filter):
    """Suppress access-log chatter for scrape/probe endpoints."""

    def __init__(self, paths: set[str]):
        super().__init__()
        self.paths = paths

    def filter(self, record: logging.LogRecord) -> bool:
        path = self._path_from_record(record)
        return path not in self.paths

    @staticmethod
    def _path_from_record(record: logging.LogRecord) -> str:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            # uvicorn.access args: client, method, path, http_version, status
            return str(args[2]).split("?", 1)[0]
        msg = record.getMessage()
        for candidate in ("/metrics", "/healthz"):
            if f" {candidate} " in msg or f" {candidate}?" in msg:
                return candidate
        return ""


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(config.settings.log_level)
    # Don't duplicate handlers under uvicorn's auto-reload.
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        fmt = jsonlogger.JsonFormatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s",
            rename_fields={"levelname": "level", "asctime": "timestamp"},
        )
        handler.setFormatter(fmt)
        root.addHandler(handler)

    access_filter = _DropAccessPaths({"/metrics", "/healthz"})
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.addFilter(access_filter)
    for handler in access_logger.handlers:
        handler.addFilter(access_filter)

    # Tame noisy libraries.
    logging.getLogger("httpx").setLevel("WARNING")
    logging.getLogger("apscheduler").setLevel("WARNING")
