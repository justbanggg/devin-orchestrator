"""FastAPI application entry point (v3).

Wires together:
  /                  -- dashboard
  /dashboard         -- dashboard (alias)
  /webhooks/github   -- GitHub webhook receiver
  /metrics           -- Prometheus exposition
  /api/status        -- JSON snapshot for programmatic clients
  /api/runs          -- list runs (debug)
  /api/scan          -- POST: manually fire a scanner pass
  /api/findings      -- POST: manually enqueue a finding (demo helper)
  /api/demo/batch    -- POST: deterministic demo batch without checkout
  /api/insights      -- GET: cached Devin consumption + session insights
  /api/bootstrap     -- POST: idempotently (re)create org primitives
  /healthz           -- liveness probe

Startup order matters:
  1. Configure logging, init DB (schema + migrations).
  2. Reconcile the in-flight gauge from any active runs left by a previous
     process.
  3. Start the scheduler (cron scans), start the insights refresh loop.
  4. If DEVIN_BOOTSTRAP_ON_START is unset and the cache exists, no-op;
     otherwise ensure_bootstrap() seeds playbooks, knowledge, and secrets.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import (
    bootstrap,
    config,
    dashboard,
    datadog_webhook,
    db,
    insights,
    orchestrator,
    scanner,
    webhook,
)
from .devin_client import get_devin_client, shutdown_devin_client
from .logging_config import setup_logging
from .metrics import REGISTRY, runs_in_flight
from .models import Finding, FindingType

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    db.init_db()

    in_flight = len(db.list_active_runs())
    if in_flight:
        runs_in_flight.inc(in_flight)

    # Best-effort bootstrap. We log and continue on failure so a missing
    # org secret doesn't prevent the dashboard from booting.
    try:
        await bootstrap.ensure_bootstrap()
    except Exception:
        log.exception("bootstrap: failed, continuing without org primitives")

    scanner.start_scheduler()
    insights.start_insights_loop()

    log.info(
        "orchestrator: booted (v3)",
        extra={
            "mock": config.settings.devin_mock,
            "repo": config.settings.github_repo,
            "org": config.settings.devin_org_id,
            "cron": config.settings.scanner_cron,
            "playbook_cve": config.settings.devin_playbook_cve,
            "playbook_ruff": config.settings.devin_playbook_ruff,
            "knowledge_count": len(bootstrap.knowledge_ids_list()),
            "batch_mode": config.settings.scanner_batch_mode,
        },
    )
    try:
        yield
    finally:
        scanner.stop_scheduler()
        insights.stop_insights_loop()
        await shutdown_devin_client()


app = FastAPI(
    title="Devin Orchestrator",
    version="0.2.0",
    description="Event-driven remediation pipeline backed by the Devin v3 API.",
    lifespan=lifespan,
)

app.include_router(webhook.router)
app.include_router(datadog_webhook.router)
app.include_router(dashboard.router)


@app.get("/healthz")
async def healthz() -> dict:
    return {
        "ok": True,
        "mock": config.settings.devin_mock,
        "version": "0.2.0",
        "api": "v3",
        "org": config.settings.devin_org_id,
    }


@app.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/status")
async def api_status() -> dict:
    s = db.stats()
    active = [r.model_dump(mode="json") for r in db.list_active_runs()]
    return {
        "mock": config.settings.devin_mock,
        "api": "v3",
        "org": config.settings.devin_org_id,
        "repo": config.settings.github_repo,
        "playbooks": {
            "cve": config.settings.devin_playbook_cve,
            "ruff": config.settings.devin_playbook_ruff,
        },
        "knowledge_ids": bootstrap.knowledge_ids_list(),
        "stats": s,
        "active_runs": active,
    }


@app.get("/api/runs")
async def api_runs(limit: int = 100) -> dict:
    runs = db.list_runs(limit=limit)
    return {"runs": [r.model_dump(mode="json") for r in runs]}


@app.post("/api/scan")
async def api_scan() -> dict:
    return await scanner.run_scan_once()


@app.post("/api/findings")
async def api_findings(finding: Finding) -> JSONResponse:
    run = await orchestrator.handle_finding(finding)
    if run is None:
        return JSONResponse({"deduped": True}, status_code=200)
    return JSONResponse(
        {"run_id": run.id, "status": run.status.value, "playbook_id": run.playbook_id},
        status_code=202,
    )


@app.post("/api/demo/batch")
async def api_demo_batch() -> JSONResponse:
    """Queue a deterministic CVE batch for demos without a local checkout.

    The real scanner still lives at /api/scan and reads /workspace/superset.
    This endpoint exists so the recorded demo can reliably show
    advanced_mode=batch on a clean laptop.
    """
    await bootstrap.ensure_bootstrap()
    findings = _demo_batch_findings()
    run = await orchestrator.handle_batch(findings)
    if run is None:
        return JSONResponse({"deduped": True, "count": len(findings)}, status_code=200)
    return JSONResponse(
        {
            "run_id": run.id,
            "status": run.status.value,
            "playbook_id": run.playbook_id,
            "count": len(findings),
        },
        status_code=202,
    )


@app.get("/api/insights")
async def api_insights() -> dict:
    return insights.latest()


@app.post("/api/bootstrap")
async def api_bootstrap() -> dict:
    """Re-run bootstrap on demand (e.g., after secret rotation)."""
    return await bootstrap.ensure_bootstrap()


@app.get("/api/sessions/{session_id}/messages")
async def api_session_messages(session_id: str) -> dict:
    """Lazy-loaded by the dashboard drawer to show Devin's reasoning trace."""
    devin = get_devin_client()
    try:
        msgs = await devin.list_session_messages(session_id)
    except Exception as exc:
        return {"messages": [], "error": f"{type(exc).__name__}: {exc}"}
    return {"messages": msgs}


