import logging

import redis
from fastapi import APIRouter, HTTPException, Request, status

from app.api.deps import DB, CurrentUser
from app.api.schemas import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.core.security import create_access_token
from app.services import audit, clients, ratelimit, users

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, db: DB, request: Request):
    """The first account becomes the administrator; later ones are viewers."""
    ip = request.client.host if request.client else None
    try:
        created = users.create_user(
            db,
            email=body.email,
            full_name=body.full_name,
            password=body.password,
            self_registration=True,
        )
    except users.RegistrationClosed:
        _note(db, "auth.register", body.email, 403, ip)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is closed") from None
    except users.EmailTaken:
        _note(db, "auth.register", body.email, 409, ip)
        raise HTTPException(status.HTTP_409_CONFLICT, "That email is already registered") from None
    _note(db, "auth.register", created.email, 201, ip, created.id)
    return created


def _note(db, action: str, email: str, status_code: int, ip: str | None, user_id=None) -> None:
    """Sign-in events carry the e-mail typed (never the password). A failed write is only logged."""
    try:
        audit.record(
            db, action=action, actor_id=user_id, actor_email=email.strip().lower()[:254], status=status_code, ip=ip
        )
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("could not write an audit event for %s", action)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: DB, request: Request):
    ip = request.client.host if request.client else None
    try:
        user = users.authenticate(db, clients.get_redis(), body.email, body.password)
    except ratelimit.TooManyAttempts:
        _note(db, "auth.login", body.email, 429, ip)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again later."
        ) from None
    except redis.RedisError:
        # Without Redis the throttle cannot work, so refuse rather than allow unlimited guessing.
        logger.exception("login throttle unavailable")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Login is unavailable") from None
    if user is None:
        _note(db, "auth.login", body.email, 401, ip)
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _note(db, "auth.login", user.email, 200, ip, user.id)
    token, expires_in = create_access_token(user.id)
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user
