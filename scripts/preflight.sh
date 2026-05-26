#!/usr/bin/env bash
# preflight.sh — verify a live-mode .env is sane before you `docker compose up`.
#
# What it checks, in order:
#   1. .env exists and parses
#   2. Required vars are set (no placeholders); empty secrets are flagged
#      WARN, not RED — the orchestrator accepts unsigned posture
#   3. DEVIN_API_KEY starts with cog_ (v3 service-user credential)
#   4. Devin v3 API responds 2xx to a list-sessions probe
#   5. GitHub repo + token resolve; issues are enabled on the fork;
#      devin-fix label exists
#   6. Datadog API key + site respond (only when --profile datadog)
#   7. Docker daemon is reachable
#   8. ngrok present + authtoken in place if you plan to use the tunnel
#
# Exit code 0 = green; non-zero = at least one RED.
#
# Usage:
#   ./scripts/preflight.sh
#   ./scripts/preflight.sh --no-datadog       # skip Datadog reachability
#   ./scripts/preflight.sh --no-network       # skip every outbound call

set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$ROOT/.env"

SKIP_DATADOG=0
SKIP_NETWORK=0
for arg in "$@"; do
  case "$arg" in
    --no-datadog) SKIP_DATADOG=1 ;;
    --no-network) SKIP_NETWORK=1 ;;
    -h|--help) sed -n '1,30p' "$0"; exit 0 ;;
  esac
done

green() { printf '\033[32m✔\033[0m %s\n' "$*"; }
red()   { printf '\033[31m✗\033[0m %s\n' "$*"; }
warn()  { printf '\033[33m!\033[0m %s\n' "$*"; }
fail=0

echo ">> Preflight against $ENV_FILE"
echo

# --- 1. .env exists --------------------------------------------------------
if [[ ! -f "$ENV_FILE" ]]; then
  red ".env not found. Run: cp .env.example .env"
  exit 1
fi
set -a; source "$ENV_FILE"; set +a
green ".env loaded"

