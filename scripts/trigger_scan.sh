#!/usr/bin/env bash
# trigger_scan.sh — fire one scanner pass on demand (don't wait for cron).
#
# The orchestrator's /api/scan endpoint runs the scanner once with
# trigger=manual; metrics labels separate this from cron-triggered runs.

set -euo pipefail
ORCH="${ORCH:-http://localhost:8080}"
echo ">> POST $ORCH/api/scan"
curl -sS -X POST "$ORCH/api/scan" | python3 -m json.tool
echo
echo ">> Dashboard: $ORCH/dashboard"
