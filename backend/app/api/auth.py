import logging

import redis
from fastapi import APIRouter, HTTPException, status

from app.api.deps import DB, CurrentUser
from app.api.schemas import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.core.security import create_access_token
from app.services import clients, ratelimit, users

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, db: DB):
    """The first account becomes the administrator; later ones are viewers."""
    try:
        return users.create_user(
            db,
            email=body.email,
            full_name=body.full_name,
            password=body.password,
            self_registration=True,
        )
    except users.RegistrationClosed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is closed") from None
    except users.EmailTaken:
        raise HTTPException(status.HTTP_409_CONFLICT, "That email is already registered") from None


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: DB):
    try:
        user = users.authenticate(db, clients.get_redis(), body.email, body.password)
    except ratelimit.TooManyAttempts:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again later."
        ) from None
    except redis.RedisError:
        # Without Redis the throttle cannot work, so refuse rather than allow unlimited guessing.
        logger.exception("login throttle unavailable")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Login is unavailable") from None
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(user.id)
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user
