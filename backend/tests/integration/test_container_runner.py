"""The worker's container steps, with a fake Docker. These prove the label re-check and that only
`docker start` / `docker stop` on the project's own container can ever be issued."""

import os
import uuid

import pytest

from test_runner import (  # noqa: F401
    FakeDocker,
    clean_state,
    configure,
    docker,
    project,
    reload,
    runner,
)

from app.models import ContainerCommand
from app.services import clients, containers, pipeline
from app.services import db as database

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("ATLAS_COMPOSE_PROJECT", "").endswith("-test"),
        reason="empties the user tables; run it with scripts/test.ps1 or scripts/test.sh",
    ),
]


def queue(project_id, user_id, action):
    with database._factory()() as db:
        command = ContainerCommand(project_id=project_id, action=action, requested_by=user_id)
        db.add(command)
        db.commit()
        return command.id


def managed_container(docker, project_id, state="running 0", label=None):
    name = pipeline.container_name(project_id)
    docker.containers[name] = state
    docker.labels[name] = label if label is not None else f"true|{project_id}"
    return name


def test_stop_stops_the_projects_own_container(runner, docker, project):
    project_id, user_id = project
    name = managed_container(docker, project_id)
    command_id = queue(project_id, user_id, "stop")
    runner.run_container_command(command_id)

    command = reload(ContainerCommand, command_id)
    assert command.status == "succeeded" and command.error is None and command.finished_at
    assert docker.ran("docker", "stop", "--time", "10", name)
    assert docker.containers[name] == "exited 0"


def test_start_starts_it(runner, docker, project):
    project_id, user_id = project
    name = managed_container(docker, project_id, state="exited 0")
    command_id = queue(project_id, user_id, "start")
    runner.run_container_command(command_id)
    assert reload(ContainerCommand, command_id).status == "succeeded"
    assert docker.ran("docker", "start", name) and docker.containers[name] == "running 0"


@pytest.mark.parametrize(
    "label",
    [
        "|",  # not labelled at all: somebody else's container that has the same name
        "false|",
        "true|",  # managed but for no project
        f"true|{uuid.uuid4()}",  # managed for another project
    ],
)
def test_a_container_without_the_right_labels_is_never_touched(runner, docker, project, label):
    project_id, user_id = project
    name = managed_container(docker, project_id, label=label)
    command_id = queue(project_id, user_id, "stop")
    runner.run_container_command(command_id)

    command = reload(ContainerCommand, command_id)
    assert command.status == "failed" and "not managed by ATLAS" in command.error
    assert docker.ran("docker", "stop") == [] and docker.ran("docker", "start") == []
    assert docker.containers[name] == "running 0"


def test_a_missing_container_fails_with_advice(runner, docker, project):
    project_id, user_id = project
    command_id = queue(project_id, user_id, "start")
    runner.run_container_command(command_id)
    command = reload(ContainerCommand, command_id)
    assert command.status == "failed" and "Deploy a build first" in command.error


def test_docker_failing_is_reported(runner, docker, project):
    project_id, user_id = project
    managed_container(docker, project_id)
    docker.fail[("docker", "stop")] = 1
    command_id = queue(project_id, user_id, "stop")
    runner.run_container_command(command_id)
    command = reload(ContainerCommand, command_id)
    assert command.status == "failed" and "Stopping the container failed (exit code 1)" in command.error


def test_only_start_and_stop_commands_are_ever_issued(runner, docker, project):
    project_id, user_id = project
    managed_container(docker, project_id)
    for action in ("stop", "start"):
        runner.run_container_command(queue(project_id, user_id, action))
    verbs = {argv[1] for argv in docker.argvs()}
    assert verbs == {"inspect", "stop", "start"}


def test_an_unknown_command_id_is_ignored(runner, docker):
    runner.run_container_command(uuid.uuid4())
    assert docker.calls == []


# ---- the inventory the worker publishes -----------------------------------------------


def test_inventory_lists_containers_and_publishes_them(runner, docker):
    ident = "abcdef123456"
    docker.output[("docker", "ps")] = [
        "\t".join([ident, "atlas-app-x", "app:1", "running", "Up 1 minute", "", "2026-12-15", "true",
                   str(uuid.uuid4()), "", ""])
    ]
    docker.output[("docker", "stats")] = [f"{ident}\t2.50%\t20MiB / 512MiB"]
    snapshot = runner.collect_inventory()
    (item,) = snapshot["containers"]
    assert item["managed"] and item["cpu_percent"] == 2.5 and item["memory_bytes"] == 20 * 1024**2
    # Only read-only listing commands, with no environment or command-line fields requested.
    assert docker.ran("docker", "ps", "--all") and docker.ran("docker", "stats", "--no-stream")
    assert "Config.Env" not in " ".join(" ".join(a) for a in docker.argvs())
    assert "Command" not in containers.PS_FORMAT and "Env" not in containers.PS_FORMAT

    clients.get_redis().delete(containers.SNAPSHOT_KEY)
    containers.publish(snapshot)
    assert containers.read_snapshot()["containers"][0]["name"] == "atlas-app-x"


def test_inventory_returns_nothing_when_docker_fails(runner, docker):
    docker.fail[("docker", "ps")] = 1
    assert runner.collect_inventory() is None
