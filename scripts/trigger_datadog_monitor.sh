#!/usr/bin/env bash
# trigger_datadog_monitor.sh — submit one custom metric point that trips the
# manual Datadog demo monitor in examples/datadog_demo_trigger_monitor.json.
#
# Usage:
#   ./scripts/trigger_datadog_monitor.sh      # send value 1, enters ALERT
#   ./scripts/trigger_datadog_monitor.sh 0    # send value 0, recovers after window
#
# This is for the "real Datadog monitor" demo path. For a local-only shortcut
# that bypasses Datadog SaaS entirely, use ./scripts/fire_datadog_alert.sh.

set -euo pipefail
trap 'echo "ERR: trigger_datadog_monitor.sh failed near line $LINENO" >&2' ERR

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
echo ">> trigger_datadog_monitor.sh"
if [[ -f "$ROOT/.env" ]]; then
  echo ">> Loading config from $ROOT/.env"
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
else
  echo ">> No .env found at $ROOT/.env; using exported environment"
fi

: "${DD_API_KEY:?DD_API_KEY is required. Add it to .env or export it first.}"
command -v curl >/dev/null 2>&1 || { echo "ERR: curl is required" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "ERR: python3 is required" >&2; exit 1; }

DD_SITE="${DD_SITE:-datadoghq.com}"
METRIC="${DD_DEMO_TRIGGER_METRIC:-devin.demo.trigger}"
VALUE="${1:-1}"
TAGS_CSV="${DD_DEMO_TRIGGER_TAGS:-service:superset-web,env:production,team:platform,source:local-demo}"
NOW="$(date +%s)"

echo ">> Building metric payload"
PAYLOAD="$(
  METRIC="$METRIC" VALUE="$VALUE" TAGS_CSV="$TAGS_CSV" NOW="$NOW" python3 - <<'PY'
import json
import os

tags = [tag.strip() for tag in os.environ["TAGS_CSV"].split(",") if tag.strip()]
payload = {
    "series": [
        {
            "metric": os.environ["METRIC"],
            "points": [[int(os.environ["NOW"]), float(os.environ["VALUE"])]],
            "type": "gauge",
            "tags": tags,
        }
    ]
}
print(json.dumps(payload, separators=(",", ":")))
PY
)"

URL="https://api.${DD_SITE}/api/v1/series"
echo ">> Submit ${METRIC}=${VALUE} to Datadog (${DD_SITE})"
echo ">> Tags: ${TAGS_CSV}"
echo ">> POST ${URL}"

RESP="$(
  curl -sS --connect-timeout 5 --max-time 30 -w '\n%{http_code}' -X POST "$URL" \
    -H "Content-Type: application/json" \
    -H "DD-API-KEY: ${DD_API_KEY}" \
    -d "$PAYLOAD"
)"
BODY="${RESP%$'\n'*}"
CODE="${RESP##*$'\n'}"

if [[ "$CODE" =~ ^2 ]]; then
  printf '%s\n' "$BODY" | python3 -m json.tool 2>/dev/null || printf '%s\n' "$BODY"
  echo
  echo ">> Metric accepted by Datadog."
  if [[ "$VALUE" == "0" || "$VALUE" == "0.0" ]]; then
    echo ">> Recovery point sent. Wait for the 1-minute monitor window to turn OK before re-triggering."
  else
    echo ">> Datadog should evaluate the demo monitor in the next 30-90s."
    echo ">> If it was already in ALERT, send './scripts/trigger_datadog_monitor.sh 0' first and wait for recovery."
  fi
  echo ">> This script only submits the metric point; it does not create the Datadog monitor."
  echo ">> If no monitor appears, import examples/datadog_demo_trigger_monitor.json first."
  echo ">> Make sure the monitor message includes @webhook-devin-orchestrator."
else
  echo "Datadog metric submit failed (HTTP ${CODE})" >&2
  printf '%s\n' "$BODY" >&2
  exit 1
fi
