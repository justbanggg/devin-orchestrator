"""Devin API client (v3).

Implements the v3 organization-scoped endpoints used by the orchestrator:

    POST   /v3/organizations/{org}/sessions
    GET    /v3/organizations/{org}/sessions/{id}
    POST   /v3/organizations/{org}/sessions/{id}/messages
    DELETE /v3/organizations/{org}/sessions/{id}
    POST   /v3/organizations/{org}/sessions/{id}/archive
    GET    /v3/organizations/{org}/sessions/{id}/messages
    POST   /v3/organizations/{org}/sessions/{id}/tags
    GET    /v3/organizations/{org}/consumption
    GET    /v3/organizations/{org}/sessions/insights

Plus bootstrap-time endpoints called once at startup:

    POST   /v3/organizations/{org}/playbooks
    POST   /v3/organizations/{org}/knowledge/notes
    POST   /v3/organizations/{org}/secrets

The client transparently flips to a mock implementation when DEVIN_MOCK=1.
Mock mode mirrors v3's response shape (status_enum, status_detail,
pull_requests as a list, acus_consumed, etc.) so every downstream code path
runs identically against mock and live.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import random
import time
import uuid
from typing import Any

import httpx

from .config import settings
from .metrics import devin_api_calls_total, devin_api_latency_seconds

log = logging.getLogger(__name__)


def _track(endpoint: str):
    """Decorator that records per-endpoint Devin API latency + count.

    Applied to every method on DevinClient and MockDevinClient so the
    /metrics endpoint surfaces "is Devin slow?" without us repeating
    timer code in 12 places.
    """
    def decorator(fn):
        @functools.wraps(fn)
        async def wrapped(*args, **kwargs):
            t0 = time.perf_counter()
            outcome = "ok"
            try:
                return await fn(*args, **kwargs)
            except Exception:
                outcome = "error"
                raise
            finally:
                elapsed = time.perf_counter() - t0
                devin_api_latency_seconds.labels(
                    endpoint=endpoint, outcome=outcome
                ).observe(elapsed)
                devin_api_calls_total.labels(
                    endpoint=endpoint, outcome=outcome
                ).inc()
        return wrapped
    return decorator

# v3 status enum from the docs.
# status:       new | claimed | running | exit | error | suspended | resuming
# status_detail: working | waiting_for_user | waiting_for_approval | finished
#               | inactivity | user_request | usage_limit_exceeded
#               | out_of_credits | payment_declined | org_usage_limit_exceeded
#               | error
TERMINAL_STATUSES = {"exit", "error"}
ACTIVE_STATUSES = {"new", "claimed", "running", "resuming"}
SUSPENDED_STATUS = "suspended"


class DevinAPIError(RuntimeError):
    """Non-2xx from Devin. Caller decides retry/escalation."""


# ---------------------------------------------------------------------------
# Live client
# ---------------------------------------------------------------------------

class DevinClient:
    """HTTP client against the v3 Organization API."""

    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=settings.devin_api_base.rstrip("/"),
            headers={
                "Authorization": f"Bearer {settings.devin_api_key}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        self._org = settings.devin_org_id

    async def aclose(self) -> None:
        await self._client.aclose()

    # ----- sessions ------------------------------------------------------

    @_track("create_session")
    async def create_session(
        self,
        prompt: str,
        *,
        title: str | None = None,
        tags: list[str] | None = None,
        playbook_id: str | None = None,
        knowledge_ids: list[str] | None = None,
        secret_ids: list[str] | None = None,
        snapshot_id: str | None = None,
        structured_output_schema: dict[str, Any] | None = None,
        create_as_user_id: str | None = None,
        repos: list[str] | None = None,
        max_acu_limit: int | None = None,
        advanced_mode: str | None = None,
        child_playbook_id: str | None = None,
        bypass_approval: bool | None = None,
        attachment_urls: list[str] | None = None,
        session_links: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create a session. Returns the v3 response body.

        Response carries: session_id, status, status_detail, url, tags,
        acus_consumed, pull_requests[], child_session_ids, etc.
        """
        body: dict[str, Any] = {"prompt": prompt}
        if title is not None:
            body["title"] = title
        if tags:
            body["tags"] = tags
        if playbook_id:
            body["playbook_id"] = playbook_id
        if knowledge_ids:
            body["knowledge_ids"] = knowledge_ids
        if secret_ids:
            body["secret_ids"] = secret_ids
        if snapshot_id:
            # v3 doesn't have snapshot_id on Create; sessions inherit the
            # org's default snapshot. Kept here for forward compatibility.
            body["snapshot_id"] = snapshot_id
        if structured_output_schema is not None:
            body["structured_output_schema"] = structured_output_schema
        if create_as_user_id:
            body["create_as_user_id"] = create_as_user_id
        if repos:
            body["repos"] = repos
        if max_acu_limit is not None:
            body["max_acu_limit"] = max_acu_limit
        if advanced_mode:
            body["advanced_mode"] = advanced_mode
        if child_playbook_id:
            body["child_playbook_id"] = child_playbook_id
        if bypass_approval is not None:
            body["bypass_approval"] = bypass_approval
        if attachment_urls:
            body["attachment_urls"] = attachment_urls
        if session_links:
            body["session_links"] = session_links

        resp = await self._client.post(
            f"/organizations/{self._org}/sessions", json=body
        )
        if resp.status_code >= 400:
            raise DevinAPIError(
                f"create_session failed: {resp.status_code} {resp.text}"
            )
        return resp.json()

    @_track("get_session")
    async def get_session(self, session_id: str) -> dict[str, Any]:
        resp = await self._client.get(
            f"/organizations/{self._org}/sessions/{session_id}"
        )
        if resp.status_code >= 400:
            raise DevinAPIError(
                f"get_session({session_id}) failed: {resp.status_code} {resp.text}"
            )
        return resp.json()

    @_track("list_session_messages")
    async def list_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        resp = await self._client.get(
            f"/organizations/{self._org}/sessions/{session_id}/messages"
        )
        if resp.status_code >= 400:
            raise DevinAPIError(
                f"list_session_messages failed: {resp.status_code} {resp.text}"
            )
        data = resp.json()
        return data.get("messages", data) if isinstance(data, dict) else data

    @_track("send_message")
    async def send_message(self, session_id: str, message: str) -> None:
        resp = await self._client.post(
            f"/organizations/{self._org}/sessions/{session_id}/messages",
            json={"message": message},
        )
        if resp.status_code >= 400:
            raise DevinAPIError(
                f"send_message failed: {resp.status_code} {resp.text}"
            )

    @_track("terminate")
    async def terminate(self, session_id: str) -> None:
        resp = await self._client.delete(
            f"/organizations/{self._org}/sessions/{session_id}"
        )
        if resp.status_code >= 400 and resp.status_code != 404:
            raise DevinAPIError(
                f"terminate failed: {resp.status_code} {resp.text}"
            )

    @_track("archive")
    async def archive(self, session_id: str) -> None:
        resp = await self._client.post(
            f"/organizations/{self._org}/sessions/{session_id}/archive"
        )
        if resp.status_code >= 400:
            raise DevinAPIError(
                f"archive failed: {resp.status_code} {resp.text}"
            )

    @_track("append_tags")
    async def append_tags(self, session_id: str, tags: list[str]) -> None:
        resp = await self._client.post(
            f"/organizations/{self._org}/sessions/{session_id}/tags",
            json={"tags": tags},
        )
        if resp.status_code >= 400:
            raise DevinAPIError(
                f"append_tags failed: {resp.status_code} {resp.text}"
            )

    # ----- bootstrap (called once at startup by scripts/bootstrap.py) ----

    @_track("create_playbook")
    async def create_playbook(self, name: str, content: str, tags: list[str] | None = None) -> dict[str, Any]:
        # v3 PlaybookCreateRequest: title + body (tags are not part of the API).
        _ = tags
        resp = await self._client.post(
            f"/organizations/{self._org}/playbooks",
            json={"title": name, "body": content},
        )
        if resp.status_code >= 400:
            raise DevinAPIError(f"create_playbook: {resp.status_code} {resp.text}")
        return resp.json()

    @_track("create_knowledge")
    async def create_knowledge(
        self,
        name: str,
        content: str,
        *,
        trigger: str = "Apache Superset orchestrator remediation sessions",
    ) -> dict[str, Any]:
        resp = await self._client.post(
            f"/organizations/{self._org}/knowledge/notes",
            json={"name": name, "body": content, "trigger": trigger},
        )
        if resp.status_code >= 400:
            raise DevinAPIError(f"create_knowledge: {resp.status_code} {resp.text}")
        return resp.json()

    @_track("create_secret")
    async def create_secret(self, name: str, value: str) -> dict[str, Any]:
        resp = await self._client.post(
            f"/organizations/{self._org}/secrets",
            json={
                "type": "key-value",
                "key": name,
                "value": value,
                "is_sensitive": True,
            },
        )
        if resp.status_code >= 400:
            raise DevinAPIError(f"create_secret: {resp.status_code} {resp.text}")
        return resp.json()

    # ----- analytics -----------------------------------------------------

    @_track("get_consumption")
    async def get_consumption(self) -> dict[str, Any]:
        resp = await self._client.get(
            f"/organizations/{self._org}/consumption"
        )
        if resp.status_code >= 400:
            raise DevinAPIError(f"get_consumption: {resp.status_code} {resp.text}")
        return resp.json()

    @_track("get_session_insights")
    async def get_session_insights(self) -> dict[str, Any]:
        resp = await self._client.get(
            f"/organizations/{self._org}/sessions/insights"
        )
        if resp.status_code >= 400:
            raise DevinAPIError(f"get_session_insights: {resp.status_code} {resp.text}")
        return resp.json()


