# Live setup runbook

From "API key in hand" to "recording-ready" — about 60 minutes if you
work through it in one sitting. This is the **real-webhook + full
Datadog observability** path. For the simulated alternative, just skip
steps 9 and 10 and run `./scripts/fire_datadog_alert.sh` during the
recording instead.

You need:

- A Devin **service-user** API key (`cog_*`) + the org_id
- A GitHub fork of `apache/superset` + a fine-grained PAT
- A Datadog account + API key (free trial works)
- Docker running locally
- ngrok (for real webhooks to reach your laptop)

```
   ╔══════════════════════════════════════════════════════════════════╗
   ║  1.  Provision Devin (service user + Devin GitHub App install)   ║
   ║  2.  Provision GitHub (fork + Issues enabled + PAT + secret)     ║
   ║  3.  Provision Datadog (API key + site)                          ║
   ║  4.  Fill .env                                                   ║
   ║  5.  ./scripts/preflight.sh                                      ║
   ║  6.  docker compose --profile datadog up --build -d              ║
   ║  7.  Verify bootstrap in Devin's UI                              ║
   ║  8.  Optional: ./scripts/seed_github_issues.sh (GitHub issue prep)║
   ║  9.  ngrok http 8080  → public URL                               ║
   ║ 10.  Register GitHub + Datadog webhooks against the ngrok URL    ║
   ║ 11.  Import Datadog dashboard + 7 monitors                       ║
   ║ 12.  Smoke test the full pipeline                                ║
   ║ 13.  Practice the 4-act demo, then record                        ║
   ╚══════════════════════════════════════════════════════════════════╝
```

---

## 1 — Devin

Verify your key's shape:

```bash
echo "$DEVIN_API_KEY" | head -c 4
```

- `cog_` → service-user key. v3-ready. ✓
- `apk_` → personal key (v1-only). Create a service user instead at
  app.devin.ai → Settings → Service Users → New, with permissions:

  | Permission                | Why                                              |
  |---------------------------|--------------------------------------------------|
  | `ManageOrgSessions`       | Create/get/message/archive sessions              |
  | `ManageOrgPlaybooks`      | Bootstrap creates 3 playbooks                    |
  | `ManageOrgKnowledge`      | Bootstrap creates 4 knowledge notes              |
  | `ManageOrgSecrets`        | Bootstrap creates the GitHub-token secret        |
  | `ImpersonateOrgSessions`  | For `create_as_user_id` attribution (recommended)|

**Find your `org_id`:**

```bash
curl -sS -H "Authorization: Bearer $DEVIN_API_KEY" \
  https://api.devin.ai/v3/self | jq '.org_id'
```

(Or read it off the `app.devin.ai/orgs/<org_id>/...` URL after sign-in.)

**Install Devin's GitHub App on your fork.** This is the step that
actually grants Devin the ability to clone, commit, and open PRs.
Without it, sessions reach Devin but no PR ever appears.

Devin UI → Settings → Integrations → GitHub → **Install / Configure**
→ choose your account → **Only select repositories** → tick your
Superset fork → Install.

You can verify by looking at github.com/settings/installations — you
should see "Devin" with access to your Superset fork.

---

## 2 — GitHub

```bash
gh repo fork apache/superset --clone=false --remote=false
```

**Enable issues on the fork** (forks have them off by default):

- Your fork → Settings → Features → tick **Issues**.

**Fine-grained PAT.** GitHub → Settings → Developer settings → Personal
access tokens → Fine-grained tokens → Generate new token.
- Resource owner: your account
- Repository access: *Only select repositories* → your Superset fork
- Permissions: Issues (rw), Contents (r), Pull requests (r), Metadata (r)

The orchestrator uses this PAT to file scanner-generated issues and
post comments back. It does **not** need write access to code — Devin's
GitHub App handles that.

**Webhook secret** — a long random string you'll paste in `.env` and in
the GitHub webhook UI later:

```bash
openssl rand -hex 32
```

Save the output somewhere; you need it twice.

---

## 3 — Datadog

- **API key:** app.datadoghq.com → Organization Settings → API Keys →
  New key.
- **Site:** usually `datadoghq.com`. Check your URL bar: it may be
  `datadoghq.eu`, `us3.datadoghq.com`, `us5.datadoghq.com`,
  `ap1.datadoghq.com`, or `ddog-gov.com`.

