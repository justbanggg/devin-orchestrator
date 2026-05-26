"""GitHub webhook handler.

Listens for `issues.labeled` with our trigger label (default: `devin-fix`).
Anything else is acknowledged but ignored.

v3 upgrade: the GitHub event's `sender.login` is captured as the finding's
`triggering_actor` so the resulting Devin session is attributed back to the
human via `create_as_user_id`. Audit trail closes the loop.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request

from . import orchestrator
from .config import settings
from .metrics import webhook_latency_seconds, webhook_total
from .models import Finding, FindingType

log = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
) -> dict[str, Any]:
    t0 = time.perf_counter()
    result = "accepted"
    try:
        raw = await request.body()
        try:
            _verify_signature(raw, x_hub_signature_256)
        except HTTPException:
            result = "invalid_signature"
            raise
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            result = "bad_payload"
            raise HTTPException(400, "invalid JSON body")

        if x_github_event != "issues":
            result = "ignored"
            return {"ignored": True, "reason": f"event {x_github_event!r}"}

        action = payload.get("action")
        if action != "labeled":
            result = "ignored"
            return {"ignored": True, "reason": f"action {action!r}"}

        label = (payload.get("label") or {}).get("name")
        if label != settings.devin_label:
            result = "ignored"
            return {"ignored": True, "reason": f"label {label!r}"}

        issue = payload.get("issue") or {}
        title = issue.get("title") or "Untitled"
        body = issue.get("body") or ""
        number = issue.get("number")
        sender_login = ((payload.get("sender") or {}).get("login")
                        or (issue.get("user") or {}).get("login"))

        finding = _finding_from_issue(title, body)
        finding.triggering_actor = sender_login

        run = await orchestrator.handle_finding(
            finding, github_issue_number=number
        )

        if run is None:
            return {"deduped": True, "issue_number": number}
        return {
            "run_id": run.id,
            "issue_number": number,
            "finding_type": finding.type.value,
            "triggering_actor": sender_login,
            "playbook_id": run.playbook_id,
        }
    except HTTPException:
        raise
    except Exception:
        result = "error"
        log.exception("webhook: github handler failed")
        raise
    finally:
        webhook_total.labels(endpoint="github", result=result).inc()
        webhook_latency_seconds.labels(endpoint="github").observe(
            time.perf_counter() - t0
        )


def _verify_signature(body: bytes, header: str | None) -> None:
    """Verify the GitHub `X-Hub-Signature-256` header.

    Semantics:
      - `GITHUB_WEBHOOK_SECRET` empty  → accept any payload with a WARN log.
                                          Used during initial setup / local dev.
      - `GITHUB_WEBHOOK_SECRET` set    → strict HMAC verification; 401 on
                                          missing/invalid signature.
    """
    secret = settings.github_webhook_secret
    if not secret:
        log.warning("github webhook: secret unset, accepting unsigned request")
        return
    if not header:
        raise HTTPException(401, "missing X-Hub-Signature-256")
    expected = (
        "sha256="
        + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    )
    if not hmac.compare_digest(expected, header):
        raise HTTPException(401, "invalid signature")


# ---------------------------------------------------------------------------
# Issue body → Finding parser
# ---------------------------------------------------------------------------

_CVE_PATTERN = re.compile(
    r"<!--\s*devin-orchestrator\s*\n"
    r"type:\s*cve\s*\n"
    r"package:\s*(?P<package>[^\n]+)\n"
    r"current_version:\s*(?P<current_version>[^\n]+)\n"
    r"fixed_version:\s*(?P<fixed_version>[^\n]+)\n"
    r"cve_id:\s*(?P<cve_id>[^\n]+)\n"
    r"severity:\s*(?P<severity>[^\n]+)\n"
    r"-->",
    re.IGNORECASE,
)

_RUFF_PATTERN = re.compile(
    r"<!--\s*devin-orchestrator\s*\n"
    r"type:\s*ruff\s*\n"
    r"file:\s*(?P<file_path>[^\n]+)\n"
    r"line:\s*(?P<line>\d+)\n"
    r"rule:\s*(?P<rule>[^\n]+)\n"
    r"-->",
    re.IGNORECASE,
)

_INCIDENT_PATTERN = re.compile(
    r"<!--\s*devin-orchestrator\s*\n"
    r"type:\s*incident\s*\n"
    r"alert_id:\s*(?P<alert_id>[^\n]*)\n"
    r"monitor:\s*(?P<monitor>[^\n]+)\n"
    r"service:\s*(?P<service>[^\n]+)\n"
    r"env:\s*(?P<env>[^\n]*)\n"
    r"priority:\s*(?P<priority>[^\n]*)\n"
    r"metric_value:\s*(?P<metric_value>[^\n]*)\n"
    r"link:\s*(?P<link>[^\n]*)\n"
    r"suspected_change:\s*(?P<suspected>[^\n]*)\n"
    r"-->",
    re.IGNORECASE,
)


def _finding_from_issue(title: str, body: str) -> Finding:
    m = _CVE_PATTERN.search(body)
    if m:
        return Finding(
            type=FindingType.cve,
            title=title,
            body=body,
            package=m.group("package").strip(),
            current_version=m.group("current_version").strip(),
            fixed_version=m.group("fixed_version").strip(),
            cve_id=m.group("cve_id").strip(),
            severity=m.group("severity").strip(),
            source="github-issue",
        )
    m = _RUFF_PATTERN.search(body)
    if m:
        return Finding(
            type=FindingType.ruff,
            title=m.group("rule").strip(),
            body=title,
            file_path=m.group("file_path").strip(),
            line=int(m.group("line")),
            source="github-issue",
        )
    m = _INCIDENT_PATTERN.search(body)
    if m:
        link = m.group("link").strip()
        return Finding(
            type=FindingType.incident,
            title=title,
            body=body,
            alert_id=m.group("alert_id").strip() or None,
            monitor_name=m.group("monitor").strip(),
            service=m.group("service").strip(),
            env=m.group("env").strip() or None,
            priority=m.group("priority").strip() or None,
            metric_value=m.group("metric_value").strip() or None,
            datadog_link=link or None,
            suspected_change=m.group("suspected").strip() or None,
            source="datadog",
            # Datadog monitor URLs are web app pages, not file attachments.
            # The link stays in the prompt; don't pass it as attachment_urls.
            attachment_urls=[],
        )
    return Finding(
        type=FindingType.deprecation,
        title=title,
        body=body,
        source="github-issue-freeform",
    )
