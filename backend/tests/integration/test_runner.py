"""The build and deploy runner against the real database, with a fake Docker and git.

Nothing here starts a real container: a FakeDocker records every command and pretends to be
git and the Docker CLI. These tests empty the user tables, so they only run in the "-test" project.
"""

import json
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.core import crypto
from app.core.config import get_settings
from app.models import Build, Deployment, PipelineSettings, Project, Repository, User
from app.services import clients, pipeline
from app.services import db as database
from app.services.runner import CommandCancelled, CommandTimeout, Runner
from app.tools import init

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

SHA = "a" * 40
GIT_TOKEN = "ghp_git_token_value_1234"
REGISTRY_TOKEN = "ghp_registry_token_value_5678"


class FakeDocker:
    """Stands in for git and the docker CLI, with a tiny model of containers and images."""

    def __init__(self):
        self.calls: list[dict] = []
        self.images: set[str] = set()
        self.containers: dict[str, str] = {}  # name -> state shown by `docker inspect`
        self.fail: dict[tuple, int] = {}  # argv prefix -> exit code
        self.raise_on: dict[tuple, Exception] = {}
        self.output: dict[tuple, list[str]] = {}
        self.new_container_state = "running 0"
        self.repo_digests: list[str] = []
        self.labels: dict[str, str] = {}  # container name -> "managed|project" as docker would print

    def argvs(self):
        return [c["argv"] for c in self.calls]

    def ran(self, *prefix):
        return [a for a in self.argvs() if tuple(a[: len(prefix)]) == prefix]

    def _match(self, table, argv):
        for prefix, value in table.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return value
        return None

    def __call__(self, argv, *, env, stdin, cwd, timeout, on_line, cancelled):
        self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
        exc = self._match(self.raise_on, argv)
        if exc:
            raise exc
        for line in self._match(self.output, argv) or []:
            on_line(line)
        code = self._match(self.fail, argv)
        if code is not None:
            return code

        if argv[0] == "git":
            if "init" in argv:
                Path(argv[-1]).mkdir(parents=True, exist_ok=True)
            elif "checkout" in argv:
                (Path(argv[argv.index("-C") + 1]) / "Dockerfile").write_text("FROM scratch\n")
            elif "rev-parse" in argv:
                on_line(SHA)
            return 0
        if argv[:2] == ["docker", "build"]:
            self.images.add(argv[argv.index("--tag") + 1])
            return 0
        if argv[:3] == ["docker", "image", "inspect"]:
            return 0 if argv[-1] in self.images else 1
        if argv[:2] == ["docker", "inspect"]:
            fmt, name = argv[3], argv[-1]
            if "RepoDigests" in fmt:
                on_line(json.dumps(self.repo_digests))
                return 0
            if name not in self.containers:
                return 1
            if "atlas.managed" in fmt:
                on_line(self.labels.get(name, "|"))
            else:
                on_line(self.containers[name] if "State.Status" in fmt else "id123")
            return 0
        if argv[:2] == ["docker", "rename"]:
            self.containers[argv[3]] = self.containers.pop(argv[2])
            return 0
        if argv[:2] == ["docker", "rm"]:
            self.containers.pop(argv[-1], None)
            return 0
        if argv[:2] == ["docker", "run"] and "--detach" in argv:
            self.containers[argv[argv.index("--name") + 1]] = self.new_container_state
            return 0
        if argv[:2] == ["docker", "start"]:
            self.containers[argv[-1]] = "running 0"
            return 0
        if argv[:2] == ["docker", "stop"]:
            self.containers[argv[-1]] = "exited 0"
            return 0
        return 0


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    init.migrate()
    with clients.get_engine().begin() as connection:
        connection.execute(text("TRUNCATE projects, users, audit_events CASCADE"))
    monkeypatch.setattr(get_settings(), "worker_dir", str(tmp_path))


@pytest.fixture
def docker():
    return FakeDocker()


@pytest.fixture
def runner(docker):
    return Runner(database._factory(), executor=docker, sleep=lambda _s: None)