Full reference for what gets ingested and how: `docs/datadog_setup.md`
and `docs/observability.md`.

---

## 4 — `.env`

```bash
cd devin-orchestrator
cp .env.example .env
```

Minimum required for the live demo:

```bash
# --- Devin ---
DEVIN_API_KEY=cog_xxxxxxxxxxxxxxxx
DEVIN_API_BASE=https://api.devin.ai/v3
DEVIN_ORG_ID=org_xxxxxxxxxxxxxxxx
DEVIN_MOCK=0
DEVIN_MAX_ACU=20

# --- GitHub ---
GITHUB_TOKEN=github_pat_xxxxxxxxx
GITHUB_REPO=<your-handle>/superset
GITHUB_WEBHOOK_SECRET=<the openssl rand -hex 32 output>

# --- Webhook secrets (separate per handler) ---
# Datadog's built-in webhook integration doesn't sign payloads; leaving
# this empty makes the orchestrator accept unsigned requests with a
# WARN log. GitHub's secret stays strict above — the two are independent.
DATADOG_WEBHOOK_SECRET=

# --- Datadog ---
DD_API_KEY=xxxxxxxxxxxxxxxx
DD_SITE=datadoghq.com

# --- Demo polish (live mode: keep at 0) ---
MOCK_FORCE_FAILURE_EVERY=0
```

Leave the bootstrap-id env vars (`DEVIN_PLAYBOOK_*`, `DEVIN_KNOWLEDGE_IDS`,
`DEVIN_SECRET_GITHUB`) blank. The first boot populates them.

---

## 5 — Preflight

```bash
chmod +x scripts/preflight.sh
./scripts/preflight.sh
```

Green means: key shape ok, Devin API accepts auth, GitHub token resolves
your repo, Docker is running. Red lines tell you exactly what to fix.

---

## 6 — Boot

```bash
docker compose --profile datadog up --build -d
docker compose logs -f orchestrator | jq -r .
```

On this laptop, Docker is using standalone Compose, so the equivalent
commands are `docker-compose --profile datadog up --build -d` and
`docker-compose logs -f orchestrator`.

You should see, in order:

1. `Devin client: LIVE mode (v3)` (NOT mock — confirm)
2. `bootstrap: created playbook` × 3 (CVE, Ruff, Incident)
3. `bootstrap: created knowledge` × 4 (conventions, tests, arch, Datadog)
4. `bootstrap: created secret` × 1
5. `orchestrator: booted (v3)` with `mock: false`
6. `insights: refreshed total_acus=0`, or a non-blocking 404 warning if
   your Devin org does not expose the analytics endpoints yet

Also check the agent is healthy:

```bash
docker compose exec dd-agent agent status | grep -E "API Key|openmetrics|Sending Logs"
```

`API Key is valid`, `openmetrics` listed under Running Checks, `Sending
Logs: enabled`. If any are missing, see `docs/datadog_setup.md`.

Open the dashboard at <http://localhost:8080/dashboard> — top-right
shows **LIVE mode (v3)** and your `org_id`.

---

## 7 — Verify bootstrap in Devin's UI

app.devin.ai → your org →

- **Playbooks** → `Devin Orchestrator — CVE bump`, `... Ruff fix`,
  `... Incident triage`.
- **Knowledge** → 4 notes including `Datadog monitor context`.
- **Secrets** → `orchestrator_github_token`.

Missing? `curl -X POST http://localhost:8080/api/bootstrap` to retry.

---

## 8 — Seed issues (optional)

```bash
set -a; source .env; set +a
chmod +x scripts/seed_github_issues.sh
./scripts/seed_github_issues.sh
```

Files 6 issues (4 CVEs, 2 lint) into your fork, each pre-labeled
`devin-fix`. This is useful if you want the GitHub Issues tab to show a
seeded backlog before recording. The deterministic Act 3 batch does not
depend on these issues.

**Heads-up:** if your GitHub webhook is already configured, remove and
re-add `devin-fix` on a seeded issue only when you intentionally want to
trigger a separate run.

---

## 9 — ngrok tunnel

This is the public URL GitHub and Datadog will use to reach your
laptop.

```bash
# Once per machine (free ngrok account):
ngrok config add-authtoken <YOUR_AUTHTOKEN>

# Then start the tunnel (keep this shell running):
ngrok http 8080
```

You'll see:

```
Forwarding   https://a1b2c3d4.ngrok-free.app -> http://localhost:8080
```

