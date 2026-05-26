#!/usr/bin/env bash
# trigger_demo_batch.sh — queue a deterministic advanced_mode=batch demo run.
#
# Use this for the recording path when /workspace/superset is not mounted.
# The real scanner remains available through ./scripts/trigger_scan.sh.

set -euo pipefail

ORCH="${ORCH:-http://localhost:8080}"
echo ">> POST $ORCH/api/demo/batch"
curl -sS -X POST "$ORCH/api/demo/batch" | python3 -m json.tool
echo
echo ">> Dashboard: $ORCH/dashboard"
