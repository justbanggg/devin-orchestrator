# Datadog observability for the orchestrator

The orchestrator ships with a Datadog Agent sidecar profile. When enabled,
**metrics, logs, and APM traces** from the orchestrator flow into Datadog
SaaS, no deployment required — the agent sits in your `docker-compose.yml`
and ships outbound over HTTPS.

This earns the closing beat of the Loom: *"and the orchestrator itself is
monitored in Datadog — Datadog alerts fire Devin sessions; Datadog also
watches whether Devin is doing its job."*

## Prerequisites

- A Datadog account (free trial works for this demo).
- Your **Datadog API key**: app.datadoghq.com → Organization Settings →
  API Keys → New Key.
- Your **Datadog site**: typically `datadoghq.com`, but check the URL bar
  of your Datadog app — could be `datadoghq.eu`, `us3.datadoghq.com`,
  `us5.datadoghq.com`, `ap1.datadoghq.com`, or `ddog-gov.com`.

## Setup (5 minutes)

### 1. Drop your key into `.env`

```bash
DD_API_KEY=<your-datadog-api-key>
DD_SITE=datadoghq.com
```

### 2. Boot with the `datadog` profile

```bash
docker compose --profile datadog up --build
```

You should see `devin-orchestrator` and `devin-dd-agent` come up. The
agent's `--profile datadog` gate keeps it out of the way for normal
local-only development.

### 3. Verify the agent is sending

```bash
docker compose exec dd-agent agent status | head -40
```

Look for:
- `API Key status: API Key is valid` (under Forwarder)
- `openmetrics` check listed under Running Checks
- `Sending Logs: enabled`

If the OpenMetrics check isn't picked up immediately, restart the agent
once after the orchestrator is healthy:

```bash
docker compose restart dd-agent
```

### 4. Import the dashboard

In Datadog UI: **Dashboards → New Dashboard → Import dashboard JSON →**
paste `examples/datadog_dashboard.json`.

You should see widgets populate within ~30s of orchestrator activity:
- Runs in flight
- PRs opened
- ACUs consumed
- Success rate
- Runs by status (time series)
- ACUs by finding type
- Session duration p50 / p95
- Findings by source
- Terminal `status_detail` breakdown
- Orchestrator log stream
- APM service map for `devin-orchestrator`

### 5. Create a monitor you can trigger on cue

For the live demo, use a purpose-built trigger monitor rather than the
observability monitors. In Datadog UI: **Monitors → New Monitor →
Import → paste `examples/datadog_demo_trigger_monitor.json`**.

Then configure the monitor's webhook to POST to your orchestrator's
`/webhooks/datadog` (via ngrok during local demo). The monitor watches a
custom metric named `devin.demo.trigger`; trigger it from your laptop:

```bash
./scripts/trigger_datadog_monitor.sh
```

Datadog should transition the monitor to ALERT in the next evaluation
cycle and call the webhook. The imported monitors in
`examples/datadog_monitors.json` are still useful for the closing
"Devin watches Devin" beat, but they need enough real orchestrator data
before they evaluate naturally.

If the script prints "Metric accepted" but nothing appears in Datadog's
monitor list, the monitor has not been imported yet. The script only
submits the `devin.demo.trigger` metric point; create the monitor from
`examples/datadog_demo_trigger_monitor.json` first, then re-run it.

## What gets ingested

### Metrics (OpenMetrics scrape from `/metrics`)

Namespaced under `devin.*`:

| Datadog metric             | Source Prometheus counter       | Tags                              |
|----------------------------|---------------------------------|-----------------------------------|
| `devin.runs.total`         | `devin_runs_total`              | status, finding_type              |
| `devin.runs.in_flight`     | `devin_runs_in_flight`          | —                                 |
| `devin.session.duration`   | `devin_session_duration_seconds`| status                            |
| `devin.findings.total`     | `devin_findings_total`          | finding_type, source              |
| `devin.acus.total`         | `devin_acus_total`              | finding_type                      |
| `devin.prs.total`          | `devin_prs_total`               | playbook_id, finding_type         |
| `devin.status_detail.total`| `devin_status_detail_total`     | status_detail, finding_type       |

### Logs (Docker container log driver)

JSON logs from stdout are auto-ingested with:

- `service: devin-orchestrator`
- `env: demo`
- `version: 0.2.0`
- `source: python`

Plus dynamic fields from our structured logger: `run_id`, `session_id`,
`status`, `status_detail`, `acu_used`, `playbook_id`, `triggering_actor`,
`finding_type`.

That means a query like `service:devin-orchestrator status:failed
status_detail:out_of_credits` filters straight to cost-bound failures.

### Traces (APM via `ddtrace-run`)

`ddtrace` auto-instruments:
- **FastAPI** — every HTTP route becomes a span. `/webhooks/datadog`,
  `/api/scan`, etc.
- **httpx** — outbound calls to Devin's v3 API and GitHub.
- **sqlite3** — every SQLite query.

Trace context is propagated via headers, so a request that fans out into
multiple Devin API calls shows up as one trace with child spans.

Set `DD_TRACE_DEBUG=true` if traces aren't appearing — most often it's an
agent connectivity issue (port 8126 not reachable).

## Cost expectations

Running the demo for a couple of hours sends ~thousands of metric points,
a few hundred log lines, and tens of traces. Comfortably within the free
trial allowance.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Metrics show in UI but no traces | `DD_AGENT_HOST` not reachable from the orchestrator container. Check `docker compose logs orchestrator` for ddtrace warnings. |
| No logs in Datadog | Docker socket not mounted (check the agent service's `volumes:` block) or DD_LOGS_ENABLED unset. |
| OpenMetrics check missing | Agent didn't pick up the auto-discovery labels. Restart the agent (`docker compose restart dd-agent`). |
| 401 from Datadog | `DD_API_KEY` empty/invalid, or wrong `DD_SITE`. |
| Lots of `dd-agent` log noise | Expected on first boot. Settles within ~30s. |

## Removing Datadog (if you decide against it)

Run without the profile:

```bash
docker compose up --build      # no `--profile datadog`
```

Or remove `ddtrace-run` from the Dockerfile CMD. The orchestrator
continues to work; metrics still serve at `/metrics` and the HTML
dashboard is unaffected.