@pytest.fixture
def project():
    with database._factory()() as db:
        user = User(email="a@example.com", full_name="A", password_hash="x", role="admin")
        db.add(user)
        db.flush()
        project = Project(name="Web App", owner_id=user.id)
        db.add(project)
        db.flush()
        db.add(
            Repository(
                project_id=project.id,
                full_name="octo/app",
                html_url="https://github.com/octo/app",
                default_branch="main",
                is_private=True,
                token_encrypted=crypto.encrypt(GIT_TOKEN),
                webhook_secret_encrypted=crypto.encrypt("whsec"),
            )
        )
        db.commit()
        return project.id, user.id


def configure(project_id, **changes):
    values = {
        "image_repo": "web-app",
        "test_command": "pytest -q",
        "container_port": 80,
        "host_port": 18080,
        **changes,
    }
    if "registry_token" in values:
        values["registry_token_encrypted"] = crypto.encrypt(values.pop("registry_token"))
    with database._factory()() as db:
        row = pipeline.get_pipeline_settings(db, project_id)
        if row is None:
            db.add(PipelineSettings(project_id=project_id, **values))
        else:
            for key, value in values.items():
                setattr(row, key, value)
        db.commit()


def make_build(project_id, user_id, ref="main", **fields):
    with database._factory()() as db:
        build = Build(project_id=project_id, ref=ref, trigger="manual", triggered_by=user_id, **fields)
        db.add(build)
        db.commit()
        return build.id


def current_id(project_id):
    # Always close the session: an open one would block the next test's TRUNCATE.
    with database._factory()() as db:
        current = pipeline.current_deployment(db, project_id)
        return current.id if current else None


def reload(model, ident):
    with database._factory()() as db:
        row = db.get(model, ident)
        db.refresh(row)
        return row


# ---- builds -----------------------------------------------------------------


def test_local_build_runs_clone_build_and_tests(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)

    build = reload(Build, build_id)
    assert build.status == "succeeded", build.error
    assert build.commit_sha == SHA
    assert build.image_tag == f"web-app:{SHA[:12]}"
    assert build.tests_ran and not build.pushed and build.image_digest is None
    assert build.finished_at is not None
    assert "Building commit " + SHA in build.log

    fetch = [a for a in docker.argvs() if "fetch" in a][0]
    assert fetch[-2:] == ["origin", "main"]
    assert "https://github.com/octo/app.git" in [a for a in docker.argvs() if "remote" in a][0]

    test_run = docker.ran("docker", "run", "--rm")[0]
    assert ["--network", "none"] == test_run[test_run.index("--network") : test_run.index("--network") + 2]
    assert "--cap-drop" in test_run and "no-new-privileges" in test_run
    assert test_run[-3:] == [f"web-app:{SHA[:12]}", "-c", "pytest -q"]
    assert test_run[test_run.index("--entrypoint") + 1] == "sh"
    assert docker.ran("docker", "push") == [] and docker.ran("docker", "login") == []
    # The test container is always removed afterwards.
    assert docker.ran("docker", "rm", "-f")


def test_build_without_test_command_says_tests_were_skipped(runner, docker, project):
    project_id, user_id = project
    configure(project_id, test_command=None)
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "succeeded" and build.tests_ran is False
    assert "skipped" in build.log
    assert docker.ran("docker", "run") == []