# ---------------------------------------------------------------------------
# Mock client — mirrors v3 response shape exactly
# ---------------------------------------------------------------------------

class _MockSession:
    def __init__(
        self,
        session_id: str,
        prompt: str,
        title: str | None,
        tags: list[str],
        playbook_id: str | None,
        user_id: str | None,
        is_batch: bool,
        child_ids: list[str],
        structured_output_schema: dict[str, Any] | None,
    ) -> None:
        self.session_id = session_id
        self.prompt = prompt
        self.title = title or "Mock Devin session"
        self.url = f"https://app.devin.ai/sessions/{session_id}"
        self.tags = list(tags)
        self.playbook_id = playbook_id
        self.user_id = user_id
        self.is_batch = is_batch
        self.child_ids = child_ids
        self.parent_id: str | None = None
        self.created_at = int(time.time() * 1000)
        self.updated_at = self.created_at
        self.status = "new"
        self.status_detail = "working"
        self.pull_requests: list[dict[str, str]] = []
        self.acus_consumed = 0.0
        self.is_archived = False
        self.structured_output: dict[str, Any] | None = None
        self.structured_output_schema = structured_output_schema
        # Lifecycle: 2-4 polls then terminal. Batch parents finish slightly
        # later than singletons.
        self._polls_remaining = random.randint(3, 5) if is_batch else random.randint(2, 4)
        self._will_succeed = random.random() < 0.9
        # Suspension path exercises status_detail enum.
        self._will_suspend_once = random.random() < 0.1
        # Set by the demo-failure-injection branch in MockDevinClient when
        # we want a specific `status_detail` on the terminal failure.
        self._forced_failure_reason: str | None = None
        self.messages: list[dict[str, Any]] = [
            {"role": "agent", "content": "Acknowledged. Cloning repo.", "timestamp": self.created_at},
        ]

    def tick(self) -> None:
        self.updated_at = int(time.time() * 1000)
        if self.status in TERMINAL_STATUSES:
            return
        # ACUs accrue continuously even on already-terminal-bound sessions.
        self.acus_consumed = round(self.acus_consumed + random.uniform(0.3, 0.8), 2)
        self._polls_remaining -= 1

        # Transition from new → running on first tick.
        if self.status == "new":
            self.status = "running"
            self.status_detail = "working"
            self.messages.append({
                "role": "agent",
                "content": "Running pre-commit and pytest...",
                "timestamp": self.updated_at,
            })
            return

        # Optional suspension excursion (recovers on next tick).
        if self._will_suspend_once and self._polls_remaining == 1:
            self.status = "suspended"
            self.status_detail = "inactivity"
            self._will_suspend_once = False
            return
        if self.status == "suspended":
            self.status = "running"
            self.status_detail = "working"
            return

        if self._polls_remaining > 0:
            return

        # Terminal.
        if self._will_succeed:
            self.status = "exit"
            self.status_detail = "finished"
            pr_num = random.randint(1000, 9999)
            self.pull_requests = [{
                "pr_url": f"https://github.com/{settings.github_repo}/pull/{pr_num}",
                "pr_state": "open",
            }]
            if self.structured_output_schema is not None:
                self.structured_output = {
                    "status": "fixed",
                    "summary": "Bumped vulnerable dependency; tests + pre-commit green.",
                    "changes": [
                        {"file": "requirements/base.txt", "before": "jinja2==3.0.0", "after": "jinja2==3.1.5"},
                    ],
                    "verification": {"pip_audit_clean": True, "tests_passed": True},
                }
        else:
            self.status = "error"
            self.status_detail = (
                self._forced_failure_reason
                or random.choice(["error", "out_of_credits"])
            )
            if self.structured_output_schema is not None:
                self.structured_output = {
                    "status": "blocked",
                    "summary": "Upgrade conflicts with transitive constraint; human review needed.",
                    "changes": [],
                    "verification": {"pip_audit_clean": False, "tests_passed": False},
                }

    def as_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "org_id": settings.devin_org_id,
            "status": self.status,
            "status_detail": self.status_detail,
            "title": self.title,
            "url": self.url,
            "tags": self.tags,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "acus_consumed": self.acus_consumed,
            "pull_requests": self.pull_requests,
            "playbook_id": self.playbook_id,
            "user_id": self.user_id,
            "service_user_id": "cog_service_orchestrator",
            "is_advanced": self.is_batch,
            "is_archived": self.is_archived,
            "parent_session_id": self.parent_id,
            "child_session_ids": self.child_ids if self.is_batch else None,
            "structured_output": self.structured_output,
        }


