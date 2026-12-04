"""JWT creation and validation helpers for API authentication."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt

from app.core.config import (
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES,
    JWT_AUDIENCE,
    JWT_ISSUER,
    JWT_SECRET_KEY,
)

ALGORITHM = "HS256"


def _get_secret() -> str:
    secret = (JWT_SECRET_KEY or "").strip()
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY must be configured with at least 32 bytes of random secret material."
        )
    if JWT_ACCESS_TOKEN_EXPIRE_MINUTES < 1:
        raise RuntimeError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be at least 1.")
    return secret


def create_access_token(user: dict) -> str:
    """Create a short-lived signed access token for a successfully authenticated user."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user["id"]),
        "email": str(user["email"]),
        "token_type": "access",
        "iat": now,
        "exp": expires_at,
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "jti": str(uuid4()),
    }
    return jwt.encode(payload, _get_secret(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Verify signature, fixed algorithm, issuer, audience, type and expiry."""
    payload = jwt.decode(
        token,
        _get_secret(),
        algorithms=[ALGORITHM],
        issuer=JWT_ISSUER,
        audience=JWT_AUDIENCE,
        options={"require": ["sub", "iat", "exp", "iss", "aud", "token_type"]},
    )
    if payload.get("token_type") != "access":
        raise jwt.InvalidTokenError("Invalid token type.")
    if not payload.get("sub"):
        raise jwt.InvalidTokenError("Token subject is missing.")
    return payload
