from app.models import Finding, FindingType


def test_fingerprint_stable_for_same_cve():
    a = Finding(
        type=FindingType.cve,
        title="bump jinja2",
        package="jinja2",
        current_version="3.0.0",
        fixed_version="3.1.5",
        cve_id="CVE-2024-56326",
    )
    b = Finding(
        type=FindingType.cve,
        title="bump jinja2",  # same title
        package="jinja2",
        current_version="3.0.0",
        fixed_version="3.1.5",
        cve_id="CVE-2024-56326",
    )
    assert a.fingerprint() == b.fingerprint()


def test_fingerprint_changes_with_cve_id():
    a = Finding(type=FindingType.cve, title="x", package="p", cve_id="CVE-1")
    b = Finding(type=FindingType.cve, title="x", package="p", cve_id="CVE-2")
    assert a.fingerprint() != b.fingerprint()


def test_fingerprint_distinguishes_ruff_by_location():
    a = Finding(type=FindingType.ruff, title="E501", file_path="a.py", line=10)
    b = Finding(type=FindingType.ruff, title="E501", file_path="a.py", line=11)
    assert a.fingerprint() != b.fingerprint()
