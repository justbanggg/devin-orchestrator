"""One-time bootstrap of org-level Devin resources.

Reads `data/bootstrap.json` (the cache); creates any missing playbooks,
knowledge notes, and secrets via the v3 org API; writes the resulting IDs
back to the cache so subsequent boots are no-ops. Settings are reloaded
after bootstrap so the orchestrator picks the IDs up immediately.

This module is import-safe to run at app startup or via
`python -m scripts.bootstrap` for manual re-bootstrapping.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from . import config
from .devin_client import get_devin_client
from .events import emit_event, emit_service_check
from .metrics import bootstrap_resource_count, bootstrap_status

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Content
# ---------------------------------------------------------------------------

PLAYBOOK_CVE = """\
You are remediating a Python dependency vulnerability in an Apache Superset
fork. The triggering finding (package, current version, fixed version,
advisory) is provided as the session prompt.

Steps you MUST take, in order:
  1. Clone the configured repo on `master`.
  2. Locate every pinned reference to the package across requirements/*.txt,
     pyproject.toml, and setup.{py,cfg}.
  3. Bump the pin to the fixed version (or the smallest higher version that
     resolves the advisory). Do not bump unrelated packages.
  4. Resolve transitive conflicts with the smallest possible change.
  5. Verify, in order:
        pip install -r requirements/development.txt
        pre-commit run --all-files
        pytest -q tests/unit_tests -x --maxfail=3
        pip-audit -r requirements/base.txt
  6. Open a PR against `master`. Title prefix: `[Devin][CVE]`.
  7. Return the structured output specified by the session's schema. Set
     `status` to `fixed` only when both `pip_audit_clean` and `tests_passed`
     are true.

Constraints:
  - Do not touch code outside dependency manifests and lockfiles unless an
    upgrade demands it; explain any code edit in the PR body.
  - Respect the session's max_acu_limit.
"""

PLAYBOOK_INCIDENT = """\
You are triaging a live production incident in an Apache Superset deployment.
The triggering Datadog monitor (service, environment, metric value, alert
message, and an incident/context link) is provided in the session prompt.

Steps you MUST take, in order:
  1. Read the incident context from the prompt to establish:
     - which service / environment is affected,
     - which monitor fired and at what metric value,
     - the suspected change window.
  2. Clone the configured repo on `master`.
  3. Inspect the most recent merges in the suspected change window
     (default: last 24h) via `git log` and the GitHub API.
  4. Form a root-cause hypothesis. Cross-reference against:
     - pip-audit output (was a vulnerable bump merged?),
     - recent test failures,
     - structural changes to the touched modules.
  5. Pick ONE of these outcomes:
       a. **fixed**     — you can produce a small, low-risk PR that fixes
                          the cause. Open it.
       b. **mitigated** — you can ship a feature-flag or revert that
                          stops the bleed. Open it.
       c. **diagnosed** — the cause is clear but a safe fix requires
                          decisions outside your scope. Open a draft PR
                          with a proposed direction and a request for
                          human review.
       d. **blocked**   — you cannot establish a root cause without more
                          context. Surface what you need.
  6. Return the structured output specified by the session's schema. The
     `related_findings` array MUST include any *other* repo locations or
     issues that match the same pattern — the orchestrator uses this to
     seed follow-up sessions.

Constraints:
  - Title every PR with prefix `[Devin][Incident]` and reference the
    Datadog monitor name in the body.
  - Respect the session's max_acu_limit. If you're approaching it, stop
    and return `status: blocked` with a summary of progress.
  - Use only org-level knowledge notes for codebase context.
"""

PLAYBOOK_RUFF = """\
You are fixing a single ruff violation in an Apache Superset fork.
The finding (file, line, rule code, message) is provided as the prompt.

Steps:
  1. Clone the repo on `master`.
  2. Reproduce: `ruff check <file>` must surface the rule.
  3. Apply the smallest possible fix. Prefer `ruff --fix` when the rule is
     auto-fixable; hand-edit only otherwise.
  4. Re-run `ruff check <file>`; confirm zero violations.
  5. Run `pytest -q tests/unit_tests -x --maxfail=3` against the touched
     module's tests if any exist.
  6. Open a PR with title prefix `[Devin][Lint]`. Return the structured
     output specified by the session's schema.

Constraints:
  - Touch only the specified file unless a one-line import change elsewhere
    is needed; justify in the PR body.
"""

KNOWLEDGE_CONVENTIONS = """\
# Apache Superset — review conventions for Devin

- Branch off `master`. Open PRs against `master`.
- PR titles follow `[type] short description` (e.g., `[fix]`, `[chore]`).
- Don't reformat untouched files. Ruff is the only allowed formatter.
- Tests live under `tests/`. Unit tests: `tests/unit_tests/`. Integration:
  `tests/integration_tests/` (require a Postgres + Redis fixture).
- Avoid editing migration files unless the change is the migration itself.
- All Python is 3.9+. Type hints are encouraged but not enforced repo-wide.
- License header is required on new files.
"""

KNOWLEDGE_TESTS = """\
# Apache Superset — test commands

Quick (sub-minute):
  pre-commit run --all-files
  ruff check superset
  pytest -q tests/unit_tests -x --maxfail=3

Full (minutes):
  pytest tests/unit_tests
  pytest tests/integration_tests   # needs Postgres+Redis; usually skipped in PRs
"""

KNOWLEDGE_ARCH = """\
# Apache Superset — high-level layout

  superset/         # main package
    models/         # SQLAlchemy models
    views/          # Flask views & API endpoints
    utils/          # cross-cutting helpers
    db_engine_specs/# per-database adapters
    connectors/     # source adapters (legacy)
  superset-frontend/# TypeScript/React UI
  requirements/     # pinned Python deps (base / development / testing)
  tests/            # unit + integration tests
"""

KNOWLEDGE_DATADOG = """\
# Reading a Datadog monitor alert

When this session is triggered by a Datadog incident, the prompt and the
GitHub audit issue carry the alert context. Some terms you'll see:

- `monitor_name`   — the human label of the alerting condition
- `service`        — the Datadog service tag (matches our APM service name,
                     e.g. `superset-web`, `superset-worker`)
- `env`            — environment tag, typically `production` / `staging`
- `priority`       — `P1` (page on-call) through `P5` (cosmetic)
- `metric_value`   — the value that breached the threshold at fire time
- `link`           — deep link to the alerting monitor in Datadog
- `snapshot`       — link to the event preview with a graph
- `suspected_change` — pre-filled hint from Datadog's CI-CD integration
                       pointing at a recent deploy or merge

The orchestrator keeps Datadog/GitHub incident links in the prompt and
issue body instead of passing them as Devin `attachment_urls`, because
monitor pages are not downloadable file attachments. APM trace links
inside the alert body (if present) are good places to start the
investigation; click through to the slowest / error-tagged traces first.
"""


PLAYBOOK_CVE_NAME = "Devin Orchestrator — CVE bump"
PLAYBOOK_RUFF_NAME = "Devin Orchestrator — Ruff fix"
PLAYBOOK_INCIDENT_NAME = "Devin Orchestrator — Incident triage v2"

PLAYBOOKS = [
    (PLAYBOOK_CVE_NAME, PLAYBOOK_CVE, ["cve", "security"]),
    (PLAYBOOK_RUFF_NAME, PLAYBOOK_RUFF, ["ruff", "lint"]),
    (PLAYBOOK_INCIDENT_NAME, PLAYBOOK_INCIDENT, ["incident", "datadog"]),
]
KNOWLEDGE = [
    ("Superset review conventions", KNOWLEDGE_CONVENTIONS),
    ("Superset test commands", KNOWLEDGE_TESTS),
    ("Superset architecture map", KNOWLEDGE_ARCH),
    ("Datadog monitor context", KNOWLEDGE_DATADOG),
]
SECRETS = [
    # value comes from env at bootstrap time; never written to disk
    ("orchestrator_github_token", lambda: config.settings.github_token),
]


# ---------------------------------------------------------------------------
# Cache I/O
# ---------------------------------------------------------------------------

def _load_cache() -> dict[str, Any]:
    p = Path(config.settings.bootstrap_path)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        log.warning("bootstrap: cache file corrupt, ignoring: %s", p)
        return {}


def _save_cache(cache: dict[str, Any]) -> None:
    p = Path(config.settings.bootstrap_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cache, indent=2))


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

async def ensure_bootstrap() -> dict[str, Any]:
    """Idempotently create org primitives. Returns the populated cache."""
    cache = _load_cache()
    cache.setdefault("playbooks", {})
    cache.setdefault("knowledge", {})
    cache.setdefault("secrets", {})

    devin = get_devin_client()

    for name, content, tags in PLAYBOOKS:
        if cache["playbooks"].get(name):
            continue
        resp = await devin.create_playbook(name=name, content=content, tags=tags)
        pid = resp.get("playbook_id") or resp.get("id")
        cache["playbooks"][name] = pid
        log.info(
            "bootstrap: created playbook",
            extra={"resource_name": name, "resource_id": pid},
        )

    for name, content in KNOWLEDGE:
        if cache["knowledge"].get(name):
            continue
        resp = await devin.create_knowledge(name=name, content=content)
        kid = resp.get("knowledge_id") or resp.get("note_id") or resp.get("id")
        cache["knowledge"][name] = kid
        log.info(
            "bootstrap: created knowledge",
            extra={"resource_name": name, "resource_id": kid},
        )

    for name, value_fn in SECRETS:
        if cache["secrets"].get(name):
            continue
        value = value_fn()
        # Don't ship the default placeholder to Devin.
        if not value or value.startswith("ghp_replace"):
            log.warning("bootstrap: skipping secret %s (placeholder value)", name)
            continue
        resp = await devin.create_secret(name=name, value=value)
        sid = resp.get("secret_id") or resp.get("id")
        cache["secrets"][name] = sid
        log.info(
            "bootstrap: created secret",
            extra={"resource_name": name, "resource_id": sid},
        )

    _save_cache(cache)
    _hydrate_settings_from_cache(cache)

    # Surface bootstrap state as Prometheus gauges so dashboards/monitors
    # can tell whether the org primitives are present.
    pb_count = len([v for v in cache.get("playbooks", {}).values() if v])
    kn_count = len([v for v in cache.get("knowledge", {}).values() if v])
    sec_count = len([v for v in cache.get("secrets", {}).values() if v])
    bootstrap_resource_count.labels(kind="playbook").set(pb_count)
    bootstrap_resource_count.labels(kind="knowledge").set(kn_count)
    bootstrap_resource_count.labels(kind="secret").set(sec_count)
    # `1` if we have at least the two minimum playbooks + one knowledge note;
    # otherwise the orchestrator runs in degraded mode and operators should be
    # alerted.
    healthy = pb_count >= 2 and kn_count >= 1
    bootstrap_status.set(1 if healthy else 0)
    emit_service_check(
        "devin_orchestrator.bootstrap",
        0 if healthy else 2,  # OK | CRITICAL
        message=f"playbooks={pb_count} knowledge={kn_count} secrets={sec_count}",
    )
    emit_event(
        title="Devin Orchestrator bootstrap complete",
        text=f"playbooks={pb_count} · knowledge={kn_count} · secrets={sec_count}",
        alert_type="success" if healthy else "warning",
        aggregation_key="bootstrap",
        tags=["component:bootstrap"],
    )

    return cache


def _hydrate_settings_from_cache(cache: dict[str, Any]) -> None:
    """Push bootstrap IDs into settings via env so reload_settings picks up."""
    import os

    pb_cve = cache.get("playbooks", {}).get(PLAYBOOK_CVE_NAME, "")
    pb_ruff = cache.get("playbooks", {}).get(PLAYBOOK_RUFF_NAME, "")
    pb_incident = cache.get("playbooks", {}).get(PLAYBOOK_INCIDENT_NAME, "")
    knowledge_ids = list(cache.get("knowledge", {}).values())
    sec_gh = cache.get("secrets", {}).get("orchestrator_github_token", "")

    if pb_cve:
        os.environ["DEVIN_PLAYBOOK_CVE"] = pb_cve
    if pb_ruff:
        os.environ["DEVIN_PLAYBOOK_RUFF"] = pb_ruff
    if pb_incident:
        os.environ["DEVIN_PLAYBOOK_INCIDENT"] = pb_incident
    if knowledge_ids:
        os.environ["DEVIN_KNOWLEDGE_IDS"] = ",".join(knowledge_ids)
    if sec_gh:
        os.environ["DEVIN_SECRET_GITHUB"] = sec_gh
    config.reload_settings()


def knowledge_ids_list() -> list[str]:
    raw = config.settings.devin_knowledge_ids
    return [s.strip() for s in raw.split(",") if s.strip()]


# ---------------------------------------------------------------------------
# CLI entry — `python -m app.bootstrap`
# ---------------------------------------------------------------------------

def main() -> None:
    from .logging_config import setup_logging
    setup_logging()
    out = asyncio.run(ensure_bootstrap())
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
