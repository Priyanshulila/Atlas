"""Encryption of secrets stored in the database (GitHub tokens, webhook secrets)."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class DecryptionFailed(Exception):
    """Wrong key (for example after restoring on another computer) or damaged data."""


def _fernet(key: str | None = None) -> Fernet:
    secret = key if key is not None else get_settings().encryption_key.get_secret_value()
    # Any long random secret works; Fernet needs exactly 32 url-safe base64 bytes.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def encrypt(plaintext: str, key: str | None = None) -> str:
    return _fernet(key).encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str, key: str | None = None) -> str:
    try:
        return _fernet(key).decrypt(ciphertext.encode()).decode()
    except InvalidToken as error:
        raise DecryptionFailed from error
