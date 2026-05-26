# Architecture

```
              ┌──────────────┐         ┌──────────────────────────┐
              │   Datadog    │         │  GitHub fork (Superset)  │
              │   Monitor    │         │  Issues · PRs · Labels   │
              └──────┬───────┘         └───┬────────────┬─────────┘
                     │ monitor fires       │ PR opened  │ issues.labeled
                     ▼                     ▲            ▼
            ┌─────────────────┐            │     ┌─────────────────┐
            │ POST /webhooks/ │  files     │     │ POST /webhooks/ │
            │     datadog     │  issue ───▶│     │     github      │
            └────────┬────────┘            │     └────────┬────────┘
                     │ enqueues run        │              │
                     │      ┌──────────────┴───┐          │
                     │      │ Scheduled scanner │         │
                     │      │  pip-audit, ruff  │         │
                     │      └──────────┬───────┘          │
                     │                 │                   │
                     ▼                 ▼                   ▼
            ┌─────────────────────────────────────────────────────┐
            │                Orchestrator core                    │
            │  • dedupe by fingerprint                            │
            │  • create v3 session: playbook + knowledge +        │
            │    secret + structured_output_schema +              │
            │    incident links + create_as_user_id               │
            │  • poll status/status_detail/acus_consumed          │
            │  • persist outcome + comment on the issue           │
            └────┬──────────────────────┬──────────────────────┬──┘
                 │                      │                      │
                 ▼                      ▼                      ▼
         ┌─────────────┐        ┌───────────────┐      ┌──────────────┐
         │   SQLite    │        │  Devin v3 API │      │  Bootstrap   │
         │  findings/  │        │   sessions    │◀─────│  (once at    │
         │    runs     │        │   playbooks   │      │   startup)   │
         └─────────────┘        │   knowledge   │      │              │
                                │   secrets     │      │ playbooks ×3 │
                                │ consumption   │      │ knowledge ×4 │
                                │   insights    │      │ secrets   ×1 │
                                └───────┬───────┘      └──────────────┘
                                        │
                  ┌─────────────────────┴─────────────────────┐
                  │                                            │
                  ▼                                            ▼
         ┌─────────────────────┐                ┌──────────────────────┐
         │  HTML dashboard     │                │  Datadog Agent       │
         │  /metrics           │                │  (sidecar)           │
         │  /api/insights      │  ──scrape──▶   │  /metrics OpenMetrics│
         │  /api/status        │  ──logs────▶   │  JSON logs           │
         │  JSON logs (stdout) │  ──traces──▶   │  ddtrace APM         │
         └─────────────────────┘                └──────────┬───────────┘
                                                            │
                                                            ▼
                                                  ┌───────────────────┐
                                                  │   Datadog SaaS    │
                                                  │ dashboard·monitor·│
                                                  │ APM·logs·metrics  │
                                                  └─────────┬─────────┘
                                                            │ monitor fires
                                                            │ on success_rate < 90%
                                                            └──▶ /webhooks/datadog
                                                                 (recursive loop)
```

## Why this shape

**Three triggers, one orchestrator.** Datadog webhook, GitHub webhook, and the scheduled scanner all produce a `Finding` and call `orchestrator.handle_finding` (or `handle_batch`). Same dedupe, same retry policy, same metrics instrumentation — wherever the work comes from.

**Issue-backed Datadog alerts.** The Datadog webhook files a GitHub issue with `devin-fix` + machine-readable incident markers, then directly calls `orchestrator.handle_finding`. That keeps the GitHub issue as the durable audit artifact without depending on GitHub to emit a second `issues.labeled` event for labels supplied at issue creation time. If a later label webhook arrives anyway, fingerprint dedupe suppresses the duplicate.

**Bootstrap is the org-primitive layer.** On first boot, the orchestrator idempotently creates three playbooks (CVE bump / Ruff fix / Incident triage), four knowledge notes (Superset conventions, test commands, architecture map, Datadog monitor context), and one secret (GitHub token) in your Devin org. IDs cached at `data/bootstrap.json`. Sessions reference these by ID, never by inline content.

**Devin is the only side-effecting code-writer.** The orchestrator writes SQLite rows and posts GitHub comments. The actual code remediation is delegated entirely to Devin via `create_session` with a playbook + knowledge + structured-output contract. Devin decides the method; we enforce the outcome shape.

**Observability has two layers.**
- *Local:* HTML dashboard, `/metrics` Prometheus endpoint, `/api/status`, `/api/insights` (which pulls Devin's own `/consumption` + `/sessions/insights`).
- *Datadog SaaS:* an Agent sidecar (opt-in via `--profile datadog`) scrapes `/metrics` as OpenMetrics, tails JSON logs from the container, receives APM traces from `ddtrace-run`. The closing loop is the recursive monitor — Datadog watches whether Devin is working, and fires a Devin investigation if it isn't.

## Failure modes

| Failure                          | Detection                                  | Action                                                                                       |
| -------------------------------- | ------------------------------------------ | -------------------------------------------------------------------------------------------- |
| Devin session times out          | Poll exceeds `MAX_POLL_DURATION_SECONDS`   | Mark `expired`; issue comment links the session URL                                          |
| Devin `suspended` (soft)         | `status_detail` ∈ {inactivity, waiting_for_user} | Mark `suspended`; one auto-nudge via `send_message`                                    |
| Devin `suspended` (hard)         | `status_detail` ∈ {out_of_credits, usage_limit_exceeded, payment_declined, org_usage_limit_exceeded, error} | Fail fast; `last_error` carries the detail; dashboard pill shows reason  |
| Devin `error`                    | Status enum                                | Mark `failed`; `last_error` carries the v3 detail                                            |
| Devin finishes without a PR      | Status `exit`, empty `pull_requests`       | Trust `structured_output.status` if present (e.g. `blocked`); else mark `failed`             |
| Bootstrap fails at boot          | Exception in `ensure_bootstrap`            | Log + continue; orchestrator runs without playbooks; `POST /api/bootstrap` retries          |
| GitHub API down                  | httpx raises                               | Run drives to completion; comment failure logged; dashboard still works                      |
| Orchestrator restart mid-run     | `runs_in_flight` gauge stale               | Lifespan handler rehydrates from `list_active_runs()`                                        |
| Duplicate webhook delivery       | Fingerprint dedupe                         | `{"deduped": true}`; no second session                                                       |
| Devin API key revoked            | 401 from any endpoint                      | Run fails; structured log line with the endpoint                                             |
| Datadog Agent unreachable        | ddtrace warnings                           | Orchestrator unaffected; traces buffer locally; metrics still served at `/metrics`           |
| Datadog SaaS quota exceeded      | Monitor doesn't fire                       | Local dashboard + `/metrics` still authoritative; no orchestrator impact                     |
