import json

import pytest

from app.services import scans

SECRET = "AKIAIOSFODNN7EXAMPLE"


def test_gitleaks_findings_never_keep_the_secret_or_the_author():
    report = json.dumps([{
        "RuleID": "aws-access-token", "Description": "AWS key", "File": "config/app.py", "StartLine": 12,
        "Commit": "0123456789abcdef0123", "Secret": SECRET, "Match": f"key = {SECRET}",
        "Author": "Someone", "Email": "someone@example.com", "Fingerprint": "x",
    }])
    (finding,) = scans.parse_gitleaks(report)
    assert finding == {
        "kind": "secret", "severity": "high", "id": "aws-access-token", "title": "AWS key",
        "target": "config/app.py", "line": 12, "commit": "0123456789ab",
    }
    assert SECRET not in json.dumps(finding) and "example.com" not in json.dumps(finding)


def test_gitleaks_empty_and_malformed_reports():
    assert scans.parse_gitleaks("") == [] and scans.parse_gitleaks("[]") == []
    for bad in ("{}", "nope", '"x"'):
        with pytest.raises(ValueError):
            scans.parse_gitleaks(bad)


TRIVY = {
    "Results": [
        {"Target": "requirements.txt", "Vulnerabilities": [
            {"VulnerabilityID": "CVE-1", "PkgName": "flask", "InstalledVersion": "0.12", "FixedVersion": "2.2.5",
             "Severity": "HIGH", "Title": "Session cookie issue"},
            {"VulnerabilityID": "CVE-2", "PkgName": "jinja2", "InstalledVersion": "2.0", "Severity": "WEIRD"},
        ]},
        {"Target": "Dockerfile", "Misconfigurations": [
            {"ID": "DS002", "Title": "Image user should not be root", "Severity": "CRITICAL", "Resolution": "Add USER"},
        ]},
        {"Target": "empty"},
    ]
}


def test_trivy_findings():
    found = scans.parse_trivy(json.dumps(TRIVY))
    assert [(f["kind"], f["id"], f["severity"]) for f in found] == [
        ("vulnerability", "CVE-1", "high"), ("vulnerability", "CVE-2", "unknown"), ("misconfiguration", "DS002", "critical"),
    ]
    assert found[0]["package"] == "flask" and found[0]["fixed"] == "2.2.5" and found[1]["fixed"] is None
    assert scans.parse_trivy("") == [] and scans.parse_trivy("{}") == []
    with pytest.raises(ValueError):
        scans.parse_trivy("[]")


def test_summary_counts_and_orders_worst_first():
    summary, counts, ranked = scans.summarize("dependencies", scans.parse_trivy(json.dumps(TRIVY)))
    assert counts == {"critical": 1, "high": 1, "medium": 0, "low": 0, "unknown": 1}
    assert [f["severity"] for f in ranked] == ["critical", "high", "unknown"]
    assert summary == "3 finding(s): 1 critical, 1 high, 1 unknown"
    assert scans.summarize("secrets", [])[0] == "No secrets found."
    assert scans.summarize("image", [])[0].startswith("No known vulnerabilities")


def test_findings_are_capped():
    many = [{"severity": "low", "kind": "vulnerability"}] * (scans.MAX_FINDINGS + 50)
    _, counts, ranked = scans.summarize("image", many)
    assert len(ranked) == scans.MAX_FINDINGS and counts["low"] == scans.MAX_FINDINGS + 50


def test_the_verdict():
    low = {"critical": 0, "high": 0, "medium": 4, "low": 2, "unknown": 1}
    assert scans.passed("dependencies", low) is True
    assert scans.passed("image", {**low, "high": 1}) is False
    assert scans.passed("secrets", {**low, "high": 0}) is False  # any secret fails, whatever its rank
    assert scans.passed("secrets", {s: 0 for s in scans.SEVERITIES}) is True
    assert scans.passed("secrets", None) is None
