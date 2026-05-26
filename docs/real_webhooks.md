# Real webhooks runbook — ngrok + GitHub + Datadog

This is the setup you want when you've decided to demo with real
inbound webhook delivery from GitHub.com and Datadog SaaS — not the
local simulator scripts.

```
   ╔══════════════════════════════════════════════════════════════╗
   ║  1.  Install + auth ngrok                                     ║
   ║  2.  Start the tunnel — get a public https:// URL             ║
   ║  3.  Configure GitHub webhook  (URL + secret + Issues event)  ║
   ║  4.  Configure Datadog webhook integration (URL + payload)    ║
   ║  5.  Smoke test both legs                                     ║
   ║  6.  Update Loom plan to use real triggers                    ║
   ╚══════════════════════════════════════════════════════════════╝
```

> **One caveat:** free ngrok URLs change every session. You'll need to
> re-paste the URL into GitHub's webhook UI and into Datadog's integration
> each time you restart the tunnel. If you record more than one take,
> consider a paid ngrok plan with a static domain (~$8/mo) — saves you
> from re-configuring twice.

---

## 1 — ngrok install + auth

**macOS:**
```bash
brew install ngrok
```

**Linux:**
```bash
curl -s https://ngrok-agent.s3.amazonaws.com/ngrok.asc | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null \
  && echo "deb https://ngrok-agent.s3.amazonaws.com buster main" | sudo tee /etc/apt/sources.list.d/ngrok.list \
  && sudo apt update && sudo apt install ngrok
```

Sign up at ngrok.com → grab your authtoken → register once per machine:

```bash
ngrok config add-authtoken <YOUR_AUTHTOKEN>
```

---

## 2 — Start the tunnel

**Option A — host-side (recommended for the demo):**

```bash
ngrok http 8080
```

You'll see:

```
Session Status                online
Forwarding                    https://a1b2c3d4.ngrok-free.app -> http://localhost:8080
```

Copy that `https://....ngrok-free.app` URL. You'll paste it twice in the
next two steps.

**Option B — docker-compose sidecar:**

Set `NGROK_AUTHTOKEN` in `.env` (added by the runbook), then:

```bash
docker compose --profile tunnel up -d ngrok
docker compose logs ngrok | grep "url="
```

You can also visit the ngrok web inspector at `http://localhost:4040` to
see live request traffic — useful when troubleshooting.

Keep this tunnel running for the duration of the demo. If it dies, the
URL changes and you'll need to redo Steps 3 + 4.

---

## 3 — GitHub webhook

On your Superset fork:

**Settings → Webhooks → Add webhook**

| Field             | Value                                                    |
|-------------------|----------------------------------------------------------|
| Payload URL       | `https://<your-ngrok>.ngrok-free.app/webhooks/github`    |
| Content type      | `application/json`                                        |
| Secret            | *paste your `GITHUB_WEBHOOK_SECRET` from .env*           |
| SSL verification  | Enabled                                                  |
| Which events?     | *Let me select* → ✅ **Issues** only (uncheck Pushes)     |
| Active            | ✅                                                        |

Click **Add webhook**.

GitHub immediately fires a `ping` event. In your orchestrator logs:

```bash
docker compose logs -f orchestrator | jq -r .
```

You should see a 200 response logged. The orchestrator's webhook handler
treats `ping` as `{"ignored": true, "reason": "event 'ping'"}` — that's
correct. The handler only acts on `issues.labeled`.

**Smoke test:** in your fork, find one of the seeded issues, **remove
the `devin-fix` label, then add it back**. The label-add fires the
webhook again and you should see:

```json
{"message": "orchestrator: queued run", "run_id": "run-...", "playbook_id": "pb_...", "triggering_actor": "<your-github-handle>"}
```

If you see `401 invalid signature`, the `GITHUB_WEBHOOK_SECRET` in
`.env` doesn't match what you pasted in the GitHub form. Fix and
retry.

---

## 4 — Datadog webhook integration

In Datadog: **Integrations → Webhooks** (built-in integration, no
install needed).

Click **New** → fill:

| Field             | Value                                                    |
|-------------------|----------------------------------------------------------|
| Name              | `devin-orchestrator`                                     |
| URL               | `https://<your-ngrok>.ngrok-free.app/webhooks/datadog`   |
| Payload           | *(see template below)*                                   |
| Custom headers    | `X-Datadog-Signature: <signature here is computed by you... see below>` |

### Payload template

Paste the following into the Payload box. Datadog templates these `$`
variables when the webhook fires:

```json
{
  "alert_id":         "$ALERT_ID",
  "monitor_name":     "$ALERT_TITLE",
  "service":          "$ALERT_TYPE",
  "env":              "$EVENT_TYPE",
  "priority":         "$ALERT_PRIORITY",
  "event_type":       "$EVENT_TYPE",
  "snapshot":         "$SNAPSHOT",
  "link":             "$LINK",
  "tags":             "$TAGS",
  "metric_value":     "$VALUE",
  "message":          "$TEXT_ONLY_MSG",
  "suspected_change": "$LAST_UPDATED"
}
```

The orchestrator's parser is tolerant — extra fields are ignored,
missing optional fields default to `—`.

### Signing the payload

Datadog's built-in webhook integration **does not natively HMAC-sign
payloads** — that's a known gap of the integration. The orchestrator
provides a dedicated env var for the Datadog secret, separate from the
GitHub one, so you can run GitHub in strict mode while accepting
unsigned Datadog payloads during the demo. Two postures:

**Posture A — accept unsigned (recommended for the demo)**

In `.env`:

```bash
DATADOG_WEBHOOK_SECRET=     # empty → orchestrator accepts unsigned with WARN log
GITHUB_WEBHOOK_SECRET=<long random>   # still strict for GitHub
```

The Datadog handler logs a `datadog webhook: secret unset, accepting
unsigned request` WARN line on every request — auditable but doesn't
reject. The GitHub path is independently locked down at strict
verification.

**Posture B — strict signing via Datadog Workflow Automation**

Use Datadog's **Workflow Automation** (or any pre-webhook proxy) to
compute the HMAC and inject it as a header. The orchestrator will
validate it.

1. Pick a secret: `openssl rand -hex 32` → put it in `.env` as
   `DATADOG_WEBHOOK_SECRET=<value>`.
2. In Datadog Workflow Automation, build a workflow that:
   - Triggers on the same monitor event
   - Computes `hex(HMAC-SHA256(secret=<value>, body=<JSON>))`
   - POSTs to `<ngrok>/webhooks/datadog` with header
     `X-Datadog-Signature: <hex>`
3. Disable the built-in webhook integration on that monitor so you
   only get the signed flow.

This is what you'd actually use in production. For the Loom, posture A
is the safer recording choice (one less moving part).

### Attach the webhook to a monitor

In Datadog: **Monitors → New Monitor** (or pick an existing one) →
under *Notify your team*, mention `@webhook-devin-orchestrator`. The
webhook fires on each transition into `Alert` state.

For the demo, the most reliable option is the manual trigger monitor:

1. Import `examples/datadog_demo_trigger_monitor.json`.
2. Confirm the monitor message includes `@webhook-devin-orchestrator`.
3. Trigger it from your laptop:

```bash
./scripts/trigger_datadog_monitor.sh
```

That script submits a single custom metric point,
`devin.demo.trigger{service:superset-web,env:production}=1`, so the
monitor goes red in the next evaluation cycle and calls your webhook.

Alternative: create a synthetic monitor whose threshold you can flip
rather than waiting for a real production signal:

- Monitor type: *Metric*
- Define the metric: anything you can artificially spike (e.g.
  `system.load.1` on your laptop). For a clean demo, use:
  `avg(last_5m):avg:system.load.1{*} > 1000` — won't fire from real
  load, so you can flip the threshold to `> 0.01` during the demo to
  trigger it, then back.

(Yes, this is theatrical. It's a demo.)

### Smoke test

Trigger the monitor:

```bash
./scripts/trigger_datadog_monitor.sh
```

In your orchestrator logs you should see:

```json
{"message": "datadog: filing issue", "alert_id": "...", "monitor": "..."}
```

…followed by `orchestrator: queued run`. The handler also files a
GitHub issue when `GITHUB_TOKEN` is configured; the run no longer
depends on GitHub emitting a separate label webhook.

---

## 5 — End-to-end smoke test

With ngrok running and both webhooks configured:

```bash
# Watch the full pipeline live
docker compose logs -f orchestrator | jq -r .
```

Then in another shell, trigger the Datadog demo monitor:

```bash
./scripts/trigger_datadog_monitor.sh
```

You should see, in order:

1. Datadog UI shows the monitor go red
2. Orchestrator logs: `datadog: filing issue`
3. Orchestrator logs: `orchestrator: queued run`
4. GitHub fork's issues tab: a new issue tagged `devin-fix`
5. Devin's UI (`app.devin.ai`): a new session
6. ~5-15 min later: Devin opens a PR in your fork
7. Datadog dashboard widgets update: ACUs ticking, runs_total
   incrementing

To recover the monitor for another take, wait for the one-minute metric
window to age out or send:

```bash
./scripts/trigger_datadog_monitor.sh 0
```

---

## 6 — Hardening notes (post-demo)

For production deployment, the following gaps need closing:

| Gap | Fix |
|---|---|
| Datadog webhook unsigned | Use Datadog Workflow Automation to compute HMAC; orchestrator already verifies the header |
| ngrok URL not stable | Pay for a static domain, or deploy the orchestrator (Render, Fly.io) for a persistent URL |
| Free ngrok shows a warning page to browsers | Doesn't affect API webhooks; use `ngrok http 8080 --domain=<paid-domain>` to remove |
| `GITHUB_WEBHOOK_SECRET` in plain `.env` | Move to a real secret manager. The orchestrator already references it from env, not from disk |
| No webhook replay protection | Add a sliding-window dedupe on the delivery ID (GitHub's `X-GitHub-Delivery` header, Datadog's `alert_id`) |
| No request-rate limit on `/webhooks/*` | Add slowapi / fastapi-limiter middleware |

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| GitHub webhook UI shows "Last delivery: 502" | Your laptop's docker is down. Restart `docker compose up` |
| GitHub webhook UI shows "Last delivery: 401" | Secret mismatch. Re-paste in both places |
| ngrok URL changed and I forgot to update | GitHub will retry deliveries 8 times then give up. The Recent Deliveries tab lets you replay them after you fix the URL |
| Datadog monitor fires but no issue appears | Check the orchestrator logs for `datadog: failed to file issue` — usually GitHub token problem. The Devin run should still queue directly. |
| Datadog monitor fires but no Devin session spawns | Check for `orchestrator: dedupe` first. If it deduped, run `curl -X POST http://localhost:8080/api/demo/reset` before retrying. |
| Devin session runs forever | Increase `DEVIN_MAX_ACU` or check the session in Devin's UI for a `waiting_for_user` state |
