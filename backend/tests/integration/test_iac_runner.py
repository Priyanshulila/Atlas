"""The IaC runner against the real database, with a fake git and Docker. Nothing real is run:
these tests check the commands, the isolation flags, what is stored and what is cleaned up.
Only runs in the disposable "-test" Compose project."""

import base64
import hashlib
import json
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from test_runner import (  # noqa: F401
    GIT_TOKEN,
    SHA,
    FakeDocker,
    clean_state,
    project,
    reload,
)

from app.core import crypto
from app.core.config import get_settings
from app.models import IacRun, IacState, IacTarget
from app.services import db as database
from app.services import iac
from app.services.iac_runner import IacRunner

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]

PLAN_BYTES = b"binary-plan-\x00\x01"
NEW_STATE = json.dumps({"version": 4, "serial": 2, "resources": []})
OLD_STATE = json.dumps({"version": 4, "serial": 1, "resources": []})


class IacDocker(FakeDocker):
    def __init__(self):
        super().__init__()
        self.plan_code = 2
        self.apply_code = 0
        self.tool_output: list[str] = []
        self.copied_in: list[str] = []
        self.state_after_apply: str | None = NEW_STATE
        self.recap = "web : ok=3 changed=2 unreachable=0 failed=0 skipped=0 rescued=0 ignored=0"
        self.ansible_code = 0
        self.copied_files: dict[str, bytes] = {}
        self.emulator_running = True
        self.network_exists = True
        # (exit code, output lines) per kubectl command kind; see _kubectl.
        self.kubectl: dict[str, tuple[int, list[str]]] = {
            "diff": (1, ["--- /tmp/LIVE-1/apps.v1.Deployment.demo.web", "+++ /tmp/MERGED-1/apps.v1.Deployment.demo.web",
                         "--- /tmp/LIVE-1/v1.Service.demo.web", "+++ /tmp/MERGED-1/v1.Service.demo.web"]),
            "client": (0, ["namespace/demo", "deployment.apps/web"]),
            "apply": (0, ["namespace/demo unchanged", "deployment.apps/web configured", "service/web created"]),
            "delete-dry": (0, ['deployment.apps "web" deleted from demo namespace (server dry run)',
                               'namespace "demo" deleted (server dry run)']),
            "delete": (0, ['deployment.apps "web" deleted from demo namespace', 'namespace "demo" deleted']),
        }
        self.cluster_json = ""

    def __call__(self, argv, *, env, stdin, cwd, timeout, on_line, cancelled):
        if argv[:2] == ["docker", "run"] and "--name" in argv and argv[argv.index("--name") + 1].endswith("-step"):
            return self._tool(argv, env, stdin, cwd, timeout, on_line)
        if argv[:3] == ["docker", "network", "inspect"]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            return 0 if self.network_exists else 1
        if argv[:2] == ["docker", "exec"]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            return self._kubectl(argv, on_line)
        if argv[:2] == ["docker", "ps"]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            if self.emulator_running:
                on_line("abc123")
            return 0
        if argv[:2] == ["docker", "cp"]:
            self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
            source, dest = argv[2], argv[3]
            if dest.endswith(":/work"):
                folder = Path(source[:-2])
                self.copied_in = sorted(p.name for p in folder.iterdir())
                self.copied_files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
                return 0
            if source.endswith(":/work/tfplan"):
                Path(dest).write_bytes(PLAN_BYTES)
                return 0
            if source.endswith(":/work/terraform.tfstate"):
                if self.state_after_apply is None:
                    return 1
                Path(dest).write_text(self.state_after_apply)
                return 0
        result = super().__call__(argv, env=env, stdin=stdin, cwd=cwd, timeout=timeout, on_line=on_line, cancelled=cancelled)
        if argv[0] == "git" and "checkout" in argv:
            work = Path(argv[argv.index("-C") + 1])
            (work / "infra").mkdir(exist_ok=True)
            (work / "infra" / "main.tf").write_text('resource "null_resource" "x" {}\n')
            (work / "infra" / "terraform.tfstate").write_text('{"committed": "state"}')
            (work / "infra" / "site.yml").write_text("- hosts: localhost\n")
            (work / "infra" / ".git").mkdir(exist_ok=True)
        return result

    def _kubectl(self, argv, on_line):
        if "kubectl" not in argv:  # rm -rf of the copied manifests
            return 0
        args = argv[argv.index("kubectl") + 1:]
        if args[:1] == ["get"] and "--raw=/readyz" in args:
            return 0
        if args[:1] == ["get"]:
            on_line(self.cluster_json)
            return 0
        if args[0] == "diff":
            key = "diff"
        elif args[0] == "apply":
            key = "client" if "--dry-run=client" in args else "apply"
        else:
            key = "delete-dry" if "--dry-run=server" in args else "delete"
        failure = self._match(self.fail, argv)
        if failure is not None:
            return failure
        code, lines = self.kubectl[key]
        for line in lines:
            on_line(line)
        return code

    def _tool(self, argv, env, stdin, cwd, timeout, on_line):
        self.calls.append({"argv": list(argv), "env": env or {}, "stdin": stdin, "timeout": timeout})
        failure = self._match(self.fail, argv)
        if failure is not None:
            return failure
        for line in self.tool_output:
            on_line(line)
        if "--entrypoint" in argv:  # ansible
            on_line("PLAY RECAP *****")
            on_line(self.recap)
            return self.ansible_code
        verb = argv[argv.index(next(a for a in argv if a in ("init", "plan", "apply")))]
        if verb == "init":
            return 0
        if verb == "plan":
            if self.plan_code == 2:
                on_line("Plan: 3 to add, 1 to change, 0 to destroy.")
            return self.plan_code
        on_line("Apply complete! Resources: 3 added, 1 changed, 0 destroyed.")
        return self.apply_code


