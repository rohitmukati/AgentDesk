"""Account and persistent refresh-session operations."""
from datetime import datetime, timezone
from functools import lru_cache

from supabase import Client, create_client

from app.core.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL
from app.core.security import hash_password, verify_password


@lru_cache(maxsize=1)
def get_auth_client() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured in .env"
        )
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def register_user(email: str, password: str) -> dict:
    email = email.strip().lower()
    if not email or not password:
        raise ValueError("Email and password are required.")

    client = get_auth_client()
    existing = (
        client.table("app_users").select("id").eq("email", email).limit(1).execute()
    )
    if existing.data:
        raise ValueError("An account with this email already exists. Sign in instead.")

    result = client.table("app_users").insert({
        "email": email,
        "password_hash": hash_password(password),
    }).execute()
    if not result.data:
        raise RuntimeError("Could not create the user account.")
    user = result.data[0]
    return {"id": user["id"], "email": user["email"]}


def authenticate_user(email: str, password: str) -> dict | None:
    email = email.strip().lower()
    if not email or not password:
        return None
    result = (
        get_auth_client()
        .table("app_users")
        .select("id, email, password_hash")
        .eq("email", email)
        .limit(1)
        .execute()
    )
    if not result.data:
        return None
    user = result.data[0]
    if not verify_password(password, user["password_hash"]):
        return None
    return {"id": user["id"], "email": user["email"]}


def create_refresh_session(user_id: str, token_hash: str, expires_at: datetime) -> None:
    """Store only a hash of the opaque refresh token, never the raw cookie value."""
    result = get_auth_client().table("auth_sessions").insert({
        "user_id": str(user_id),
        "token_hash": token_hash,
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
    }).execute()
    if not result.data:
        raise RuntimeError("Could not create a persistent login session.")


def rotate_refresh_session(
    old_token_hash: str,
    new_token_hash: str,
    expires_at: datetime,
) -> dict | None:
    """Atomically rotate a refresh token, then return the associated account."""
    client = get_auth_client()
    rotated = client.rpc("rotate_auth_session", {
        "p_old_token_hash": old_token_hash,
        "p_new_token_hash": new_token_hash,
        "p_new_expires_at": expires_at.astimezone(timezone.utc).isoformat(),
    }).execute()
    rows = rotated.data or []
    if not rows:
        return None
    user_id = rows[0].get("user_id")
    if not user_id:
        return None
    account = (
        client.table("app_users")
        .select("id, email")
        .eq("id", str(user_id))
        .limit(1)
        .execute()
    )
    if not account.data:
        return None
    user = account.data[0]
    return {"id": user["id"], "email": user["email"]}


def revoke_refresh_session(token_hash: str) -> None:
    """Revoke a single refresh session; safe to call during best-effort logout."""
    get_auth_client().table("auth_sessions").update({
        "revoked_at": datetime.now(timezone.utc).isoformat(),
    }).eq("token_hash", token_hash).execute()
