# Devin Orchestrator

Event-driven remediation pipeline for Apache Superset, backed by the
[Devin v3 Organization API](https://docs.devin.ai/api-reference/v3/sessions/post-organizations-sessions).

A GitHub issue gets labelled `devin-fix` (manually, or by the built-in
scanner). The orchestrator spawns a Devin session for it — using an
org-level **playbook**, **knowledge notes**, **secrets**, and a
**structured output schema** — polls until Devin finishes, and surfaces
the resulting PR back on the issue. A dashboard, a `/metrics` endpoint,
and Devin's own `/consumption` + `/sessions/insights` answer the only
question that matters to an engineering leader: *is this working, and
what is it costing me?*

```
                      GitHub Fork (Superset)
                       ┌────┬─────────┬────┐
       issues.labeled  │    │         │    │  PR opened
                       ▼    ▼         │    ▲
              Webhook   Scanner       │    │
                  \     /             │    │
                   ▼   ▼              │    │
              Orchestrator ──────► Devin v3
                  ▲   │              (playbooks, knowledge,
        bootstrap │   │ structured_output_schema,
         once ──► │   │ create_as_user_id,
  Playbooks       │   │ advanced_mode=batch)
  Knowledge       │   │
  Secrets         │   │  consumption / insights
                  │   ▼
             Dashboard, /metrics, JSON logs, /api/insights
```

## Triggers — three event paths converge on one orchestrator

| Trigger | Endpoint | Spec category |
|---|---|---|
| **Datadog monitor alert** | `POST /webhooks/datadog` — files a GitHub audit issue tagged `devin-fix` and directly queues the incident run | webhook + ticket creation |
| **GitHub `issues.labeled`** | `POST /webhooks/github` — HMAC-verified, parses CVE/ruff/incident markers, attributes to the sender | webhook + ticket creation |
| **Scheduled scanner** | APScheduler cron (default 6h) running `pip-audit` + `ruff` against the Superset checkout. Files findings → batch session | scheduled / scan results |
| **Manual** | `POST /api/findings` — inject a Finding directly. ChatOps / debugging | — |

## v3 capability coverage

| Devin feature | How the orchestrator uses it |
|---|---|
| **Playbooks** (org-level) | Three created at bootstrap: CVE bump, Ruff fix, Incident triage. Sessions reference by ID, not inline. |
| **Knowledge notes** | Four created at bootstrap: Superset review conventions, test commands, architecture map, Datadog monitor context. Attached to every session. |
| **Org secrets** | `orchestrator_github_token` stored in Devin's secret store, referenced by ID — never re-shipped per session. |
| **`structured_output_schema`** | Per finding type (CVE / Ruff / Incident). Devin's terminal output must conform. Dashboard renders root_cause + recommended_fix highlighted. |
| **`create_as_user_id`** | Every session attributed to the human who labeled the GitHub issue (or fired the Datadog monitor). |
| **Incident links** | Incident prompts include the Datadog/GitHub issue URL; non-file monitor pages are not sent as Devin `attachment_urls`. |
| **`advanced_mode="batch"`** | Scheduled scanner spawns one parent + N children. Single approval, single rollup. |
| **`bypass_approval`** | Set on batch sessions for autonomous fan-out. |
| **`/sessions/insights` + `/consumption`** | Polled every 60s; dashboard "Devin insights" tile cross-checks orchestrator-side accounting against the platform's own number. |
| **`status` + `status_detail`** | Lifecycle pill + raw enum visible per row. `out_of_credits` etc. surfaced as cost-guardrail beats, not silent failures. |
| **Multi-PR** | `pull_requests[]` rendered as a list of issue-link chips per row. |
| **List session messages** | Dashboard drawer (per row) lazy-loads `/v3/.../sessions/{id}/messages` so reviewers see Devin's reasoning trace inline. |
| **Append tags / archive** | Plumbed in client; archive call available post-run. |

## What's in the box

| Path                          | Why it exists                                                                 |
| ----------------------------- | ----------------------------------------------------------------------------- |
| `app/main.py`                 | FastAPI app — wires routers, lifespan, scheduler, bootstrap                    |
| `app/orchestrator.py`         | Talks to Devin. Dedupe, retry, lifecycle, metrics, batch driver                |
| `app/devin_client.py`         | Live + mock v3 clients. Sessions + playbooks + knowledge + secrets + analytics |
| `app/bootstrap.py`            | Idempotent org-primitive bootstrap (playbooks, knowledge, secrets)             |
| `app/schemas.py`              | JSON Schemas for Devin's structured output (CVE + ruff reports)                |
| `app/insights.py`             | Background refresher for `/consumption` + `/sessions/insights`                 |
| `app/webhook.py`              | `POST /webhooks/github` — HMAC verify, sender attribution, hand off            |
| `app/scanner.py`              | APScheduler: pip-audit + ruff → GitHub issues → batch or per-finding sessions  |
| `app/dashboard.py`            | Auto-refreshing HTML dashboard at `/`                                          |
| `app/metrics.py`              | Prometheus counters/gauges/histograms                                          |
| `app/db.py`, `app/models.py`  | SQLite persistence + domain models (acus_used, status_detail, parent/child)    |
| `docs/architecture.md`        | Architecture + failure-mode table                                              |
| `docs/v3_upgrade_proposal.md` | Full rationale for the v3 surface area we adopted                              |
| `docs/loom_script.md`         | 5-minute talk track for the VPE pitch                                          |
| `docs/workflow.excalidraw`    | Editable Excalidraw diagram of the workflow                                    |
| `examples/seed_superset_issues.md` | Six ready-to-file issues for your Superset fork                            |
| `scripts/`                    | `fire_webhook.sh`, `fire_datadog_alert.sh`, `trigger_datadog_monitor.sh`, `trigger_demo_batch.sh`, `trigger_scan.sh`, `seed_demo.sh`, `bootstrap.py` |

## Quickstart (mock mode — no API keys)

```bash
git clone <this repo>
cd devin-orchestrator
cp .env.example .env                 # defaults are fine for mock mode

docker compose up --build
# orchestrator at http://localhost:8080
# dashboard at  http://localhost:8080/dashboard
```

If your Docker install has standalone Compose instead of the plugin,
use `docker-compose` for the same commands.

At first boot the orchestrator runs `bootstrap.ensure_bootstrap()` which
creates the playbooks, knowledge notes, and secrets in (mock) Devin and
caches the IDs at `data/bootstrap.json`. Subsequent boots are no-ops.

In a second shell:

```bash
./scripts/seed_demo.sh
# Six findings ingest. Each one references the org-level incident/CVE/ruff
# playbook, attaches Superset knowledge notes, and posts a structured
# output schema. Watch the dashboard tile "ACUs consumed" tick up live;
# when your Devin org exposes analytics endpoints, the "Devin insights"
# tile reflects /consumption too.
```

To kick off the incident/demo beat without waiting for Datadog SaaS, run:

```bash
./scripts/fire_datadog_alert.sh
```

That posts the same payload Datadog would send to `/webhooks/datadog`.
The handler now queues the incident run directly, and files the GitHub
audit issue too when `GITHUB_TOKEN` is configured.

## Live mode

```bash
# 1. Create a service user at app.devin.ai → Settings → Service Users.
#    Grant ManageOrgSessions + ImpersonateOrgSessions permissions.
#    Copy the cog_* key.

# 2. In .env:
DEVIN_API_KEY=cog_...
DEVIN_API_BASE=https://api.devin.ai/v3
DEVIN_ORG_ID=org_...
DEVIN_MOCK=0

# 3. GitHub:
GITHUB_TOKEN=ghp_...
GITHUB_REPO=your-org/superset
GITHUB_WEBHOOK_SECRET=<long random string>

# 4. On the Superset fork:
#    - Create label `devin-fix`
#    - Add a webhook to http://<your-host>:8080/webhooks/github
#      (content-type application/json, secret as above, Issues only)

# 5. Boot. First run will bootstrap the org primitives idempotently.
docker compose up --build

# Re-bootstrap on demand (e.g. after rotating the GitHub token):
curl -X POST http://localhost:8080/api/bootstrap
```

Need to expose `localhost:8080` to GitHub for a live demo?

```bash
NGROK_AUTHTOKEN=... docker compose --profile tunnel up
```

For a real Datadog monitor that you can trip on cue, import
`examples/datadog_demo_trigger_monitor.json`, attach the
`@webhook-devin-orchestrator` integration, then run:

```bash
./scripts/trigger_datadog_monitor.sh
```

## Endpoints

| Path                                         | Purpose                                                       |
| -------------------------------------------- | ------------------------------------------------------------- |
| `GET  /`                                     | Dashboard (HTML, auto-refresh, message drawer per row)        |
| `GET  /dashboard`                            | Alias for `/`                                                 |
| `POST /webhooks/github`                      | GitHub `issues.labeled` receiver                              |
| `POST /webhooks/datadog`                     | Datadog monitor alert receiver — files audit issue + queues run |
| `GET  /metrics`                              | Prometheus exposition (scraped by the DD Agent sidecar)        |
| `GET  /api/status`                           | JSON snapshot — stats + active runs + bootstrap IDs            |
| `GET  /api/runs`                             | JSON — last N runs                                             |
| `GET  /api/sessions/{id}/messages`           | Devin's reasoning trace for a specific session                 |
| `GET  /api/insights`                         | Cached Devin `/consumption` + `/sessions/insights`             |
| `POST /api/scan`                             | Manually fire one scanner pass                                 |
| `POST /api/findings`                         | Manually inject a `Finding` (bypasses GitHub)                  |
| `POST /api/demo/batch`                       | Deterministic CVE batch for recording without a Superset checkout |
| `POST /api/bootstrap`                        | Re-run org-primitive bootstrap (idempotent)                    |
| `POST /api/demo/reset`                       | Wipe runs + findings (keep bootstrap cache); for clean Loom takes |
| `GET  /healthz`                              | Liveness probe                                                 |

## Environment variables

See [`.env.example`](.env.example). Only `DEVIN_API_KEY`, `DEVIN_ORG_ID`,
and `DEVIN_MOCK=0` are required to leave mock mode.

| Variable                | Default                  | Notes                                              |
| ----------------------- | ------------------------ | -------------------------------------------------- |
| `DEVIN_MOCK`            | `1`                      | Set to `0` for live Devin v3 calls                 |
| `DEVIN_API_KEY`         | `cog_replace_me`         | Service-user credential (cog_*)                    |
| `DEVIN_API_BASE`        | `https://api.devin.ai/v3`| Override for self-hosted Devin Enterprise          |
| `DEVIN_ORG_ID`          | `org_replace_me`         | Organization ID                                    |
| `DEVIN_MAX_ACU`         | `20`                     | Per-session ACU ceiling                            |
| `DEVIN_PLAYBOOK_CVE`    | *(empty)*                | Populated by bootstrap; override to pin a version  |
| `DEVIN_PLAYBOOK_RUFF`   | *(empty)*                | Populated by bootstrap                             |
| `DEVIN_KNOWLEDGE_IDS`   | *(empty)*                | Populated by bootstrap; comma-separated            |
| `DEVIN_SECRET_GITHUB`   | *(empty)*                | Populated by bootstrap                             |
| `GITHUB_TOKEN`          | `ghp_replace_me`         | Required for issue posting + bootstrap secret      |
| `GITHUB_REPO`           | `your-org/superset`      | `owner/name` of the fork                           |
| `GITHUB_WEBHOOK_SECRET` | `change-me`              | HMAC secret                                        |
| `SCANNER_CRON`          | `0 */6 * * *`            | Cron 5-field, UTC                                  |
| `SCANNER_BATCH_MODE`    | `1`                      | One batch session vs. N independent sessions       |
| `SUPERSET_CHECKOUT`     | `/workspace/superset`    | Scanner reads `requirements/*.txt` from here       |
| `DEVIN_LABEL`           | `devin-fix`              | Label that triggers the webhook path               |
| `INSIGHTS_REFRESH_SECONDS` | `60`                  | How often to refresh cached Devin analytics        |
| `MOCK_FORCE_FAILURE_EVERY` | `0`                   | When >0, every Nth mock session fails with `out_of_credits`. Recording aid. |
| `DD_API_KEY`               | *(empty)*             | Datadog API key. Required for `--profile datadog`. |
| `DD_SITE`                  | `datadoghq.com`       | Override for non-US Datadog orgs.                  |

## Tests

```bash
pip install -r requirements.txt pytest pytest-asyncio
pytest -q
```

Test suites:
- `test_models.py` — fingerprint dedupe semantics
- `test_devin_client.py` — v3 response shape, batch fan-out, bootstrap idempotency, consumption/insights
- `test_orchestrator.py` — single + batch lifecycle, structured output persistence
- `test_bootstrap.py` — idempotency, settings hydration
- `test_webhook.py` — signature verify, attribution wiring, v3 dashboard rendering

All run in mock mode against the temp-DB conftest fixture; never touch
the network.

## Failure-mode summary

Full table in [`docs/architecture.md`](docs/architecture.md). Highlights:

- **Devin times out** → run marked `expired`; issue comment links the
  session URL.
- **Devin reports `suspended` with hard reason** (`out_of_credits`,
  `usage_limit_exceeded`, `payment_declined`, `org_usage_limit_exceeded`,
  `error`) → run fails fast with `last_error` carrying the v3
  `status_detail`. Dashboard shows it.
- **Devin reports `suspended` with soft reason** (`inactivity`,
  `waiting_for_user`) → one auto-nudge via `send_message`; otherwise
  surfaces as a yellow `suspended` pill for human pickup.
- **Restart mid-run** → lifespan handler rehydrates the in-flight gauge
  from the DB.
- **Bootstrap fails at startup** → orchestrator logs and continues
  without org primitives; `POST /api/bootstrap` can be invoked once
  the underlying issue is resolved.

## License & attribution

Permissively licensed for the take-home review. Targets the Apache
Superset repository (Apache 2.0); the fork referenced in `GITHUB_REPO`
is yours. Built against the Devin v3 Organization API:
<https://docs.devin.ai/api-reference/overview>.