def test_git_token_never_appears_in_commands_or_the_log(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    build_id = make_build(project_id, user_id)
    # A misbehaving step that prints the secret must still not leak it.
    docker.output[("docker", "build")] = [f"leaking {GIT_TOKEN}"]
    runner.run_build(build_id)

    for call in docker.calls:
        assert not any(GIT_TOKEN in part for part in call["argv"])
    fetch = [c for c in docker.calls if "fetch" in c["argv"]][0]
    assert fetch["env"]["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    log = reload(Build, build_id).log
    assert GIT_TOKEN not in log and "leaking ***" in log


def test_push_to_ghcr_uses_stdin_for_the_token_and_records_the_digest(runner, docker, project):
    project_id, user_id = project
    configure(
        project_id,
        image_repo="ghcr.io/octo/app",
        registry_username="octo",
        registry_token=REGISTRY_TOKEN,
    )
    docker.repo_digests = ["ghcr.io/other/x@sha256:" + "1" * 64, "ghcr.io/octo/app@sha256:" + "2" * 64]
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)

    build = reload(Build, build_id)
    assert build.status == "succeeded", build.error
    assert build.pushed and build.image_digest == "ghcr.io/octo/app@sha256:" + "2" * 64
    login = [c for c in docker.calls if c["argv"][:2] == ["docker", "login"]][0]
    assert login["stdin"] == REGISTRY_TOKEN
    assert "--password-stdin" in login["argv"]
    assert all(REGISTRY_TOKEN not in part for c in docker.calls for part in c["argv"])
    assert "DOCKER_CONFIG" in login["env"]  # a throw-away config, not the machine's
    assert docker.ran("docker", "push", f"ghcr.io/octo/app:{SHA[:12]}")
    assert REGISTRY_TOKEN not in build.log


def test_failing_tests_stop_the_pipeline_before_push(runner, docker, project):
    project_id, user_id = project
    configure(project_id, image_repo="ghcr.io/octo/app", registry_username="octo", registry_token=REGISTRY_TOKEN)
    docker.fail[("docker", "run", "--rm")] = 1
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)

    build = reload(Build, build_id)
    assert build.status == "failed" and build.error == "The tests failed (exit code 1)"
    assert build.stage == "test" and build.image_digest is None and not build.pushed
    assert docker.ran("docker", "push") == [] and docker.ran("docker", "login") == []
    assert docker.ran("docker", "rm", "-f")  # cleaned up


