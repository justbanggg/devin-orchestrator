"""Bootstrap idempotency tests."""

import json
from pathlib import Path

import pytest

from app import bootstrap


@pytest.mark.asyncio
async def test_bootstrap_creates_then_skips():
    # First pass: creates everything.
    first = await bootstrap.ensure_bootstrap()
    assert first["playbooks"]
    assert first["knowledge"]
    # Verify the cache file exists.
    from app.config import settings
    assert Path(settings.bootstrap_path).exists()
    raw = json.loads(Path(settings.bootstrap_path).read_text())
    assert raw["playbooks"]
    # Second pass: idempotent — same IDs.
    second = await bootstrap.ensure_bootstrap()
    assert first["playbooks"] == second["playbooks"]
    assert first["knowledge"] == second["knowledge"]


@pytest.mark.asyncio
async def test_bootstrap_hydrates_settings():
    await bootstrap.ensure_bootstrap()
    # After bootstrap, settings carry the playbook ids and knowledge ids.
    from app.config import settings as s
    assert s.devin_playbook_cve
    assert s.devin_playbook_ruff
    assert bootstrap.knowledge_ids_list()