@app.post("/api/demo/reset")
async def api_demo_reset() -> dict:
    """Wipe runs + findings so the Loom can be re-recorded cleanly.

    Bootstrap cache is preserved — we keep the playbook/knowledge/secret IDs
    so we don't re-create them in Devin on every reset. Add ?bootstrap=1 to
    also blow away the bootstrap cache (will re-create org primitives next
    boot).
    """
    import os
    from .db import _connect
    with _connect() as conn:
        conn.execute("DELETE FROM runs")
        conn.execute("DELETE FROM findings")
    # Reset Prometheus in-flight gauge to match the now-empty DB.
    runs_in_flight._value.set(0) if hasattr(runs_in_flight, "_value") else None
    log.info("demo: state reset")
    return {"reset": True, "db": config.settings.db_path, "bootstrap_kept": True}


def _demo_batch_findings() -> list[Finding]:
    return [
        Finding(
            type=FindingType.cve,
            title="CVE: bump jinja2 3.0.0 -> 3.1.5",
            package="jinja2",
            current_version="3.0.0",
            fixed_version="3.1.5",
            cve_id="CVE-2024-56326",
            severity="high",
            source="demo-batch",
        ),
        Finding(
            type=FindingType.cve,
            title="CVE: bump cryptography 41.0.0 -> 44.0.1",
            package="cryptography",
            current_version="41.0.0",
            fixed_version="44.0.1",
            cve_id="CVE-2024-12797",
            severity="high",
            source="demo-batch",
        ),
        Finding(
            type=FindingType.cve,
            title="CVE: bump sqlalchemy 1.4.46 -> 1.4.52",
            package="sqlalchemy",
            current_version="1.4.46",
            fixed_version="1.4.52",
            cve_id="GHSA-4xj7-7p36-7vrh",
            severity="medium",
            source="demo-batch",
        ),
        Finding(
            type=FindingType.cve,
            title="CVE: bump werkzeug 3.0.0 -> 3.0.6",
            package="werkzeug",
            current_version="3.0.0",
            fixed_version="3.0.6",
            cve_id="CVE-2024-49767",
            severity="high",
            source="demo-batch",
        ),
    ]
