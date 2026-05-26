import asyncio

import pytest

from app import db, orchestrator
from app.models import Finding, FindingType, RunStatus


@pytest.mark.asyncio
async def test_handle_finding_creates_run_and_terminates():
    f = Finding(
        type=FindingType.cve,
        title="bump x",
        package="x",
        current_version="1.0.0",
        fixed_version="1.0.1",
        cve_id="CVE-TEST-1",
        triggering_actor="alice",
    )
    run = await orchestrator.handle_finding(f)
    assert run is not None
    assert run.triggering_actor == "alice"

    orchestrator.POLL_INTERVAL_SECONDS = 0.05
    for _ in range(400):
        await asyncio.sleep(0.05)
        latest = db.get_run(run.id)
        if latest.status in (RunStatus.succeeded, RunStatus.failed,
                              RunStatus.expired, RunStatus.suspended):
            break
    assert latest.status in (RunStatus.succeeded, RunStatus.failed)
    # v3 fields persisted.
    assert latest.acu_used is not None and latest.acu_used > 0
    if latest.status == RunStatus.succeeded:
        # structured_output should be schema-conformant.
        assert latest.structured_output is not None
        assert latest.structured_output.get("status") == "fixed"


@pytest.mark.asyncio
async def test_handle_finding_dedupes():
    f = Finding(
        type=FindingType.cve, title="bump y", package="y",
        current_version="2.0.0", fixed_version="2.0.1", cve_id="CVE-TEST-2",
    )
    first = await orchestrator.handle_finding(f)
    second = await orchestrator.handle_finding(f)
    assert first is not None
    assert second is None


@pytest.mark.asyncio
async def test_handle_batch_creates_parent_with_children():
    findings = [
        Finding(type=FindingType.cve, title=f"CVE {i}",
                package=f"p{i}", cve_id=f"CVE-B-{i}",
                current_version="1.0.0", fixed_version="1.0.1")
        for i in range(3)
    ]
    # Need a playbook id for batch to engage.
    from app import config as cfg
    cfg.settings.devin_playbook_cve = "pb_cve_test"
    try:
        run = await orchestrator.handle_batch(findings)
    finally:
        cfg.settings.devin_playbook_cve = ""

    assert run is not None
    assert run.is_batch_parent is True

    # Let the polling loop populate child_session_ids.
    orchestrator.POLL_INTERVAL_SECONDS = 0.05
    for _ in range(400):
        await asyncio.sleep(0.05)
        latest = db.get_run(run.id)
        if latest.child_session_ids:
            break
    assert latest.child_session_ids, "batch parent should have child sessions"
