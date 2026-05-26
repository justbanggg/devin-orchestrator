"""Orchestrator — the core event handler.

Lifecycle of a single finding:

    Finding ─► dedupe ─► create Run (queued) ─► create Devin v3 session
        └──────────────────────────────────────────────►  ─► poll until terminal
                                                             └►  update Run + metrics
                                                             └►  parse structured output
                                                             └►  comment on GitHub issue

v3 upgrade:
  * Session creation passes playbook_id, knowledge_ids, secret_ids,
    structured_output_schema, and create_as_user_id.
  * Polling reads v3 status (new/claimed/running/exit/error/suspended/
    resuming) and status_detail (working/waiting_for_user/.../
    out_of_credits/...).
  * acus_consumed is sampled live and persisted on every poll.
  * pull_requests is a list; we keep both primary url and full list.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from . import config, db, github_client
from .bootstrap import knowledge_ids_list
from .events import emit_event
from .devin_client import (
    ACTIVE_STATUSES,
    SUSPENDED_STATUS,
    TERMINAL_STATUSES,
    get_devin_client,
)
from .metrics import (
    acus_total,
    dedupe_total,
    devin_session_acus_consumed,
    findings_pending,
    findings_total,
    prs_total,
    runs_in_flight,
    runs_total,
    session_duration,
    status_detail_total,
    time_to_pr_seconds,
)
from .models import Finding, FindingType, Run, RunStatus
from .schemas import schema_for

# ddtrace is auto-instrumented via `ddtrace-run` in the Dockerfile, so
# httpx + fastapi + sqlite3 calls already produce spans. We add custom
# spans + tags for orchestrator phases so a single trace covers
# webhook → spawn → poll → terminal. `tracer` is a no-op if ddtrace is
# not installed (e.g. during unit tests).
try:
    from ddtrace import tracer  # type: ignore
except Exception:  # pragma: no cover - ddtrace optional
    class _NoopSpan:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def set_tag(self, *a, **k):
            return None
        def set_tags(self, *a, **k):
            return None

    class _NoopTracer:
        def trace(self, *a, **k):
            return _NoopSpan()
        def current_trace_context(self):
            return None
        def context_provider(self):
            class _CP:
                def activate(self, *_a, **_k):
                    return None
            return _CP()
    tracer = _NoopTracer()  # type: ignore

log = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 15
MAX_POLL_DURATION_SECONDS = 60 * 60 * 2


# v3 status_detail values that indicate the session can't recover on its
# own. We treat these as terminal-failure causes even before the session
# enum flips to `error` or `exit`.
HARD_SUSPEND_REASONS = {
    "usage_limit_exceeded",
    "out_of_credits",
    "payment_declined",
    "org_usage_limit_exceeded",
    "error",
}


def _playbook_for(finding_type: FindingType) -> str | None:
    if finding_type == FindingType.cve and config.settings.devin_playbook_cve:
        return config.settings.devin_playbook_cve
    if finding_type == FindingType.ruff and config.settings.devin_playbook_ruff:
        return config.settings.devin_playbook_ruff
    if finding_type == FindingType.incident and config.settings.devin_playbook_incident:
        return config.settings.devin_playbook_incident
    return None


def _secret_ids() -> list[str]:
    return [config.settings.devin_secret_github] if config.settings.devin_secret_github else []


def _build_prompt(finding: Finding) -> str:
    """Lean prompt — playbooks carry the heavy procedural detail.

    When a playbook is referenced, the prompt only needs to convey the
    specific finding payload; Devin pulls the rest from the playbook
    content + knowledge notes.
    """
    if finding.type == FindingType.cve:
        return (
            f"Remediate {finding.cve_id} in {config.settings.github_repo}.\n"
            f"Package: {finding.package}\n"
            f"Current: {finding.current_version}\n"
            f"Fixed:   {finding.fixed_version}\n"
            f"Severity: {finding.severity}\n"
            f"Follow the CVE-bump playbook. Return structured output per schema."
        )
    if finding.type == FindingType.ruff:
        return (
            f"Fix ruff {finding.title} at {finding.file_path}:{finding.line} "
            f"in {config.settings.github_repo}.\n"
            f"Message: {finding.body}\n"
            f"Follow the ruff playbook. Return structured output per schema."
        )
    if finding.type == FindingType.incident:
        lines = [
            f"Triage a production incident in {config.settings.github_repo}.",
            f"Monitor: {finding.monitor_name}",
            f"Service: {finding.service}",
            f"Environment: {finding.env}",
            f"Priority: {finding.priority}",
            f"Metric value at fire time: {finding.metric_value}",
        ]
        if finding.suspected_change:
            lines.append(f"Suspected change: {finding.suspected_change}")
        if finding.datadog_link:
            lines.append(f"Incident link: {finding.datadog_link}")
        lines.append(
            "Follow the incident-triage playbook. Return structured output "
            "per schema."
        )
        return "\n".join(lines)
    return f"{finding.title}\n\n{finding.body}"


def _refresh_pending_gauge() -> None:
    """Recompute the queue-depth gauge from SQLite.

    Cheap: one SELECT count(*). Called whenever the lifecycle transitions
    so the dashboard tile reflects reality without a separate poller.
    """
    try:
        active = len(db.list_active_runs())
        findings_pending.set(active)
    except Exception:
        # Never let metric instrumentation break the orchestrator.
        log.exception("metrics: failed to refresh findings_pending gauge")


def _devin_user_id_for(actor: str | None) -> str | None:
    """Resolve a GitHub login to a Devin user_id.

    In mock mode we just pass through the login. In live mode you'd cache
    a lookup from GET /v3/organizations/{org}/users keyed by external
    identity. We expose the seam now and document the lookup as a TODO.
    """
    if not actor:
        return None
    # TODO(live): replace with a cached lookup against /v3/.../users.
    # For mock + initial live runs we just attribute by the GitHub handle.
    return f"user_{actor}"


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------

async def handle_finding(
    finding: Finding,
    *,
    github_issue_number: int | None = None,
) -> Run | None:
    """Entry point used by webhook + scanner + /api/findings."""

    findings_total.labels(
        finding_type=finding.type.value, source=finding.source
    ).inc()

    with tracer.trace(
        "orchestrator.handle_finding",
        service="devin-orchestrator",
        resource=finding.type.value,
    ) as span:
        span.set_tag("finding.type", finding.type.value)
        span.set_tag("finding.source", finding.source)
        span.set_tag("finding.actor", finding.triggering_actor or "none")

        is_new_finding = db.upsert_finding(finding)
        fp = finding.fingerprint()
        span.set_tag("finding.fingerprint", fp)

        existing = db.find_existing_run(fp)
        if existing is not None:
            dedupe_total.labels(finding_type=finding.type.value).inc()
            span.set_tag("dedupe", True)
            span.set_tag("dedupe.existing_run_id", existing.id)
            log.info(
                "orchestrator: dedupe — existing run, skipping",
                extra={
                    "fingerprint": fp,
                    "existing_run_id": existing.id,
                    "existing_status": existing.status.value,
                },
            )
            return None

        run = Run(
            id=f"run-{uuid.uuid4().hex[:12]}",
            fingerprint=fp,
            finding_type=finding.type,
            title=finding.title,
            github_issue_number=github_issue_number,
            status=RunStatus.queued,
            triggering_actor=finding.triggering_actor,
            playbook_id=_playbook_for(finding.type),
        )
        db.insert_run(run)
        span.set_tag("run.id", run.id)
        span.set_tag("run.playbook_id", run.playbook_id or "none")
        log.info(
            "orchestrator: queued run",
            extra={
                "run_id": run.id,
                "fingerprint": fp,
                "finding_type": finding.type.value,
                "playbook_id": run.playbook_id,
                "triggering_actor": run.triggering_actor,
                "new_finding": is_new_finding,
            },
        )
        _refresh_pending_gauge()

        # Propagate the current trace context into the background task so the
        # webhook span and the _drive_run span belong to the same trace.
        # `tracer.current_trace_context()` returns None when ddtrace is the
        # no-op fallback — _drive_run handles that.
        trace_ctx = None
        try:
            trace_ctx = tracer.current_trace_context()
        except Exception:
            trace_ctx = None

    asyncio.create_task(_drive_run(run, finding, trace_ctx=trace_ctx))
    return run


async def handle_batch(findings: list[Finding]) -> Run | None:
    """Spawn a single batch session (advanced_mode=batch) for N findings.

    Used by the scanner when SCANNER_BATCH_MODE=1. We materialise one
    parent Run that owns the children; the children are not first-class
    Runs in our DB (Devin tracks them on its side via child_session_ids).
    The parent Run carries the rollup status.
    """
    if not findings:
        return None
    by_type = {f.type for f in findings}
    if len(by_type) != 1:
        # Mixed types — fall back to the per-finding path. Batch mode
        # makes sense only when every child shares a playbook.
        for f in findings:
            await handle_finding(f)
        return None
    ftype = next(iter(by_type))
    playbook = _playbook_for(ftype)
    if not playbook:
        # No playbook yet (bootstrap not run) — fall back to per-finding.
        for f in findings:
            await handle_finding(f)
        return None

    # Dedupe: only include findings we haven't already queued.
    fresh = [f for f in findings if db.find_existing_run(f.fingerprint()) is None]
    if not fresh:
        log.info("orchestrator: batch — all findings deduped, no run created")
        return None

    fp = "batch-" + ",".join(sorted(f.fingerprint() for f in fresh))[:48]
    run = Run(
        id=f"run-{uuid.uuid4().hex[:12]}",
        fingerprint=fp,
        finding_type=ftype,
        title=f"Batch: {len(fresh)} {ftype.value} findings",
        status=RunStatus.queued,
        playbook_id=playbook,
        is_batch_parent=True,
    )
    db.insert_run(run)
    for f in fresh:
        db.upsert_finding(f)
    log.info(
        "orchestrator: queued batch run",
        extra={"run_id": run.id, "n": len(fresh), "playbook_id": playbook},
    )
    asyncio.create_task(_drive_batch_run(run, fresh))
    return run


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------

async def _drive_run(run: Run, finding: Finding, *, trace_ctx=None) -> None:
    """Lifecycle driver for a single-finding session."""

    # Re-attach the caller's trace context so this background coroutine's
    # spans link to the originating webhook trace.
    if trace_ctx is not None:
        try:
            tracer.context_provider().activate(trace_ctx)
        except Exception:
            pass

    runs_in_flight.inc()
    started_at = datetime.now(timezone.utc)
    devin = get_devin_client()
    # `_pr_first_seen_at` is set on the `Run` instance by the polling
    # loop the moment a PR URL first appears in the v3 response. Used to
    # compute time-to-PR in the finally block.
    pr_first_seen_at: datetime | None = None
    _ = pr_first_seen_at  # silence unused-variable; we read from getattr below

    try:
      with tracer.trace(
          "orchestrator.drive_run",
          service="devin-orchestrator",
          resource=finding.type.value,
      ) as run_span:
        run_span.set_tag("run.id", run.id)
        run_span.set_tag("finding.type", finding.type.value)
        run_span.set_tag("finding.source", finding.source)
        run_span.set_tag("run.playbook_id", run.playbook_id or "none")

        title = f"[orchestrator] {finding.title[:80]}"
        tags = ["devin-orchestrator", finding.type.value, finding.source]

        created = await devin.create_session(
            prompt=_build_prompt(finding),
            title=title,
            tags=tags,
            playbook_id=run.playbook_id,
            knowledge_ids=knowledge_ids_list() or None,
            secret_ids=_secret_ids() or None,
            structured_output_schema=schema_for(finding.type.value),
            create_as_user_id=_devin_user_id_for(finding.triggering_actor),
            max_acu_limit=config.settings.devin_max_acu,
            repos=[config.settings.github_repo] if "/" in config.settings.github_repo else None,
            attachment_urls=_attachment_urls_for(finding) or None,
        )
        run.devin_session_id = created["session_id"]
        run.devin_session_url = created.get("url")
        run.devin_user_id = created.get("user_id")
        run.status = RunStatus.running
        db.update_run(run)

        log.info(
            "orchestrator: session created",
            extra={
                "run_id": run.id,
                "session_id": run.devin_session_id,
                "playbook_id": run.playbook_id,
                "devin_user_id": run.devin_user_id,
            },
        )

        if run.github_issue_number is not None:
            await _safe_comment(
                run.github_issue_number,
                f"Spawned Devin session: {run.devin_session_url}\n\n"
                f"Tracking as orchestrator run `{run.id}`. "
                f"Playbook: `{run.playbook_id or '(none)'}`.",
            )

        await _poll_until_terminal(devin, run)

    except Exception as exc:
        log.exception("orchestrator: run failed")
        run.status = RunStatus.failed
        run.last_error = f"{type(exc).__name__}: {exc}"

    finally:
        runs_in_flight.dec()
        db.update_run(run)
        _refresh_pending_gauge()
        ended_at = datetime.now(timezone.utc)
        duration_s = (ended_at - started_at).total_seconds()
        session_duration.labels(status=run.status.value).observe(duration_s)
        runs_total.labels(
            status=run.status.value, finding_type=run.finding_type.value
        ).inc()
        if run.acu_used:
            acus_total.labels(finding_type=run.finding_type.value).inc(run.acu_used)
            devin_session_acus_consumed.labels(
                finding_type=run.finding_type.value,
                status=run.status.value,
            ).observe(run.acu_used)
        if run.pr_url:
            prs_total.labels(
                playbook_id=run.playbook_id or "none",
                finding_type=run.finding_type.value,
            ).inc()
            # Time-to-PR: the SLI a VPE actually cares about. We use the
            # PR-first-seen instant rather than the terminal time so a
            # session that polls for a while after opening the PR doesn't
            # inflate the number.
            tt_pr_at = getattr(run, "_pr_first_seen_at", None) or ended_at
            time_to_pr_seconds.labels(
                finding_type=run.finding_type.value,
                source=finding.source,
            ).observe((tt_pr_at - started_at).total_seconds())
        if run.status_detail:
            status_detail_total.labels(
                status_detail=run.status_detail,
                finding_type=run.finding_type.value,
            ).inc()
        log.info(
            "orchestrator: run terminal",
            extra={
                "run_id": run.id,
                "status": run.status.value,
                "status_detail": run.status_detail,
                "pr_url": run.pr_url,
                "acu_used": run.acu_used,
                "duration_s": duration_s,
            },
        )
        if run.github_issue_number is not None:
            await _safe_comment(run.github_issue_number, _final_comment(run))
        # Post a DD event so the run shows up in Datadog's event stream and
        # can overlay on dashboard widgets / drive event-based monitors.
        _emit_terminal_event(run, duration_s)


def _emit_terminal_event(run: Run, duration_s: float) -> None:
    if run.status == RunStatus.succeeded:
        alert_type = "success"
    elif run.status_detail in {"out_of_credits", "usage_limit_exceeded",
                                "payment_declined", "org_usage_limit_exceeded"}:
        alert_type = "warning"
    else:
        alert_type = "error"
    body = [
        f"finding={run.finding_type.value}",
        f"status={run.status.value}",
    ]
    if run.status_detail:
        body.append(f"detail={run.status_detail}")
    if run.acu_used is not None:
        body.append(f"acus={run.acu_used}")
    if run.pr_url:
        body.append(f"pr={run.pr_url}")
    if run.devin_session_url:
        body.append(f"session={run.devin_session_url}")
    body.append(f"duration_s={int(duration_s)}")
    emit_event(
        title=f"Devin run {run.id} {run.status.value}",
        text=" · ".join(body),
        alert_type=alert_type,
        aggregation_key=f"run:{run.id}",
        tags=[
            f"finding_type:{run.finding_type.value}",
            f"status:{run.status.value}",
            f"status_detail:{run.status_detail or 'none'}",
            f"playbook:{run.playbook_id or 'none'}",
            f"actor:{run.triggering_actor or 'none'}",
        ],
    )


def _attachment_urls_for(finding: Finding) -> list[str]:
    """Return file-like attachments safe for Devin's attachment URL field.

    Datadog monitor/event pages are web app URLs, not downloadable file
    attachments. Devin rejects those as `attachment_urls`, so incident links stay
    in the prompt/GitHub issue body instead.
    """
    if finding.type == FindingType.incident:
        return []
    return finding.attachment_urls


async def _drive_batch_run(run: Run, findings: list[Finding]) -> None:
    """Lifecycle driver for a batch (parent) session."""
    runs_in_flight.inc()
    started_at = datetime.now(timezone.utc)
    devin = get_devin_client()

    try:
        # Compose a single prompt that enumerates the children.
        bullets = []
        for i, f in enumerate(findings, 1):
            bullets.append(
                f"{i}. [{f.type.value}] {f.title}"
                + (f" — {f.cve_id}" if f.cve_id else "")
            )
        prompt = (
            f"Batch remediation for {config.settings.github_repo}.\n\n"
            f"Spawn a child session per item below; follow the configured "
            f"playbook for each. Return when all children terminate.\n\n"
            + "\n".join(bullets)
        )

        created = await devin.create_session(
            prompt=prompt,
            title=f"[orchestrator] {run.title}",
            tags=["devin-orchestrator", "batch", run.finding_type.value],
            advanced_mode="batch",
            child_playbook_id=run.playbook_id,
            bypass_approval=True,
            knowledge_ids=knowledge_ids_list() or None,
            secret_ids=_secret_ids() or None,
            structured_output_schema=schema_for(run.finding_type.value),
            max_acu_limit=config.settings.devin_max_acu * len(findings),
        )
        run.devin_session_id = created["session_id"]
        run.devin_session_url = created.get("url")
        run.child_session_ids = created.get("child_session_ids") or []
        run.status = RunStatus.running
        db.update_run(run)

        log.info(
            "orchestrator: batch session created",
            extra={
                "run_id": run.id,
                "session_id": run.devin_session_id,
                "children": len(run.child_session_ids),
            },
        )

        await _poll_until_terminal(devin, run)

    except Exception as exc:
        log.exception("orchestrator: batch run failed")
        run.status = RunStatus.failed
        run.last_error = f"{type(exc).__name__}: {exc}"

    finally:
        runs_in_flight.dec()
        db.update_run(run)
        _refresh_pending_gauge()
        ended_at = datetime.now(timezone.utc)
        duration_s = (ended_at - started_at).total_seconds()
        session_duration.labels(status=run.status.value).observe(duration_s)
        if run.acu_used:
            acus_total.labels(finding_type=run.finding_type.value).inc(run.acu_used)
            devin_session_acus_consumed.labels(
                finding_type=run.finding_type.value,
                status=run.status.value,
            ).observe(run.acu_used)
        if run.status_detail:
            status_detail_total.labels(
                status_detail=run.status_detail,
                finding_type=run.finding_type.value,
            ).inc()
        log.info(
            "orchestrator: batch run terminal",
            extra={
                "run_id": run.id,
                "session_id": run.devin_session_id,
                "status": run.status.value,
                "status_detail": run.status_detail,
                "children": len(run.child_session_ids),
                "acu_used": run.acu_used,
                "duration_s": duration_s,
            },
        )
        runs_total.labels(
            status=run.status.value, finding_type=run.finding_type.value
        ).inc()
        _emit_terminal_event(run, duration_s)


# ---------------------------------------------------------------------------
# Polling
# ---------------------------------------------------------------------------

async def _poll_until_terminal(devin, run: Run) -> None:
    """Poll a session until terminal, persisting v3 fields each tick."""
    elapsed = 0
    last_status: str | None = None
    last_status_detail: str | None = None
    last_child_count = len(run.child_session_ids)
    last_progress_log_at = 0
    while elapsed < MAX_POLL_DURATION_SECONDS:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        elapsed += POLL_INTERVAL_SECONDS

        detail = await devin.get_session(run.devin_session_id)
        status = (detail.get("status") or "").lower()
        status_detail = detail.get("status_detail")
        run.status_detail = status_detail
        run.acu_used = detail.get("acus_consumed", run.acu_used)
        prs = detail.get("pull_requests") or []
        if prs:
            new_pr = run.pr_url is None
            run.pr_urls = [p.get("pr_url") for p in prs if p.get("pr_url")]
            run.pr_url = run.pr_urls[0] if run.pr_urls else None
            if new_pr and run.pr_url:
                # Capture the moment the PR first becomes visible so the
                # caller can record time-to-PR cleanly in the finally block.
                setattr(run, "_pr_first_seen_at", datetime.now(timezone.utc))
        if detail.get("child_session_ids"):
            run.child_session_ids = detail["child_session_ids"]
        if detail.get("structured_output"):
            run.structured_output = detail["structured_output"]

        child_count = len(run.child_session_ids)
        should_log_progress = (
            status != last_status
            or status_detail != last_status_detail
            or child_count != last_child_count
            or (prs and new_pr)
            or elapsed - last_progress_log_at >= 60
        )
        if should_log_progress:
            log.info(
                "orchestrator: devin progress",
                extra={
                    "run_id": run.id,
                    "session_id": run.devin_session_id,
                    "status": status,
                    "status_detail": status_detail,
                    "acu_used": run.acu_used,
                    "pr_url": run.pr_url,
                    "children": child_count,
                    "elapsed_s": elapsed,
                },
            )
            last_status = status
            last_status_detail = status_detail
            last_child_count = child_count
            last_progress_log_at = elapsed

        # Persist progress on every tick so the dashboard stays live.
        db.update_run(run)

        if status in TERMINAL_STATUSES:
            return _finalise(run, status, status_detail)

        if status == SUSPENDED_STATUS:
            # Hard reasons → fail fast. Soft reasons → one auto-nudge then keep polling.
            if status_detail in HARD_SUSPEND_REASONS:
                run.status = RunStatus.failed
                run.last_error = f"suspended: {status_detail}"
                log.warning(
                    "orchestrator: devin hard suspended",
                    extra={
                        "run_id": run.id,
                        "session_id": run.devin_session_id,
                        "status_detail": status_detail,
                        "acu_used": run.acu_used,
                    },
                )
                return
            if status_detail in {"waiting_for_user", "inactivity"}:
                run.status = RunStatus.suspended
                db.update_run(run)
                log.warning(
                    "orchestrator: devin soft suspended, nudging",
                    extra={
                        "run_id": run.id,
                        "session_id": run.devin_session_id,
                        "status_detail": status_detail,
                        "acu_used": run.acu_used,
                    },
                )
                await devin.send_message(
                    run.devin_session_id,
                    "Please proceed using your best judgement. If a human decision "
                    "is required, summarise the question in the PR description and "
                    "open the PR as a draft.",
                )
        elif status in ACTIVE_STATUSES:
            run.status = RunStatus.running

    # Timeout.
    run.status = RunStatus.expired
    run.last_error = "Polling timeout exceeded"
    log.error(
        "orchestrator: devin polling timeout",
        extra={
            "run_id": run.id,
            "session_id": run.devin_session_id,
            "elapsed_s": elapsed,
            "acu_used": run.acu_used,
        },
    )


def _finalise(run: Run, status: str, status_detail: str | None) -> None:
    """Set the final Run status given v3 terminal status + detail."""
    if status == "exit":
        # Trust structured output if present; fall back to PR presence.
        if run.structured_output and run.structured_output.get("status") == "fixed":
            run.status = RunStatus.succeeded
        elif run.pr_url:
            run.status = RunStatus.succeeded
        else:
            run.status = RunStatus.failed
            run.last_error = run.last_error or "Devin exited without a PR"
    else:  # "error"
        run.status = RunStatus.failed
        run.last_error = (
            f"Devin errored: {status_detail}" if status_detail else "Devin errored"
        )


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------

def _final_comment(run: Run) -> str:
    lines = [f"Devin run `{run.id}` finished with status `{run.status.value}`."]
    if run.status_detail:
        lines.append(f"Status detail: `{run.status_detail}`.")
    if run.acu_used is not None:
        lines.append(f"ACUs consumed: **{run.acu_used}**.")
    if run.pr_urls:
        for u in run.pr_urls:
            lines.append(f"PR: {u}")
    elif run.last_error:
        lines.append(f"Reason: {run.last_error}")
    if run.structured_output:
        s = run.structured_output
        if s.get("summary"):
            lines.append("")
            lines.append(f"> {s['summary']}")
    lines.append(f"\nSession: {run.devin_session_url}")
    return "\n".join(lines)


async def _safe_comment(issue_number: int, body: str) -> None:
    try:
        await github_client.comment_on_issue(issue_number, body)
    except Exception:
        log.exception("github: failed to comment on issue %s", issue_number)