Copy that URL. You'll paste it twice in step 10.

> Free ngrok URLs change on every restart. If you record more than one
> take, consider a paid static domain (~$8/mo) — saves re-pasting twice
> for every retry. Full ngrok options in `docs/real_webhooks.md`.

---

## 10 — Register the real webhooks

### GitHub

Your fork → **Settings → Webhooks → Add webhook**:

| Field             | Value                                                  |
|-------------------|--------------------------------------------------------|
| Payload URL       | `https://<your-ngrok>.ngrok-free.app/webhooks/github`  |
| Content type      | `application/json`                                     |
| Secret            | *paste your `GITHUB_WEBHOOK_SECRET` from .env*         |
| SSL verification  | Enabled                                                |
| Which events?     | *Let me select* → ✅ **Issues** only                    |
| Active            | ✅                                                     |

Click **Add webhook**. GitHub fires a `ping` immediately — orchestrator
logs `{"ignored": true, "reason": "event 'ping'"}` which is correct.

### Datadog

Datadog UI → **Integrations → Webhooks → New**:

| Field             | Value                                                   |
|-------------------|---------------------------------------------------------|
| Name              | `devin-orchestrator`                                    |
| URL               | `https://<your-ngrok>.ngrok-free.app/webhooks/datadog`  |
| Payload           | *(see template in `docs/real_webhooks.md` §4)*          |

**Signing caveat:** Datadog's built-in webhook integration doesn't
HMAC payloads. The orchestrator uses a *separate* secret for the
Datadog path (`DATADOG_WEBHOOK_SECRET`) so this doesn't compromise
GitHub signing.

For the demo, leave `DATADOG_WEBHOOK_SECRET=` empty in `.env` — the
Datadog handler then accepts unsigned requests with a WARN log, while
`GITHUB_WEBHOOK_SECRET` remains strict. Production hardening (using
Datadog Workflow Automation to inject a signed header) is in
`docs/real_webhooks.md` → Posture B.

**Create the monitor that will fire the webhook on demand**:

- Datadog → **Monitors → New Monitor → Import**
- Paste `examples/datadog_demo_trigger_monitor.json`
- Confirm the message contains `@webhook-devin-orchestrator`

When you want it to fire during the demo:

```bash
./scripts/trigger_datadog_monitor.sh
```

The script submits `devin.demo.trigger=1` to Datadog. The monitor goes
red in the next evaluation cycle; orchestrator files the audit issue and
queues the incident run directly, so it does not depend on GitHub
emitting a separate label webhook.

---

## 11 — Import the Datadog dashboard + monitors

In Datadog:

- **Dashboards → New Dashboard → Import dashboard JSON** → paste
  `examples/datadog_dashboard.json`. 23 widgets across three rows
  (outcome / pipeline / dependency).
- **Monitors → New Monitor → Import** → paste the contents of one
  monitor from `examples/datadog_monitors.json` at a time. The file
  contains 7 monitors:

| # | Monitor | Why |
|---|---|---|
| 1 | Success rate < 90% (15m) | The recursive "Devin watches Devin" hook — wire `@webhook-devin-orchestrator` for the closing-loop demo beat |
| 2 | Out-of-credits failures > 0 | Cost-runaway alarm |
| 3 | Time-to-PR p95 > 30 min | SLO breach |
| 4 | Webhook signature failures > 5 | Security signal |
| 5 | Bootstrap service check CRITICAL | Operational health |
| 6 | Devin API errors > 5 | Devin platform health |
| 7 | Insights cache age > 5 min | Background-loop health |

The imported observability monitors are intentionally data-dependent.
If the success-rate monitor does not fire on a clean demo, that usually
means the denominator has no recent completed runs. Use
`examples/datadog_demo_trigger_monitor.json` as the reliable kickoff
monitor, then show the imported monitors as the "Datadog watches the
orchestrator" layer.

---

## 12 — Smoke test

End-to-end happy path:

```bash
# In one shell: tail the full log stream
docker compose logs -f orchestrator | jq -r .
```

Then trigger the Datadog demo monitor:

```bash
./scripts/trigger_datadog_monitor.sh
```

You should see, in order:

1. **Datadog UI** — monitor goes red
2. **Orchestrator logs** — `datadog: filing issue`
3. **Orchestrator logs** — `orchestrator: queued run`
4. **GitHub fork → Issues** — new issue tagged `devin-fix` appears
5. **Devin UI** (`app.devin.ai`) — new session listed; click in to see
   the incident playbook, Datadog knowledge, and incident link in the prompt