# --- 2. Required vars + secret hygiene -------------------------------------
# Hard-required (placeholder = RED):
for var in DEVIN_API_KEY DEVIN_ORG_ID GITHUB_TOKEN GITHUB_REPO; do
  val="${!var:-}"
  case "$val" in
    ""|*replace_me*|cog_replace_me|apk_user_replace_me|ghp_replace_me|your-org/*|your-handle/*)
      red "$var is empty or a placeholder"
      fail=1
      ;;
    *) green "$var set" ;;
  esac
done

# Soft secrets (empty = demo posture, just a WARN):
for var in GITHUB_WEBHOOK_SECRET DATADOG_WEBHOOK_SECRET; do
  val="${!var:-}"
  if [[ -z "$val" ]]; then
    warn "$var empty — orchestrator will accept unsigned ${var%_WEBHOOK_SECRET} webhooks with a WARN log (demo posture)"
  elif [[ "$val" == "change-me" ]]; then
    red "$var is the literal 'change-me' string — regenerate: openssl rand -hex 32"
    fail=1
  else
    green "$var set (strict signature verification)"
  fi
done

# --- 3. API key shape ------------------------------------------------------
case "${DEVIN_API_KEY:-}" in
  cog_*)
    green "DEVIN_API_KEY shape: cog_* (v3 service-user)"
    ;;
  apk_*)
    red   "DEVIN_API_KEY shape: apk_* (v1 personal). The orchestrator uses v3; create a service user at app.devin.ai → Settings → Service Users"
    fail=1
    ;;
  *)
    red   "DEVIN_API_KEY has unrecognized prefix. Expected cog_*"
    fail=1
    ;;
esac

# --- 4. Devin API reachability --------------------------------------------
if [[ "$SKIP_NETWORK" -eq 0 ]] && command -v curl >/dev/null 2>&1; then
  base="${DEVIN_API_BASE:-https://api.devin.ai/v3}"
  url="${base}/organizations/${DEVIN_ORG_ID}/sessions?limit=1"
  code=$(curl -sS -o /dev/null -w '%{http_code}' \
    -H "Authorization: Bearer $DEVIN_API_KEY" "$url" || echo "000")
  case "$code" in
    2*)      green "Devin v3 API reachable (HTTP $code)" ;;
    401|403) red   "Devin API rejected the key (HTTP $code). Service user needs ManageOrgSessions permission" ; fail=1 ;;
    404)     red   "Devin API 404. org_id likely wrong: ${DEVIN_ORG_ID}" ; fail=1 ;;
    000)     red   "Devin API unreachable (network / DNS / proxy)" ; fail=1 ;;
    *)       warn  "Devin API returned HTTP $code — investigate" ;;
  esac
else
  warn "Skipping Devin reachability check"
fi

# --- 5. GitHub repo + token + fork hygiene ---------------------------------
if [[ "$SKIP_NETWORK" -eq 0 ]] && command -v curl >/dev/null 2>&1; then
  # 5a. Repo reachable
  repo_json=$(curl -sS \
    -H "Authorization: Bearer $GITHUB_TOKEN" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$GITHUB_REPO")
  code=$(echo "$repo_json" | python3 -c '
import json, sys
try:
    obj = json.loads(sys.stdin.read())
    print("ok" if "name" in obj else "bad")
except Exception:
    print("bad")
')
  if [[ "$code" == "ok" ]]; then
    green "GitHub repo + token verified"
    # 5b. Issues enabled? Forks default to off; this catches the common miss.
    has_issues=$(echo "$repo_json" | python3 -c '
import json, sys
print(json.loads(sys.stdin.read()).get("has_issues", False))
')
    if [[ "$has_issues" == "True" ]]; then
      green "Issues are enabled on $GITHUB_REPO"
    else
      red   "Issues are DISABLED on $GITHUB_REPO — fork → Settings → Features → tick 'Issues'"
      fail=1
    fi
    # 5c. Token can file issues (read-only fine-grained PATs pass GET /repos
    # but still 403 on POST /issues — the orchestrator needs write).
    write_code=$(curl -sS -o /dev/null -w '%{http_code}' \
      -X POST \
      -H "Authorization: Bearer $GITHUB_TOKEN" \
      -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/$GITHUB_REPO/issues" \
      -d '{"title":"__orchestrator_write_probe__","body":"delete me"}' || echo "000")
    if [[ "$write_code" == "201" ]]; then
      green "GITHUB_TOKEN can create issues on $GITHUB_REPO"
      # Clean up the probe issue (best-effort).
      probe_num=$(curl -sS \
        -H "Authorization: Bearer $GITHUB_TOKEN" \
        -H "Accept: application/vnd.github+json" \
        "https://api.github.com/repos/$GITHUB_REPO/issues?state=all&per_page=5" \
        | python3 -c '
import json, sys
for i in json.loads(sys.stdin.read()):
    if i.get("title") == "__orchestrator_write_probe__":
        print(i["number"]); break
')
      if [[ -n "${probe_num:-}" ]]; then
        curl -sS -o /dev/null -X PATCH \
          -H "Authorization: Bearer $GITHUB_TOKEN" \
          -H "Accept: application/vnd.github+json" \
          "https://api.github.com/repos/$GITHUB_REPO/issues/$probe_num" \
          -d '{"state":"closed"}' || true
      fi
    else
      red "GITHUB_TOKEN cannot create issues (HTTP $write_code). Fine-grained PAT needs Issues: Read and write on $GITHUB_REPO"
      fail=1
    fi
    # 5d. devin-fix label exists
    label_code=$(curl -sS -o /dev/null -w '%{http_code}' \
      -H "Authorization: Bearer $GITHUB_TOKEN" \
      "https://api.github.com/repos/$GITHUB_REPO/labels/${DEVIN_LABEL:-devin-fix}" || echo "000")
    if [[ "$label_code" == "200" ]]; then
      green "Label '${DEVIN_LABEL:-devin-fix}' exists"
    else
      warn "Label '${DEVIN_LABEL:-devin-fix}' missing — ./scripts/seed_github_issues.sh creates it"
    fi
  else
    red "GitHub repo not reachable (token invalid or repo wrong)"
    fail=1
  fi
else
  warn "Skipping GitHub checks"
fi

# --- 6. Datadog API + site --------------------------------------------------
if [[ "$SKIP_DATADOG" -eq 0 ]] && [[ -n "${DD_API_KEY:-}" ]] && command -v curl >/dev/null 2>&1; then
  site="${DD_SITE:-datadoghq.com}"
  code=$(curl -sS -o /dev/null -w '%{http_code}' \
    -H "DD-API-KEY: $DD_API_KEY" \
    "https://api.${site}/api/v1/validate" || echo "000")
  case "$code" in
    200) green "Datadog API key valid (site=$site)" ;;
    403) red   "Datadog API key rejected (HTTP 403). Check DD_API_KEY + DD_SITE" ; fail=1 ;;
    000) warn  "Datadog API unreachable" ;;
    *)   warn  "Datadog returned HTTP $code" ;;
  esac
elif [[ -z "${DD_API_KEY:-}" ]]; then
  warn "DD_API_KEY not set — required only for 'docker compose --profile datadog up'"
fi

# --- 7. Docker -------------------------------------------------------------
if docker info >/dev/null 2>&1; then
  green "Docker daemon reachable"
else
  red   "Docker daemon not running. Start Docker Desktop or your daemon"
  fail=1
fi

# --- 8. ngrok (optional, only relevant for real webhooks) -----------------
if command -v ngrok >/dev/null 2>&1; then
  green "ngrok installed"
  if [[ -n "${NGROK_AUTHTOKEN:-}" ]]; then
    green "NGROK_AUTHTOKEN set in env"
  elif [[ -f "$HOME/.config/ngrok/ngrok.yml" || -f "$HOME/Library/Application Support/ngrok/ngrok.yml" ]]; then
    green "ngrok authtoken found in user config"
  else
    warn "ngrok authtoken not configured — run: ngrok config add-authtoken <tok>"
  fi
else
  warn "ngrok not installed — required only if you want real inbound webhooks from GitHub/Datadog"
fi

echo
if [[ "$fail" -eq 0 ]]; then
  green "All required checks passed. You can: docker compose --profile datadog up --build"
  exit 0
else
  red "Preflight failed. Fix the items above before booting."
  exit 1
fi
