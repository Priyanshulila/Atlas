import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core import security
from app.core.config import get_settings
from app.models import Project, Role, User
from app.services import projects


def test_password_round_trip_and_hash_is_not_plaintext():
    hashed = security.hash_password("correct horse battery")
    assert "correct horse" not in hashed
    assert hashed.startswith("$argon2id$")
    assert security.verify_password("correct horse battery", hashed)
    assert not security.verify_password("wrong", hashed)


def test_same_password_gets_different_hashes():
    assert security.hash_password("same-password-1") != security.hash_password("same-password-1")


def test_missing_account_never_verifies():
    assert not security.verify_password("anything", None)
    assert not security.verify_password("atlas-timing-equaliser", None)


def test_token_round_trip():
    user_id = uuid.uuid4()
    token, lifetime = security.create_access_token(user_id)
    assert lifetime == get_settings().access_token_minutes * 60
    assert security.decode_access_token(token) == user_id


def _forge(**overrides):
    payload = {
        "sub": str(uuid.uuid4()),
        "exp": datetime.now(UTC) + timedelta(minutes=5),
        **overrides,
    }
    return jwt.encode(payload, get_settings().jwt_secret.get_secret_value(), algorithm="HS256")


def test_expired_token_is_rejected():
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(_forge(exp=datetime.now(UTC) - timedelta(seconds=1)))


def test_token_signed_with_another_key_is_rejected():
    token = jwt.encode({"sub": str(uuid.uuid4()), "exp": 9999999999}, "x" * 40, algorithm="HS256")
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(token)


def test_unsigned_token_is_rejected():
    token = jwt.encode({"sub": str(uuid.uuid4()), "exp": 9999999999}, None, algorithm="none")
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(token)


def test_token_without_expiry_or_with_bad_subject_is_rejected():
    secret = get_settings().jwt_secret.get_secret_value()
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(jwt.encode({"sub": str(uuid.uuid4())}, secret, algorithm="HS256"))
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(_forge(sub="not-a-uuid"))


def make_user(role: Role) -> User:
    return User(id=uuid.uuid4(), role=role.value)


@pytest.mark.parametrize(
    ("role", "owns", "allowed"),
    [
        (Role.ADMIN, False, True),
        (Role.DEVELOPER, True, True),
        (Role.DEVELOPER, False, False),
        (Role.VIEWER, True, False),
        (Role.VIEWER, False, False),
    ],
)
def test_project_modify_permission(role, owns, allowed):
    user = make_user(role)
    project = Project(owner_id=user.id if owns else uuid.uuid4())
    assert projects.can_modify(user, project) is allowed


def test_only_admins_and_developers_create_projects():
    assert projects.can_create(make_user(Role.ADMIN))
    assert projects.can_create(make_user(Role.DEVELOPER))
    assert not projects.can_create(make_user(Role.VIEWER))