@pytest.fixture
def docker():
    return IacDocker()


@pytest.fixture
def runner(docker):
    return IacRunner(database._factory(), executor=docker, sleep=lambda _s: None)


def make_target(project_id, tool="terraform", **fields):
    values = {"name": "network", "directory": "infra", **fields}  # environment may be among the fields
    if tool == "ansible":
        values.setdefault("playbook", "site.yml")
    with database._factory()() as db:
        target = IacTarget(project_id=project_id, tool=tool, **values)
        db.add(target)
        db.commit()
        return target.id


def make_run(project_id, user_id, target_id, action="plan", **fields):
    with database._factory()() as db:
        run = IacRun(
            project_id=project_id, target_id=target_id, action=action, ref=fields.pop("ref", "main"),
            requested_by=user_id, **fields,
        )
        db.add(run)
        db.commit()
        return run.id


def stored_state(target_id):
    with database._factory()() as db:
        return iac.load_state(db, target_id)


def plan_blob(run_id):
    # plan_encrypted is a deferred column, so read it inside a session.
    with database._factory()() as db:
        return db.scalar(select(IacRun.plan_encrypted).where(IacRun.id == run_id))


def put_state(target_id, content):
    with database._factory()() as db:
        iac.save_state(db, target_id, content)


def approved_plan(project_id, user_id, target_id, **fields):
    """A finished plan, as the plan step would have left it."""
    return make_run(
        project_id, user_id, target_id, status="succeeded", has_changes=True, commit_sha=SHA,
        plan_digest=hashlib.sha256(PLAN_BYTES).hexdigest(),
        plan_encrypted=crypto.encrypt(base64.b64encode(PLAN_BYTES).decode()), **fields,
    )


def tool_runs(docker):
    return [a for a in docker.ran("docker", "run") if "--rm" in a]


# ---- terraform plan ----------------------------------------------------------------------


