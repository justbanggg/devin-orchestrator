#!/usr/bin/env bash
# fire_datadog_alert.sh — simulate a Datadog monitor alert hitting our
# /webhooks/datadog endpoint. Drop-in replacement for "configure a real
# Datadog webhook integration" during the Loom recording.
#
# Usage:
#   ./scripts/fire_datadog_alert.sh                       # default: Superset #33304
#   ./scripts/fire_datadog_alert.sh recovered             # recovery event (no-op)
#   ./scripts/fire_datadog_alert.sh custom payload.json   # any payload file
#
# Signing: if DATADOG_WEBHOOK_SECRET is set (or present in .env), we sign the
# body with HMAC-SHA256 so the orchestrator's signature check passes.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

ORCH="${ORCH:-http://localhost:8080}"
MODE="${1:-triggered}"

if [[ "$MODE" == "custom" ]]; then
  PAYLOAD_FILE="${2:?usage: $0 custom <payload.json>}"
  PAYLOAD=$(cat "$PAYLOAD_FILE")
elif [[ "$MODE" == "recovered" ]]; then
  PAYLOAD=$(cat <<'EOF'
{
  "alert_id":     "superset-33304-demo",
  "monitor_name": "Superset · Swagger OpenAPI broken behind route prefix",
  "service":      "superset-web",
  "env":          "production",
  "priority":     "P2",
  "event_type":   "recovered",
  "metric_value": "0",
  "message":      "Monitor recovered."
}
EOF
)
else
  ALERT_ID="${DATADOG_ALERT_ID:-superset-33304-$(date +%s)}"
  # Default: a triggered app-health alert pointing at a real, scoped Superset
  # issue that should make for a small Devin PR.
  PAYLOAD=$(cat <<EOF
{
  "alert_id":     "${ALERT_ID}",
  "monitor_name": "Superset · Swagger OpenAPI broken behind route prefix",
  "service":      "superset-web",
  "env":          "production",
  "priority":     "P2",
  "event_type":   "triggered",
  "snapshot":     "https://github.com/apache/superset/issues/33304",
  "link":         "https://github.com/apache/superset/issues/33304",
  "tags":         "service:superset-web,env:production,team:platform,github_issue:33304",
  "metric_value": "18",
  "message":      "Apache Superset issue #33304: Swagger UI fails when SUPERSET_APP_ROOT is set to /prefix. /prefix/swagger/v1 loads, but the UI requests /api/v1/_openapi instead of /prefix/api/v1/_openapi, causing the OpenAPI spec request to fail.",
  "suspected_change": "Route-prefix support does not appear to be applied to the Swagger/OpenAPI config URL. Reproduce with SUPERSET_APP_ROOT=/prefix and visit /prefix/swagger/v1."
}
EOF
)
fi

HEADERS=(-H "Content-Type: application/json")
# Only sign when DATADOG_WEBHOOK_SECRET is set. The orchestrator's
# verification accepts unsigned requests when its secret is empty, which
# is the demo default — Datadog's native webhook integration doesn't
# sign payloads.
if [[ -n "${DATADOG_WEBHOOK_SECRET:-}" ]]; then
  SIG=$(printf '%s' "$PAYLOAD" | openssl dgst -sha256 -hmac "$DATADOG_WEBHOOK_SECRET" -binary | xxd -p -c 256)
  HEADERS+=(-H "X-Datadog-Signature: $SIG")
fi

echo ">> POST $ORCH/webhooks/datadog  ($MODE)"
curl -sS -X POST "${HEADERS[@]}" -d "$PAYLOAD" "$ORCH/webhooks/datadog" | python3 -m json.tool
echo
if [[ "$MODE" == "recovered" ]]; then
  echo ">> Recovered events are acknowledged and ignored; no run is queued."
else
  echo ">> The Datadog handler queues the incident run directly."
  echo "   If GITHUB_TOKEN is set, it also files a devin-fix issue as the audit trail."
  echo "   Watch the dashboard at $ORCH/dashboard."
fi