def test_failing_build_is_reported(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.fail[("docker", "build")] = 2
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "image build failed (exit code 2)" in build.error
    assert build.stage == "build"


def test_pushing_without_a_registry_token_fails_clearly(runner, docker, project):
    project_id, user_id = project
    configure(project_id, image_repo="ghcr.io/octo/app", registry_username="octo")
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "No registry token" in build.error


def test_missing_dockerfile_fails_clearly(runner, docker, project):
    project_id, user_id = project
    configure(project_id, dockerfile="deploy/Dockerfile")
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and build.error == "No Dockerfile at deploy/Dockerfile."


def test_a_symlink_cannot_point_the_build_outside_the_repository(runner, docker, project, tmp_path):
    project_id, user_id = project
    configure(project_id, dockerfile="evil")
    original = docker.__call__

    def with_symlink(argv, **kwargs):
        code = original(argv, **kwargs)
        if argv[0] == "git" and "checkout" in argv:
            src = Path(argv[argv.index("-C") + 1])
            outside = tmp_path / "outside-secret"
            outside.write_text("secret")
            (src / "evil").symlink_to(outside)
        return code

    runner.executor = with_symlink
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "outside the repository" in build.error
    assert docker.ran("docker", "build") == []


def test_cancelling_a_running_build(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.raise_on[("docker", "build")] = CommandCancelled()
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "cancelled" and build.finished_at is not None


def test_a_step_that_takes_too_long_is_failed(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.raise_on[("docker", "build")] = CommandTimeout()
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "too long" in build.error


def test_log_is_capped(runner, docker, project, monkeypatch):
    from app.services import runner as runner_module

    monkeypatch.setattr(runner_module, "MAX_LOG_CHARS", 500)
    project_id, user_id = project
    configure(project_id)
    docker.output[("docker", "build")] = ["x" * 100 for _ in range(50)]
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    log = reload(Build, build_id).log
    assert len(log) < 2000 and "[log truncated]" in log


def test_build_fails_cleanly_when_the_repository_was_disconnected(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    build_id = make_build(project_id, user_id)
    with database._factory()() as db:
        db.execute(text("DELETE FROM repositories"))
        db.commit()
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "removed" in build.error
    assert docker.calls == []


def test_unreadable_credentials_fail_the_build_without_running_anything(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    with database._factory()() as db:
        repo = db.scalar(select(Repository))
        repo.token_encrypted = crypto.encrypt("x" * 20, key="a-different-key-entirely-for-test-1234")
        db.commit()
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "cannot be read" in build.error
    assert docker.calls == []


# ---- deployments --------------------------------------------------------------


def succeeded_build(project_id, user_id, tag, pushed=False, digest=None):
    return make_build(
        project_id, user_id, status="succeeded", commit_sha=tag * 40, image_tag=f"web-app:{tag * 12}",
        image_digest=digest, pushed=pushed,
    )


def queue_deployment(project_id, user_id, build_id, kind="deploy"):
    with database._factory()() as db:
        dep = Deployment(project_id=project_id, build_id=build_id, kind=kind, triggered_by=user_id)
        db.add(dep)
        db.commit()
        return dep.id


def test_first_deployment_starts_a_hardened_container(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    build_id = succeeded_build(project_id, user_id, "1")
    docker.images.add(f"web-app:{'1' * 12}")
    dep_id = queue_deployment(project_id, user_id, build_id)
    runner.run_deployment(dep_id)

    dep = reload(Deployment, dep_id)
    assert dep.status == "succeeded", dep.error
    name = pipeline.container_name(project_id)
    run = docker.ran("docker", "run", "--detach")[0]
    assert run[run.index("--name") + 1] == name
    assert run[-1] == f"web-app:{'1' * 12}"
    assert "127.0.0.1:18080:80" in run
    assert "--privileged" not in run and "-v" not in run and "--volume" not in run
    assert "--cap-drop" in run and "no-new-privileges" in " ".join(run)
    assert "atlas.managed=true" in run and f"atlas.deployment={dep_id}" in run
    assert docker.containers == {name: "running 0"}
    assert current_id(project_id) == dep_id


def test_new_deployment_replaces_the_old_one_and_marks_it_superseded(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    name = pipeline.container_name(project_id)
    first = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1"))
    docker.images |= {f"web-app:{'1' * 12}", f"web-app:{'2' * 12}"}
    runner.run_deployment(first)
    second = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "2"))
    runner.run_deployment(second)

    assert reload(Deployment, second).status == "succeeded"
    old = reload(Deployment, first)
    assert old.status == "succeeded" and old.superseded_at is not None
    assert current_id(project_id) == second
    assert docker.containers == {name: "running 0"}  # the previous container is gone
    assert docker.ran("docker", "stop")


def test_a_failed_deployment_puts_the_previous_version_back(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    name = pipeline.container_name(project_id)
    docker.images |= {f"web-app:{'1' * 12}", f"web-app:{'2' * 12}"}
    first = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1"))
    runner.run_deployment(first)

    docker.new_container_state = "restarting 3"  # the new version keeps crashing
    second = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "2"))
    runner.run_deployment(second)

    failed = reload(Deployment, second)
    assert failed.status == "failed" and "previous version is running again" in failed.error
    assert docker.containers == {name: "running 0"}
    # The first deployment is still the current one.
    assert current_id(project_id) == first
    assert docker.ran("docker", "logs", "--tail", "40", name)


def test_failed_deployment_with_nothing_to_restore_leaves_no_container(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.images.add(f"web-app:{'1' * 12}")
    docker.new_container_state = "exited 0"
    dep_id = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1"))
    runner.run_deployment(dep_id)
    dep = reload(Deployment, dep_id)
    assert dep.status == "failed" and "did not stay running" in dep.error
    assert docker.containers == {}


def test_failed_start_with_a_port_in_use_restores_too(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.images |= {f"web-app:{'1' * 12}", f"web-app:{'2' * 12}"}
    runner.run_deployment(queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1")))
    docker.fail[("docker", "run", "--detach")] = 125
    second = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "2"))
    runner.run_deployment(second)
    dep = reload(Deployment, second)
    assert dep.status == "failed" and "Starting the container failed" in dep.error
    assert "previous version is running again" in dep.error


def test_missing_local_image_asks_for_a_rebuild(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    dep_id = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1"))
    runner.run_deployment(dep_id)
    dep = reload(Deployment, dep_id)
    assert dep.status == "failed" and "Build it again" in dep.error
    assert docker.ran("docker", "run") == []


def test_missing_pushed_image_is_pulled_by_digest_with_a_temporary_login(runner, docker, project):
    project_id, user_id = project
    digest = "ghcr.io/octo/app@sha256:" + "3" * 64
    configure(project_id, image_repo="ghcr.io/octo/app", registry_username="octo", registry_token=REGISTRY_TOKEN)
    build_id = succeeded_build(project_id, user_id, "3", pushed=True, digest=digest)
    dep_id = queue_deployment(project_id, user_id, build_id)
    runner.run_deployment(dep_id)

    assert reload(Deployment, dep_id).status == "succeeded"
    assert docker.ran("docker", "pull", digest)
    login = [c for c in docker.calls if c["argv"][:2] == ["docker", "login"]][0]
    assert login["stdin"] == REGISTRY_TOKEN
    assert docker.ran("docker", "run", "--detach")[0][-1] == digest


def test_rollback_deploys_the_older_build_again(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.images |= {f"web-app:{'1' * 12}", f"web-app:{'2' * 12}"}
    build_1 = succeeded_build(project_id, user_id, "1")
    build_2 = succeeded_build(project_id, user_id, "2")
    first = queue_deployment(project_id, user_id, build_1)
    runner.run_deployment(first)
    runner.run_deployment(queue_deployment(project_id, user_id, build_2))

    with database._factory()() as db:
        project_row = db.get(Project, project_id)
        target = db.get(Deployment, first)
        rollback = pipeline.enqueue_rollback(db, project_row, target, user_id)
        rollback_id = rollback.id
        assert rollback.kind == "rollback" and rollback.build_id == build_1
    runner.run_deployment(rollback_id)

    assert reload(Deployment, rollback_id).status == "succeeded"
    assert current_id(project_id) == rollback_id
    assert docker.ran("docker", "run", "--detach")[-1][-1] == f"web-app:{'1' * 12}"


def test_deployment_without_ports_publishes_nothing(runner, docker, project):
    project_id, user_id = project
    configure(project_id, container_port=None, host_port=None)
    docker.images.add(f"web-app:{'1' * 12}")
    dep_id = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1"))
    runner.run_deployment(dep_id)
    assert "--publish" not in docker.ran("docker", "run", "--detach")[0]
    assert reload(Deployment, dep_id).status == "succeeded"


def test_leftover_previous_container_is_recovered(runner, docker, project):
    """A worker that died mid-deployment leaves the old container renamed; the next run restores it."""
    project_id, user_id = project
    configure(project_id)
    name = pipeline.container_name(project_id)
    docker.images.add(f"web-app:{'1' * 12}")
    docker.containers[f"{name}-previous"] = "exited 0"
    dep_id = queue_deployment(project_id, user_id, succeeded_build(project_id, user_id, "1"))
    runner.run_deployment(dep_id)
    assert reload(Deployment, dep_id).status == "succeeded"
    assert set(docker.containers) == {name}


def test_unexpected_crash_does_not_escape_the_runner(runner, docker, project):
    project_id, user_id = project
    configure(project_id)
    docker.raise_on[("git", "-c")] = RuntimeError("boom")
    build_id = make_build(project_id, user_id)
    runner.run_build(build_id)
    build = reload(Build, build_id)
    assert build.status == "failed" and "Unexpected error" in build.error
    assert "boom" not in build.error and "boom" not in build.log


def test_workspace_is_removed_after_a_build(runner, docker, project, tmp_path):
    project_id, user_id = project
    configure(project_id)
    runner.run_build(make_build(project_id, user_id))
    assert list(Path(tmp_path).glob("build-*")) == []


def test_unknown_ids_are_ignored(runner):
    runner.run_build(uuid.uuid4())
    runner.run_deployment(uuid.uuid4())
