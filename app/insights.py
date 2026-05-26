"""Devin-side analytics: consumption + session insights.

Periodically polls /v3/.../consumption and /v3/.../sessions/insights and
caches the latest snapshot in memory. Exposed via /api/insights and rolled
into the dashboard.

Why poll instead of fetch-on-request? The dashboard auto-refreshes every
10s and we don't want to hammer Devin every tick. A 60s cache is plenty
for "is this working?" — the underlying numbers change on the order of
sessions/minute at most.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .config import settings
from .devin_client import get_devin_client
from .metrics import insights_cache_age_seconds, insights_refresh_seconds

log = logging.getLogger(__name__)


_cache: dict[str, Any] = {
    "consumption": None,
    "session_insights": None,
    "fetched_at": None,
    "error": None,
}
_task: asyncio.Task | None = None
_last_error_logged_at = 0.0
_last_error_message: str | None = None
_ERROR_LOG_INTERVAL_SECONDS = 10 * 60


def latest() -> dict[str, Any]:
    return dict(_cache)


def _log_refresh_error(error: str) -> None:
    """Log repeated analytics endpoint failures at a demo-friendly cadence."""
    global _last_error_logged_at, _last_error_message

    now = time.time()
    should_warn = (
        error != _last_error_message
        or now - _last_error_logged_at >= _ERROR_LOG_INTERVAL_SECONDS
    )
    if should_warn:
        log.warning("insights: refresh failed: %s", error)
        _last_error_logged_at = now
        _last_error_message = error
    else:
        log.debug("insights: refresh still failing: %s", error)


async def _refresh_once() -> None:
    devin = get_devin_client()
    t0 = time.perf_counter()
    outcome = "ok"
    try:
        consumption = await devin.get_consumption()
        insights = await devin.get_session_insights()
        _cache["consumption"] = consumption
        _cache["session_insights"] = insights
        _cache["fetched_at"] = time.time()
        _cache["error"] = None
        log.info("insights: refreshed", extra={
            "total_acus": consumption.get("total_acus") if isinstance(consumption, dict) else None,
            "total_sessions": insights.get("total_sessions") if isinstance(insights, dict) else None,
        })
    except Exception as exc:
        outcome = "error"
        error = f"{type(exc).__name__}: {exc}"
        _cache["error"] = error
        _log_refresh_error(error)
    finally:
        insights_refresh_seconds.labels(outcome=outcome).observe(
            time.perf_counter() - t0
        )
        fetched = _cache.get("fetched_at")
        if fetched:
            insights_cache_age_seconds.set(time.time() - fetched)


async def _loop() -> None:
    # Initial fetch quickly so the dashboard has data within ~5s of boot.
    try:
        await asyncio.sleep(2)
        await _refresh_once()
    except Exception:
        log.exception("insights: initial fetch failed")
    while True:
        try:
            await asyncio.sleep(settings.insights_refresh_seconds)
            await _refresh_once()
        except asyncio.CancelledError:
            return
        except Exception:
            log.exception("insights: loop tick failed")


def start_insights_loop() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())


def stop_insights_loop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        _task = None
