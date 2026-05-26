"""Domain models — the vocabulary the rest of the system speaks.

Three concepts:
    Finding   — a thing the system wants Devin to fix. CVE, ruff violation,
                deprecated API usage. Has a stable fingerprint so reruns are
                idempotent.
    Event     — an external trigger (GitHub webhook, scheduler tick).
    Run       — a single Devin session attempting to resolve a Finding. Carries
                the lifecycle state we surface to the dashboard.

v3 upgrade: Run now tracks acus_consumed (live cost ticker), status_detail
(why a session suspended), parent/child relationships (batch mode), and
attribution (which human triggered the work).
"""

from __future__ import annotations

import enum
import hashlib
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FindingType(str, enum.Enum):
    cve = "cve"
    ruff = "ruff"
    mypy = "mypy"
    deprecation = "deprecation"
    flaky_test = "flaky_test"
    incident = "incident"        # Datadog monitor / production alert


class Finding(BaseModel):
    """A normalised remediation target. Same shape regardless of source."""

    type: FindingType
    title: str
    body: str = ""
    file_path: str | None = None
    line: int | None = None
    package: str | None = None
    current_version: str | None = None
    fixed_version: str | None = None
    cve_id: str | None = None
    severity: str | None = None
    source: str = "manual"
    # Human attribution — propagated to Devin as create_as_user_id.
    triggering_actor: str | None = None  # GitHub login, e.g. "bang-truong"
    # Incident-class fields (Datadog monitor alerts).
    alert_id: str | None = None
    monitor_name: str | None = None
    service: str | None = None
    env: str | None = None
    priority: str | None = None
    metric_value: str | None = None
    datadog_link: str | None = None
    suspected_change: str | None = None
    # Optional URLs Devin can use as session attachments at create time.
    attachment_urls: list[str] = Field(default_factory=list)

    def fingerprint(self) -> str:
        material = "|".join(
            [
                self.type.value,
                self.package or "",
                self.cve_id or "",
                self.file_path or "",
                str(self.line or ""),
                self.alert_id or "",
                self.title,
            ]
        )
        return hashlib.sha256(material.encode()).hexdigest()[:16]


class RunStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    suspended = "suspended"     # transient; v3 status enum
    succeeded = "succeeded"     # Devin exited with a PR
    failed = "failed"           # Devin exited without a PR, or errored
    expired = "expired"
    cancelled = "cancelled"


class Run(BaseModel):
    """One attempt by Devin to fix one Finding."""

    id: str
    fingerprint: str
    finding_type: FindingType
    title: str
    devin_session_id: str | None = None
    devin_session_url: str | None = None
    # v3 returns pull_requests as a list. We keep both: a primary url for the
    # dashboard and the full list for the API/audit consumers.
    pr_url: str | None = None
    pr_urls: list[str] = Field(default_factory=list)
    github_issue_number: int | None = None
    status: RunStatus = RunStatus.queued
    # Raw v3 status_detail enum: working / waiting_for_user / waiting_for_approval
    # / finished / inactivity / user_request / usage_limit_exceeded
    # / out_of_credits / payment_declined / org_usage_limit_exceeded / error.
    status_detail: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    last_error: str | None = None
    # Live ACU ticker; updated every poll.
    acu_used: float | None = None
    # Devin attribution.
    devin_user_id: str | None = None         # create_as_user_id used
    triggering_actor: str | None = None      # GitHub login
    playbook_id: str | None = None
    # Batch mode.
    parent_session_id: str | None = None
    child_session_ids: list[str] = Field(default_factory=list)
    is_batch_parent: bool = False
    # Validated structured output from Devin (schema-conformed JSON).
    structured_output: dict[str, Any] | None = None
