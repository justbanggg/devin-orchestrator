# Seed issues for the Apache Superset fork

These are the issues to file in your fork of `apache/superset` so the
orchestrator has something concrete to demonstrate against. Each one is
machine-parseable by the orchestrator's webhook handler (note the embedded
`<!-- devin-orchestrator -->` block — the parser keys off that).

Workflow:

1. Fork `apache/superset` into your org.
2. Create the label `devin-fix` on the fork.
3. File the issues below verbatim (`gh issue create --title ... --body ...`
   works, or paste into the GitHub UI).
4. With the orchestrator running and a webhook configured on the fork,
   adding the `devin-fix` label to any of these issues will fire a Devin
   session.

The CVE versions reflect well-known advisories from the Python ecosystem
that Superset has historically depended on. Verify against the live
`requirements/*.txt` in your fork before filing — pip-audit will surface the
exact set you need on demand once the scanner runs.

---

## Issue 1 — CVE: bump `jinja2` to 3.1.5

**Title:** `CVE: bump jinja2 to 3.1.5 (CVE-2024-56326)`

**Labels:** `devin-fix`, `security`, `dependencies`

**Body:**

````markdown
**Vulnerable dependency:** `jinja2` (currently pinned in `requirements/base.txt`)

Advisory: **CVE-2024-56326** (high severity).
Sandbox escape via crafted template; affected `jinja2 < 3.1.5`.

Fix: bump to `3.1.5` (or higher). Verify with `pip-audit -r requirements/base.txt`.

<!-- devin-orchestrator
type: cve
package: jinja2
current_version: 3.0.0
fixed_version: 3.1.5
cve_id: CVE-2024-56326
severity: high
-->
````

---

## Issue 2 — CVE: bump `cryptography` to 44.0.1

**Title:** `CVE: bump cryptography to 44.0.1 (CVE-2024-12797)`

**Labels:** `devin-fix`, `security`, `dependencies`

**Body:**

````markdown
**Vulnerable dependency:** `cryptography`

Advisory: **CVE-2024-12797** (high severity). OpenSSL bundled with affected
versions is vulnerable to a use-after-free in X.509 parsing.

Fix: bump to `44.0.1` (or higher).

<!-- devin-orchestrator
type: cve
package: cryptography
current_version: 41.0.0
fixed_version: 44.0.1
cve_id: CVE-2024-12797
severity: high
-->
````

---

## Issue 3 — CVE: bump `sqlalchemy` to 1.4.52

**Title:** `CVE: bump sqlalchemy to 1.4.52 (GHSA-4xj7-7p36-7vrh)`

**Labels:** `devin-fix`, `security`, `dependencies`

**Body:**

````markdown
**Vulnerable dependency:** `sqlalchemy`

Advisory: **GHSA-4xj7-7p36-7vrh** (medium severity). SQL injection via
unfiltered parameter expansion in the legacy `text()` path.

Fix: bump to `1.4.52`.

<!-- devin-orchestrator
type: cve
package: sqlalchemy
current_version: 1.4.46
fixed_version: 1.4.52
cve_id: GHSA-4xj7-7p36-7vrh
severity: medium
-->
````

---

## Issue 4 — CVE: bump `werkzeug` to 3.0.6

**Title:** `CVE: bump werkzeug to 3.0.6 (CVE-2024-49767)`

**Labels:** `devin-fix`, `security`, `dependencies`

**Body:**

````markdown
**Vulnerable dependency:** `werkzeug`

Advisory: **CVE-2024-49767** (high severity). Resource exhaustion via
multipart form parsing.

Fix: bump to `3.0.6`.

<!-- devin-orchestrator
type: cve
package: werkzeug
current_version: 3.0.0
fixed_version: 3.0.6
cve_id: CVE-2024-49767
severity: high
-->
````

---

## Issue 5 — Lint: F401 unused import in `superset/utils/core.py`

**Title:** `Lint: F401 at superset/utils/core.py:48`

**Labels:** `devin-fix`, `code-quality`

**Body:**

````markdown
**Lint violation:** `F401` (imported but unused) at
`superset/utils/core.py:48`.

The import has no remaining references after #28341 dropped the legacy
helper. Remove the import.

<!-- devin-orchestrator
type: ruff
file: superset/utils/core.py
line: 48
rule: F401
-->
````

---

## Issue 6 — Lint: E501 line too long in `superset/views/core.py`

**Title:** `Lint: E501 at superset/views/core.py:512`

**Labels:** `devin-fix`, `code-quality`

**Body:**

````markdown
**Lint violation:** `E501` (line too long) at `superset/views/core.py:512`.

> 104 columns; project limit is 100. Fix in-line.

<!-- devin-orchestrator
type: ruff
file: superset/views/core.py
line: 512
rule: E501
-->
````
