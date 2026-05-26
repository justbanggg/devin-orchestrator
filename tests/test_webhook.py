import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def _sign(body: bytes, secret: str = "test-secret") -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_webhook_rejects_invalid_signature(client):
    payload = {"action": "labeled", "label": {"name": "devin-fix"},
               "issue": {"number": 1, "title": "x", "body": ""}}
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhooks/github", content=body,
        headers={
            "X-GitHub-Event": "issues",
            "X-Hub-Signature-256": "sha256=bogus",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 401


def test_webhook_ignores_wrong_event(client):
    payload = {"action": "opened"}
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhooks/github", content=body,
        headers={
            "X-GitHub-Event": "push",
            "X-Hub-Signature-256": _sign(body),
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["ignored"] is True


def test_webhook_triggers_run_with_attribution(client):
    body_text = (
        "Some text\n"
        "<!-- devin-orchestrator\n"
        "type: cve\n"
        "package: jinja2\n"
        "current_version: 3.0.0\n"
        "fixed_version: 3.1.5\n"
        "cve_id: CVE-2024-56326\n"
        "severity: high\n"
        "-->"
    )
    payload = {
        "action": "labeled",
        "label": {"name": "devin-fix"},
        "issue": {"number": 7, "title": "CVE: jinja2", "body": body_text,
                  "user": {"login": "issue-author"}},
        "sender": {"login": "bang-truong"},
    }
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhooks/github", content=body,
        headers={
            "X-GitHub-Event": "issues",
            "X-Hub-Signature-256": _sign(body),
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "run_id" in data
    assert data["finding_type"] == "cve"
    # Attribution: the sender (who labelled) wins over the issue author.
    assert data["triggering_actor"] == "bang-truong"


def test_healthz_advertises_v3(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["api"] == "v3"


def test_metrics_endpoint_serves_prometheus(client):
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "devin_runs_total" in resp.text or "devin_runs_in_flight" in resp.text


def test_api_status_returns_v3_fields(client):
    resp = client.get("/api/status")
    assert resp.status_code == 200
    j = resp.json()
    assert "stats" in j
    assert "active_runs" in j
    assert "playbooks" in j
    assert "knowledge_ids" in j
    assert j["api"] == "v3"


def test_api_insights_returns_cached_shape(client):
    resp = client.get("/api/insights")
    assert resp.status_code == 200
    j = resp.json()
    # Even with no refresh tick, keys exist.
    assert set(j.keys()) >= {"consumption", "session_insights", "fetched_at"}


def test_dashboard_renders_with_v3_columns(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert "Devin Orchestrator" in resp.text
    assert "ACUs consumed" in resp.text
    assert "Devin insights" in resp.text
    assert "v3" in resp.text or "MOCK mode" in resp.text
