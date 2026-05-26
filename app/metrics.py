"""Prometheus metrics.

Every metric below is scraped by the Datadog Agent sidecar via the
`openmetrics` integration (see docker-compose.yml labels) and re-emitted
under the `devin.*` namespace.

The set is organised in three tiers:

  *Outcome metrics*  — what the VPE cares about: success rate, PRs, ACUs.
  *Pipeline metrics* — how the system is processing work: queue depth,
                       time-to-PR, scanner timings.
  *Dependency metrics* — health of the things we depend on: Devin API
                         latency, GitHub API latency, webhook ingest.

Adding metrics is cheap; deleting them later is hard. If you're tempted
to add another, ask first: does this answer a question someone will ask
during an incident? If yes, add it.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry()


# ---------------------------------------------------------------------------
# Outcome metrics — "is the system doing its job?"
# ---------------------------------------------------------------------------

runs_total = Counter(
    "devin_runs_total",
    "Devin runs that reached a terminal status, by outcome.",
    labelnames=("status", "finding_type"),
    registry=REGISTRY,
)

runs_in_flight = Gauge(
    "devin_runs_in_flight",
    "Devin sessions currently in queued/running state.",
    registry=REGISTRY,
)

session_duration = Histogram(
    "devin_session_duration_seconds",
    "Wall-clock time from session creation to terminal status.",
    labelnames=("status",),
    buckets=(10, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200),
    registry=REGISTRY,
)

acus_total = Counter(
    "devin_acus_total",
    "Cumulative ACUs consumed across all runs, by finding type.",
    labelnames=("finding_type",),
    registry=REGISTRY,
)

prs_total = Counter(
    "devin_prs_total",
    "Pull requests opened by Devin, by playbook used.",
    labelnames=("playbook_id", "finding_type"),
    registry=REGISTRY,
)

status_detail_total = Counter(
    "devin_status_detail_total",
    "Terminal status_detail breakdown — surfaces out_of_credits, "
    "usage_limit_exceeded, payment_declined as distinct failure modes.",
    labelnames=("status_detail", "finding_type"),
    registry=REGISTRY,
)

findings_total = Counter(
    "devin_findings_total",
    "Findings ingested by the orchestrator, by type + source.",
    labelnames=("finding_type", "source"),
    registry=REGISTRY,
)


# ---------------------------------------------------------------------------
# Pipeline metrics — "how is work flowing?"
# ---------------------------------------------------------------------------

time_to_pr_seconds = Histogram(
    "devin_time_to_pr_seconds",
    "End-to-end: from Finding ingestion to first PR URL appearing on the run. "
    "This is the SLI a VPE actually cares about.",
    labelnames=("finding_type", "source"),
    buckets=(30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 14400),
    registry=REGISTRY,
)

findings_pending = Gauge(
    "devin_findings_pending",
    "Findings ingested but not yet terminal. Queue depth proxy.",
    registry=REGISTRY,
)

dedupe_total = Counter(
    "devin_dedupe_total",
    "Findings that were deduplicated against an existing run.",
    labelnames=("finding_type",),
    registry=REGISTRY,
)

scanner_pass_seconds = Histogram(
    "devin_scanner_pass_seconds",
    "Wall-clock time of one scanner pass (pip-audit + ruff + ingest).",
    labelnames=("trigger",),  # cron | manual
    buckets=(1, 5, 15, 30, 60, 120, 300, 600),
    registry=REGISTRY,
)

scanner_findings = Histogram(
    "devin_scanner_findings_count",
    "Findings produced by one scanner pass, broken down by kind.",
    labelnames=("kind",),  # cve | ruff
    buckets=(0, 1, 5, 10, 25, 50, 100, 250),
    registry=REGISTRY,
)


# ---------------------------------------------------------------------------
# Dependency metrics — "are the things we depend on healthy?"
# ---------------------------------------------------------------------------

webhook_total = Counter(
    "devin_webhook_total",
    "Webhook deliveries received, by endpoint + result.",
    # endpoint: github | datadog;  result: accepted | ignored | invalid_signature | bad_payload | error
    labelnames=("endpoint", "result"),
    registry=REGISTRY,
)

webhook_latency_seconds = Histogram(
    "devin_webhook_latency_seconds",
    "Webhook handler wall time (verify + parse + ingest, NOT the Devin "
    "session lifecycle).",
    labelnames=("endpoint",),
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
    registry=REGISTRY,
)

devin_api_latency_seconds = Histogram(
    "devin_api_latency_seconds",
    "Per-endpoint latency of calls to the Devin v3 API.",
    # endpoint: create_session | get_session | send_message | terminate |
    #           archive | append_tags | create_playbook | create_knowledge |
    #           create_secret | get_consumption | get_session_insights
    labelnames=("endpoint", "outcome"),  # outcome: ok | error
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
    registry=REGISTRY,
)

devin_api_calls_total = Counter(
    "devin_api_calls_total",
    "Devin v3 API call counter (covers everything devin_api_latency does, "
    "plus errors that didn't complete the request).",
    labelnames=("endpoint", "outcome"),
    registry=REGISTRY,
)

github_api_latency_seconds = Histogram(
    "devin_github_api_latency_seconds",
    "Latency of GitHub API calls from the orchestrator.",
    labelnames=("endpoint", "outcome"),  # create_issue | comment_on_issue | list_issues
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
    registry=REGISTRY,
)

insights_refresh_seconds = Histogram(
    "devin_insights_refresh_seconds",
    "Time taken to refresh the Devin consumption + session-insights cache.",
    labelnames=("outcome",),
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30),
    registry=REGISTRY,
)

insights_cache_age_seconds = Gauge(
    "devin_insights_cache_age_seconds",
    "Age of the in-memory Devin insights snapshot. Should stay below ~120s "
    "if the refresh loop is healthy.",
    registry=REGISTRY,
)


# ---------------------------------------------------------------------------
# Operational metrics — "is the orchestrator itself healthy?"
# ---------------------------------------------------------------------------

bootstrap_status = Gauge(
    "devin_bootstrap_status",
    "1 if the org primitives (playbooks + knowledge + secret) are present, "
    "0 otherwise.",
    registry=REGISTRY,
)

bootstrap_resource_count = Gauge(
    "devin_bootstrap_resource_count",
    "Count of org primitives created by bootstrap, by kind.",
    labelnames=("kind",),  # playbook | knowledge | secret
    registry=REGISTRY,
)

devin_session_acus_consumed = Histogram(
    "devin_session_acus",
    "ACUs consumed per terminal session.",
    labelnames=("finding_type", "status"),
    buckets=(0.5, 1, 2, 5, 10, 20, 50, 100),
    registry=REGISTRY,
)
