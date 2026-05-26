"""Mock client tests — assert v3 response shape and lifecycle."""

import pytest

from app.devin_client import MockDevinClient, TERMINAL_STATUSES


@pytest.mark.asyncio
async def test_v3_create_response_shape():
    client = MockDevinClient()
    created = await client.create_session(
        prompt="hello",
        title="t",
        playbook_id="pb_test",
        knowledge_ids=["kn_a", "kn_b"],
        create_as_user_id="user_alice",
    )
    # v3 fields must be present.
    for field in ("session_id", "org_id", "status", "url", "tags",
                  "pull_requests", "playbook_id", "user_id", "is_advanced"):
        assert field in created, f"missing {field!r} in v3 create response"
    assert created["playbook_id"] == "pb_test"
    assert created["user_id"] == "user_alice"
    assert created["status"] == "new"
    assert created["pull_requests"] == []
    assert created["is_advanced"] is False


@pytest.mark.asyncio
async def test_v3_session_progresses_to_terminal_with_structured_output():
    schema = {"type": "object", "properties": {"status": {"type": "string"}}}
    client = MockDevinClient()
    created = await client.create_session(
        prompt="x", title="t", structured_output_schema=schema,
    )
    sid = created["session_id"]
    # Drive to terminal.
    for _ in range(15):
        detail = await client.get_session(sid)
        if detail["status"] in TERMINAL_STATUSES:
            break
    assert detail["status"] in TERMINAL_STATUSES
    # v3 fields populated on terminal.
    assert "acus_consumed" in detail
    assert detail["acus_consumed"] > 0
    assert "status_detail" in detail
    if detail["status"] == "exit":
        assert isinstance(detail["pull_requests"], list)
        # Structured output was requested, so it must be present.
        assert detail["structured_output"] is not None
        assert "status" in detail["structured_output"]


@pytest.mark.asyncio
async def test_batch_mode_creates_children():
    client = MockDevinClient()
    created = await client.create_session(
        prompt="batch me",
        advanced_mode="batch",
        child_playbook_id="pb_cve",
    )
    assert created["is_advanced"] is True
    assert created["child_session_ids"]
    assert len(created["child_session_ids"]) >= 3


@pytest.mark.asyncio
async def test_bootstrap_endpoints_idempotent():
    client = MockDevinClient()
    a = await client.create_playbook(name="pb1", content="...")
    b = await client.create_playbook(name="pb1", content="...")
    # Same name → same id (the mock keys by name to mimic real upsert semantics).
    assert a["playbook_id"] == b["playbook_id"]

    c = await client.create_knowledge(name="kn1", content="...")
    d = await client.create_knowledge(name="kn1", content="...")
    assert c["knowledge_id"] == d["knowledge_id"]


@pytest.mark.asyncio
async def test_consumption_and_insights_present():
    client = MockDevinClient()
    consumption = await client.get_consumption()
    insights = await client.get_session_insights()
    assert "total_acus" in consumption
    assert "total_sessions" in insights
