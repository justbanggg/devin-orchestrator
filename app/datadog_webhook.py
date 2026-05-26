"""Datadog webhook receiver.

A Datadog monitor — typically an APM error-rate or SLO burn — fires its
configured webhook integration at us. We translate that alert into a
GitHub issue with the `devin-fix` label and machine-readable markers, then
enqueue the same finding directly so the demo does not depend on GitHub
emitting a second `issues.labeled` event for labels supplied at issue
creation time.

Why still file the issue?

  1. GitHub issue is the durable audit artifact a human can review.
  2. The direct enqueue reuses the same orchestrator entry point as GitHub,
     so dedupe, retry policy, and dashboard state stay in one place.
  3. Touches *two* of the spec's trigger categories in one flow: webhook
     (Datadog inbound) and ticket creation (GitHub outbound).

Datadog's webhook integration lets you template the payload. We assume a
JSON body with these fields (configurable in Datadog's webhook UI):

    {
      "alert_id":      "superset-33304-demo",
      "monitor_name":  "Superset · Swagger OpenAPI broken behind route prefix",
      "service":       "superset-web",
      "env":           "production",
      "priority":      "P2",
      "event_type":    "triggered",        // triggered | recovered
      "snapshot":      "https://github.com/apache/superset/issues/33304",
      "link":          "https://github.com/apache/superset/issues/33304",
      "tags":          "service:superset-web,env:production,github_issue:33304",
      "message":       "Swagger UI requests /api/v1/_openapi instead of /prefix/api/v1/_openapi.",
      "metric_value":  "18",
      "suspected_change": "SUPERSET_APP_ROOT=/prefix path handling"  // optional
    }

Signature verification: Datadog signs the body when you configure a
`Webhook secret` in the integration. We HMAC-verify it the same way we do
GitHub webhooks. If the secret isn't set, we accept unsigned requests
with a warning (demo mode).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request

from . import github_client, orchestrator
from .config import settings
from .events import emit_event
from .metrics import webhook_latency_seconds, webhook_total
from .models import Finding, FindingType

log = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/datadog")
async def datadog_webhook(
    request: Request,
    x_datadog_signature: str | None = Header(default=None),
) -> dict[str, Any]:
    t0 = time.perf_counter()
    result = "accepted"
    try:
        raw = await request.body()
        try:
            _verify_signature(raw, x_datadog_signature)
        except HTTPException:
            result = "invalid_signature"
            raise
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            result = "bad_payload"
            raise HTTPException(400, "invalid JSON body")

        event_type = (payload.get("event_type") or "").lower()
        if event_type not in {"triggered", "alert", ""}:
            result = "ignored"
            log.info(
                "datadog: ignoring event",
                extra={"event_type": event_type, "alert_id": payload.get("alert_id")},
            )
            return {"ignored": True, "event_type": event_type}

        issue = await _create_issue_for_alert(payload)
        issue_number = issue.get("number") if issue else None
        finding = _finding_for_alert(payload)
        run = await orchestrator.handle_finding(
            finding,
            github_issue_number=issue_number,
        )

        # Post a DD event so the round-trip "Datadog alert → orchestrator
        # filed an issue" shows up in Datadog's own event stream.
        emit_event(
            title="Datadog alert ingested by orchestrator",
            text=(
                f"monitor={payload.get('monitor_name')} "
                f"service={payload.get('service')} "
                f"priority={payload.get('priority')} "
                f"issue={issue.get('html_url') if issue else 'none'}"
                f" run={run.id if run else 'deduped'}"
            ),
            alert_type="info",
            aggregation_key=f"datadog-alert:{payload.get('alert_id','unknown')}",
            tags=[
                f"alert_id:{payload.get('alert_id','unknown')}",
                f"service:{payload.get('service','unknown')}",
                f"priority:{(payload.get('priority') or 'unknown').lower()}",
            ],
        )
        return {
            "filed_issue": issue_number,
            "filed_issue_url": issue.get("html_url") if issue else None,
            "run_id": run.id if run else None,
            "status": run.status.value if run else None,
            "deduped": run is None,
            "alert_id": payload.get("alert_id"),
        }
    except HTTPException:
        raise
    except Exception:
        result = "error"
        log.exception("webhook: datadog handler failed")
        raise
    finally:
        webhook_total.labels(endpoint="datadog", result=result).inc()
        webhook_latency_seconds.labels(endpoint="datadog").observe(
            time.perf_counter() - t0
        )


def _verify_signature(body: bytes, header: str | None) -> None:
    """Verify the `X-Datadog-Signature` header.

    Datadog's built-in webhook integration doesn't sign bodies. To get
    signatures you front it with Datadog Workflow Automation that adds
    a custom header computed as `HMAC-SHA256(secret, body).hexdigest()`.

    Semantics:
      - `DATADOG_WEBHOOK_SECRET` empty → accept any payload with a WARN
                                          log (the demo default).
      - `DATADOG_WEBHOOK_SECRET` set   → strict verification; 401 on
                                          missing/invalid signature.

    Note: this is independent of `GITHUB_WEBHOOK_SECRET`. The two webhook
    paths have completely separate secrets so you can run GitHub in
    strict mode while accepting unsigned Datadog payloads during the
    demo.
    """
    secret = settings.datadog_webhook_secret
    if not secret:
        log.warning("datadog webhook: secret unset, accepting unsigned request")
        return
    if not header:
        raise HTTPException(401, "missing X-Datadog-Signature")
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, header):
        raise HTTPException(401, "invalid signature")


async def _create_issue_for_alert(alert: dict[str, Any]) -> dict[str, Any] | None:
    """File a GitHub issue from a Datadog alert payload."""
    title = _issue_title(alert)
    body = _issue_body(alert)
    labels = [settings.devin_label, "incident", "datadog"]
    if priority := alert.get("priority"):
        labels.append(f"priority:{priority.lower()}")

    log.info(
        "datadog: filing issue",
        extra={
            "alert_id": alert.get("alert_id"),
            "monitor": alert.get("monitor_name"),
            "service": alert.get("service"),
        },
    )
    try:
        return await github_client.create_issue(title=title, body=body, labels=labels)
    except Exception:
        log.exception("datadog: failed to file issue (alert dropped)")
        return None


def _issue_title(alert: dict[str, Any]) -> str:
    monitor = alert.get("monitor_name") or "Datadog alert"
    service = _alert_value(alert, "service", "")
    if service:
        return f"[Incident] {service}: {monitor}"
    return f"[Incident] {monitor}"


def _issue_body(alert: dict[str, Any]) -> str:
    """Render the incident issue body with machine-readable markers.

    The HTML-comment block at the bottom is what `webhook.py:_finding_from_issue`
    parses to materialise a FindingType.incident. The visible text above is for
    humans triaging the issue.
    """
    monitor = alert.get("monitor_name", "—")
    service = _alert_value(alert, "service", "—")
    env = _alert_value(alert, "env", "—")
    priority = alert.get("priority", "—")
    metric = alert.get("metric_value", "—")
    message = alert.get("message", "")
    link = alert.get("link") or alert.get("snapshot") or ""
    snapshot = alert.get("snapshot", "")
    suspected = alert.get("suspected_change", "")
    tags = alert.get("tags", "")

    parts = [
        f"**Datadog monitor fired:** `{monitor}`",
        "",
        f"- **Service:** `{service}`",
        f"- **Environment:** `{env}`",
        f"- **Priority:** `{priority}`",
        f"- **Metric value:** `{metric}`",
    ]
    if tags:
        parts.append(f"- **Tags:** `{tags}`")
    if link:
        link_label = "Open in Datadog" if "datadoghq." in link else "Related issue"
        parts.append(f"- [{link_label}]({link})")
    if snapshot and snapshot != link:
        snapshot_label = "Event snapshot" if "datadoghq." in snapshot else "Context link"
        parts.append(f"- [{snapshot_label}]({snapshot})")
    if message:
        parts.extend(["", "> " + message.replace("\n", "\n> ")])
    if suspected:
        parts.extend([
            "",
            f"**Suspected change:** {suspected}",
        ])

    parts.extend([
        "",
        "<!-- devin-orchestrator",
        "type: incident",
        f"alert_id: {alert.get('alert_id', '')}",
        f"monitor: {monitor}",
        f"service: {service}",
        f"env: {env}",
        f"priority: {priority}",
        f"metric_value: {metric}",
        f"link: {link}",
        f"suspected_change: {suspected}",
        "-->",
    ])
    return "\n".join(parts)


def _finding_for_alert(alert: dict[str, Any]) -> Finding:
    """Build the incident Finding that the GitHub webhook would parse later.

    GitHub may still deliver an `issues.labeled` event for a human label add;
    fingerprint dedupe makes that harmless. The important part for the demo is
    that the Datadog webhook itself is now sufficient to start the run.
    """
    link = (alert.get("link") or alert.get("snapshot") or "").strip()
    actor = (
        alert.get("triggering_actor")
        or alert.get("actor")
        or alert.get("user")
        or ""
    )
    return Finding(
        type=FindingType.incident,
        title=_issue_title(alert),
        body=_issue_body(alert),
        alert_id=str(alert.get("alert_id") or "").strip() or None,
        monitor_name=str(alert.get("monitor_name") or "Datadog alert").strip(),
        service=_alert_value(alert, "service", "unknown"),
        env=_alert_value(alert, "env", "") or None,
        priority=str(alert.get("priority") or "").strip() or None,
        metric_value=str(alert.get("metric_value") or "").strip() or None,
        datadog_link=link or None,
        suspected_change=str(alert.get("suspected_change") or "").strip() or None,
        source="datadog",
        triggering_actor=str(actor).strip() or None,
        attachment_urls=[],
    )


def _alert_value(alert: dict[str, Any], field: str, default: str) -> str:
    """Return a payload field, falling back to Datadog tags when useful."""
    raw = str(alert.get(field) or "").strip()
    # Some Datadog webhook templates use generic variables like $ALERT_TYPE for
    # service, which render as "query alert" or "metric alert". Prefer the
    # scoped tag when it is present.
    generic = {"alert", "query alert", "metric alert", "service check"}
    if raw and raw.lower() not in generic:
        return raw
    tag_value = _tag_value(alert.get("tags"), field)
    return tag_value or raw or default


def _tag_value(tags: Any, key: str) -> str:
    if isinstance(tags, str):
        items = tags.split(",")
    elif isinstance(tags, list):
        items = [str(item) for item in tags]
    else:
        return ""
    prefix = f"{key}:"
    for item in items:
        item = item.strip()
        if item.startswith(prefix):
            return item[len(prefix):].strip()
    return ""
