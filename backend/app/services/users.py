"""User accounts. Raises domain errors; the API layer turns them into HTTP responses."""

import uuid
from datetime import UTC, datetime

import redis
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password, verify_password
from app.models import Role, User
from app.services import ratelimit


class EmailTaken(Exception):
    pass


class RegistrationClosed(Exception):
    pass


class LastAdmin(Exception):
    """The change would leave the platform without an active administrator."""


class NotFound(Exception):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def create_user(
    db: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    role: Role | None = None,
    self_registration: bool = False,
) -> User:
    """The very first account becomes the administrator. Self-registered ones are viewers."""
    email = normalize_email(email)
    # Serialise creation, so two simultaneous "first" registrations cannot both become admin.
    db.execute(text("SELECT pg_advisory_xact_lock(7101)"))
    is_first = db.scalar(select(func.count()).select_from(User)) == 0

    if is_first:
        role = Role.ADMIN
    elif self_registration:
        if not get_settings().registration_enabled:
            raise RegistrationClosed
        role = Role.VIEWER
    role = role or Role.VIEWER

    user = User(
        email=email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=role.value,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise EmailTaken from error
    return user


def authenticate(db: Session, cache: redis.Redis, email: str, password: str) -> User | None:
    """Returns the user, or None for any failure (the caller must not say which)."""
    email = normalize_email(email)
    ratelimit.ensure_allowed(cache, email)

    user = db.scalar(select(User).where(User.email == email))
    valid = verify_password(password, user.password_hash if user else None)
    if not (user and valid and user.is_active):
        ratelimit.record_failure(cache, email)
        return None

    ratelimit.reset(cache, email)
    user.last_login_at = datetime.now(UTC)
    db.commit()
    return user


def list_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).order_by(User.created_at)))


def update_user(
    db: Session, user_id: uuid.UUID, *, role: Role | None, is_active: bool | None
) -> User:
    db.execute(text("SELECT pg_advisory_xact_lock(7102)"))
    user = db.get(User, user_id)
    if user is None:
        raise NotFound

    stays_active_admin = (role or user.role) == Role.ADMIN and (
        user.is_active if is_active is None else is_active
    )
    if user.role == Role.ADMIN and user.is_active and not stays_active_admin:
        others = db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == Role.ADMIN, User.is_active, User.id != user.id)
        )
        if not others:
            db.rollback()
            raise LastAdmin

    if role is not None:
        user.role = role.value
    if is_active is not None:
        user.is_active = is_active
    db.commit()
    return user
