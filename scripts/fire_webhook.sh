#!/usr/bin/env bash
# fire_webhook.sh — simulate a GitHub `issues.labeled` event against a
# locally-running orchestrator. Useful when you're not exposing the box
# to GitHub.com via ngrok but still want to drive the end-to-end pipeline.
#
# Usage:
#   ./scripts/fire_webhook.sh                                  # CVE (jinja2 default)
#   ./scripts/fire_webhook.sh cve cryptography 41.0.0 44.0.1 CVE-2024-12797 high
#   ./scripts/fire_webhook.sh ruff superset/views/core.py 512 E501
#   ./scripts/fire_webhook.sh incident                         # Datadog-style incident
#
# Auth / signing:
#   - The repository in the payload defaults to GITHUB_REPO if set, else
#     `demo/superset`.
#   - The sender (used for create_as_user_id attribution) defaults to
#     `$GITHUB_ACTOR`, then `$USER`, then `demo-user`.
#   - If GITHUB_WEBHOOK_SECRET is set, the body is HMAC-signed correctly
#     so the orchestrator's strict-mode verification passes. If unset,
#     the orchestrator's WARN-and-accept posture kicks in.

set -euo pipefail
ORCH="${ORCH:-http://localhost:8080}"
KIND="${1:-cve}"
REPO="${GITHUB_REPO:-demo/superset}"
ACTOR="${GITHUB_ACTOR:-${USER:-demo-user}}"

case "$KIND" in
  cve)
    PACKAGE="${2:-jinja2}"
    CURRENT="${3:-3.0.0}"
    FIXED="${4:-3.1.5}"
    CVE="${5:-CVE-2024-56326}"
    SEVERITY="${6:-high}"
    TITLE="CVE: bump ${PACKAGE} ${CURRENT} -> ${FIXED}"
    BODY=$(cat <<EOF
**Vulnerable dependency: \`${PACKAGE}\` (${CURRENT})**

Advisory: **${CVE}** (${SEVERITY} severity).

Fix: bump to \`${FIXED}\` (or higher).

<!-- devin-orchestrator
type: cve
package: ${PACKAGE}
current_version: ${CURRENT}
fixed_version: ${FIXED}
cve_id: ${CVE}
severity: ${SEVERITY}
-->
EOF
)
    ;;
  ruff)
    FILE="${2:-superset/views/core.py}"
    LINE="${3:-512}"
    RULE="${4:-E501}"
    TITLE="Lint: ${RULE} at ${FILE}:${LINE}"
    BODY=$(cat <<EOF
**Lint violation:** \`${RULE}\` at \`${FILE}:${LINE}\`

> line too long (104 > 100 characters)

<!-- devin-orchestrator
type: ruff
file: ${FILE}
line: ${LINE}
rule: ${RULE}
-->
EOF
)
    ;;
  incident)
    ALERT_ID="${2:-sim-$(date +%s)}"
    SERVICE="${3:-superset-web}"
    MONITOR="${4:-Superset · Swagger OpenAPI broken behind route prefix}"
    TITLE="[Incident] ${SERVICE}: ${MONITOR}"
    BODY=$(cat <<EOF
**Datadog monitor fired:** \`${MONITOR}\`

- **Service:** \`${SERVICE}\`
- **Environment:** \`production\`
- **Priority:** \`P2\`
- **Metric value:** \`18\`

> Apache Superset issue #33304: Swagger UI fails when SUPERSET_APP_ROOT is set to /prefix. /prefix/swagger/v1 loads, but the UI requests /api/v1/_openapi instead of /prefix/api/v1/_openapi.

**Suspected change:** Route-prefix support does not appear to be applied to the Swagger/OpenAPI config URL.

<!-- devin-orchestrator
type: incident
alert_id: ${ALERT_ID}
monitor: ${MONITOR}
service: ${SERVICE}
env: production
priority: P2
metric_value: 18
link: https://github.com/apache/superset/issues/33304
suspected_change: Route-prefix support does not appear to be applied to the Swagger/OpenAPI config URL. Reproduce with SUPERSET_APP_ROOT=/prefix and visit /prefix/swagger/v1.
-->
EOF
)
    ;;
  *)
    echo "unknown kind: $KIND (expected: cve | ruff | incident)" >&2
    echo "usage: $0 <cve|ruff|incident> [args...]" >&2
    exit 1
    ;;
esac

# Build the payload via Python — easier than jq for embedded newlines.
PAYLOAD=$(REPO="$REPO" ACTOR="$ACTOR" python3 -c '
import json, os, time
title, body = os.sys.argv[1], os.sys.argv[2]
print(json.dumps({
    "action": "labeled",
    "label": {"name": "devin-fix"},
    "issue": {
        "number": int(time.time()) % 100000,
        "title": title,
        "body": body,
        "user": {"login": os.environ["ACTOR"]},
    },
    "sender": {"login": os.environ["ACTOR"]},
    "repository": {"full_name": os.environ["REPO"]},
}))
' "$TITLE" "$BODY")

HEADERS=(
  -H "Content-Type: application/json"
  -H "X-GitHub-Event: issues"
  -H "X-GitHub-Delivery: $(uuidgen 2>/dev/null || python3 -c 'import uuid; print(uuid.uuid4())')"
)

if [[ -n "${GITHUB_WEBHOOK_SECRET:-}" ]]; then
  SIG=$(printf '%s' "$PAYLOAD" | openssl dgst -sha256 -hmac "$GITHUB_WEBHOOK_SECRET" -binary | xxd -p -c 256)
  HEADERS+=(-H "X-Hub-Signature-256: sha256=$SIG")
fi

echo ">> POST $ORCH/webhooks/github  (kind=$KIND, repo=$REPO, actor=$ACTOR)"
curl -sS -X POST "${HEADERS[@]}" -d "$PAYLOAD" "$ORCH/webhooks/github" | python3 -m json.tool
echo
echo ">> Watch progress: $ORCH/dashboard"
