import uuid
from datetime import UTC, datetime

import pytest

from app.services import containers

PROJECT = str(uuid.uuid4())


def ps_line(ident="abc123def456", name="web", image="nginx:1", state="running", status="Up 2 hours",
            ports="127.0.0.1:18080->80/tcp", created="2026-12-15 09:00:00 +0000 UTC",
            managed="", project="", compose="", cloud=""):
    return "\t".join([ident, name, image, state, status, ports, created, managed, project, compose, cloud])


@pytest.mark.parametrize(
    "text,expected",
    [
        ("12.5MiB", int(12.5 * 1024**2)),
        ("1GiB", 1024**3),
        ("512MB", 512 * 1000**2),
        ("0B", 0),
        ("  3.2 kB ", 3200),
        ("--", None),
        ("", None),
        ("12", None),
        ("5 parsecs", None),
    ],
)
def test_parse_size(text, expected):
    assert containers.parse_size(text) == expected


@pytest.mark.parametrize("text,expected", [("0.05%", 0.05), ("123.4%", 123.4), (" 7% ", 7.0), ("--", None), ("", None)])
def test_parse_percent(text, expected):
    assert containers.parse_percent(text) == expected


def test_parse_ps_reads_fields_and_flags_atlas_containers():
    out = "\n".join(
        [
            ps_line(),
            ps_line("111111111111", "atlas-app-1", "app:1", managed="true", project=PROJECT),
            ps_line("222222222222", "db", "postgres", state="exited", status="Exited (0) 2 days ago", ports="",
                    compose="atlas"),
        ]
    )
    web, app, db = containers.parse_ps(out)
    assert web["managed"] is False and web["project_id"] is None and web["compose_project"] is None
    assert app["managed"] is True and app["project_id"] == PROJECT
    assert db["state"] == "exited" and db["compose_project"] == "atlas" and db["ports"] == ""


def test_a_managed_label_other_than_true_does_not_count():
    (row,) = containers.parse_ps(ps_line(managed="TRUE", project=PROJECT))
    assert row["managed"] is False and row["project_id"] is None


def test_a_garbage_project_label_is_dropped_not_trusted():
    (row,) = containers.parse_ps(ps_line(managed="true", project="../../etc"))
    assert row["managed"] is True and row["project_id"] is None


def test_cloud_emulators_are_recognised_by_their_label_only():
    rows = containers.parse_ps("\n".join([
        ps_line(name="moto", cloud="aws"),
        ps_line(name="x", cloud="gcp"),
        ps_line(name="y", cloud="azure"),
        ps_line(name="z", cloud="something-else"),
        ps_line(name="plain"),
    ]))
    assert [r["cloud"] for r in rows] == ["aws", "gcp", "azure", None, None]


def test_malformed_lines_are_skipped():
    assert containers.parse_ps("garbage\n\nonly\ttwo\n") == []


def test_only_the_first_name_is_used():
    (row,) = containers.parse_ps(ps_line(name="a,b"))
    assert row["name"] == "a"


def test_snapshot_adds_usage_to_running_containers_only_and_sorts_managed_first():
    ps = "\n".join(
        [
            ps_line("aaaaaaaaaaaa", "zeta"),
            ps_line("bbbbbbbbbbbb", "stopped", state="exited"),
            ps_line("cccccccccccc", "atlas-app-x", managed="true", project=PROJECT),
        ]
    )
    stats = "aaaaaaaaaaaa\t1.50%\t10MiB / 1GiB\ncccccccccccc\t0.00%\t3MiB / 512MiB\nbbbbbbbbbbbb\t--\t0B / 0B"
    snapshot = containers.build_snapshot(ps, stats, datetime(2026, 12, 15, tzinfo=UTC))
    names = [c["name"] for c in snapshot["containers"]]
    assert names == ["atlas-app-x", "stopped", "zeta"]
    by_name = {c["name"]: c for c in snapshot["containers"]}
    assert by_name["zeta"]["cpu_percent"] == 1.5 and by_name["zeta"]["memory_limit_bytes"] == 1024**3
    assert by_name["atlas-app-x"]["memory_bytes"] == 3 * 1024**2
    assert by_name["stopped"]["cpu_percent"] is None  # not running: stats ignored
    assert snapshot["taken_at"].startswith("2026-12-15")


def test_snapshot_survives_empty_output():
    assert containers.build_snapshot("", "")["containers"] == []


def test_a_container_is_only_found_with_labels_and_the_right_name():
    project_id = uuid.uuid4()
    name = f"atlas-app-{project_id.hex[:12]}"
    good = {"managed": True, "project_id": str(project_id), "name": name}
    snapshot = {"containers": [
        {"managed": False, "project_id": None, "name": name},                       # same name, no label
        {"managed": True, "project_id": str(uuid.uuid4()), "name": name},           # another project's
        {"managed": True, "project_id": str(project_id), "name": "something-else"},  # wrong name
        good,
    ]}
    assert containers.find_for_project(snapshot, project_id) is good
    assert containers.find_for_project({"containers": snapshot["containers"][:3]}, project_id) is None
