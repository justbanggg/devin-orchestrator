# Observability — signals, metrics, logs, traces

Every signal the orchestrator emits, where it goes, and what question
it answers.

## Coverage matrix

| Signal | Where it lives | Question it answers |
|---|---|---|
| `devin.runs.total{status,finding_type}` | Prometheus → DD metric | How many runs reached a terminal status, by outcome? |
| `devin.runs.in_flight` | Prometheus → DD metric | How many sessions are running RIGHT NOW? |
| `devin.session.duration` (histogram, labelled by status) | Prometheus → DD metric | How long do sessions take? p50 / p95 / p99 |
| `devin.session_acus` (histogram per finding+status) | Prometheus → DD metric | What's the cost distribution per session? Find outliers |
| `devin.findings.total{finding_type,source}` | Prometheus → DD metric | What is the system being asked to fix, from where? |
| `devin.findings_pending` | Prometheus → DD metric | Queue depth — how many findings are not yet terminal? |
| `devin.dedupe.total{finding_type}` | Prometheus → DD metric | How often are we suppressing duplicate work? |
| `devin.acus.total{finding_type}` | Prometheus → DD metric | Total ACU spend, broken down by what we're spending on |
| `devin.prs.total{playbook_id,finding_type}` | Prometheus → DD metric | PR production rate, attributable to playbook |
| `devin.status_detail.total{status_detail,finding_type}` | Prometheus → DD metric | Why are sessions ending? `out_of_credits`, `usage_limit_exceeded`, etc. |
| `devin.time_to_pr_seconds` (histogram) | Prometheus → DD metric | End-to-end SLI: time from Finding ingestion to first PR URL |
| `devin.scanner_pass_seconds{trigger}` | Prometheus → DD metric | Is the scanner healthy? p95 should be stable |
| `devin.scanner_findings_count{kind}` | Prometheus → DD metric | What's the scanner discovering, over time? |
| `devin.webhook.total{endpoint,result}` | Prometheus → DD metric | Webhook ingest rate + failure breakdown (signature/payload/etc.) |
| `devin.webhook_latency_seconds{endpoint}` | Prometheus → DD metric | How fast does webhook ingest return? Should be sub-100ms |
| `devin.api_latency_seconds{endpoint,outcome}` | Prometheus → DD metric | Per-endpoint Devin v3 API health |
| `devin.api_calls.total{endpoint,outcome}` | Prometheus → DD metric | Devin API call counter (covers errors too) |
| `devin.github_api_latency_seconds{endpoint,outcome}` | Prometheus → DD metric | GitHub API health |
| `devin.insights_refresh_seconds{outcome}` | Prometheus → DD metric | Is the cached-insights loop healthy? |
| `devin.insights_cache_age_seconds` | Prometheus → DD metric | Is the insights data stale? Should stay < 120s |
| `devin.bootstrap_status` | Prometheus → DD metric | 1 if org primitives are present, 0 otherwise |
| `devin.bootstrap_resource_count{kind}` | Prometheus → DD metric | Count of playbooks/knowledge/secrets in Devin |
| JSON logs to stdout | DD log management (container_collect_all) | Searchable, joinable on `run_id` / `session_id` / `trace_id` |
| `fastapi.request` spans (auto) | DD APM | Per-endpoint latency, error rate, sample traces |
| `httpx.request` spans (auto) | DD APM | Per-Devin-API-call traces |
| `sqlite3.query` spans (auto) | DD APM | SQLite query timing |
| `orchestrator.handle_finding` (custom span) | DD APM | Phase-level timing inside the orchestrator |
| `orchestrator.drive_run` (custom span) | DD APM | Lifecycle span linked to the originating webhook trace |
| DD event: bootstrap complete | DD event stream | Auditable lifecycle moment |
| DD event: run terminal | DD event stream | Per-run outcome, overlayable on dashboard graphs |
| DD event: Datadog alert ingested | DD event stream | Confirms the round-trip from Datadog SaaS back through us |
| DD service check: `devin_orchestrator.bootstrap` | DD monitors | OK / CRITICAL based on bootstrap state |

