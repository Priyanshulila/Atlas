"""Failed-login throttling, kept in Redis so it survives API restarts."""

import redis

from app.core.config import get_settings


class TooManyAttempts(Exception):
    pass


def _key(email: str) -> str:
    return f"atlas:login-failures:{email}"


def ensure_allowed(client: redis.Redis, email: str) -> None:
    count = client.get(_key(email))
    if count is not None and int(count) >= get_settings().login_max_attempts:
        raise TooManyAttempts


def record_failure(client: redis.Redis, email: str) -> None:
    pipe = client.pipeline()
    pipe.incr(_key(email))
    pipe.expire(_key(email), get_settings().login_window_seconds, nx=True)
    pipe.execute()


def reset(client: redis.Redis, email: str) -> None:
    client.delete(_key(email))
