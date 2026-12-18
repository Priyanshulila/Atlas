"""Runs Terraform plans/applies and Ansible check/runs. Used only by the worker.

Each run gets a throw-away Docker volume. The repository checkout (and, for Terraform, the saved
state and the approved plan) is copied into it with ``docker cp``; no host folder is mounted, and
the Docker socket is never given to the tool. The tool runs in a container with all capabilities
dropped, ``no-new-privileges`` and memory/CPU/process limits, and receives no ATLAS secrets.

Like every other worker job, all commands are argument lists sent through the one Executor, so
tests can check exactly what would run.
"""

import base64
import hashlib
import json
import logging
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select, update

from app.core import crypto
from app.core.config import get_settings
from app.models import IacRun, IacTarget, Repository
from app.services import cloud, iac, kube
from app.services.runner import (
    HARDENING,
    CommandTimeout,
    Job,
    Redactor,
    Runner,
    StepFailed,
    _git_auth_env,
    _inside,
)

logger = logging.getLogger(__name__)

IAC_LIMITS = ["--memory", "1g", "--cpus", "2", "--pids-limit", "512"]
_PLAN_COUNTS = re.compile(r"Plan: (\d+) to add, (\d+) to change, (\d+) to destroy")
_APPLY_COUNTS = re.compile(r"Apply complete! Resources: (\d+) added, (\d+) changed, (\d+) destroyed")
_RECAP = re.compile(r"ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)")
_COPY_IGNORE = shutil.ignore_patterns(".git", ".terraform", "terraform.tfstate", "terraform.tfstate.backup", "tfplan")


