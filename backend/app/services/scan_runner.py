"""Runs Gitleaks and Trivy scans. Used only by the worker.

Same isolation as IaC runs: a throw-away Docker volume filled with ``docker cp`` (no host mounts, no
Docker socket for the scanner), capabilities dropped, memory/CPU/process limits. Images to scan are
exported with ``docker save`` by the worker and handed over as a file.
"""

import logging
import shutil
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select

from app.core import crypto
from app.core.config import get_settings
from app.models import Build, Repository, ScanRun
from app.services import scans
from app.services.iac_runner import IacRunner, _Names
from app.services.runner import CommandTimeout, Job, Redactor, StepFailed

logger = logging.getLogger(__name__)
REPORT = "atlas-report.json"


class ScanRunner(IacRunner):
    def run_scan(self, scan_id: uuid.UUID) -> None:
        with self.sessions() as db:
            scan = db.get(ScanRun, scan_id)
            if scan is None:
                return
            repo = db.scalar(select(Repository).where(Repository.project_id == scan.project_id))
            build = db.get(Build, scan.build_id) if scan.build_id else None
            try:
                token = crypto.decrypt(repo.token_encrypted) if repo and repo.token_encrypted else None
            except crypto.DecryptionFailed:
                self._finish(ScanRun, scan_id, "failed", "Stored credentials cannot be read (the encryption key changed).")
                return
            spec = {
                "kind": scan.kind,
                "ref": scan.ref,
                "expected_sha": None,
                "full_name": repo.full_name if repo else None,
                "image_tag": build.image_tag if build else None,
                "depth": get_settings().scan_history_depth if scan.kind == "secrets" else 1,
            }
            if scan.kind != "image" and repo is None:
                self._finish(ScanRun, scan_id, "failed", "The repository was removed.")
                return
            if scan.kind == "image" and not spec["image_tag"]:
                self._finish(ScanRun, scan_id, "failed", "The build or its image was removed.")
                return

        settings = get_settings()
        job = Job(self, ScanRun, scan_id, Redactor([token] if token else []))
        workspace = Path(tempfile.mkdtemp(prefix="scan-", dir=settings.worker_dir))
        names = _Names(scan_id)
        fields: dict = {}
        error = None
        try:
            if spec["kind"] == "image":
                findings = self._image(job, spec, names, workspace, settings)
            else:
                fields["commit_sha"] = self._checkout(job, spec, token, workspace, settings.scan_timeout_seconds)
                findings = self._code(job, spec, names, workspace, settings)
            summary, counts, ranked = scans.summarize(spec["kind"], findings)
            fields.update(summary=summary, counts=counts, findings=ranked)
            job.log(f"=== {summary}")
        except CommandTimeout:
            error = "A step took too long and was stopped."
        except StepFailed as failure:
            error = str(failure)
        except (ValueError, KeyError, TypeError) as failure:
            logger.warning("scan %s: unreadable report: %s", scan_id, failure)
            error = "The scanner's report could not be read. See the log."
        except Exception:  # noqa: BLE001 - never let one job kill the worker
            logger.exception("scan %s crashed", scan_id)
            error = "Unexpected error in the worker. See the worker log."
        finally:
            self._cleanup(job, names)
            shutil.rmtree(workspace, ignore_errors=True)
        if error:
            job.log(f"--- {error}")
        self._finish(ScanRun, scan_id, "failed" if error else "succeeded", error, job=job, **fields)

    # ------------------------------------------------------------------ code

    def _code(self, job: Job, spec: dict, names: _Names, workspace: Path, settings) -> list[dict]:
        secrets = spec["kind"] == "secrets"
        image = settings.gitleaks_image if secrets else settings.trivy_image
        job.log("=== workspace")
        self._volume_with(job, names, image, workspace / "src")
        if secrets:
            job.log("=== gitleaks (code and git history)")
            args = ["git", "--redact", "--no-banner", "--exit-code", "0", "--report-format", "json",
                    "--report-path", f"/work/{REPORT}", "/work"]
            code = self._tool(job, names, image, args, timeout=settings.scan_timeout_seconds)
            if code != 0:
                raise StepFailed(f"gitleaks failed (exit code {code}). Check the log.")
            return scans.parse_gitleaks(self._report(job, names, image, workspace))
        job.log("=== trivy (dependencies and configuration)")
        args = ["fs", "--scanners", "vuln,misconfig", "--skip-dirs", ".git", "--no-progress",
                "--skip-files", f"/work/{REPORT}", "--cache-dir", "/cache", "--format", "json", "--output", f"/work/{REPORT}",
                "--timeout", f"{settings.scan_timeout_seconds // 60}m", "/work"]
        return self._trivy(job, names, image, args, workspace, settings)

    # ------------------------------------------------------------------ image

    def _image(self, job: Job, spec: dict, names: _Names, workspace: Path, settings) -> list[dict]:
        tag = spec["image_tag"]
        image = settings.trivy_image
        job.log(f"=== image {tag}")
        code, size = job.capture(["docker", "image", "inspect", "--format", "{{.Size}}", tag])
        if code != 0:
            raise StepFailed("The image no longer exists on this computer. Build it again, then scan.")
        if size.strip().isdigit() and int(size.strip()) > settings.scan_max_image_bytes:
            raise StepFailed("The image is larger than the scan limit.")
        export = workspace / "src"
        export.mkdir(exist_ok=True)
        job.must(["docker", "save", "-o", str(export / "image.tar"), tag], "Exporting the image", timeout=600)
        job.log("=== workspace")
        self._volume_with(job, names, image, export)
        job.log("=== trivy (image)")
        args = ["image", "--input", "/work/image.tar", "--scanners", "vuln", "--no-progress",
                "--cache-dir", "/cache", "--format", "json", "--output", f"/work/{REPORT}",
                "--timeout", f"{settings.scan_timeout_seconds // 60}m"]
        return self._trivy(job, names, image, args, workspace, settings)

    # ------------------------------------------------------------------ shared

    def _trivy(self, job: Job, names: _Names, image: str, args: list[str], workspace: Path, settings) -> list[dict]:
        # The vulnerability database is kept between scans in one named volume.
        job.must(["docker", "volume", "create", settings.trivy_cache_volume], "Creating the scanner cache", timeout=60)
        code = self._tool(
            job, names, image, args, timeout=settings.scan_timeout_seconds,
            mounts=[f"{settings.trivy_cache_volume}:/cache"],
        )
        if code != 0:
            raise StepFailed(f"trivy failed (exit code {code}). Check the log.")
        return scans.parse_trivy(self._report(job, names, image, workspace))

    def _report(self, job: Job, names: _Names, image: str, workspace: Path) -> str:
        out = workspace / "out"
        out.mkdir(exist_ok=True)
        got = self._copy_out(job, names, image, {REPORT: out / REPORT})
        path = out / REPORT
        if REPORT not in got:
            raise StepFailed("The scanner did not produce a report.")
        if path.stat().st_size > scans.MAX_REPORT_BYTES:
            raise StepFailed("The scanner's report is larger than 20 MB.")
        return path.read_text(encoding="utf-8", errors="replace")
