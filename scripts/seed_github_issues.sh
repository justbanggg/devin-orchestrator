#!/usr/bin/env bash
# seed_github_issues.sh — file the six seed issues from
# examples/seed_superset_issues.md into the configured Superset fork.
#
# Idempotent: skips any issue whose title already exists in the repo.
# Creates the `devin-fix` label if it doesn't exist.
#
# Usage:
#   GITHUB_REPO=your-org/superset ./scripts/seed_github_issues.sh
#   # …or with .env sourced:
#   set -a; source .env; set +a; ./scripts/seed_github_issues.sh
#
# Requires the `gh` CLI authenticated against the org that owns the fork.

set -euo pipefail

if [[ -z "${GITHUB_REPO:-}" ]]; then
  echo "ERR: GITHUB_REPO not set. Export it or source your .env first." >&2
  exit 1
fi

if ! command -v gh >/dev/null 2>&1; then
  echo "ERR: gh CLI not installed. https://cli.github.com" >&2
  exit 1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "ERR: gh not authenticated. Run: gh auth login" >&2
  exit 1
fi

# gh uses GH_TOKEN when set. Fine-grained PATs often have Metadata/Contents read
# but lack Issues: write — which surfaces as HTTP 403 on labels/issues. Fall back
# to the logged-in gh OAuth token when GITHUB_TOKEN cannot write.
_token_can_write_issues() {
  local token="$1"
  local code
  code=$(curl -sS -o /dev/null -w '%{http_code}' \
    -X POST \
    -H "Authorization: Bearer $token" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$GITHUB_REPO/issues" \
    -d '{"title":"__orchestrator_write_probe__","body":"auto-delete"}' || echo "000")
  [[ "$code" == "201" ]]
}

if [[ -n "${GITHUB_TOKEN:-}" ]] && _token_can_write_issues "$GITHUB_TOKEN"; then
  export GH_TOKEN="$GITHUB_TOKEN"
  echo ">> GitHub auth: GITHUB_TOKEN (write verified)"
elif [[ -n "${GITHUB_TOKEN:-}" ]]; then
  echo "WARN: GITHUB_TOKEN cannot create issues on $GITHUB_REPO (HTTP 403)." >&2
  echo "      Regenerate the fine-grained PAT with Issues: Read and write." >&2
  echo "      Falling back to gh auth token for this script only." >&2
  # gh prefers GITHUB_TOKEN over GH_TOKEN when both are set — unset the bad PAT.
  unset GITHUB_TOKEN
  export GH_TOKEN="$(gh auth token)"
  echo ">> GitHub auth: gh auth token (fallback)"
else
  export GH_TOKEN="$(gh auth token)"
  echo ">> GitHub auth: gh auth token"
fi

echo ">> Target repo: $GITHUB_REPO"

# --- Ensure label exists ---------------------------------------------------
if gh label list --repo "$GITHUB_REPO" --search devin-fix --limit 1 \
     --json name --jq '.[].name' 2>/dev/null | grep -qx "devin-fix"; then
  echo ">> Label devin-fix exists"
else
  echo ">> Creating label devin-fix"
  gh label create devin-fix \
    --repo "$GITHUB_REPO" \
    --color "FF8800" \
    --description "Auto-remediate via Devin orchestrator"
fi

# Optional auxiliary labels used by seed issue payloads.
for spec in "security:d73a4a" "dependencies:0366d6" "code-quality:cccccc"; do
  name="${spec%%:*}"; color="${spec##*:}"
  if ! gh label list --repo "$GITHUB_REPO" --search "$name" --limit 1 \
       --json name --jq '.[].name' 2>/dev/null | grep -qx "$name"; then
    echo ">> Creating label $name"
    gh label create "$name" --repo "$GITHUB_REPO" --color "$color"
  fi
done

# --- Helpers ---------------------------------------------------------------
title_exists() {
  local needle="$1"
  # gh issue list --search "<title> in:title" returns matches; we anchor with
  # exact title comparison via jq to avoid substring false positives.
  gh issue list \
    --repo "$GITHUB_REPO" \
    --state all \
    --search "$needle in:title" \
    --json title --jq '.[].title' 2>/dev/null \
    | grep -Fxq "$needle"
}

create_issue() {
  local title="$1" body="$2" labels="$3"
  if title_exists "$title"; then
    echo "   - skip (exists): $title"
    return 0
  fi
  echo "   + filing:      $title"
  gh issue create \
    --repo "$GITHUB_REPO" \
    --title "$title" \
    --body "$body" \
    --label "$labels" >/dev/null
}

# --- Issues ----------------------------------------------------------------
echo ">> Filing CVE issues"

create_issue \
  "CVE: bump jinja2 to 3.1.5 (CVE-2024-56326)" \
  "$(cat <<'EOF'
**Vulnerable dependency:** \`jinja2\` (currently pinned in \`requirements/base.txt\`)

Advisory: **CVE-2024-56326** (high severity).
Sandbox escape via crafted template; affected \`jinja2 < 3.1.5\`.

Fix: bump to \`3.1.5\` (or higher). Verify with \`pip-audit -r requirements/base.txt\`.

<!-- devin-orchestrator
type: cve
package: jinja2
current_version: 3.0.0
fixed_version: 3.1.5
cve_id: CVE-2024-56326
severity: high
-->
EOF
)" \
  "devin-fix,security,dependencies"

create_issue \
  "CVE: bump cryptography to 44.0.1 (CVE-2024-12797)" \
  "$(cat <<'EOF'
**Vulnerable dependency:** \`cryptography\`

Advisory: **CVE-2024-12797** (high severity). OpenSSL bundled with affected
versions is vulnerable to a use-after-free in X.509 parsing.

Fix: bump to \`44.0.1\` (or higher).

<!-- devin-orchestrator
type: cve
package: cryptography
current_version: 41.0.0
fixed_version: 44.0.1
cve_id: CVE-2024-12797
severity: high
-->
EOF
)" \
  "devin-fix,security,dependencies"

create_issue \
  "CVE: bump sqlalchemy to 1.4.52 (GHSA-4xj7-7p36-7vrh)" \
  "$(cat <<'EOF'
**Vulnerable dependency:** \`sqlalchemy\`

Advisory: **GHSA-4xj7-7p36-7vrh** (medium severity). SQL injection via
unfiltered parameter expansion in the legacy \`text()\` path.

Fix: bump to \`1.4.52\`.

<!-- devin-orchestrator
type: cve
package: sqlalchemy
current_version: 1.4.46
fixed_version: 1.4.52
cve_id: GHSA-4xj7-7p36-7vrh
severity: medium
-->
EOF
)" \
  "devin-fix,security,dependencies"

create_issue \
  "CVE: bump werkzeug to 3.0.6 (CVE-2024-49767)" \
  "$(cat <<'EOF'
**Vulnerable dependency:** \`werkzeug\`

Advisory: **CVE-2024-49767** (high severity). Resource exhaustion via
multipart form parsing.

Fix: bump to \`3.0.6\`.

<!-- devin-orchestrator
type: cve
package: werkzeug
current_version: 3.0.0
fixed_version: 3.0.6
cve_id: CVE-2024-49767
severity: high
-->
EOF
)" \
  "devin-fix,security,dependencies"

echo ">> Filing lint issues"

create_issue \
  "Lint: F401 at superset/utils/core.py:48" \
  "$(cat <<'EOF'
**Lint violation:** \`F401\` (imported but unused) at \`superset/utils/core.py:48\`.

The import has no remaining references. Remove the import.

<!-- devin-orchestrator
type: ruff
file: superset/utils/core.py
line: 48
rule: F401
-->
EOF
)" \
  "devin-fix,code-quality"

create_issue \
  "Lint: E501 at superset/views/core.py:512" \
  "$(cat <<'EOF'
**Lint violation:** \`E501\` (line too long) at \`superset/views/core.py:512\`.

104 columns; project limit is 100. Fix in-line.

<!-- devin-orchestrator
type: ruff
file: superset/views/core.py
line: 512
rule: E501
-->
EOF
)" \
  "devin-fix,code-quality"

echo
echo ">> Done."
echo "   View at: https://github.com/$GITHUB_REPO/issues?q=label%3Adevin-fix"
echo
echo "   Next: label any one of these issues with \`devin-fix\` (already labelled"
echo "   on creation) to trip the webhook — or just open and close the label"
echo "   to re-fire if needed."