class MockDevinClient:
    """Used when DEVIN_MOCK=1. Faithful to v3 response shapes."""

    def __init__(self) -> None:
        self._sessions: dict[str, _MockSession] = {}
        # Org-level resources keyed by name → id, so bootstrap is idempotent.
        self._playbooks: dict[str, str] = {}
        self._knowledge: dict[str, str] = {}
        self._secrets: dict[str, str] = {}
        # Synthetic consumption counter that ticks up as sessions accrue ACUs.
        self._total_acu = 0.0
        self._total_sessions = 0
        # Deterministic failure injection for demo recording.
        self._sessions_created = 0

    async def aclose(self) -> None:
        return

    @_track("create_session")
    async def create_session(
        self,
        prompt: str,
        *,
        title: str | None = None,
        tags: list[str] | None = None,
        playbook_id: str | None = None,
        knowledge_ids: list[str] | None = None,
        secret_ids: list[str] | None = None,
        snapshot_id: str | None = None,
        structured_output_schema: dict[str, Any] | None = None,
        create_as_user_id: str | None = None,
        repos: list[str] | None = None,
        max_acu_limit: int | None = None,
        advanced_mode: str | None = None,
        child_playbook_id: str | None = None,
        bypass_approval: bool | None = None,
        attachment_urls: list[str] | None = None,
        session_links: list[str] | None = None,
    ) -> dict[str, Any]:
        sid = f"devin-mock-{uuid.uuid4().hex[:12]}"
        is_batch = advanced_mode == "batch"
        children: list[str] = []
        if is_batch:
            # Spawn 3-5 child sessions to mimic batch fan-out.
            for _ in range(random.randint(3, 5)):
                cid = f"devin-mock-{uuid.uuid4().hex[:12]}"
                child = _MockSession(
                    cid, prompt=prompt, title=f"{title or 'batch'} (child)",
                    tags=list(tags or []) + ["batch-child"],
                    playbook_id=child_playbook_id or playbook_id,
                    user_id=create_as_user_id,
                    is_batch=False, child_ids=[],
                    structured_output_schema=structured_output_schema,
                )
                child.parent_id = sid
                self._sessions[cid] = child
                children.append(cid)

        session = _MockSession(
            sid, prompt=prompt, title=title, tags=list(tags or []),
            playbook_id=playbook_id, user_id=create_as_user_id,
            is_batch=is_batch, child_ids=children,
            structured_output_schema=structured_output_schema,
        )
        self._sessions[sid] = session
        self._total_sessions += 1
        self._sessions_created += 1
        # Deterministic failure injection for the demo: every Nth session
        # is forced to fail with `out_of_credits`. Lets the cost-guardrail
        # beat appear on cue during the Loom recording.
        force_n = settings.mock_force_failure_every
        if force_n and self._sessions_created % force_n == 0 and not is_batch:
            session._will_succeed = False
            session._forced_failure_reason = "out_of_credits"
        # Same for any child of a batch about to be the Nth.
        if is_batch and force_n:
            for cid in children:
                self._sessions_created += 1
                if self._sessions_created % force_n == 0:
                    self._sessions[cid]._will_succeed = False
                    self._sessions[cid]._forced_failure_reason = "out_of_credits"
        log.info(
            "mock: created session",
            extra={
                "session_id": sid, "title": title, "playbook_id": playbook_id,
                "user_id": create_as_user_id, "batch": is_batch,
                "children": len(children),
            },
        )
        await asyncio.sleep(0)
        # v3 create response shape.
        return {
            "session_id": sid,
            "org_id": settings.devin_org_id,
            "status": "new",
            "status_detail": "working",
            "url": session.url,
            "tags": session.tags,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "acus_consumed": 0,
            "pull_requests": [],
            "child_session_ids": children if is_batch else None,
            "parent_session_id": None,
            "playbook_id": playbook_id,
            "user_id": create_as_user_id,
            "service_user_id": "cog_service_orchestrator",
            "is_advanced": is_batch,
            "is_archived": False,
            "title": session.title,
            "structured_output": None,
        }

    @_track("get_session")
    async def get_session(self, session_id: str) -> dict[str, Any]:
        s = self._sessions.get(session_id)
        if s is None:
            raise DevinAPIError(f"unknown session_id {session_id}")
        s.tick()
        # Roll up child ACUs into the parent for batch sessions.
        if s.is_batch:
            for cid in s.child_ids:
                child = self._sessions.get(cid)
                if child:
                    child.tick()
            s.acus_consumed = round(
                sum(self._sessions[c].acus_consumed for c in s.child_ids if c in self._sessions),
                2,
            )
            # Parent finishes when all children finish.
            child_statuses = {self._sessions[c].status for c in s.child_ids if c in self._sessions}
            if child_statuses and child_statuses.issubset(TERMINAL_STATUSES):
                succeeded = sum(
                    1 for c in s.child_ids
                    if c in self._sessions and self._sessions[c].status == "exit"
                )
                s.status = "exit" if succeeded >= len(s.child_ids) // 2 else "error"
                s.status_detail = "finished" if s.status == "exit" else "error"
                # Roll up child PRs.
                s.pull_requests = []
                for c in s.child_ids:
                    if c in self._sessions:
                        s.pull_requests.extend(self._sessions[c].pull_requests)
        self._total_acu = round(
            sum(x.acus_consumed for x in self._sessions.values() if not x.is_batch), 2
        )
        return s.as_dict()

    @_track("list_session_messages")
    async def list_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        s = self._sessions.get(session_id)
        return list(s.messages) if s else []

    @_track("send_message")
    async def send_message(self, session_id: str, message: str) -> None:
        s = self._sessions.get(session_id)
        if s is not None:
            s.messages.append({"role": "user", "content": message, "timestamp": int(time.time() * 1000)})

    @_track("terminate")
    async def terminate(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    @_track("archive")
    async def archive(self, session_id: str) -> None:
        s = self._sessions.get(session_id)
        if s is not None:
            s.is_archived = True

    @_track("append_tags")
    async def append_tags(self, session_id: str, tags: list[str]) -> None:
        s = self._sessions.get(session_id)
        if s is not None:
            for t in tags:
                if t not in s.tags:
                    s.tags.append(t)

    @_track("create_playbook")
    async def create_playbook(self, name: str, content: str, tags: list[str] | None = None) -> dict[str, Any]:
        pid = self._playbooks.setdefault(name, f"pb_{uuid.uuid4().hex[:10]}")
        return {"playbook_id": pid, "name": name}

    async def create_knowledge(self, name: str, content: str) -> dict[str, Any]:
        kid = self._knowledge.setdefault(name, f"kn_{uuid.uuid4().hex[:10]}")
        return {"knowledge_id": kid, "name": name}

    @_track("create_secret")
    async def create_secret(self, name: str, value: str) -> dict[str, Any]:
        sid = self._secrets.setdefault(name, f"sec_{uuid.uuid4().hex[:10]}")
        return {"secret_id": sid, "name": name}

    @_track("get_consumption")
    async def get_consumption(self) -> dict[str, Any]:
        # Mock returns a structure that mirrors the docs' shape: window +
        # totals + per-tag breakdown.
        return {
            "window": "last_7d",
            "total_acus": self._total_acu,
            "total_sessions": self._total_sessions,
            "by_tag": {
                "cve": round(self._total_acu * 0.7, 2),
                "ruff": round(self._total_acu * 0.3, 2),
            },
        }

    @_track("get_session_insights")
    async def get_session_insights(self) -> dict[str, Any]:
        finished = sum(1 for s in self._sessions.values() if s.status in TERMINAL_STATUSES)
        succeeded = sum(1 for s in self._sessions.values() if s.status == "exit")
        return {
            "total_sessions": self._total_sessions,
            "finished": finished,
            "succeeded": succeeded,
            "success_rate": (succeeded / finished) if finished else None,
            "median_acu": round(self._total_acu / max(1, self._total_sessions), 2),
        }


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_singleton: DevinClient | MockDevinClient | None = None


def get_devin_client() -> DevinClient | MockDevinClient:
    """Process-wide singleton."""
    global _singleton
    if _singleton is None:
        if settings.devin_mock:
            log.info("Devin client: MOCK mode (v3 shape)")
            _singleton = MockDevinClient()
        else:
            log.info(
                "Devin client: LIVE mode",
                extra={"base": settings.devin_api_base, "org": settings.devin_org_id},
            )
            _singleton = DevinClient()
    return _singleton


async def shutdown_devin_client() -> None:
    global _singleton
    if _singleton is not None:
        await _singleton.aclose()
        _singleton = None


def reset_devin_client_for_tests() -> None:
    """Test hook only — never call in production."""
    global _singleton
    _singleton = None
