"""Runs builds and deployments with the Docker CLI. Used only by the worker process.

Everything that touches Docker or git goes through one ``Executor`` function, so tests can
replace it and check exactly which commands would run. Commands are always argument lists, never
shell strings, and child processes get a small allow-list of environment variables, so the
ATLAS secrets (database password, JWT secret, encryption key) never reach a build or a test.
"""

import base64
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.models import Build, ContainerCommand, Deployment, Repository
from app.services import containers, pipeline

logger = logging.getLogger(__name__)

MAX_LOG_CHARS = 300_000
FLUSH_SECONDS = 1.0
# Limits for containers started from user images (tests and deployed apps).
TEST_LIMITS = ["--memory", "1g", "--cpus", "2", "--pids-limit", "512"]
APP_LIMITS = ["--memory", "512m", "--cpus", "1", "--pids-limit", "256"]
HARDENING = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
_CHILD_ENV = ("PATH", "LANG", "DOCKER_HOST", "TZ")


class CommandTimeout(Exception):
    pass


class CommandCancelled(Exception):
    pass


class StepFailed(Exception):
    """A pipeline step failed. The message is safe to show to users."""


class Executor(Protocol):
    def __call__(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None,
        stdin: str | None,
        cwd: str | None,
        timeout: float,
        on_line: Callable[[str], None],
        cancelled: Callable[[], bool],
    ) -> int: ...


_IDLE = object()


def subprocess_executor(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
    cwd: str | None = None,
    timeout: float,
    on_line: Callable[[str], None],
    cancelled: Callable[[], bool],
) -> int:
    child_env = {key: os.environ[key] for key in _CHILD_ENV if key in os.environ}
    child_env.update(env or {})
    proc = subprocess.Popen(  # noqa: S603 - argument list, no shell
        argv,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=cwd,
        env=child_env,
    )
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        assert proc.stdout is not None
        for raw in iter(lambda: proc.stdout.readline(4096), b""):
            lines.put(raw)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    if stdin is not None:
        assert proc.stdin is not None
        try:
            proc.stdin.write(stdin.encode())
            proc.stdin.close()
        except BrokenPipeError:
            pass

    def stop() -> None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    deadline = time.monotonic() + timeout
    while True:
        try:
            item = lines.get(timeout=0.5)
        except queue.Empty:
            item = _IDLE
        if item is None:
            break
        if item is not _IDLE:
            on_line(item.decode(errors="replace").rstrip("\r\n"))
        if time.monotonic() > deadline:
            stop()
            raise CommandTimeout
        if cancelled():
            stop()
            raise CommandCancelled
    return proc.wait()


class Redactor:
    """Removes secret values (and their base64 forms) from anything that is logged."""

    def __init__(self, secrets: list[str]):
        values: set[str] = set()
        for secret in secrets:
            if len(secret) >= 4:
                values.add(secret)
                values.add(base64.b64encode(f"x-access-token:{secret}".encode()).decode())
        self._values = sorted(values, key=len, reverse=True)

    def __call__(self, line: str) -> str:
        for value in self._values:
            line = line.replace(value, "***")
        return line


class Job:
    """One build or deployment in progress: batches log lines into the database."""

    def __init__(
        self,
        runner: "Runner",
        model: type[Build] | type[Deployment] | type[ContainerCommand],
        job_id: uuid.UUID,
        redact: Redactor,
    ):
        self.runner = runner
        self.model = model
        self.id = job_id
        self.redact = redact
        self._buffer: list[str] = []
        self._size = 0
        self._truncated = False
        self._last_flush = time.monotonic()
        self._last_cancel_check = 0.0
        self._cancel = False

    # -- log --
    def log(self, line: str) -> None:
        line = self.redact(line)
        if self._size >= MAX_LOG_CHARS:
            if not self._truncated:
                self._truncated = True
                self._buffer.append("[log truncated]")
            return
        self._size += len(line) + 1
        self._buffer.append(line)
        if time.monotonic() - self._last_flush >= FLUSH_SECONDS:
            self.flush()

    def flush(self) -> None:
        if not self._buffer:
            return
        chunk = "\n".join(self._buffer) + "\n"
        self._buffer = []
        self._last_flush = time.monotonic()
        with self.runner.sessions() as db:
            db.execute(
                text(f"UPDATE {self.model.__tablename__} SET log = log || :chunk WHERE id = :id"),
                {"chunk": chunk, "id": self.id},
            )
            db.commit()

    # -- cancellation (builds only) --
    def cancelled(self) -> bool:
        if self.model is not Build or self._cancel:
            return self._cancel
        now = time.monotonic()
        if now - self._last_cancel_check >= 1.0:
            self._last_cancel_check = now
            with self.runner.sessions() as db:
                self._cancel = bool(
                    db.scalar(select(Build.cancel_requested).where(Build.id == self.id))
                )
        return self._cancel

    # -- commands --
    def run(
        self,
        argv: list[str],
        *,
        timeout: float,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        cwd: str | None = None,
    ) -> int:
        self.log("$ " + " ".join(argv))
        code = self.runner.executor(
            argv,
            env=env,
            stdin=stdin,
            cwd=cwd,
            timeout=timeout,
            on_line=self.log,
            cancelled=self.cancelled,
        )
        return code

    def must(self, argv: list[str], what: str, **kwargs) -> None:
        code = self.run(argv, **kwargs)
        if code != 0:
            raise StepFailed(f"{what} failed (exit code {code})")

    def capture(self, argv: list[str], *, timeout: float = 60, env: dict[str, str] | None = None) -> tuple[int, str]:
        """Runs a command and returns its output without writing it to the log."""
        out: list[str] = []
        code = self.runner.executor(
            argv,
            env=env,
            stdin=None,
            cwd=None,
            timeout=timeout,
            on_line=out.append,
            cancelled=self.cancelled,
        )
        return code, "\n".join(out)


