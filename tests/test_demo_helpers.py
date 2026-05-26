"""Tests for the demo-polish endpoints + deterministic failure injection."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def test_demo_reset_wipes_runs(client, monkeypatch):
    # Seed a finding so there's something to wipe.
    resp = client.post(
        "/api/findings",
        json={"type": "ruff", "title": "E501", "file_path": "a.py", "line": 1, "source": "test"},
    )
    assert resp.status_code in (200, 202)
    # Confirm at least one run exists.
    r = client.get("/api/runs")
    assert r.status_code == 200
    assert len(r.json()["runs"]) >= 1
    # Reset.
    resp = client.post("/api/demo/reset")
    assert resp.status_code == 200
    assert resp.json()["reset"] is True
    # Confirm wiped.
    r = client.get("/api/runs")
    assert r.json()["runs"] == []


def test_demo_batch_queues_batch_parent(client):
    resp = client.post("/api/demo/batch")
    assert resp.status_code in (200, 202)
    data = resp.json()
    assert data["count"] == 4
    if resp.status_code == 202:
        assert data["run_id"].startswith("run-")
        assert data["playbook_id"]
        runs = client.get("/api/runs").json()["runs"]
        assert runs[0]["is_batch_parent"] is True
        assert runs[0]["finding_type"] == "cve"


def test_session_messages_endpoint_returns_messages(client):
    """The dashboard drawer calls this lazily; mock client always returns a list."""
    # Create a finding to spawn a session.
    resp = client.post(
        "/api/findings",
        json={"type": "cve", "title": "x", "package": "x", "cve_id": "CVE-test-demo",
              "current_version": "1.0", "fixed_version": "1.1", "source": "test"},
    )
    assert resp.status_code in (200, 202)
    # The run_id we got back doesn't give us the session_id directly without
    # waiting for the async driver. Pull it from /api/runs.
    import time
    sid = None
    for _ in range(40):
        time.sleep(0.05)
        runs = client.get("/api/runs").json()["runs"]
        if runs and runs[0].get("devin_session_id"):
            sid = runs[0]["devin_session_id"]
            break
    assert sid, "session_id never populated"
    resp = client.get(f"/api/sessions/{sid}/messages")
    assert resp.status_code == 200
    j = resp.json()
    assert "messages" in j
    assert isinstance(j["messages"], list)


def test_force_failure_every_drives_out_of_credits(monkeypatch):
    """When MOCK_FORCE_FAILURE_EVERY=1, every session ends with out_of_credits."""
    import asyncio
    monkeypatch.setenv("MOCK_FORCE_FAILURE_EVERY", "1")
    from app import config, devin_client
    import importlib
    importlib.reload(config)
    importlib.reload(devin_client)
    devin_client.reset_devin_client_for_tests()
    client = devin_client.MockDevinClient()

    async def drive():
        created = await client.create_session(prompt="x")
        sid = created["session_id"]
        for _ in range(20):
            detail = await client.get_session(sid)
            if detail["status"] in devin_client.TERMINAL_STATUSES:
                return detail
        return detail

    detail = asyncio.run(drive())
    assert detail["status"] == "error"
    assert detail["status_detail"] == "out_of_credits"
