"""Centralised settings, loaded from environment.

Using pydantic-settings keeps validation and defaults in one place. Every
module imports `settings` from here rather than reaching into os.environ.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Devin (v3 API) ------------------------------------------------------
    # v3 uses service-user credentials (prefix cog_*) and scopes all endpoints
    # under /v3/organizations/{org_id}/. v1 personal keys still work via the
    # legacy client but new features (playbooks, knowledge, structured output,
    # consumption, batch mode) are v3-only.
    devin_api_key: str = "cog_replace_me"
    devin_api_base: str = "https://api.devin.ai/v3"
    devin_org_id: str = "org_replace_me"
    devin_mock: bool = True
    devin_max_acu: int = 20

    # When non-empty, these bootstrap IDs are passed on every session create.
    # Populated by scripts/bootstrap.py and cached at data/bootstrap.json so
    # the orchestrator picks them up after a restart without re-bootstrapping.
    devin_playbook_cve: str = ""
    devin_playbook_ruff: str = ""
    devin_playbook_incident: str = ""
    devin_knowledge_ids: str = ""   # comma-separated
    devin_secret_github: str = ""
    devin_snapshot_id: str = ""

    # --- GitHub --------------------------------------------------------------
    github_token: str = "ghp_replace_me"
    github_repo: str = "your-org/superset"
    # HMAC secret for verifying GitHub webhook payloads. Set this to the
    # same value you paste into the GitHub webhook UI. If left empty the
    # orchestrator accepts unsigned requests with a WARN log — convenient
    # for first-boot but not safe for production.
    github_webhook_secret: str = ""

    # --- Datadog webhook -----------------------------------------------------
    # HMAC secret for verifying Datadog webhook payloads. Datadog's built-in
    # webhook integration doesn't sign by default; this secret is only used
    # if you front Datadog with Workflow Automation that adds an
    # `X-Datadog-Signature` header. Leave empty to accept unsigned (the demo
    # default) with a WARN log.
    datadog_webhook_secret: str = ""

    # --- App -----------------------------------------------------------------
    host: str = "0.0.0.0"
    port: int = 8080
    log_level: str = "INFO"
    db_path: str = "/data/orchestrator.db"
    bootstrap_path: str = "/data/bootstrap.json"

    # --- Scanner -------------------------------------------------------------
    scanner_cron: str = "0 */6 * * *"
    superset_checkout: str = "/workspace/superset"
    devin_label: str = "devin-fix"
    # When True, the scanner spawns ONE parent session in batch mode for the
    # whole CVE run instead of N independent sessions. Cleaner attribution
    # and a single approval gate.
    scanner_batch_mode: bool = True

    # --- Insights ------------------------------------------------------------
    insights_refresh_seconds: int = 60

    # --- Demo polish ---------------------------------------------------------
    # When non-zero, every Nth mock session is forced to fail with
    # out_of_credits. Lets the Loom recording deterministically show the
    # cost-guardrail story without waiting for random chance.
    mock_force_failure_every: int = 0


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def reload_settings() -> Settings:
    """Refresh settings after bootstrap writes IDs into the environment.

    Several modules import the module-level `settings` object directly. Keep
    that object alive and mutate its fields in place so those imports see the
    newly bootstrapped playbook, knowledge, and secret IDs immediately.
    """
    get_settings.cache_clear()
    fresh = get_settings()
    for name in fresh.__class__.model_fields:
        setattr(settings, name, getattr(fresh, name))
    return settings
