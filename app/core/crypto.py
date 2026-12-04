"""Encryption at rest for user-supplied API keys (Fernet = AES-128-CBC + HMAC-SHA256)."""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core import config


class EncryptionNotConfigured(RuntimeError):
    pass


def _fernet() -> MultiFernet:
    raw = (config.API_KEY_ENCRYPTION_KEY or "").strip()
    if not raw:
        raise EncryptionNotConfigured(
            "API_KEY_ENCRYPTION_KEY is not set. Generate one with: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    try:
        return MultiFernet([Fernet(part.strip().encode()) for part in raw.split(",") if part.strip()])
    except (ValueError, TypeError) as exc:
        raise EncryptionNotConfigured("API_KEY_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def encrypt_secret(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return None
