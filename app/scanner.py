"""Scheduled scanner.

Periodically scans the local Superset checkout for two classes of issue:

  1. Python dependency CVEs (pip-audit on requirements/*.txt)
  2. Ruff violations on the python source tree

For each finding we don't already track, the scanner files a GitHub issue
with the `devin-fix` label and machine-readable markers in the body. In
batch mode, it also hands findings directly to the orchestrator so the demo
does not depend on GitHub emitting label events for labels attached at issue
creation time. Human-filed issues and third-party tools can still converge
through the GitHub webhook path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

import time as _time

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from . import github_client, orchestrator
from .config import settings
from .metrics import scanner_findings, scanner_pass_seconds
from .models import Finding, FindingType

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool runners
# ---------------------------------------------------------------------------

def _which(tool: str) -> str | None:
    return shutil.which(tool)


def _run_pip_audit(requirements_files: list[Path]) -> list[dict]:
    """Returns a flat list of dicts as emitted by pip-audit --format=json."""
    if not _which("pip-audit"):
        log.warning("scanner: pip-audit not installed, skipping CVE scan")
        return []
    findings: list[dict] = []
    for req in requirements_files:
        if not req.exists():
            continue
        try:
            proc = subprocess.run(
                ["pip-audit", "-r", str(req), "--format=json", "--strict"],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            if proc.stdout:
                data = json.loads(proc.stdout)
                # pip-audit shape: {"dependencies":[{"name","version","vulns":[...]}]}
                for dep in data.get("dependencies", []):
                    for v in dep.get("vulns", []):
                        findings.append(
                            {
                                "package": dep["name"],
                                "current_version": dep.get("version", ""),
                                "fixed_version": (v.get("fix_versions") or [""])[0],
                                "cve_id": v.get("id"),
                                "severity": v.get("severity", "unknown"),
                                "description": v.get("description", ""),
                                "source_file": str(req.relative_to(req.parent.parent)),
                            }
                        )
        except (subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            log.warning("scanner: pip-audit failed for %s: %s", req, exc)
    return findings


_RUFF_LINE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+):\d+:\s+(?P<code>\w+)\s+(?P<msg>.+)$"
)


def _run_ruff(target: Path, limit: int = 5) -> list[dict]:
    """Return up to `limit` ruff findings, oldest-rule-first.

    Limit is deliberate: we don't want to flood the issue tracker on first
    run. In production this would be replaced with a sort by severity and a
    per-day budget.
    """
    if not _which("ruff"):
        log.warning("scanner: ruff not installed, skipping lint scan")
        return []
    try:
        proc = subprocess.run(
            ["ruff", "check", "--output-format=concise", str(target)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        log.warning("scanner: ruff timed out")
        return []
    out: list[dict] = []
    for line in proc.stdout.splitlines():
        m = _RUFF_LINE.match(line)
        if not m:
            continue
        out.append(
            {
                "file_path": m.group("file"),
                "line": int(m.group("line")),
                "rule": m.group("code"),
                "message": m.group("msg"),
            }
        )
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Scan → Finding → GitHub issue
# ---------------------------------------------------------------------------

def _cve_issue_body(f: dict) -> str:
    return f"""\
**Vulnerable dependency: `{f['package']}` ({f['current_version']})**

Advisory: **{f['cve_id']}** ({f.get('severity', 'unknown')} severity)

Fix: bump to `{f['fixed_version']}` (or higher).

Discovered by the Devin Orchestrator scanner against `{f.get('source_file','requirements')}`.

<details><summary>Advisory description</summary>

{f.get('description', '_no description provided_')}

</details>

<!-- devin-orchestrator
type: cve
package: {f['package']}
current_version: {f['current_version']}
fixed_version: {f['fixed_version']}
cve_id: {f['cve_id']}
severity: {f.get('severity', 'unknown')}
-->
"""


def _ruff_issue_body(f: dict) -> str:
    return f"""\
**Lint violation:** `{f['rule']}` at `{f['file_path']}:{f['line']}`

> {f['message']}

Discovered by the Devin Orchestrator scanner.