class IacRunner(Runner):
    def run_iac(self, run_id: uuid.UUID) -> None:
        with self.sessions() as db:
            run = db.get(IacRun, run_id)
            if run is None:
                return
            target = db.get(IacTarget, run.target_id)
            repo = db.scalar(select(Repository).where(Repository.project_id == run.project_id))
            if target is None or repo is None:
                self._finish(IacRun, run_id, "failed", "The repository or the target was removed.")
                return
            try:
                git_token = crypto.decrypt(repo.token_encrypted) if repo.token_encrypted else None
                state = iac.load_state(db, target.id) if target.tool == "terraform" else None
                plan_data = None
                if run.action == "apply" and target.tool == "terraform":
                    plan_run = db.get(IacRun, run.plan_run_id) if run.plan_run_id else None
                    if plan_run is None or not plan_run.plan_encrypted:
                        self._finish(IacRun, run_id, "failed", "The approved plan is no longer stored.")
                        return
                    plan_data = base64.b64decode(crypto.decrypt(plan_run.plan_encrypted))
                    expected_digest = plan_run.plan_digest
                else:
                    expected_digest = None
            except crypto.DecryptionFailed:
                self._finish(
                    IacRun, run_id, "failed",
                    "Stored credentials or state cannot be read (the encryption key changed).",
                )
                return
            spec = {
                "id": run.id,
                "action": run.action,
                "destroy": run.destroy,
                "ref": run.ref,
                "expected_sha": run.commit_sha,
                "full_name": repo.full_name,
                "tool": target.tool,
                "target_id": target.id,
                "directory": target.directory,
                "playbook": target.playbook,
                "inventory": target.inventory,
                "environment": target.environment,
                "plan_run_id": run.plan_run_id,
            }

        settings = get_settings()
        job = Job(self, IacRun, run_id, Redactor([git_token] if git_token else []))
        workspace = Path(tempfile.mkdtemp(prefix="iac-", dir=settings.worker_dir))
        names = _Names(run_id)
        fields: dict = {}
        error = None
        state_to_save: str | None = None
        try:
            sha = self._checkout(job, spec, git_token, workspace, settings.iac_timeout_seconds)
            fields["commit_sha"] = sha
            work = _inside(workspace / "src", spec["directory"])
            if not work.is_dir():
                raise StepFailed(f"The directory {spec['directory']} does not exist in the repository.")
            staged = workspace / "stage"
            shutil.copytree(work, staged, symlinks=True, ignore=_COPY_IGNORE)
            if spec["tool"] == "terraform":
                state_to_save = self._terraform(
                    job, spec, names, staged, workspace, state, plan_data, expected_digest,
                    settings, fields,
                )
            elif spec["tool"] == "kubernetes":
                self._kubernetes(job, spec, staged, settings, fields)
            else:
                self._ansible(job, spec, names, staged, work, settings, fields)
        except CommandTimeout:
            error = "A step took too long and was stopped."
        except _ApplyFailed as failure:
            error = str(failure)
            state_to_save = failure.state
        except StepFailed as failure:
            error = str(failure)
        except Exception:  # noqa: BLE001 - never let one job kill the worker
            logger.exception("iac run %s crashed", run_id)
            error = "Unexpected error in the worker. See the worker log."
        finally:
            self._cleanup(job, names)
            shutil.rmtree(workspace, ignore_errors=True)
        # State is saved even when the run failed: a half-finished apply may have created things.
        if state_to_save is not None:
            try:
                with self.sessions() as db:
                    iac.save_state(db, spec["target_id"], state_to_save)
            except Exception:  # noqa: BLE001
                logger.exception("could not store the state for run %s", run_id)
                error = error or "The apply finished but its state could not be stored. See the worker log."
        if error:
            job.log(f"--- {error}")
        self._finish(IacRun, run_id, "failed" if error else "succeeded", error, job=job, **fields)

    # ------------------------------------------------------------------ checkout

    def _checkout(self, job: Job, spec: dict, token: str | None, workspace: Path, timeout: float) -> str:
        job.log("=== checkout")
        src = workspace / "src"
        env = _git_auth_env(token)
        git = ["git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-C", str(src)]
        url = f"https://github.com/{spec['full_name']}.git"
        job.must(["git", "init", "-q", str(src)], "git init", timeout=60, env=env)
        job.must([*git, "remote", "add", "origin", url], "git remote", timeout=60, env=env)
        job.must([*git, "fetch", "--depth", str(spec.get("depth", 1)), "origin", spec["ref"]], "Fetching the code", timeout=timeout, env=env)
        job.must([*git, "checkout", "-q", "FETCH_HEAD"], "Checking out the code", timeout=120, env=env)
        code, out = job.capture([*git, "rev-parse", "HEAD"], env=env)
        sha = out.strip()
        if code != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            raise StepFailed("Could not read the commit that was checked out.")
        if spec["expected_sha"] and sha != spec["expected_sha"]:
            raise StepFailed("The code is not the commit that was planned. Run a new plan.")
        job.log(f"Commit {sha}")
        return sha

    # ------------------------------------------------------------------ docker helpers

    def _tool(self, job: Job, names: "_Names", image: str, args: list[str], *, entrypoint: str | None = None,
              workdir: str = "/work", env: dict[str, str] | None = None, timeout: float,
              seen: list[str] | None = None, network: str | None = None,
              mounts: list[str] | None = None) -> int:
        """Runs one step in a fresh hardened container on the run's volume. Returns the exit code."""
        argv = [
            "docker", "run", "--rm", "--name", names.step, "-v", f"{names.volume}:/work", "-w", workdir,
            *HARDENING, *IAC_LIMITS, "--label", "atlas.iac=true",
        ]
        if network:
            argv += ["--network", network]
        for mount in mounts or []:
            argv += ["-v", mount]
        for key, value in (env or {}).items():
            argv += ["-e", f"{key}={value}"]
        if entrypoint:
            argv += ["--entrypoint", entrypoint]
        argv += [image, *args]
        job.log("$ " + " ".join(argv))

        def on_line(line: str) -> None:
            job.log(line)
            if seen is not None and len(seen) < 5000:
                seen.append(line)

        return self.executor(
            argv, env=None, stdin=None, cwd=None, timeout=timeout, on_line=on_line, cancelled=job.cancelled
        )

    def _volume_with(self, job: Job, names: "_Names", image: str, source: Path) -> None:
        job.must(["docker", "volume", "create", names.volume], "Creating the workspace", timeout=60)
        job.must(
            ["docker", "create", "--name", names.loader, "-v", f"{names.volume}:/work", "--entrypoint", "true", image],
            "Preparing the workspace", timeout=120,
        )
        job.must(["docker", "cp", f"{source}/.", f"{names.loader}:/work"], "Copying the code in", timeout=300)
        job.run(["docker", "rm", "-f", names.loader], timeout=60)

    def _copy_out(self, job: Job, names: "_Names", image: str, files: dict[str, Path]) -> set[str]:
        """Copies files out of the volume. Returns the names that existed."""
        got: set[str] = set()
        code = job.run(
            ["docker", "create", "--name", names.saver, "-v", f"{names.volume}:/work", "--entrypoint", "true", image],
            timeout=120,
        )
        if code != 0:
            return got
        for name, destination in files.items():
            out: list[str] = []
            code = self.executor(
                ["docker", "cp", f"{names.saver}:/work/{name}", str(destination)],
                env=None, stdin=None, cwd=None, timeout=120, on_line=out.append, cancelled=lambda: False,
            )
            if code == 0:
                got.add(name)
        job.run(["docker", "rm", "-f", names.saver], timeout=60)
        return got

    def _cleanup(self, job: Job, names: "_Names") -> None:
        for name in (names.step, names.loader, names.saver):
            try:
                self.executor(["docker", "rm", "-f", name], env=None, stdin=None, cwd=None, timeout=60,
                              on_line=lambda _l: None, cancelled=lambda: False)
            except Exception:  # noqa: BLE001
                logger.warning("could not remove %s", name)
        try:
            self.executor(["docker", "volume", "rm", "-f", names.volume], env=None, stdin=None, cwd=None,
                          timeout=60, on_line=lambda _l: None, cancelled=lambda: False)
        except Exception:  # noqa: BLE001
            logger.warning("could not remove volume %s", names.volume)

    # ------------------------------------------------------------------ cloud emulators

    def _emulator(self, job: Job, spec: dict, settings) -> tuple[str | None, dict[str, str]]:
        """The network and (dummy) settings that point Terraform at a local emulator, if chosen."""
        environment = cloud.get(spec["environment"])
        if environment is None:
            return None, {}
        job.log(f"=== environment: {environment.label}")
        network = settings.cloud_network
        code, _ = job.capture(["docker", "network", "inspect", "--format", "{{.Name}}", network])
        code2, running = job.capture(
            ["docker", "ps", "--quiet", "--filter", f"label=atlas.cloud={environment.cloud}", "--filter", "status=running"]
        )
        if code != 0 or code2 != 0 or not running.strip():
            raise StepFailed(
                f"The {environment.label} emulator is not running. Start it with scripts/cloud (see docs/CLOUD.md)."
            )
        return network, dict(environment.env)

    # ------------------------------------------------------------------ terraform

    def _terraform(self, job, spec, names, staged: Path, workspace: Path, state, plan_data, expected_digest,
                   settings, fields) -> str | None:
        image, timeout = settings.terraform_image, settings.iac_timeout_seconds
        env = {"TF_IN_AUTOMATION": "1", "TF_INPUT": "0", "CHECKPOINT_DISABLE": "1", "TF_IN_CONTAINER": "1"}
        network, emulator_env = self._emulator(job, spec, settings)
        env |= emulator_env
        if state is not None:
            (staged / "terraform.tfstate").write_text(state)
        applying = spec["action"] == "apply"
        if applying:
            assert plan_data is not None
            if hashlib.sha256(plan_data).hexdigest() != expected_digest:
                raise StepFailed("The stored plan does not match the approved one. Run a new plan.")
            (staged / "tfplan").write_bytes(plan_data)

        job.log("=== workspace")
        self._volume_with(job, names, image, staged)
        job.log("=== init")
        code = self._tool(job, names, image, ["init", "-input=false", "-no-color"], env=env, timeout=timeout, network=network)
        if code != 0:
            raise StepFailed(f"terraform init failed (exit code {code})")

        if not applying:
            job.log("=== plan")
            seen: list[str] = []
            args = ["plan", "-input=false", "-no-color", "-detailed-exitcode", "-out=tfplan"]
            if spec["destroy"]:
                args.append("-destroy")
            code = self._tool(job, names, image, args, env=env, timeout=timeout, seen=seen, network=network)
            if code not in (0, 2):
                raise StepFailed(f"terraform plan failed (exit code {code})")
            fields["has_changes"] = code == 2
            if code == 0:
                fields["summary"] = "No changes. Infrastructure matches the configuration."
                return None
            out_dir = workspace / "out"
            out_dir.mkdir()
            got = self._copy_out(job, names, image, {"tfplan": out_dir / "tfplan"})
            plan_file = out_dir / "tfplan"
            if "tfplan" not in got or plan_file.stat().st_size > iac.MAX_PLAN_BYTES:
                raise StepFailed("The plan file could not be saved (missing or larger than 8 MB).")
            data = plan_file.read_bytes()
            fields["plan_digest"] = hashlib.sha256(data).hexdigest()
            fields["plan_encrypted"] = crypto.encrypt(base64.b64encode(data).decode())
            counts = next((m for line in reversed(seen) if (m := _PLAN_COUNTS.search(line))), None)
            fields["summary"] = (
                f"{counts.group(1)} to add, {counts.group(2)} to change, {counts.group(3)} to destroy"
                if counts else "Changes planned"
            )
            return None

        job.log("=== apply")
        seen = []
        try:
            code = self._tool(job, names, image, ["apply", "-input=false", "-no-color", "tfplan"], env=env,
                              timeout=timeout, seen=seen, network=network)
        except CommandTimeout:
            # The container is stopped by the cleanup below; still rescue whatever state exists.
            job.run(["docker", "rm", "-f", names.step], timeout=60)
            code = -1
            job.log("The apply took too long and was stopped.")
        # Whatever happened, take the state back out before the volume is deleted.
        out_dir = workspace / "out"
        out_dir.mkdir()
        got = self._copy_out(job, names, image, {"terraform.tfstate": out_dir / "terraform.tfstate"})
        new_state = None
        state_file = out_dir / "terraform.tfstate"
        if "terraform.tfstate" in got and state_file.stat().st_size <= iac.MAX_STATE_BYTES:
            text = state_file.read_text()
            try:
                json.loads(text)
                new_state = text
            except ValueError:
                job.log("The state file could not be read back; keeping the previous state.")
        if code == 0 and new_state is None:
            # Without the new state ATLAS would forget what it created, so this is an error.
            raise StepFailed(
                "The apply finished but its state could not be read back, so ATLAS kept the previous "
                "state. Resources may exist that ATLAS does not know about. Only Terraform's default "
                "local backend is supported."
            )
        counts = next((m for line in reversed(seen) if (m := _APPLY_COUNTS.search(line))), None)
        if counts:
            fields["summary"] = f"{counts.group(1)} added, {counts.group(2)} changed, {counts.group(3)} destroyed"
        if code != 0:
            fields["summary"] = fields.get("summary") or "Apply failed. Some changes may have been made."
            raise _ApplyFailed(
                f"terraform apply failed (exit code {code}). Check the log: some changes may have been made.",
                new_state,
            )
        return new_state

    # ------------------------------------------------------------------ ansible

    def _ansible(self, job, spec, names, staged: Path, work: Path, settings, fields) -> None:
        image, timeout = settings.ansible_image, settings.iac_timeout_seconds
        playbook = _inside(work, spec["playbook"])
        if not playbook.is_file():
            raise StepFailed(f"The playbook {spec['playbook']} does not exist.")
        inventory_args: list[str] = []
        if spec["inventory"]:
            if not _inside(work, spec["inventory"]).exists():
                raise StepFailed(f"The inventory {spec['inventory']} does not exist.")
            inventory_args = ["-i", spec["inventory"]]
        checking = spec["action"] == "plan"

        job.log("=== workspace")
        self._volume_with(job, names, image, staged)
        job.log("=== check" if checking else "=== run")
        # Install ansible-core inside the throw-away container (it has network access), then run.
        script = 'pip install --quiet --no-cache-dir --user "$0" && exec "$HOME/.local/bin/ansible-playbook" "$@"'
        args = ["-c", script, settings.ansible_core_requirement, spec["playbook"], *inventory_args]
        if checking:
            args += ["--check", "--diff"]
        env = {
            "HOME": "/tmp", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_ROOT_USER_ACTION": "ignore",
            "ANSIBLE_NOCOLOR": "1", "ANSIBLE_FORCE_COLOR": "0", "ANSIBLE_RETRY_FILES_ENABLED": "0",
        }
        seen: list[str] = []
        # Only the target's directory is copied in, so it is the root (/work) inside the container.
        code = self._tool(job, names, image, args, entrypoint="sh", env=env, timeout=timeout, seen=seen)
        changed = failed = 0
        for line in seen:
            if m := _RECAP.search(line):
                changed += int(m.group(2))
                failed += int(m.group(3)) + int(m.group(4))
        if code != 0 or failed:
            raise StepFailed(f"ansible-playbook failed (exit code {code}). Check the log.")
        if not any(_RECAP.search(line) for line in seen):
            raise StepFailed("ansible-playbook did not report a result. Check the log.")
        fields["has_changes"] = changed > 0 if checking else None
        fields["summary"] = (
            f"{changed} task(s) would change" if checking else f"{changed} task(s) changed"
        )
        if checking:
            fields["plan_digest"] = iac.ansible_digest(
                fields["commit_sha"], spec["directory"], spec["playbook"], spec["inventory"]
            )


    # ------------------------------------------------------------------ kubernetes

    def _cluster(self, job: Job) -> str:
        """The name of the running K3s container, or a clear failure."""
        code, out = job.capture(
            ["docker", "ps", "--filter", f"label={kube.LABEL}", "--filter", "status=running", "--format", "{{.Names}}"]
        )
        names = [line.strip() for line in out.splitlines() if line.strip()]
        if code != 0 or not names:
            raise StepFailed(
                "The Kubernetes cluster is not running. Start it with scripts/k8s (see docs/KUBERNETES.md)."
            )
        if job.capture(["docker", "exec", names[0], "kubectl", "get", "--raw=/readyz"])[0] != 0:
            raise StepFailed("The Kubernetes cluster is still starting. Try again in a minute.")
        return names[0]

    def _kubectl(self, job: Job, container: str, args: list[str], timeout: float, seen: list[str]) -> int:
        argv = ["docker", "exec", container, "kubectl", *args]
        job.log("$ " + " ".join(argv))

        def on_line(line: str) -> None:
            job.log(line)
            if len(seen) < 5000:
                seen.append(line)

        return self.executor(
            argv, env=None, stdin=None, cwd=None, timeout=timeout, on_line=on_line, cancelled=job.cancelled
        )

    def _kubernetes(self, job: Job, spec: dict, staged: Path, settings, fields) -> None:
        """Plan = `kubectl diff` (or a server-side dry-run delete). Apply = `kubectl apply` / `delete`.

        kubectl runs inside the K3s container, which is the only thing it can reach. The manifests are
        copied in with `docker cp` and removed afterwards.
        """
        timeout = settings.iac_timeout_seconds
        container = self._cluster(job)
        remote = f"/tmp/atlas-{spec['id'].hex[:12]}"
        planning, destroying = spec["action"] == "plan", spec["destroy"]
        job.log("=== workspace")
        try:
            job.must(["docker", "cp", f"{staged}/.", f"{container}:{remote}"], "Copying the manifests in", timeout=300)
            seen: list[str] = []
            if planning:
                self._kubernetes_plan(job, container, remote, destroying, timeout, seen, fields)
                fields["plan_digest"] = iac.ansible_digest(
                    fields["commit_sha"], spec["directory"], f"kubernetes:destroy={destroying}", None
                )
                return
            job.log("=== delete" if destroying else "=== apply")
            verb = ["delete", "--ignore-not-found"] if destroying else ["apply"]
            code = self._kubectl(job, container, [*verb, "-R", "-f", remote], timeout, seen)
            fields["summary"] = f"{kube.count_changes(seen)} resource(s) {'deleted' if destroying else 'changed'}"
            if code != 0:
                raise StepFailed(
                    f"kubectl failed (exit code {code}). Check the log: some changes may have been made."
                )
        finally:
            job.run(["docker", "exec", container, "rm", "-rf", remote], timeout=60)

    def _kubernetes_plan(self, job, container, remote, destroying, timeout, seen, fields) -> None:
        if destroying:
            job.log("=== plan (delete, dry run on the server)")
            code = self._kubectl(
                job, container, ["delete", "--dry-run=server", "--ignore-not-found", "-R", "-f", remote], timeout, seen
            )
            if code != 0:
                raise StepFailed(f"kubectl delete --dry-run failed (exit code {code})")
            count = kube.count_changes(seen)
            fields["has_changes"] = count > 0
            fields["summary"] = f"{count} resource(s) would be deleted" if count else "Nothing to delete."
            return
        job.log("=== plan (kubectl diff)")
        code = self._kubectl(job, container, ["diff", "-R", "-f", remote], timeout, seen)
        if code == 0:
            fields["has_changes"] = False
            fields["summary"] = "No changes. The cluster matches the manifests."
        elif code == 1:
            fields["has_changes"] = True
            fields["summary"] = f"{kube.count_diffed(seen)} resource(s) would change"
        elif code == 2 and kube.missing_namespace(seen):
            # A diff cannot be computed for objects whose namespace does not exist yet.
            job.log("=== the namespace does not exist yet, so listing what would be created")
            names: list[str] = []
            if self._kubectl(job, container, ["apply", "--dry-run=client", "-R", "-f", remote, "-o", "name"],
                             timeout, names) != 0:
                raise StepFailed("The manifests are not valid. Check the log.")
            fields["has_changes"] = True
            fields["summary"] = (
                f"{kube.count_listed(names)} resource(s) would be created "
                "(their namespace does not exist yet, so there is no detailed diff)"
            )
        else:
            raise StepFailed(f"kubectl diff failed (exit code {code}). Check the log.")

    def collect_cluster(self) -> dict | None:
        """What is running in the local cluster, or None if there is no running cluster."""
        names: list[str] = []
        code = self.executor(
            ["docker", "ps", "--filter", f"label={kube.LABEL}", "--filter", "status=running", "--format", "{{.Names}}"],
            env=None, stdin=None, cwd=None, timeout=30, on_line=names.append, cancelled=lambda: False,
        )
        names = [n.strip() for n in names if n.strip()]
        if code != 0 or not names:
            return None
        out: list[str] = []
        code = self.executor(
            ["docker", "exec", names[0], "kubectl", "get", "nodes,deployments,pods", "-A", "-o", "json"],
            env=None, stdin=None, cwd=None, timeout=30, on_line=out.append, cancelled=lambda: False,
        )
        return kube.reduce_cluster("\n".join(out)) if code == 0 else None


class _ApplyFailed(StepFailed):
    def __init__(self, message: str, state: str | None):
        super().__init__(message)
        self.state = state


class _Names:
    def __init__(self, run_id: uuid.UUID):
        short = run_id.hex[:12]
        self.volume = f"atlas-iac-{short}"
        self.step = f"atlas-iac-{short}-step"
        self.loader = f"atlas-iac-{short}-load"
        self.saver = f"atlas-iac-{short}-save"