## "How do I know it's working?" answered four ways

1. **At a glance** — Dashboard tile `Success rate (24h)` should be > 90%. `Bootstrap healthy` should be 1.
2. **By outcome** — `PRs opened (24h)` and `ACUs consumed (24h)` should be moving in proportion. Time-to-PR p95 should be < 30 min.
3. **By trace** — Click any FastAPI span in APM. You should see the full chain webhook → orchestrator → Devin API → GitHub API.
4. **By event** — Datadog Event Stream filtered by `tags:service:devin-orchestrator` shows the lifecycle moments in order.

## Monitors that ship by default

Import `examples/datadog_monitors.json` (one JSON array, seven monitors):

1. Success rate < 90% (15m)
2. Out-of-credits failures > 0 (30m)
3. Time-to-PR p95 > 30 min (1h)
4. Webhook signature failures > 5 (15m)
5. Bootstrap service check CRITICAL
6. Devin API errors > 5 (15m)
7. Insights cache age > 5 min (10m)

The first one is the recursive monitor — it fires its webhook back at
`/webhooks/datadog`, which the orchestrator turns into an issue, which
spawns a Devin session to investigate the orchestrator. That's the
closing-loop story for the Loom.

For the opening demo beat, import
`examples/datadog_demo_trigger_monitor.json` as well. It watches the
custom metric `devin.demo.trigger`; run
`./scripts/trigger_datadog_monitor.sh` to submit a point and force the
monitor into ALERT on cue.

## Tracing context across asyncio

When a webhook hits `/webhooks/github`, ddtrace creates a `fastapi.request`
span. The orchestrator's `handle_finding` adds an
`orchestrator.handle_finding` child span. It then calls
`asyncio.create_task(_drive_run(...))` which by default *breaks* the
trace context — the new task starts with a fresh trace.

We work around this by capturing `tracer.current_trace_context()` in
`handle_finding` and re-activating it inside `_drive_run` via
`tracer.context_provider().activate(ctx)`. Result: a single trace
spans the webhook acceptance, all the Devin API calls in the polling
loop, the SQLite writes, the GitHub comment, and the terminal event
emission.

This shows up in Datadog APM as one flame graph with phases. During
the Loom you can click any webhook trace and see the whole story.

## What we deliberately don't ship

- **Per-finding-id metric labels.** Would create high-cardinality
  series (one per CVE id, ruff rule, etc.). We surface this in
  *logs* instead — searchable by `run_id` / `cve_id`.
- **Synthetic checks against Devin's API.** Would need a separate
  cron + dedicated billing budget. The recursive monitor + the actual
  in-flight sessions are a better health signal.
- **Profiling.** `DD_PROFILING_ENABLED=false` in the Dockerfile. Turn
  on if you want CPU/heap profiles, but most orchestrator time is
  spent waiting on httpx, so it's low yield.

## Sampling + cardinality budget

Every label combination is a separate time series. Our labels are
small-cardinality enums by design:

- `status` ∈ 7 values
- `finding_type` ∈ 6 values
- `status_detail` ∈ 11 values
- `source` ∈ {pip-audit, ruff, github-issue, datadog, seed, manual}
- `endpoint` ∈ ~12 values

Max realistic cardinality: `7 × 6 × 11 = 462` series for `status_detail_total`.
Comfortably below DD's 1k-per-metric soft limit.

## Cost expectations

- ~30 metric points/min sent to Datadog (well under free-trial limit)
- ~1-5 log lines/min during idle, ~30/min during active demo
- ~1-3 traces/min idle, ~10-50 during demo
- A few DD events per session (terminal, lifecycle)

A 1-hour demo session uses a small fraction of the trial quota.