<!-- devin-orchestrator
type: ruff
file: {f['file_path']}
line: {f['line']}
rule: {f['rule']}
-->
"""


async def run_scan_once(trigger: str = "manual") -> dict:
    """One pass of the scanner. Returns a summary dict for /api/scan and tests.

    Behaviour:
      * `SCANNER_BATCH_MODE=1` (default): file GitHub issues for traceability,
        then hand the whole batch to orchestrator.handle_batch which spawns
        ONE Devin parent session in advanced_mode=batch. Cleaner attribution,
        single approval, parent+children visible in the dashboard.
      * `SCANNER_BATCH_MODE=0`: legacy per-finding path — one session per
        finding via handle_finding. Useful when batch is unavailable.
    """
    t0 = _time.perf_counter()
    checkout = Path(settings.superset_checkout)
    summary = {
        "cve_findings": 0, "ruff_findings": 0,
        "new_runs": 0, "deduped": 0, "batches": 0,
    }

    if not checkout.exists():
        log.warning("scanner: checkout %s does not exist", checkout)
        scanner_pass_seconds.labels(trigger=trigger).observe(
            _time.perf_counter() - t0
        )
        return summary

    req_dir = checkout / "requirements"
    req_files = [req_dir / "base.txt", req_dir / "development.txt", req_dir / "testing.txt"]
    cve_findings_raw = _run_pip_audit(req_files)
    summary["cve_findings"] = len(cve_findings_raw)

    ruff_findings_raw = _run_ruff(checkout / "superset")
    summary["ruff_findings"] = len(ruff_findings_raw)

    cve_findings: list[Finding] = []
    for raw in cve_findings_raw:
        cve_findings.append(Finding(
            type=FindingType.cve,
            title=f"CVE: bump {raw['package']} {raw['current_version']} -> {raw['fixed_version']}",
            body=raw.get("description", ""),
            package=raw["package"],
            current_version=raw["current_version"],
            fixed_version=raw["fixed_version"],
            cve_id=raw["cve_id"],
            severity=raw.get("severity"),
            source="pip-audit",
        ))

    ruff_findings: list[Finding] = []
    for raw in ruff_findings_raw:
        ruff_findings.append(Finding(
            type=FindingType.ruff,
            title=raw["rule"],
            body=raw["message"],
            file_path=raw["file_path"],
            line=raw["line"],
            source="ruff",
        ))

    # File GitHub issues either way — they're the audit trail.
    for raw, finding in zip(cve_findings_raw, cve_findings):
        await _file_issue_silently(finding, finding.title, _cve_issue_body(raw))
    for raw, finding in zip(ruff_findings_raw, ruff_findings):
        await _file_issue_silently(
            finding,
            f"Lint: {raw['rule']} at {raw['file_path']}:{raw['line']}",
            _ruff_issue_body(raw),
        )

    if settings.scanner_batch_mode:
        for batch in (cve_findings, ruff_findings):
            if not batch:
                continue
            run = await orchestrator.handle_batch(batch)
            if run is not None:
                summary["batches"] += 1
                summary["new_runs"] += 1
    else:
        for finding in [*cve_findings, *ruff_findings]:
            run = await orchestrator.handle_finding(finding)
            if run is not None:
                summary["new_runs"] += 1
            else:
                summary["deduped"] += 1

    scanner_findings.labels(kind="cve").observe(summary["cve_findings"])
    scanner_findings.labels(kind="ruff").observe(summary["ruff_findings"])
    scanner_pass_seconds.labels(trigger=trigger).observe(
        _time.perf_counter() - t0
    )
    log.info("scanner: pass complete", extra=summary)
    return summary


async def _file_issue_silently(finding, title: str, body: str) -> None:
    """File a GitHub issue but don't fail the scan if GitHub is unreachable."""
    try:
        await github_client.create_issue(
            title=title, body=body, labels=[settings.devin_label]
        )
    except Exception:
        log.exception("scanner: failed to file issue (continuing)")


# ---------------------------------------------------------------------------
# APScheduler wiring
# ---------------------------------------------------------------------------

_scheduler: AsyncIOScheduler | None = None


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = AsyncIOScheduler(timezone="UTC")
    _scheduler.add_job(
        _scan_job,
        CronTrigger.from_crontab(settings.scanner_cron),
        id="periodic-scan",
        replace_existing=True,
    )
    _scheduler.start()
    log.info("scanner: scheduler started", extra={"cron": settings.scanner_cron})


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


async def _scan_job() -> None:
    try:
        await run_scan_once(trigger="cron")
    except Exception:
        log.exception("scanner: scheduled pass failed")
