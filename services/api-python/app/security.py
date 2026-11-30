"""Password hashing, session tokens, CSRF, and secret-at-rest encryption."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, Response

from .db import db_session, now_iso
from .settings import settings

SESSION_COOKIE = "df_session"
CSRF_COOKIE = "df_csrf"

_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _fernet() -> Fernet:
    material = (settings.secret_master_key or settings.session_secret or "datafoundry-local-dev").encode()
    key = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(key)


def encrypt_secret(payload: dict[str, Any]) -> str:
    return _fernet().encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> dict[str, Any]:
    try:
        raw = _fernet().decrypt(ciphertext.encode("utf-8"))
    except InvalidToken as exc:  # pragma: no cover - misconfigured key
        raise HTTPException(status_code=500, detail={"code": "SECRET_DECRYPT_FAILED", "message": "Cannot decrypt secret."}) from exc
    return json.loads(raw.decode("utf-8"))


def write_secret(user_id: str, workspace_id: str, ref: str, payload: dict[str, Any]) -> str:
    ciphertext = encrypt_secret(payload)
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO secrets (ref, user_id, workspace_id, ciphertext, created_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(ref) DO UPDATE SET ciphertext = excluded.ciphertext
            """,
            (ref, user_id, workspace_id, ciphertext, now_iso()),
        )
    return ref


def read_secret(user_id: str, ref: str | None) -> dict[str, Any]:
    if not ref:
        return {}
    with db_session() as conn:
        row = conn.execute(
            "SELECT ciphertext FROM secrets WHERE ref = ? AND user_id = ?", (ref, user_id)
        ).fetchone()
    return decrypt_secret(row["ciphertext"]) if row else {}


def set_auth_cookies(response: Response, session_token: str, csrf_token: str, max_age: int) -> None:
    response.set_cookie(SESSION_COOKIE, session_token, max_age=max_age, httponly=True, samesite="lax", path="/")
    response.set_cookie(CSRF_COOKIE, csrf_token, max_age=max_age, httponly=True, samesite="lax", path="/")


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def create_session(user_id: str) -> tuple[str, str, int]:
    token = new_token()
    csrf = new_token()
    ttl = settings.session_ttl_seconds
    expires = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
    with db_session() as conn:
        conn.execute(
            "INSERT INTO auth_sessions (token_hash, user_id, csrf_token, created_at, expires_at) VALUES (?,?,?,?,?)",
            (token_hash(token), user_id, csrf, now_iso(), expires),
        )
    return token, csrf, ttl


def current_identity(request: Request) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "Authentication required."})
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT s.token_hash, s.csrf_token, s.expires_at, u.id AS user_id, u.email, u.display_name
            FROM auth_sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash(token),),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "Authentication required."})
        if row["expires_at"] < now_iso():
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (row["token_hash"],))
            raise HTTPException(status_code=401, detail={"code": "SESSION_EXPIRED", "message": "Session expired."})
        workspace = conn.execute(
            "SELECT id, name FROM workspaces WHERE user_id = ? ORDER BY created_at LIMIT 1",
            (row["user_id"],),
        ).fetchone()
    return {
        "user_id": row["user_id"],
        "email": row["email"],
        "display_name": row["display_name"] or row["email"].split("@")[0],
        "csrf_token": row["csrf_token"],
        "workspace_id": workspace["id"] if workspace else f"personal-{row['user_id']}",
        "workspace_name": workspace["name"] if workspace else "Personal",
    }


def require_csrf(request: Request, identity: dict[str, Any]) -> None:
    if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
        provided = request.headers.get("x-csrf-token") or ""
        if not provided or not secrets.compare_digest(provided, identity["csrf_token"]):
            raise HTTPException(status_code=403, detail={"code": "CSRF_INVALID", "message": "Invalid CSRF token."})
