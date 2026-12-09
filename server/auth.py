import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

SECRET_KEY = os.environ.get("LBD_SECRET_KEY", "local-business-directory-dev-secret-2026")
SESSION_COOKIE_NAME = "lbd_session"
SESSION_TTL_DAYS = 7


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    ).hex()
    return f"pbkdf2_sha256$120000${salt}${derived}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        scheme, iter_str, salt, expected = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        derived = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        ).hex()
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def _sign_token(raw_token: str) -> str:
    sig = hmac.new(
        SECRET_KEY.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{raw_token}.{sig}"


def verify_signed_token(signed_token: str) -> str | None:
    """Verify the HMAC signature on a session cookie value and return the raw token."""
    if not signed_token or "." not in signed_token:
        return None
    raw_token, sig = signed_token.rsplit(".", 1)
    expected = hmac.new(
        SECRET_KEY.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if hmac.compare_digest(sig, expected):
        return raw_token
    return None


def create_session(conn, user_id: int) -> str:
    """Create a persistent session row and return the signed token."""
    raw_token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)).isoformat()
    conn.execute(
        "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
        (raw_token, user_id, expires_at),
    )
    conn.commit()
    return _sign_token(raw_token)


def get_user_by_session(conn, signed_token: str | None) -> dict | None:
    """Resolve the authenticated user from a signed session token."""
    raw_token = verify_signed_token(signed_token or "")
    if not raw_token:
        return None
    row = conn.execute(
        """
        SELECT u.id, u.name, u.email, u.role, u.campus_affiliation, s.expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ?
        """,
        (raw_token,),
    ).fetchone()
    if not row:
        return None
    try:
        exp = datetime.fromisoformat(row["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            conn.execute("DELETE FROM sessions WHERE token = ?", (raw_token,))
            conn.commit()
            return None
    except Exception:
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role": row["role"],
        "campus_affiliation": row["campus_affiliation"],
    }


def delete_session(conn, signed_token: str | None) -> None:
    raw_token = verify_signed_token(signed_token or "")
    if raw_token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (raw_token,))
        conn.commit()