def test_plan_stores_the_encrypted_plan_and_its_digest(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    run_id = make_run(project_id, user_id, target_id)
    runner.run_iac(run_id)

    run = reload(IacRun, run_id)
    assert run.status == "succeeded" and run.error is None and run.finished_at
    assert run.has_changes is True and run.summary == "3 to add, 1 to change, 0 to destroy"
    assert run.commit_sha == SHA
    assert run.plan_digest == hashlib.sha256(PLAN_BYTES).hexdigest()
    blob = plan_blob(run_id)
    assert blob and PLAN_BYTES.decode("latin1") not in blob
    assert base64.b64decode(crypto.decrypt(blob)) == PLAN_BYTES
    assert stored_state(target_id) is None  # planning never writes state


def test_plan_runs_in_a_hardened_container_with_no_atlas_secrets(runner, docker, project):
    project_id, user_id = project
    runner.run_iac(make_run(project_id, user_id, make_target(project_id)))
    runs = tool_runs(docker)
    assert [r[r.index(get_settings().terraform_image) + 1] for r in runs] == ["init", "plan"]
    for argv in runs:
        assert "--cap-drop" in argv and argv[argv.index("--cap-drop") + 1] == "ALL"
        assert "no-new-privileges" in argv
        assert "--memory" in argv and "--pids-limit" in argv
        assert not any("docker.sock" in a or "--privileged" in a or "--network" in a for a in argv)
        # Only the run's own volume is mounted: nothing from the worker or the host.
        mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        assert len(mounts) == 1 and mounts[0].endswith(":/work")
    everything = json.dumps(docker.argvs())
    for secret in (get_settings().encryption_key.get_secret_value(), get_settings().jwt_secret.get_secret_value()):
        assert secret not in everything


def test_plan_copies_the_directory_without_git_or_committed_state(runner, docker, project):
    project_id, user_id = project
    runner.run_iac(make_run(project_id, user_id, make_target(project_id)))
    assert docker.copied_in == ["main.tf", "site.yml"]


def test_plan_uses_the_stored_state(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    put_state(target_id, OLD_STATE)
    runner.run_iac(make_run(project_id, user_id, target_id))
    assert docker.copied_in == ["main.tf", "site.yml", "terraform.tfstate"]
    assert docker.copied_files["terraform.tfstate"].decode() == OLD_STATE


def test_a_destroy_plan_passes_destroy(runner, docker, project):
    project_id, user_id = project
    run_id = make_run(project_id, user_id, make_target(project_id), destroy=True)
    runner.run_iac(run_id)
    plan_call = [r for r in tool_runs(docker) if "plan" in r][0]
    assert "-destroy" in plan_call and "-out=tfplan" in plan_call and "-detailed-exitcode" in plan_call
    assert reload(IacRun, run_id).status == "succeeded"


def test_no_changes_means_nothing_to_approve(runner, docker, project):
    project_id, user_id = project
    docker.plan_code = 0
    run_id = make_run(project_id, user_id, make_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "succeeded" and run.has_changes is False and "No changes" in run.summary
    assert run.plan_digest is None and plan_blob(run_id) is None


def test_a_failing_plan_is_reported(runner, docker, project):
    project_id, user_id = project
    docker.plan_code = 1
    run_id = make_run(project_id, user_id, make_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "terraform plan failed (exit code 1)" in run.error
    assert run.plan_digest is None


def test_a_failing_init_stops_before_planning(runner, docker, project):
    project_id, user_id = project
    docker.fail[("docker", "run")] = 1
    run_id = make_run(project_id, user_id, make_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "terraform init failed" in run.error
    assert len(tool_runs(docker)) == 1  # plan never ran


def test_a_missing_directory_fails_clearly(runner, docker, project):
    project_id, user_id = project
    run_id = make_run(project_id, user_id, make_target(project_id, directory="nope"))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "nope does not exist" in run.error


def test_the_git_token_is_in_no_command_and_no_log(runner, docker, project):
    project_id, user_id = project
    docker.tool_output = [f"leaked {GIT_TOKEN}"]
    run_id = make_run(project_id, user_id, make_target(project_id))
    runner.run_iac(run_id)
    assert GIT_TOKEN not in json.dumps(docker.argvs())
    log = reload(IacRun, run_id).log
    assert GIT_TOKEN not in log and "leaked ***" in log


def test_everything_is_cleaned_up_even_when_the_run_fails(runner, docker, project, tmp_path):
    project_id, user_id = project
    docker.plan_code = 1
    run_id = make_run(project_id, user_id, make_target(project_id))
    runner.run_iac(run_id)
    short = run_id.hex[:12]
    assert docker.ran("docker", "volume", "create", f"atlas-iac-{short}")
    assert docker.ran("docker", "volume", "rm", "-f", f"atlas-iac-{short}")
    removed = {a[-1] for a in docker.ran("docker", "rm", "-f")}
    assert {f"atlas-iac-{short}-step", f"atlas-iac-{short}-load", f"atlas-iac-{short}-save"} <= removed
    assert list(Path(get_settings().worker_dir).glob("iac-*")) == []


# ---- cloud emulators ---------------------------------------------------------------------------


def test_an_aws_target_runs_on_the_emulator_network_with_dummy_settings(runner, docker, project):
    project_id, user_id = project
    run_id = make_run(project_id, user_id, make_target(project_id, environment="aws-local"))
    runner.run_iac(run_id)
    assert reload(IacRun, run_id).status == "succeeded"
    runs = tool_runs(docker)
    assert len(runs) == 2
    for argv in runs:
        assert argv[argv.index("--network") + 1] == get_settings().cloud_network
        assert "AWS_ENDPOINT_URL=http://moto:5000" in argv
        assert "AWS_ACCESS_KEY_ID=test" in argv
    ps = docker.ran("docker", "ps")
    assert any("label=atlas.cloud=aws" in a for a in ps[0])


def test_a_gcp_target_gets_the_google_settings(runner, docker, project):
    project_id, user_id = project
    runner.run_iac(make_run(project_id, user_id, make_target(project_id, environment="gcp-local")))
    argv = tool_runs(docker)[0]
    assert "GOOGLE_STORAGE_CUSTOM_ENDPOINT=http://fake-gcs:4443/storage/v1/" in argv
    assert not any(a.startswith("AWS_") for a in argv)


def test_a_target_without_an_environment_has_no_network_and_no_cloud_settings(runner, docker, project):
    project_id, user_id = project
    runner.run_iac(make_run(project_id, user_id, make_target(project_id)))
    for argv in tool_runs(docker):
        assert "--network" not in argv
        assert not any(a.startswith(("AWS_", "GOOGLE_")) for a in argv)
    assert docker.ran("docker", "ps") == []


def test_a_stopped_emulator_fails_clearly_before_anything_runs(runner, docker, project):
    project_id, user_id = project
    docker.emulator_running = False
    run_id = make_run(project_id, user_id, make_target(project_id, environment="aws-local"))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "emulator is not running" in run.error and "scripts/cloud" in run.error
    assert tool_runs(docker) == []


def test_a_missing_network_fails_the_same_way(runner, docker, project):
    project_id, user_id = project
    docker.network_exists = False
    run_id = make_run(project_id, user_id, make_target(project_id, environment="gcp-local"))
    runner.run_iac(run_id)
    assert "emulator is not running" in reload(IacRun, run_id).error


# ---- terraform apply -----------------------------------------------------------------------


def test_apply_applies_the_stored_plan_at_the_planned_commit_and_saves_state(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    put_state(target_id, OLD_STATE)
    plan_id = approved_plan(project_id, user_id, target_id)
    run_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(run_id)

    run = reload(IacRun, run_id)
    assert run.status == "succeeded" and run.summary == "3 added, 1 changed, 0 destroyed"
    assert docker.copied_files["tfplan"] == PLAN_BYTES
    assert docker.copied_files["terraform.tfstate"].decode() == OLD_STATE
    apply_call = [r for r in tool_runs(docker) if "apply" in r][0]
    assert apply_call[-1] == "tfplan" and "-auto-approve" not in apply_call
    assert stored_state(target_id) == NEW_STATE
    with database._factory()() as db:  # stored encrypted
        assert NEW_STATE not in db.scalar(select(IacState.data_encrypted))
    fetch = docker.ran("git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always")
    assert any("fetch" in a and SHA in a for a in fetch)


def test_a_failed_apply_still_saves_what_it_created(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    docker.apply_code = 1
    plan_id = approved_plan(project_id, user_id, target_id)
    run_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "some changes may have been made" in run.error
    assert stored_state(target_id) == NEW_STATE


def test_a_state_that_cannot_be_read_back_is_an_error_and_keeps_the_previous_one(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    put_state(target_id, OLD_STATE)
    docker.state_after_apply = "not json"
    plan_id = approved_plan(project_id, user_id, target_id)
    run_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "state could not be read back" in run.error
    assert stored_state(target_id) == OLD_STATE


def test_apply_refuses_code_that_is_not_the_planned_commit(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    plan_id = approved_plan(project_id, user_id, target_id)
    run_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref="b" * 40, commit_sha="b" * 40)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "not the commit that was planned" in run.error
    assert tool_runs(docker) == []


def test_apply_refuses_a_plan_whose_content_changed(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    plan_id = approved_plan(project_id, user_id, target_id)
    with database._factory()() as db:
        db.get(IacRun, plan_id).plan_digest = "f" * 64
        db.commit()
    run_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "does not match the approved one" in run.error
    assert tool_runs(docker) == []


def test_apply_fails_cleanly_when_the_plan_was_removed(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    run_id = make_run(project_id, user_id, target_id, action="apply", ref=SHA, commit_sha=SHA)
    runner.run_iac(run_id)
    assert "no longer stored" in reload(IacRun, run_id).error


def test_unreadable_state_fails_without_running_anything(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id)
    with database._factory()() as db:
        db.add(IacState(target_id=target_id, data_encrypted=crypto.encrypt("x", key="another key")))
        db.commit()
    run_id = make_run(project_id, user_id, target_id)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "encryption key" in run.error
    assert docker.calls == []


def test_a_timeout_is_reported(runner, docker, project):
    from app.services.runner import CommandTimeout

    project_id, user_id = project
    docker.raise_on[("git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-C")] = CommandTimeout()
    run_id = make_run(project_id, user_id, make_target(project_id))
    runner.run_iac(run_id)
    assert "took too long" in reload(IacRun, run_id).error


def test_unknown_runs_are_ignored(runner, docker):
    runner.run_iac(uuid.uuid4())
    assert docker.calls == []


# ---- ansible -----------------------------------------------------------------------------------


def ansible_args(docker):
    (call,) = tool_runs(docker)
    return call


def test_ansible_missing_inventory_fails_clearly(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id, "ansible", inventory="hosts.ini")  # the fake checkout has none
    run_id = make_run(project_id, user_id, target_id)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "inventory hosts.ini does not exist" in run.error
    assert tool_runs(docker) == []


def test_ansible_plan_and_apply(runner, docker, project, monkeypatch):
    project_id, user_id = project
    target_id = make_target(project_id, "ansible")
    plan_id = make_run(project_id, user_id, target_id)
    runner.run_iac(plan_id)

    plan = reload(IacRun, plan_id)
    assert plan.status == "succeeded" and plan.has_changes is True and plan.summary == "2 task(s) would change"
    assert plan.plan_digest == iac.ansible_digest(SHA, "infra", "site.yml", None)
    call = ansible_args(docker)
    assert "--check" in call and "--diff" in call
    assert call[call.index("--entrypoint") + 1] == "sh"
    # The playbook is an argument of the script, never part of the shell text.
    script = call[call.index("-c") + 1]
    assert "site.yml" not in script and call[call.index("-c") + 2] == get_settings().ansible_core_requirement
    assert call[call.index("-c") + 3] == "site.yml"
    assert "-v" in call and not any("docker.sock" in a for a in call)

    docker.calls.clear()
    apply_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(apply_id)
    applied = reload(IacRun, apply_id)
    assert applied.status == "succeeded" and applied.summary == "2 task(s) changed"
    assert "--check" not in ansible_args(docker)


def test_ansible_failures_are_reported(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id, "ansible")
    docker.recap = "web : ok=1 changed=0 unreachable=0 failed=1 skipped=0 rescued=0 ignored=0"
    docker.ansible_code = 2
    run_id = make_run(project_id, user_id, target_id)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "ansible-playbook failed" in run.error and run.plan_digest is None


def test_ansible_unreachable_hosts_fail_even_if_the_exit_code_is_zero(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id, "ansible")
    docker.recap = "web : ok=0 changed=0 unreachable=1 failed=0 skipped=0 rescued=0 ignored=0"
    run_id = make_run(project_id, user_id, target_id)
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and run.plan_digest is None


def test_ansible_without_a_recap_is_not_a_success(runner, docker, project):
    project_id, user_id = project
    target_id = make_target(project_id, "ansible")
    docker.recap = "something unexpected"
    run_id = make_run(project_id, user_id, target_id)
    runner.run_iac(run_id)
    assert "did not report a result" in reload(IacRun, run_id).error


# ---- kubernetes ---------------------------------------------------------------------------------


def kubectl_calls(docker):
    return [a[a.index("kubectl") + 1:] for a in docker.ran("docker", "exec") if "kubectl" in a and "get" not in a]


def k8s_target(project_id):
    return make_target(project_id, "kubernetes", environment="k8s-local")


def test_kubernetes_plan_is_a_diff_and_never_starts_a_tool_container(runner, docker, project):
    project_id, user_id = project
    run_id = make_run(project_id, user_id, k8s_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "succeeded" and run.has_changes is True
    assert run.summary == "2 resource(s) would change"
    assert run.plan_digest == iac.ansible_digest(SHA, "infra", "kubernetes:destroy=False", None)
    (call,) = kubectl_calls(docker)
    assert call[0] == "diff" and "-R" in call and call[call.index("-f") + 1].startswith("/tmp/atlas-")
    assert tool_runs(docker) == []
    # the manifests went into the cluster container and were removed again
    copies = [a for a in docker.ran("docker", "cp") if a[3].startswith("abc123:/tmp/atlas-")]
    assert copies and all(c == copies[0] for c in copies)  # the fake logs a copy twice
    assert any(a[:3] == ["docker", "exec", "abc123"] and a[3:5] == ["rm", "-rf"] for a in docker.ran("docker", "exec"))


def test_kubernetes_plan_without_changes(runner, docker, project):
    project_id, user_id = project
    docker.kubectl["diff"] = (0, [])
    run_id = make_run(project_id, user_id, k8s_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "succeeded" and run.has_changes is False and run.summary.startswith("No changes")


def test_kubernetes_plan_for_a_namespace_that_does_not_exist_yet(runner, docker, project):
    project_id, user_id = project
    docker.kubectl["diff"] = (2, ['Error from server (NotFound): namespaces "demo" not found'])
    run_id = make_run(project_id, user_id, k8s_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "succeeded" and run.has_changes is True
    assert run.summary.startswith("2 resource(s) would be created")
    assert any("--dry-run=client" in c for c in kubectl_calls(docker))


def test_kubernetes_diff_errors_fail_the_plan(runner, docker, project):
    project_id, user_id = project
    docker.kubectl["diff"] = (2, ['error: error validating "x.yaml": unknown field "replica"'])
    run_id = make_run(project_id, user_id, k8s_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "kubectl diff failed" in run.error and run.plan_digest is None


def test_kubernetes_apply_counts_only_what_changed(runner, docker, project):
    project_id, user_id = project
    target_id = k8s_target(project_id)
    plan_id = make_run(project_id, user_id, target_id, status="succeeded", has_changes=True, commit_sha=SHA)
    apply_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(apply_id)
    run = reload(IacRun, apply_id)
    assert run.status == "succeeded" and run.summary == "2 resource(s) changed"
    (call,) = kubectl_calls(docker)
    assert call[0] == "apply" and not any(a.startswith("--dry-run") for a in call)


def test_kubernetes_failed_apply_says_changes_may_have_been_made(runner, docker, project):
    project_id, user_id = project
    docker.kubectl["apply"] = (1, ["deployment.apps/web created", "error: the server rejected the service"])
    target_id = k8s_target(project_id)
    plan_id = make_run(project_id, user_id, target_id, status="succeeded", has_changes=True, commit_sha=SHA)
    apply_id = make_run(project_id, user_id, target_id, action="apply", plan_run_id=plan_id, ref=SHA, commit_sha=SHA)
    runner.run_iac(apply_id)
    run = reload(IacRun, apply_id)
    assert run.status == "failed" and "some changes may have been made" in run.error


def test_kubernetes_destroy_plan_and_apply_use_delete(runner, docker, project):
    project_id, user_id = project
    target_id = k8s_target(project_id)
    plan_id = make_run(project_id, user_id, target_id, destroy=True)
    runner.run_iac(plan_id)
    plan = reload(IacRun, plan_id)
    assert plan.summary == "2 resource(s) would be deleted" and plan.has_changes is True
    assert plan.plan_digest == iac.ansible_digest(SHA, "infra", "kubernetes:destroy=True", None)
    assert plan.plan_digest != iac.ansible_digest(SHA, "infra", "kubernetes:destroy=False", None)
    (call,) = kubectl_calls(docker)
    assert call[:2] == ["delete", "--dry-run=server"]

    docker.calls.clear()
    apply_id = make_run(project_id, user_id, target_id, action="apply", destroy=True, plan_run_id=plan_id,
                        ref=SHA, commit_sha=SHA)
    runner.run_iac(apply_id)
    applied = reload(IacRun, apply_id)
    assert applied.status == "succeeded" and applied.summary == "2 resource(s) deleted"
    (call,) = kubectl_calls(docker)
    assert call[0] == "delete" and "--ignore-not-found" in call and not any(a.startswith("--dry-run") for a in call)


def test_kubernetes_needs_a_running_cluster(runner, docker, project):
    project_id, user_id = project
    docker.emulator_running = False
    run_id = make_run(project_id, user_id, k8s_target(project_id))
    runner.run_iac(run_id)
    run = reload(IacRun, run_id)
    assert run.status == "failed" and "cluster is not running" in run.error and "scripts/k8s" in run.error
    assert kubectl_calls(docker) == [] and docker.ran("docker", "cp") == []


def test_cluster_snapshot_is_none_without_a_cluster_and_reduced_with_one(runner, docker):
    docker.emulator_running = False
    assert runner.collect_cluster() is None
    docker.emulator_running = True
    docker.cluster_json = '{"items": [{"kind": "Node", "metadata": {"name": "n1"}, "status": {"conditions": [{"type": "Ready", "status": "True"}], "nodeInfo": {"kubeletVersion": "v1.34"}}}]}'
    snapshot = runner.collect_cluster()
    assert snapshot["nodes"] == [{"name": "n1", "ready": True, "version": "v1.34"}]
    docker.cluster_json = "not json"
    assert runner.collect_cluster() is None
