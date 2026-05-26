"""Lightweight SQLite persistence.

We deliberately avoid an ORM. The schema is two tables and the queries are
trivial; raw sqlite3 keeps the dependency surface small and the data file
diff-able for debugging. State files live under DB_PATH and are bind-mounted
in docker-compose so a container restart doesn't lose history.

v3 upgrade: runs table now carries acus_consumed, status_detail,
attribution fields, batch parent/child, and structured_output (as JSON blob).
We use IF NOT EXISTS migrations rather than a tool because the schema is
tiny and the SQLite ALTER TABLE surface is fully sufficient.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import settings
from .models import Finding, Run, RunStatus, utcnow

_DDL = """
CREATE TABLE IF NOT EXISTS findings (
    fingerprint TEXT PRIMARY KEY,
    payload     TEXT NOT NULL,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id                  TEXT PRIMARY KEY,
    fingerprint         TEXT NOT NULL,
    finding_type        TEXT NOT NULL,
    title               TEXT NOT NULL,
    devin_session_id    TEXT,
    devin_session_url   TEXT,
    pr_url              TEXT,
    pr_urls_json        TEXT NOT NULL DEFAULT '[]',
    github_issue_number INTEGER,
    status              TEXT NOT NULL,
    status_detail       TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    last_error          TEXT,
    acu_used            REAL,
    devin_user_id       TEXT,
    triggering_actor    TEXT,
    playbook_id         TEXT,
    parent_session_id   TEXT,
    child_session_ids_json TEXT NOT NULL DEFAULT '[]',
    is_batch_parent     INTEGER NOT NULL DEFAULT 0,
    structured_output_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_fingerprint ON runs(fingerprint);
CREATE INDEX IF NOT EXISTS idx_runs_parent ON runs(parent_session_id);
"""

# Forward-compatible: also try ALTER TABLE if upgrading an existing v1 DB.
_MIGRATIONS = [
    "ALTER TABLE runs ADD COLUMN pr_urls_json TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE runs ADD COLUMN status_detail TEXT",
    "ALTER TABLE runs ADD COLUMN devin_user_id TEXT",
    "ALTER TABLE runs ADD COLUMN triggering_actor TEXT",
    "ALTER TABLE runs ADD COLUMN playbook_id TEXT",
    "ALTER TABLE runs ADD COLUMN parent_session_id TEXT",
    "ALTER TABLE runs ADD COLUMN child_session_ids_json TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE runs ADD COLUMN is_batch_parent INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE runs ADD COLUMN structured_output_json TEXT",
]


_lock = threading.Lock()


def init_db() -> None:
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.executescript(_DDL)
        # Best-effort: ignore "duplicate column" errors from re-applied ALTERs.
        for stmt in _MIGRATIONS:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    with _lock:
        conn = sqlite3.connect(settings.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

def upsert_finding(finding: Finding) -> bool:
    fp = finding.fingerprint()
    now = utcnow().isoformat()
    payload = finding.model_dump_json()
    with _connect() as conn:
        existed = conn.execute(
            "SELECT 1 FROM findings WHERE fingerprint = ?", (fp,)
        ).fetchone() is not None
        if existed:
            conn.execute(
                "UPDATE findings SET last_seen = ?, payload = ? WHERE fingerprint = ?",
                (now, payload, fp),
            )
        else:
            conn.execute(
                "INSERT INTO findings (fingerprint, payload, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?)",
                (fp, payload, now, now),
            )
    return not existed


def get_finding(fingerprint: str) -> Finding | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT payload FROM findings WHERE fingerprint = ?", (fingerprint,)
        ).fetchone()
    if not row:
        return None
    return Finding.model_validate(json.loads(row["payload"]))


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

def insert_run(run: Run) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO runs (
                id, fingerprint, finding_type, title,
                devin_session_id, devin_session_url, pr_url, pr_urls_json,
                github_issue_number, status, status_detail,
                created_at, updated_at, last_error, acu_used,
                devin_user_id, triggering_actor, playbook_id,
                parent_session_id, child_session_ids_json, is_batch_parent,
                structured_output_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.id, run.fingerprint, run.finding_type.value, run.title,
                run.devin_session_id, run.devin_session_url, run.pr_url,
                json.dumps(run.pr_urls), run.github_issue_number,
                run.status.value, run.status_detail,
                run.created_at.isoformat(), run.updated_at.isoformat(),
                run.last_error, run.acu_used,
                run.devin_user_id, run.triggering_actor, run.playbook_id,
                run.parent_session_id, json.dumps(run.child_session_ids),
                1 if run.is_batch_parent else 0,
                json.dumps(run.structured_output) if run.structured_output else None,
            ),
        )


def update_run(run: Run) -> None:
    run.updated_at = utcnow()
    with _connect() as conn:
        conn.execute(
            """
            UPDATE runs SET
                devin_session_id = ?, devin_session_url = ?, pr_url = ?,
                pr_urls_json = ?, github_issue_number = ?,
                status = ?, status_detail = ?, updated_at = ?,
                last_error = ?, acu_used = ?,
                devin_user_id = ?, triggering_actor = ?, playbook_id = ?,
                parent_session_id = ?, child_session_ids_json = ?,
                is_batch_parent = ?, structured_output_json = ?
            WHERE id = ?
            """,
            (
                run.devin_session_id, run.devin_session_url, run.pr_url,
                json.dumps(run.pr_urls), run.github_issue_number,
                run.status.value, run.status_detail,
                run.updated_at.isoformat(), run.last_error, run.acu_used,
                run.devin_user_id, run.triggering_actor, run.playbook_id,
                run.parent_session_id, json.dumps(run.child_session_ids),
                1 if run.is_batch_parent else 0,
                json.dumps(run.structured_output) if run.structured_output else None,
                run.id,
            ),
        )


def _row_to_run(row: sqlite3.Row) -> Run:
    return Run(
        id=row["id"],
        fingerprint=row["fingerprint"],
        finding_type=row["finding_type"],
        title=row["title"],
        devin_session_id=row["devin_session_id"],
        devin_session_url=row["devin_session_url"],
        pr_url=row["pr_url"],
        pr_urls=json.loads(row["pr_urls_json"] or "[]"),
        github_issue_number=row["github_issue_number"],
        status=row["status"],
        status_detail=row["status_detail"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_error=row["last_error"],
        acu_used=row["acu_used"],
        devin_user_id=row["devin_user_id"],
        triggering_actor=row["triggering_actor"],
        playbook_id=row["playbook_id"],
        parent_session_id=row["parent_session_id"],
        child_session_ids=json.loads(row["child_session_ids_json"] or "[]"),
        is_batch_parent=bool(row["is_batch_parent"]),
        structured_output=json.loads(row["structured_output_json"]) if row["structured_output_json"] else None,
    )


def get_run(run_id: str) -> Run | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row else None


def list_runs(limit: int = 100) -> list[Run]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_run(r) for r in rows]


def list_active_runs() -> list[Run]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM runs WHERE status IN ('queued','running','suspended') "
            "ORDER BY created_at ASC"
        ).fetchall()
    return [_row_to_run(r) for r in rows]


def find_existing_run(fingerprint: str) -> Run | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM runs WHERE fingerprint = ? "
            "AND status IN ('queued','running','suspended','succeeded') "
            "ORDER BY created_at DESC LIMIT 1",
            (fingerprint,),
        ).fetchone()
    return _row_to_run(row) if row else None


def stats() -> dict:
    with _connect() as conn:
        by_status = {
            row["status"]: row["c"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS c FROM runs GROUP BY status"
            ).fetchall()
        }
        total = sum(by_status.values())
        succeeded = by_status.get(RunStatus.succeeded.value, 0)
        failed = by_status.get(RunStatus.failed.value, 0)
        finished = succeeded + failed
        success_rate = (succeeded / finished) if finished else None
        # Cost rollups.
        cost_row = conn.execute(
            "SELECT COALESCE(SUM(acu_used), 0) AS acus, "
            "COUNT(*) FILTER (WHERE pr_url IS NOT NULL) AS prs "
            "FROM runs"
        ).fetchone()
        total_acus = cost_row["acus"] or 0
        prs_opened = cost_row["prs"] or 0
        return {
            "total_runs": total,
            "by_status": by_status,
            "success_rate": success_rate,
            "total_acus": round(total_acus, 2),
            "prs_opened": prs_opened,
            "acus_per_pr": round(total_acus / prs_opened, 2) if prs_opened else None,
        }