6. **Dashboard** (`localhost:8080/dashboard`) — new row, ACU ticker
   climbing, status flips through `new → running → succeeded`
7. **GitHub fork → PRs** — Devin opens a PR (5-15 min typically)
8. **Datadog dashboard** — widgets update: runs_total, PRs opened,
   ACUs consumed
9. **Datadog Event Stream** — three events: "Datadog alert ingested",
   "Devin run terminal", maybe "bootstrap complete"

To let the monitor recover for another take, either wait for the
one-minute metric window to age out or send a recovery point:

```bash
./scripts/trigger_datadog_monitor.sh 0
```

If anything in 1-9 doesn't happen, the troubleshooting matrix at the
bottom of this doc + the one in `docs/real_webhooks.md` cover the
common causes.

For clean re-takes between smoke tests / practice runs:

```bash
curl -X POST http://localhost:8080/api/demo/reset
```

(Bootstrap cache is preserved; SQLite runs + findings are wiped.)

---

## 13 — Practice & record

Follow `docs/loom_script.md`. The four-act flow with real webhooks:

1. **Act 1 (0:00-1:30):** Run `./scripts/trigger_datadog_monitor.sh`.
   Watch real Datadog → orchestrator → GitHub issue → Devin session.
2. **Act 2 (1:30-2:30):** Walk through Devin's UI live. Show the
   playbook + knowledge + incident link. Switch to your dashboard;
   session reaches `succeeded` with PR link.
3. **Act 3 (2:30-3:30):** `./scripts/trigger_demo_batch.sh` → batch
   parent + children for deterministic CVE backlog work. Use
   `./scripts/trigger_scan.sh` only when `workspace/superset` is mounted
   and you want the real scanner path.
4. **Act 4 (3:30-4:30):** Switch to the Datadog dashboard. Show the
   tiles, the trace map (APM widget), the event stream, the recursive
   monitor.

Pre-recording prep:
- Make sure the manual Datadog demo monitor is recovered
- `POST /api/demo/reset` to clear any prior runs
- Use `./scripts/trigger_demo_batch.sh` for Act 3 on this local setup;
  `./scripts/trigger_scan.sh` currently needs `workspace/superset`
- All 6+ tabs from the Loom checklist pre-loaded
- ngrok tunnel up and stable
- Devin API key has enough ACU budget for ~5-7 sessions

---

## Cost expectations

- Devin: ~25-40 ACUs total for the 4-act recording, plus any practice
  runs. Comfortably within a Teams-tier monthly allowance.
- Datadog: well under free-trial limits. ~30 metric points/min,
  ~10-50 traces/min during the recording.
- ngrok: free tier is enough; only thing you'd pay for is a static
  domain.
- GitHub: free.

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| `Devin client: MOCK mode` in logs | `DEVIN_MOCK` not set to `0` |
| `bootstrap: failed` | Service user missing one of the `Manage*` permissions |
| GitHub webhook UI shows 401 in Recent Deliveries | `GITHUB_WEBHOOK_SECRET` mismatch between `.env` and the GitHub form. Re-paste both |
| GitHub webhook UI shows 502 | Your laptop/Docker is down or ngrok dropped. Restart and re-paste the URL |
| Webhook returns `{"deduped": true}` | Run for that finding already exists. `POST /api/demo/reset` then retry |
| Session reaches Devin but no PR appears | Devin GitHub App not installed on your fork (step 1) |
| Datadog widgets empty after 5 min | DD Agent not healthy. `docker compose logs dd-agent | tail -30` |
| Datadog monitor fires but no GitHub issue | Check orchestrator logs for `datadog: failed to file issue` — usually GitHub token problem |
| `out_of_credits` in dashboard | Real — top up at app.devin.ai → Billing, or raise `DEVIN_MAX_ACU` |
| ngrok URL changed and webhooks 404 | Free tier rotates. Update URL in GitHub form + Datadog integration, or pay for a static domain |
| ngrok shows a warning page first | Affects browsers only, not API webhooks. No action needed |

For the deep webhook setup (signature templates, monitor configuration,
hardening), see `docs/real_webhooks.md`.

For the full signal inventory (metrics, logs, traces, events), see
`docs/observability.md`.
