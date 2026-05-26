#!/usr/bin/env bash
# seed_demo.sh — push a representative mix of findings into a running
# orchestrator so the dashboard has substance immediately. Useful when
# you want a self-contained demo without GitHub webhooks or a Superset
# checkout.
#
# Every call goes through /api/findings, which exercises the SAME
# orchestrator code path a real GitHub webhook would. Attribution is
# populated so the dashboard "Actor" column has a name to show.

set -euo pipefail
ORCH="${ORCH:-http://localhost:8080}"
ACTOR="${GITHUB_ACTOR:-${USER:-demo-user}}"

post() {
  echo ">> POST $ORCH/api/findings"
  curl -sS -X POST -H 'Content-Type: application/json' -d "$1" "$ORCH/api/findings" | python3 -m json.tool
  echo
}

# Helper: inject the actor field into a payload.
with_actor() {
  python3 -c '
import json, os, sys
d = json.loads(sys.argv[1])
d["triggering_actor"] = os.environ["ACTOR"]
print(json.dumps(d))
' "$1"
}

echo ">> Seeding demo findings (actor=$ACTOR)"
echo

# --- One incident (the headline beat of the Loom) -------------------------
post "$(with_actor '{
  "type": "incident",
  "title": "[Incident] superset-web: Swagger OpenAPI broken behind route prefix",
  "source": "seed-datadog",
  "alert_id": "superset-33304-demo",
  "monitor_name": "Superset · Swagger OpenAPI broken behind route prefix",
  "service": "superset-web",
  "env": "production",
  "priority": "P2",
  "metric_value": "18",
  "datadog_link": "https://github.com/apache/superset/issues/33304",
  "suspected_change": "Route-prefix support does not appear to be applied to the Swagger/OpenAPI config URL. Reproduce with SUPERSET_APP_ROOT=/prefix and visit /prefix/swagger/v1.",
  "attachment_urls": []
}')"

# --- Three CVEs ------------------------------------------------------------
post "$(with_actor '{
  "type": "cve",
  "title": "CVE: bump jinja2 3.0.0 -> 3.1.5",
  "package": "jinja2",
  "current_version": "3.0.0",
  "fixed_version": "3.1.5",
  "cve_id": "CVE-2024-56326",
  "severity": "high",
  "source": "seed"
}')"

post "$(with_actor '{
  "type": "cve",
  "title": "CVE: bump cryptography 41.0.0 -> 44.0.1",
  "package": "cryptography",
  "current_version": "41.0.0",
  "fixed_version": "44.0.1",
  "cve_id": "CVE-2024-12797",
  "severity": "high",
  "source": "seed"
}')"

post "$(with_actor '{
  "type": "cve",
  "title": "CVE: bump sqlalchemy 1.4.46 -> 1.4.52",
  "package": "sqlalchemy",
  "current_version": "1.4.46",
  "fixed_version": "1.4.52",
  "cve_id": "GHSA-4xj7-7p36-7vrh",
  "severity": "medium",
  "source": "seed"
}')"

# --- Two ruff findings -----------------------------------------------------
post "$(with_actor '{
  "type": "ruff",
  "title": "E501",
  "body": "line too long (104 > 100)",
  "file_path": "superset/views/core.py",
  "line": 512,
  "source": "seed"
}')"

post "$(with_actor '{
  "type": "ruff",
  "title": "F401",
  "body": "imported but unused",
  "file_path": "superset/utils/core.py",
  "line": 48,
  "source": "seed"
}')"

echo ">> Seeded 6 findings (1 incident, 3 CVEs, 2 lint)."
echo "   Dashboard: $ORCH/dashboard"
echo "   Insights : $ORCH/api/insights"
