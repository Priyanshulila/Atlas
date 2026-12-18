import pytest

from app.services import iac
from app.services.iac import TargetInput, clean_target


def tf(**changes):
    return TargetInput(**{"name": "network", "tool": "terraform", **changes})


def ans(**changes):
    return TargetInput(**{"name": "web", "tool": "ansible", "playbook": "site.yml", **changes})


def test_a_terraform_target_is_cleaned():
    cleaned = clean_target(tf(name="  Network ", directory=" infra/prod "))
    assert (cleaned.name, cleaned.directory, cleaned.playbook, cleaned.inventory) == ("network", "infra/prod", None, None)


def test_an_empty_directory_means_the_repository_root():
    assert clean_target(tf(directory="")).directory == "."


@pytest.mark.parametrize("name", ["", "-a", "a-", "A B", "a_b", "x" * 41, "a/b", "../x"])
def test_bad_names_are_refused(name):
    with pytest.raises(ValueError):
        clean_target(tf(name=name))


@pytest.mark.parametrize("directory", ["/etc", "../x", "a/../../b", "-rf", "a b", "a;b", "x" * 201, "a//b"])
def test_bad_directories_are_refused(directory):
    with pytest.raises(ValueError):
        clean_target(tf(directory=directory))


def test_environments():
    assert clean_target(tf()).environment == "none"
    assert clean_target(tf(environment="aws-local")).environment == "aws-local"
    assert clean_target(tf(environment="gcp-local")).environment == "gcp-local"
    for bad in ("azure-local", "aws", "prod", "../x"):
        with pytest.raises(ValueError):
            clean_target(tf(environment=bad))


def test_ansible_cannot_use_a_cloud_emulator_environment():
    with pytest.raises(ValueError):
        clean_target(ans(environment="aws-local"))


def kube(**kw):
    return TargetInput(**{"name": "web", "tool": "kubernetes", "directory": "k8s", "environment": "k8s-local", **kw})


def test_kubernetes_targets_must_use_the_local_cluster():
    assert clean_target(kube()).environment == "k8s-local"
    for bad in ("none", "aws-local"):
        with pytest.raises(ValueError):
            clean_target(kube(environment=bad))
    for extra in ({"playbook": "site.yml"}, {"inventory": "hosts"}):
        with pytest.raises(ValueError):
            clean_target(kube(**extra))


def test_the_cluster_environment_is_for_kubernetes_only():
    for target in (tf(environment="k8s-local"), ans(environment="k8s-local")):
        with pytest.raises(ValueError):
            clean_target(target)


def test_unknown_tools_are_refused():
    with pytest.raises(ValueError):
        clean_target(tf(tool="pulumi"))


def test_terraform_targets_cannot_have_playbooks_or_inventories():
    for extra in ({"playbook": "site.yml"}, {"inventory": "hosts"}):
        with pytest.raises(ValueError):
            clean_target(tf(**extra))


def test_ansible_needs_a_yaml_playbook():
    assert clean_target(ans(inventory="hosts.ini")).inventory == "hosts.ini"
    for playbook in (None, "", "site.sh", "site.yml.bak", "../site.yml", "-e.yml"):
        with pytest.raises(ValueError):
            clean_target(ans(playbook=playbook))


def test_inventory_paths_are_checked_like_other_paths():
    with pytest.raises(ValueError):
        clean_target(ans(inventory="../hosts"))


def test_ansible_digest_covers_commit_and_what_runs():
    base = iac.ansible_digest("a" * 40, ".", "site.yml", None)
    assert base == iac.ansible_digest("a" * 40, ".", "site.yml", None)
    assert base != iac.ansible_digest("b" * 40, ".", "site.yml", None)
    assert base != iac.ansible_digest("a" * 40, ".", "other.yml", None)
    assert base != iac.ansible_digest("a" * 40, ".", "site.yml", "hosts")
    assert base != iac.ansible_digest("a" * 40, "sub", "site.yml", None)
