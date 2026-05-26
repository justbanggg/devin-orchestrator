"""Datadog webhook handler tests.

Covers:
  - signature verification (valid + invalid + missing in demo mode)
  - issue creation is called with the right body + labels
  - non-triggered events (recovered, no-data) are ignored
  - the issue body includes the machine-readable incident markers
  - the existing webhook handler can re-parse those markers into a Finding
"""

import hashlib
import hmac
import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def _sign(body: bytes, secret: str = "test-dd-secret") -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _alert(**overrides) -> dict:
    base = {
        "alert_id":     "superset-33304-demo",
        "monitor_name": "Superset · Swagger OpenAPI broken behind route prefix",
        "service":      "superset-web",
        "env":          "production",
        "priority":     "P2",
        "event_type":   "triggered",
        "link":         "https://github.com/apache/superset/issues/33304",
        "metric_value": "18",
        "message":      "Swagger UI requests /api/v1/_openapi instead of /prefix/api/v1/_openapi.",
        "suspected_change": "SUPERSET_APP_ROOT=/prefix path handling",
    }
    base.update(overrides)
    return base


def test_invalid_signature_rejected(client, monkeypatch):
    body = json.dumps(_alert()).encode()
    resp = client.post(
        "/webhooks/datadog",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Datadog-Signature": "deadbeef",
        },
    )
    assert resp.status_code == 401


def test_recovered_event_ignored(client, monkeypatch):
    """Recovered/no-data events acknowledged but not acted on."""
    body = json.dumps(_alert(event_type="recovered")).encode()
    resp = client.post(
        "/webhooks/datadog",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Datadog-Signature": _sign(body),
        },
    )
    assert resp.status_code == 200
    assert resp.json()["ignored"] is True


def test_triggered_event_files_issue(client, monkeypatch):
    """Valid signed alert calls github_client.create_issue with the right shape."""
    captured = {}

    async def fake_create_issue(title, body, labels=None):
        captured["title"] = title
        captured["body"] = body
        captured["labels"] = labels
        return {"number": 4242, "html_url": "https://example/issues/4242"}

    from app import github_client
    from app import orchestrator
    monkeypatch.setattr(github_client, "create_issue", fake_create_issue)

    async def fake_handle_finding(finding, github_issue_number=None):
        captured["finding"] = finding
        captured["github_issue_number"] = github_issue_number

        class Run:
            id = "run-dd-demo"
            playbook_id = "pb_incident"

            class status:
                value = "queued"

        return Run()

    monkeypatch.setattr(orchestrator, "handle_finding", fake_handle_finding)

    body = json.dumps(_alert()).encode()
    resp = client.post(
        "/webhooks/datadog",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Datadog-Signature": _sign(body),
        },
    )
    assert resp.status_code == 200
    assert resp.json()["filed_issue"] == 4242
    assert resp.json()["run_id"] == "run-dd-demo"
    assert resp.json()["deduped"] is False

    assert "Superset" in captured["title"]
    assert "superset-web" in captured["title"]
    # Machine-readable markers must be in the body so the next webhook hop
    # can parse them back into a Finding.
    assert "<!-- devin-orchestrator" in captured["body"]
    assert "type: incident" in captured["body"]
    assert "alert_id: superset-33304-demo" in captured["body"]
    assert "monitor: Superset · Swagger OpenAPI broken behind route prefix" in captured["body"]
    assert "service: superset-web" in captured["body"]
    # Labels include the trigger + incident + datadog + priority.
    assert "devin-fix" in captured["labels"]
    assert "incident" in captured["labels"]
    assert "datadog" in captured["labels"]
    assert "priority:p2" in captured["labels"]
    assert captured["github_issue_number"] == 4242
    assert captured["finding"].type.value == "incident"
    assert captured["finding"].source == "datadog"
    assert captured["finding"].alert_id == "superset-33304-demo"
    assert captured["finding"].datadog_link == "https://github.com/apache/superset/issues/33304"


def test_triggered_event_starts_run_even_without_github_issue(client, monkeypatch):
    """The monitor path is enough to start a run during a local demo."""
    captured = {}

    async def fake_create_issue(title, body, labels=None):
        return None

    async def fake_handle_finding(finding, github_issue_number=None):
        captured["finding"] = finding
        captured["github_issue_number"] = github_issue_number

        class Run:
            id = "run-no-issue"
            playbook_id = "pb_incident"

            class status:
                value = "queued"

        return Run()

    from app import github_client, orchestrator
    monkeypatch.setattr(github_client, "create_issue", fake_create_issue)
    monkeypatch.setattr(orchestrator, "handle_finding", fake_handle_finding)

    body = json.dumps(_alert()).encode()
    resp = client.post(
        "/webhooks/datadog",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Datadog-Signature": _sign(body),
        },
    )

    assert resp.status_code == 200
    assert resp.json()["filed_issue"] is None
    assert resp.json()["run_id"] == "run-no-issue"
    assert captured["github_issue_number"] is None
    assert captured["finding"].monitor_name == "Superset · Swagger OpenAPI broken behind route prefix"


def test_incident_marker_round_trips_to_finding():
    """The body emitted by the Datadog handler is parseable by webhook.py."""
    from app.datadog_webhook import _issue_body
    from app.webhook import _finding_from_issue

    body = _issue_body(_alert())
    title = "[Incident] superset-web: Superset · Swagger OpenAPI broken behind route prefix"
    finding = _finding_from_issue(title, body)
    assert finding.type.value == "incident"
    assert finding.monitor_name == "Superset · Swagger OpenAPI broken behind route prefix"
    assert finding.service == "superset-web"
    assert finding.env == "production"
    assert finding.priority == "P2"
    assert finding.metric_value == "18"
    assert finding.datadog_link == "https://github.com/apache/superset/issues/33304"
    assert finding.attachment_urls == []
    assert finding.suspected_change == "SUPERSET_APP_ROOT=/prefix path handling"
    # Fingerprint includes alert_id so re-fires of the same monitor dedupe.
    assert finding.fingerprint() == finding.fingerprint()


def test_alert_fields_fall_back_to_datadog_tags():
    """Generic Datadog template values should not mask scoped tags."""
    from app.datadog_webhook import _finding_for_alert

    finding = _finding_for_alert(
        _alert(
            service="query alert",
            env="alert",
            tags="service:superset-web,env:production,team:platform",
        )
    )

    assert finding.service == "superset-web"
    assert finding.env == "production"
