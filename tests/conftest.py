"""Pytest fixtures.

Each test gets a fresh SQLite file and a clean Devin mock client. We force
DEVIN_MOCK=1 unconditionally — tests must never make real API calls. We
also point the bootstrap cache at a temp file so test runs don't pollute
each other.
"""

from __future__ import annotations

import importlib
import os
import tempfile

import pytest


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch):
    db_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db_tmp.close()
    bs_tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
    bs_tmp.close()

    monkeypatch.setenv("DEVIN_MOCK", "1")
    monkeypatch.setenv("DEVIN_API_KEY", "cog_test")
    monkeypatch.setenv("DEVIN_ORG_ID", "org_test")
    monkeypatch.setenv("DB_PATH", db_tmp.name)
    monkeypatch.setenv("BOOTSTRAP_PATH", bs_tmp.name)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("DATADOG_WEBHOOK_SECRET", "test-dd-secret")
    monkeypatch.setenv("GITHUB_REPO", "demo/superset")

    from app import config, db, devin_client
    importlib.reload(config)
    importlib.reload(db)
    importlib.reload(devin_client)
    db.init_db()
    devin_client.reset_devin_client_for_tests()
    yield
    os.unlink(db_tmp.name)
    os.unlink(bs_tmp.name)