def _git_auth_env(token: str | None) -> dict[str, str]:
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
    if token:
        # In the environment rather than on the command line, so it is not in the process list.
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        }
    return env


def _inside(base: Path, relative: str) -> Path:
    """Resolves a path from the repository and refuses anything that escapes it (such as a symlink)."""
    resolved = (base / relative).resolve()
    if resolved != base.resolve() and base.resolve() not in resolved.parents:
        raise StepFailed("A path points outside the repository.")
    return resolved


class Runner:
    def __init__(
        self,
        sessions: Callable[[], AbstractContextManager[Session]],
        executor: Executor = subprocess_executor,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.sessions = sessions
        self.executor = executor
        self.sleep = sleep

    # ------------------------------------------------------------------ builds

    def run_build(self, build_id: uuid.UUID) -> None:
        with self.sessions() as db:
            build = db.get(Build, build_id)
            settings = pipeline.get_pipeline_settings(db, build.project_id) if build else None
            repo = (
                db.scalar(select(Repository).where(Repository.project_id == build.project_id))
                if build
                else None
            )
            if build is None:
                return
            if settings is None or repo is None:
                self._finish(Build, build_id, "failed", "The repository or pipeline settings were removed.")
                return
            try:
                git_token = crypto.decrypt(repo.token_encrypted) if repo.token_encrypted else None
                registry_token = pipeline.registry_token(settings)
            except (crypto.DecryptionFailed, pipeline.CredentialsUnreadable):
                self._finish(
                    Build,
                    build_id,
                    "failed",
                    "Stored credentials cannot be read (the encryption key changed). Enter them again.",
                )
                return
            plan = {
                "project_id": build.project_id,
                "ref": build.ref,
                "full_name": repo.full_name,
                "image_repo": settings.image_repo,
                "dockerfile": settings.dockerfile,
                "context_dir": settings.context_dir,
                "test_command": settings.test_command,
                "username": settings.registry_username,
            }

        job = Job(self, Build, build_id, Redactor([t for t in (git_token, registry_token) if t]))
        limits = get_settings()
        workspace = Path(tempfile.mkdtemp(prefix="build-", dir=limits.worker_dir))
        status, error = "failed", None
        try:
            sha = self._clone(job, plan, git_token, workspace, limits.build_timeout_seconds)
            tag = self._build_image(job, plan, build_id, sha, workspace, limits.build_timeout_seconds)
            tests_ran = self._test_image(job, plan, build_id, tag, limits.test_timeout_seconds)
            digest = None
            if pipeline.pushes_to_registry(plan["image_repo"]):
                digest = self._push_image(job, plan, tag, registry_token, workspace, limits.push_timeout_seconds)
            status = "succeeded"
            self._finish(Build, build_id, status, None, image_tag=tag, image_digest=digest,
                         tests_ran=tests_ran, pushed=digest is not None, job=job)
            return
        except CommandCancelled:
            status, error = "cancelled", "Cancelled"
        except CommandTimeout:
            error = "A step took too long and was stopped."
        except StepFailed as failure:
            error = str(failure)
        except Exception:  # noqa: BLE001 - never let one job kill the worker
            logger.exception("build %s crashed", build_id)
            error = "Unexpected error in the worker. See the worker log."
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
        job.log(f"--- {error}")
        self._finish(Build, build_id, status, error, job=job)

    def _stage(self, job: Job, name: str) -> None:
        job.log(f"=== {name}")
        with self.sessions() as db:
            db.execute(update(Build).where(Build.id == job.id).values(stage=name))
            db.commit()

    def _clone(self, job: Job, plan: dict, token: str | None, workspace: Path, timeout: float) -> str:
        self._stage(job, "clone")
        src = workspace / "src"
        url = f"https://github.com/{plan['full_name']}.git"
        env = _git_auth_env(token)
        git = ["git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-C", str(src)]
        job.must(["git", "init", "-q", str(src)], "git init", timeout=60, env=env)
        job.must([*git, "remote", "add", "origin", url], "git remote", timeout=60, env=env)
        job.must([*git, "fetch", "--depth", "1", "origin", plan["ref"]], "Fetching the code", timeout=timeout, env=env)
        job.must([*git, "checkout", "-q", "FETCH_HEAD"], "Checking out the code", timeout=120, env=env)
        code, out = job.capture([*git, "rev-parse", "HEAD"], env=env)
        sha = out.strip()
        if code != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            raise StepFailed("Could not read the commit that was checked out.")
        job.log(f"Building commit {sha}")
        with self.sessions() as db:
            db.execute(update(Build).where(Build.id == job.id).values(commit_sha=sha))
            db.commit()
        return sha

    def _build_image(
        self, job: Job, plan: dict, build_id: uuid.UUID, sha: str, workspace: Path, timeout: float
    ) -> str:
        self._stage(job, "build")
        src = workspace / "src"
        dockerfile = _inside(src, plan["dockerfile"])
        context = _inside(src, plan["context_dir"])
        if not dockerfile.is_file():
            raise StepFailed(f"No Dockerfile at {plan['dockerfile']}.")
        if not context.is_dir():
            raise StepFailed(f"Build context {plan['context_dir']} is not a folder.")
        tag = f"{plan['image_repo']}:{sha[:12]}"
        job.must(
            [
                "docker", "build",
                "--tag", tag,
                "--file", str(dockerfile),
                "--label", f"atlas.project={plan['project_id']}",
                "--label", f"atlas.build={build_id}",
                "--label", f"org.opencontainers.image.revision={sha}",
                str(context),
            ],
            "The image build",
            timeout=timeout,
        )
        return tag

    def _test_image(self, job: Job, plan: dict, build_id: uuid.UUID, tag: str, timeout: float) -> bool:
        command = plan["test_command"]
        if not command:
            job.log("=== test (skipped: no test command is set)")
            return False
        self._stage(job, "test")
        name = f"atlas-test-{build_id.hex[:12]}"
        try:
            # No network, no privileges, limited memory: the tests run code from the repository.
            job.must(
                [
                    "docker", "run", "--rm", "--name", name, "--network", "none",
                    *HARDENING, *TEST_LIMITS,
                    "--entrypoint", "sh", tag, "-c", command,
                ],
                "The tests",
                timeout=timeout,
            )
        finally:
            # After a timeout or cancel only the CLI is stopped, so remove the container itself.
            self.executor(
                ["docker", "rm", "-f", name], env=None, stdin=None, cwd=None, timeout=30,
                on_line=lambda _line: None, cancelled=lambda: False,
            )
        return True

    def _push_image(
        self, job: Job, plan: dict, tag: str, token: str | None, workspace: Path, timeout: float
    ) -> str:
        self._stage(job, "push")
        if not token:
            raise StepFailed("No registry token is set, so the image cannot be pushed to ghcr.io.")
        docker_config = workspace / "docker-config"
        docker_config.mkdir()
        env = {"DOCKER_CONFIG": str(docker_config)}
        # The token goes in on stdin, never on the command line.
        job.must(
            ["docker", "login", "ghcr.io", "--username", plan["username"], "--password-stdin"],
            "Logging in to ghcr.io",
            timeout=60,
            env=env,
            stdin=token,
        )
        job.must(["docker", "push", tag], "Pushing the image", timeout=timeout, env=env)
        code, out = job.capture(["docker", "inspect", "--format", "{{json .RepoDigests}}", tag])
        try:
            digests = json.loads(out) if code == 0 else []
        except ValueError:
            digests = []
        prefix = plan["image_repo"] + "@"
        digest = next((d for d in digests if d.startswith(prefix)), None)
        if digest is None:
            raise StepFailed("The image was pushed but its digest could not be read.")
        job.log(f"Pushed {digest}")
        return digest

    # ------------------------------------------------------------- deployments

    def run_deployment(self, deployment_id: uuid.UUID) -> None:
        with self.sessions() as db:
            deployment = db.get(Deployment, deployment_id)
            if deployment is None:
                return
            settings = pipeline.get_pipeline_settings(db, deployment.project_id)
            if settings is None:
                self._finish(Deployment, deployment_id, "failed", "Pipeline settings were removed.")
                return
            try:
                registry_token = pipeline.registry_token(settings)
            except pipeline.CredentialsUnreadable:
                self._finish(
                    Deployment, deployment_id, "failed",
                    "The stored registry token cannot be read (the encryption key changed).",
                )
                return
            plan = {
                "project_id": deployment.project_id,
                "image": deployment.build.image_digest or deployment.build.image_tag,
                "pushed": deployment.build.pushed,
                "username": settings.registry_username,
                "container_port": settings.container_port,
                "host_port": settings.host_port,
            }

        job = Job(self, Deployment, deployment_id, Redactor([registry_token] if registry_token else []))
        error = None
        try:
            self._deploy(job, plan, deployment_id, registry_token)
        except StepFailed as failure:
            error = str(failure)
        except CommandTimeout:
            error = "A step took too long and was stopped."
        except Exception:  # noqa: BLE001
            logger.exception("deployment %s crashed", deployment_id)
            error = "Unexpected error in the worker. See the worker log."
        if error:
            job.log(f"--- {error}")
            self._finish(Deployment, deployment_id, "failed", error, job=job)
        else:
            self._finish(Deployment, deployment_id, "succeeded", None, job=job)
            with self.sessions() as db:
                db.execute(
                    update(Deployment)
                    .where(
                        Deployment.project_id == plan["project_id"],
                        Deployment.id != deployment_id,
                        Deployment.status == "succeeded",
                        Deployment.superseded_at.is_(None),
                    )
                    .values(superseded_at=datetime.now(UTC))
                )
                db.commit()

    def _exists(self, job: Job, name: str) -> bool:
        return job.capture(["docker", "inspect", "--format", "{{.Id}}", name])[0] == 0

    def _deploy(self, job: Job, plan: dict, deployment_id: uuid.UUID, registry_token: str | None) -> None:
        image = plan["image"]
        if not image:
            raise StepFailed("The build has no image.")
        name = pipeline.container_name(plan["project_id"])
        previous = f"{name}-previous"

        job.log(f"=== deploy {image}")
        if job.capture(["docker", "image", "inspect", "--format", "{{.Id}}", image])[0] != 0:
            if not plan["pushed"]:
                raise StepFailed(
                    "This image is no longer on this computer and was never pushed to a registry. "
                    "Build it again."
                )
            self._pull(job, image, plan, registry_token)

        # An earlier deployment may have been interrupted half way: put things back in order.
        if self._exists(job, previous):
            if self._exists(job, name):
                job.must(["docker", "rm", "-f", previous], "Removing a leftover container", timeout=60)
            else:
                job.must(["docker", "rename", previous, name], "Recovering the previous container", timeout=60)
        had_previous = self._exists(job, name)
        if had_previous:
            job.must(["docker", "rename", name, previous], "Renaming the running container", timeout=60)
            job.must(["docker", "stop", "--time", "10", previous], "Stopping the running container", timeout=60)

        run = [
            "docker", "run", "--detach", "--name", name,
            "--label", "atlas.managed=true",
            "--label", f"atlas.project={plan['project_id']}",
            "--label", f"atlas.deployment={deployment_id}",
            "--restart", "unless-stopped",
            *HARDENING, *APP_LIMITS,
        ]
        if plan["host_port"]:
            run += ["--publish", f"127.0.0.1:{plan['host_port']}:{plan['container_port']}"]
        run.append(image)

        try:
            job.must(run, "Starting the container", timeout=120)
            self._wait_healthy(job, name)
        except (StepFailed, CommandTimeout) as failure:
            job.run(["docker", "logs", "--tail", "40", name], timeout=30)
            self.executor(
                ["docker", "rm", "-f", name], env=None, stdin=None, cwd=None, timeout=60,
                on_line=lambda _line: None, cancelled=lambda: False,
            )
            message = str(failure) if isinstance(failure, StepFailed) else "Starting took too long."
            if had_previous:
                restored = (
                    job.run(["docker", "rename", previous, name], timeout=60) == 0
                    and job.run(["docker", "start", name], timeout=60) == 0
                )
                if restored:
                    raise StepFailed(f"{message} The previous version is running again.") from None
                self._supersede_current(plan["project_id"], deployment_id)
                raise StepFailed(f"{message} The previous version could not be restored.") from None
            raise StepFailed(message) from None

        if had_previous:
            job.run(["docker", "rm", "-f", previous], timeout=60)
        job.log("Deployment finished: the container is running.")

    def _pull(self, job: Job, image: str, plan: dict, token: str | None) -> None:
        with tempfile.TemporaryDirectory(dir=get_settings().worker_dir) as config:
            env = {"DOCKER_CONFIG": config}
            if token and plan["username"]:
                job.must(
                    ["docker", "login", "ghcr.io", "--username", plan["username"], "--password-stdin"],
                    "Logging in to ghcr.io", timeout=60, env=env, stdin=token,
                )
            job.must(["docker", "pull", image], "Pulling the image", timeout=get_settings().push_timeout_seconds, env=env)

    def _wait_healthy(self, job: Job, name: str) -> None:
        """The container must stay up, with no restarts, for a few seconds."""
        for _ in range(3):
            self.sleep(2)
            code, out = job.capture(
                ["docker", "inspect", "--format", "{{.State.Status}} {{.RestartCount}}", name]
            )
            parts = out.split()
            if code != 0 or len(parts) != 2 or parts[0] != "running" or parts[1] != "0":
                raise StepFailed("The container did not stay running.")

    def _supersede_current(self, project_id: uuid.UUID, except_id: uuid.UUID) -> None:
        with self.sessions() as db:
            db.execute(
                update(Deployment)
                .where(
                    Deployment.project_id == project_id,
                    Deployment.id != except_id,
                    Deployment.status == "succeeded",
                    Deployment.superseded_at.is_(None),
                )
                .values(superseded_at=datetime.now(UTC))
            )
            db.commit()

    # --------------------------------------------------------------- containers

    def collect_inventory(self) -> dict | None:
        """Lists every container on the Docker host with CPU and memory. None if Docker fails."""
        outputs: dict[str, list[str]] = {"ps": [], "stats": []}
        commands = {
            "ps": ["docker", "ps", "--all", "--format", containers.PS_FORMAT],
            "stats": ["docker", "stats", "--no-stream", "--format", containers.STATS_FORMAT],
        }
        for key, argv in commands.items():
            code = self.executor(
                argv, env=None, stdin=None, cwd=None, timeout=30,
                on_line=outputs[key].append, cancelled=lambda: False,
            )
            if code != 0:
                return None
        return containers.build_snapshot("\n".join(outputs["ps"]), "\n".join(outputs["stats"]))

    def run_container_command(self, command_id: uuid.UUID) -> None:
        with self.sessions() as db:
            command = db.get(ContainerCommand, command_id)
            if command is None:
                return
            project_id, action = command.project_id, command.action

        job = Job(self, ContainerCommand, command_id, Redactor([]))
        name = pipeline.container_name(project_id)
        error = None
        try:
            # Check the labels again right before acting: the container may have been replaced.
            code, out = job.capture(
                [
                    "docker", "inspect", "--format",
                    '{{index .Config.Labels "atlas.managed"}}|{{index .Config.Labels "atlas.project"}}',
                    name,
                ]
            )
            if code != 0:
                raise StepFailed("The container does not exist any more. Deploy a build first.")
            if out.strip() != f"true|{project_id}":
                raise StepFailed("That container is not managed by ATLAS for this project, so ATLAS will not touch it.")
            if action == "start":
                job.must(["docker", "start", name], "Starting the container", timeout=60)
            else:
                job.must(["docker", "stop", "--time", "10", name], "Stopping the container", timeout=60)
        except StepFailed as failure:
            error = str(failure)
        except CommandTimeout:
            error = "The command took too long."
        except Exception:  # noqa: BLE001
            logger.exception("container command %s crashed", command_id)
            error = "Unexpected error in the worker. See the worker log."
        if error:
            job.log(f"--- {error}")
        self._finish(ContainerCommand, command_id, "failed" if error else "succeeded", error, job=job)

    # ------------------------------------------------------------------ shared

    def _finish(
        self,
        model: type[Build] | type[Deployment] | type[ContainerCommand],
        job_id: uuid.UUID,
        status: str,
        error: str | None,
        job: Job | None = None,
        **fields,
    ) -> None:
        if job:
            job.flush()
        with self.sessions() as db:
            db.execute(
                update(model)
                .where(model.id == job_id)
                .values(status=status, error=error, finished_at=datetime.now(UTC), **fields)
            )
            db.commit()
