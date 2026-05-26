"""Prompt templates for Devin sessions.

The quality of Devin's output is dominated by prompt quality. We keep prompts
in one place so we can iterate on them without touching the orchestrator. Each
template is engineered around three principles:

1.  State the *outcome* (open a PR), not the *method*. Devin chooses the
    approach, the system enforces the deliverable.
2.  Constrain the blast radius: specify the exact file, the exact
    requirement, the exact verification step.
3.  Demand verification before the PR is opened (tests pass, no new failures).
    A green CI is the contract we're buying from Devin.
"""

from __future__ import annotations

from .config import settings
from .models import Finding


def build_prompt(finding: Finding) -> str:
    if finding.type.value == "cve":
        return _cve_prompt(finding)
    if finding.type.value == "ruff":
        return _ruff_prompt(finding)
    return _generic_prompt(finding)


def _cve_prompt(f: Finding) -> str:
    return f"""\
You are remediating a Python dependency vulnerability in the Apache Superset
fork at {settings.github_repo}.

VULNERABILITY
  Package:           {f.package}
  Current version:   {f.current_version}
  Fixed version:     {f.fixed_version}
  Advisory:          {f.cve_id}
  Severity:          {f.severity}

WHAT TO DO
  1. Clone {settings.github_repo} on the `master` branch.
  2. Locate every pinned reference to {f.package} across:
     - requirements/*.txt
     - pyproject.toml
     - setup.py / setup.cfg (if present)
  3. Bump the pin to {f.fixed_version} (or the smallest higher version that
     resolves {f.cve_id}). Do not bump unrelated packages.
  4. Resolve transitive constraints if the upgrade conflicts. Prefer the
     minimum change that compiles.
  5. Run, in order, and only proceed if each succeeds:
       pip install -r requirements/development.txt
       pre-commit run --all-files
       pytest -q tests/unit_tests -x --maxfail=3
  6. Open a PR against `master`. The PR description must include:
       - The {f.cve_id} advisory link.
       - Before/after version table.
       - Output of `pip-audit` showing the finding is resolved.
       - The commit hash you tested against.
  7. Tag the PR title: `[Devin][CVE] Bump {f.package} -> {f.fixed_version}`.

CONSTRAINTS
  - Do not edit code outside dependency manifests and lockfiles.
  - If the upgrade requires a code change, STOP and surface the conflict
    instead of guessing.
  - Hard ACU ceiling: {settings.devin_max_acu}.
"""


def _ruff_prompt(f: Finding) -> str:
    return f"""\
You are fixing a code-quality violation in the Apache Superset fork at
{settings.github_repo}.

FINDING
  File:  {f.file_path}
  Line:  {f.line}
  Rule:  {f.title}
  Notes: {f.body}

WHAT TO DO
  1. Clone {settings.github_repo} on `master`.
  2. Run `ruff check {f.file_path}` and confirm the violation reproduces.
  3. Apply the smallest possible fix. Prefer `ruff --fix` when the rule is
     auto-fixable. Hand-edit only if it isn't.
  4. Re-run `ruff check {f.file_path}` and confirm zero violations.
  5. Run `pytest -q tests/unit_tests -x --maxfail=3` against the touched
     module's tests.
  6. Open a PR against `master`, title: `[Devin][Lint] Fix {f.title} in
     {f.file_path}`. Include the ruff before/after output.

CONSTRAINTS
  - Touch only {f.file_path} unless a fix demands a one-line import change
    elsewhere — in which case justify it in the PR body.
  - Hard ACU ceiling: {settings.devin_max_acu}.
"""


def _generic_prompt(f: Finding) -> str:
    return f"""\
You are remediating an engineering finding in {settings.github_repo}.

TITLE
  {f.title}

DETAILS
  {f.body}

WHAT TO DO
  - Investigate the finding, propose a minimal fix, verify with tests, and
    open a PR titled `[Devin] {f.title}` against `master`.
  - Hard ACU ceiling: {settings.devin_max_acu}.
"""
