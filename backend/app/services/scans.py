"""Security scans (Phase 9): Gitleaks for secrets in the code and its history, Trivy for known
vulnerabilities and misconfigurations in the code's dependencies and in built images.

Findings are reduced to a few fields and capped. Secret values are never kept: Gitleaks runs with
--redact, and only the rule, file, line and commit are stored.
"""

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Build, Project, Repository, ScanRun
from app.services.pipeline import validate_ref

KINDS = ("secrets", "dependencies", "image")
SEVERITIES = ("critical", "high", "medium", "low", "unknown")
MAX_FINDINGS = 500
MAX_REPORT_BYTES = 20_000_000
FAILING = ("critical", "high")


class NoRepository(Exception):
    pass


class NoImage(Exception):
    """There is no built image to scan."""


class Busy(Exception):
    pass


# ---- parsing ------------------------------------------------------------------------


def _severity(value: Any) -> str:
    text = str(value or "").lower()
    return text if text in SEVERITIES else "unknown"


def _text(value: Any, limit: int) -> str | None:
    return str(value)[:limit] if value not in (None, "") else None


def parse_gitleaks(raw: str) -> list[dict]:
    """Gitleaks' JSON report as findings. Only where a secret is, never what it is."""
    data = json.loads(raw) if raw.strip() else []
    if not isinstance(data, list):
        raise ValueError("unexpected Gitleaks report")
    return [
        {
            "kind": "secret",
            "severity": "high",
            "id": _text(item.get("RuleID"), 80),
            "title": _text(item.get("Description"), 200),
            "target": _text(item.get("File"), 300),
            "line": item.get("StartLine") if isinstance(item.get("StartLine"), int) else None,
            "commit": _text(item.get("Commit"), 12),
        }
        for item in data
        if isinstance(item, dict)
    ]


def parse_trivy(raw: str) -> list[dict]:
    """Trivy's JSON report as findings (vulnerabilities and misconfigurations)."""
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("unexpected Trivy report")
    findings: list[dict] = []
    for result in data.get("Results") or []:
        target = _text(result.get("Target"), 300)
        for vuln in result.get("Vulnerabilities") or []:
            findings.append({
                "kind": "vulnerability", "severity": _severity(vuln.get("Severity")),
                "id": _text(vuln.get("VulnerabilityID"), 80), "title": _text(vuln.get("Title"), 200),
                "target": target, "package": _text(vuln.get("PkgName"), 120),
                "installed": _text(vuln.get("InstalledVersion"), 80), "fixed": _text(vuln.get("FixedVersion"), 80),
            })
        for issue in result.get("Misconfigurations") or []:
            findings.append({
                "kind": "misconfiguration", "severity": _severity(issue.get("Severity")),
                "id": _text(issue.get("ID"), 80), "title": _text(issue.get("Title"), 200),
                "target": target, "package": None, "installed": None, "fixed": None,
                "resolution": _text(issue.get("Resolution"), 300),
            })
    return findings


def summarize(kind: str, findings: list[dict]) -> tuple[str, dict[str, int], list[dict]]:
    """(summary text, counts by severity, findings capped at MAX_FINDINGS, worst first)."""
    counts = {s: 0 for s in SEVERITIES}
    for finding in findings:
        counts[finding["severity"]] += 1
    order = {s: i for i, s in enumerate(SEVERITIES)}
    ranked = sorted(findings, key=lambda f: order[f["severity"]])
    total = len(findings)
    if total == 0:
        summary = "No secrets found." if kind == "secrets" else "No known vulnerabilities or misconfigurations found."
    elif kind == "secrets":
        summary = f"{total} possible secret(s) found."
    else:
        parts = [f"{counts[s]} {s}" for s in SEVERITIES if counts[s]]
        summary = f"{total} finding(s): " + ", ".join(parts)
    return summary, counts, ranked[:MAX_FINDINGS]


def passed(kind: str, counts: dict | None) -> bool | None:
    """The simple verdict shown in the UI. It is advice only: nothing is blocked automatically."""
    if counts is None:
        return None
    return not any(counts.get(s, 0) for s in (SEVERITIES if kind == "secrets" else FAILING))


# ---- queue --------------------------------------------------------------------------


def latest_image_build(db: Session, project_id: uuid.UUID) -> Build | None:
    return db.scalar(
        select(Build)
        .where(Build.project_id == project_id, Build.status == "succeeded", Build.image_tag.is_not(None))
        .order_by(Build.queued_at.desc())
        .limit(1)
    )


def enqueue(
    db: Session,
    project: Project,
    kind: str,
    ref: str | None,
    build_id: uuid.UUID | None,
    user_id: uuid.UUID,
) -> ScanRun:
    if kind not in KINDS:
        raise ValueError("Unknown scan type.")
    repo = db.scalar(select(Repository).where(Repository.project_id == project.id))
    if kind != "image" and repo is None:
        raise NoRepository
    scan = ScanRun(project_id=project.id, kind=kind, requested_by=user_id)
    if kind == "image":
        build = db.get(Build, build_id) if build_id else latest_image_build(db, project.id)
        if build is None or build.project_id != project.id or not build.image_tag:
            raise NoImage
        scan.build_id, scan.ref = build.id, build.image_tag[:250]
    else:
        scan.ref = validate_ref(ref) if ref else repo.default_branch
    db.add(scan)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise Busy from error
    return scan


def list_scans(db: Session, project_id: uuid.UUID, limit: int = 20) -> list[ScanRun]:
    return list(
        db.scalars(
            select(ScanRun).where(ScanRun.project_id == project_id).order_by(ScanRun.queued_at.desc()).limit(limit)
        )
    )


def get_scan(db: Session, project_id: uuid.UUID, scan_id: uuid.UUID) -> ScanRun | None:
    scan = db.get(ScanRun, scan_id)
    return scan if scan and scan.project_id == project_id else None
