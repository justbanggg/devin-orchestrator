"""JSON Schemas for Devin's structured_output.

When we attach one of these on session create, Devin's terminal message must
validate against the schema. We get back a parseable, typed remediation
report instead of free-form text — meaning:

  * The dashboard can render before/after diffs without scraping the PR.
  * The orchestrator can confirm `verification.pip_audit_clean: true` before
    declaring success, independent of whether a PR was opened.
  * Downstream consumers (audit log, security ticketing) get a stable shape.

Keep these schemas small. Devin populates exactly what you ask for; every
extra field is another thing it can fail to produce.
"""

from __future__ import annotations

from typing import Any

CVE_REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "summary", "changes"],
    "properties": {
        "status": {
            "type": "string",
            "enum": ["fixed", "partial", "blocked"],
            "description": "Outcome of the remediation.",
        },
        "summary": {
            "type": "string",
            "description": "One-paragraph human summary for the PR description.",
        },
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["file", "before", "after"],
                "properties": {
                    "file": {"type": "string"},
                    "before": {"type": "string"},
                    "after": {"type": "string"},
                },
            },
        },
        "verification": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "pip_audit_clean": {"type": "boolean"},
                "tests_passed": {"type": "boolean"},
                "test_command": {"type": "string"},
                "duration_seconds": {"type": "number"},
            },
        },
    },
}

RUFF_REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "summary"],
    "properties": {
        "status": {"type": "string", "enum": ["fixed", "blocked"]},
        "summary": {"type": "string"},
        "rule": {"type": "string"},
        "file": {"type": "string"},
        "line": {"type": "integer"},
        "auto_fixed": {"type": "boolean"},
        "verification": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "ruff_clean": {"type": "boolean"},
                "tests_passed": {"type": "boolean"},
            },
        },
    },
}


INCIDENT_REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "root_cause", "recommended_fix"],
    "properties": {
        "status": {
            "type": "string",
            "enum": ["fixed", "mitigated", "diagnosed", "blocked"],
            "description": "Outcome class. `fixed` ships a PR. `mitigated` "
                           "applies a temporary workaround. `diagnosed` "
                           "identifies the cause but defers the fix. "
                           "`blocked` needs human input.",
        },
        "root_cause": {
            "type": "string",
            "description": "One-paragraph root-cause explanation suitable "
                           "for an incident timeline / post-mortem.",
        },
        "recommended_fix": {
            "type": "string",
            "description": "One-paragraph description of the fix being "
                           "shipped (or proposed) in the resulting PR.",
        },
        "risk_level": {
            "type": "string",
            "enum": ["low", "medium", "high", "critical"],
        },
        "related_findings": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Other repo locations (file:line) or open issues "
                           "that match the same pattern. For the post-merge "
                           "sweep, this seeds the next batch.",
        },
        "suspected_commit_sha": {"type": "string"},
        "verification": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "tests_passed": {"type": "boolean"},
                "monitor_recovered": {"type": "boolean"},
            },
        },
    },
}


def schema_for(finding_type: str) -> dict[str, Any] | None:
    if finding_type == "cve":
        return CVE_REPORT_SCHEMA
    if finding_type == "ruff":
        return RUFF_REPORT_SCHEMA
    if finding_type == "incident":
        return INCIDENT_REPORT_SCHEMA
    return None
