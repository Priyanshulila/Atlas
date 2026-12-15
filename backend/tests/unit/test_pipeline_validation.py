import base64

import pytest

from app.services import pipeline
from app.services.runner import Redactor, _git_auth_env


@pytest.mark.parametrize(
    "value",
    ["my-app", "team/web", "ghcr.io/octo/app", "ghcr.io/octo/app/sub", "a.b_c-d"],
)
def test_accepts_image_names(value):
    assert pipeline.validate_image_repo(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "My-App",  # uppercase
        "-app",
        "app:latest",  # tags are chosen by ATLAS
        "app@sha256:abc",
        "docker.io/library/app",  # only ghcr.io is a supported registry
        "my.registry.com/app",
        "evil.example:5000/app",
        "ghcr.io/onlyowner",
        "a b",
        "a" * 201,
    ],
)
def test_rejects_image_names(value):
    with pytest.raises(ValueError):
        pipeline.validate_image_repo(value)


@pytest.mark.parametrize("value", ["Dockerfile", "docker/Dockerfile.prod", ".", "backend", "a/b/c"])
def test_accepts_relative_paths(value):
    assert pipeline.validate_relative_path(value, "x") == value


@pytest.mark.parametrize("value", ["/etc/passwd", "../outside", "a/../../b", "-rf", "a//b", "a b", "a;b", "$HOME"])
def test_rejects_unsafe_paths(value):
    with pytest.raises(ValueError):
        pipeline.validate_relative_path(value, "x")


def test_empty_path_means_current_folder():
    assert pipeline.validate_relative_path("  ", "x") == "."


@pytest.mark.parametrize("value", ["main", "feature/login", "release-1.2", "a" * 40])
def test_accepts_refs(value):
    assert pipeline.validate_ref(value) == value


@pytest.mark.parametrize("value", ["", "-x", "--upload-pack=evil", "a..b", "a//b", "a b", "x;y", "end/", "end."])
def test_rejects_refs(value):
    with pytest.raises(ValueError):
        pipeline.validate_ref(value)


def test_test_command_is_one_line():
    assert pipeline.validate_test_command("  pytest -q  ") == "pytest -q"
    assert pipeline.validate_test_command("   ") is None
    assert pipeline.validate_test_command(None) is None
    with pytest.raises(ValueError):
        pipeline.validate_test_command("a\nb")
    with pytest.raises(ValueError):
        pipeline.validate_test_command("x" * 501)


def test_ports_come_as_a_pair_and_avoid_privileged_ones():
    pipeline.validate_ports(None, None)
    pipeline.validate_ports(80, 18080)
    with pytest.raises(ValueError):
        pipeline.validate_ports(80, None)
    with pytest.raises(ValueError):
        pipeline.validate_ports(None, 18080)
    with pytest.raises(ValueError):
        pipeline.validate_ports(80, 80)  # privileged host port
    with pytest.raises(ValueError):
        pipeline.validate_ports(0, 18080)
    with pytest.raises(ValueError):
        pipeline.validate_ports(80, 70000)


def test_ports_used_by_atlas_are_refused(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "atlas_reserved_ports", "8080,8000")
    with pytest.raises(ValueError, match="used by ATLAS"):
        pipeline.validate_ports(80, 8080)
    pipeline.validate_ports(80, 8081)


def test_ghcr_needs_a_username_and_local_images_drop_it():
    with pytest.raises(ValueError, match="username"):
        pipeline.clean_settings(pipeline.SettingsInput(image_repo="ghcr.io/octo/app"))
    with pytest.raises(ValueError, match="username"):
        pipeline.clean_settings(
            pipeline.SettingsInput(image_repo="ghcr.io/octo/app", registry_username="bad name!")
        )
    pushed = pipeline.clean_settings(
        pipeline.SettingsInput(image_repo="ghcr.io/octo/app", registry_username="octo")
    )
    assert pushed.registry_username == "octo"
    local = pipeline.clean_settings(pipeline.SettingsInput(image_repo="app", registry_username="octo"))
    assert local.registry_username is None


def test_pushes_only_to_ghcr():
    assert pipeline.pushes_to_registry("ghcr.io/octo/app")
    assert not pipeline.pushes_to_registry("app")


def test_redactor_hides_secrets_and_their_base64_form():
    secret = "ghp_supersecretvalue"
    encoded = base64.b64encode(f"x-access-token:{secret}".encode()).decode()
    redact = Redactor([secret, "abc"])  # values shorter than 4 characters are ignored
    assert redact(f"token={secret} header={encoded} abc") == "token=*** header=*** abc"


def test_git_token_goes_in_the_environment_only():
    env = _git_auth_env("ghp_supersecretvalue")
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    assert "GIT_CONFIG_COUNT" not in _git_auth_env(None)
