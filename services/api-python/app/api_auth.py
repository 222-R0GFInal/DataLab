"""Auth endpoints mirroring the TypeScript API contract."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Request, Response

from .db import db_session, now_iso, seed_demo_datasource
from .security import (
    current_identity,
    hash_password,
    new_token,
    set_auth_cookies,
    clear_auth_cookies,
    token_hash,
    verify_password,
)
from .settings import settings

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
me_router = APIRouter(prefix="/api/v1", tags=["me"])


def ok(data: Any, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"success": True, "data": data}
    if meta:
        payload["meta"] = meta
    return payload


def user_dto(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["user_id"] if "user_id" in row else row["id"],
        "email": row["email"],
        "displayName": row.get("display_name") or row["email"].split("@")[0],
    }


@router.get("/status")
def auth_status() -> dict[str, Any]:
    return ok(
        {
            "publicBaseUrl": settings.public_base_url,
            "registrationEnabled": settings.registration_mode == "open",
            "provider": "python",
        }
    )


@router.post("/register", status_code=201)
def register(body: dict[str, Any]) -> dict[str, Any]:
    email = str(body.get("email") or "").strip().lower()
    password = str(body.get("password") or "")
    display_name = str(body.get("displayName") or "").strip() or None
    if not email or "@" not in email:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST", "message": "email is required."})
    if len(password) < 8:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST", "message": "password must be at least 8 characters."})

    user_id = new_token()[:22]
    workspace_id = f"personal-{user_id}"
    verification = new_token()
    ts = now_iso()
    with db_session() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            from fastapi import HTTPException

            raise HTTPException(status_code=409, detail={"code": "EMAIL_TAKEN", "message": "Email already registered."})
        conn.execute(
            "INSERT INTO users (id, email, display_name, created_at) VALUES (?,?,?,?)",
            (user_id, email, display_name, ts),
        )
        conn.execute(
            "INSERT INTO user_password_credentials (user_id, password_hash, updated_at) VALUES (?,?,?)",
            (user_id, hash_password(password), ts),
        )
        conn.execute(
            "INSERT INTO workspaces (id, user_id, name, created_at) VALUES (?,?,?,?)",
            (workspace_id, user_id, f"{display_name or email.split('@')[0]}'s workspace", ts),
        )
        conn.execute(
            "INSERT INTO auth_tokens (token_hash, user_id, kind, created_at, expires_at) VALUES (?,?,?,?,?)",
            (token_hash(verification), user_id, "email_verification", ts, (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()),
        )
    seed_demo_datasource(user_id, workspace_id)
    return ok(
        {
            "user": {"id": user_id, "email": email, "displayName": display_name or email.split("@")[0]},
            "workspace": {"id": workspace_id, "name": f"{display_name or email.split('@')[0]}'s workspace"},
            "verificationToken": verification,
        }
    )


@router.post("/verify-email")
def verify_email(body: dict[str, Any]) -> dict[str, Any]:
    token = str(body.get("token") or "").strip()
    with db_session() as conn:
        row = conn.execute(
            "SELECT user_id, used_at FROM auth_tokens WHERE token_hash = ? AND kind = 'email_verification'",
            (token_hash(token),),
        ).fetchone()
        if not row:
            from fastapi import HTTPException

            raise HTTPException(status_code=400, detail={"code": "INVALID_TOKEN", "message": "Invalid verification token."})
        conn.execute("UPDATE auth_tokens SET used_at = ? WHERE token_hash = ?", (now_iso(), token_hash(token)))
        conn.execute("UPDATE users SET email_verified_at = ? WHERE id = ?", (now_iso(), row["user_id"]))
        user = conn.execute("SELECT id, email, display_name FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    return ok({"user": user_dto(dict(user))})


@router.post("/login")
def login(body: dict[str, Any], response: Response) -> dict[str, Any]:
    email = str(body.get("email") or "").strip().lower()
    password = str(body.get("password") or "")
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.email, u.display_name, c.password_hash, w.id AS workspace_id, w.name AS workspace_name
            FROM users u
            JOIN user_password_credentials c ON c.user_id = u.id
            LEFT JOIN workspaces w ON w.user_id = u.id
            WHERE u.email = ?
            """,
            (email,),
        ).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail={"code": "INVALID_CREDENTIALS", "message": "Email or password is incorrect."})
    token, csrf, ttl = create_session_for(row["id"])
    set_auth_cookies(response, token, csrf, ttl)
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
    return ok(
        {
            "user": {"id": row["id"], "email": row["email"], "displayName": row["display_name"] or row["email"].split("@")[0]},
            "workspace": {"id": row["workspace_id"], "name": row["workspace_name"]},
            "session": {"expiresAt": expires_at},
        }
    )


def create_session_for(user_id: str) -> tuple[str, str, int]:
    from .security import create_session

    return create_session(user_id)


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, Any]:
    token = request.cookies.get("df_session")
    if token:
        with db_session() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash(token),))
    clear_auth_cookies(response)
    return ok({"loggedOut": True})


@router.get("/csrf")
def csrf(request: Request) -> dict[str, Any]:
    identity = current_identity(request)
    return ok({"csrfToken": identity["csrf_token"]})


@me_router.get("/me")
def me(request: Request) -> dict[str, Any]:
    identity = current_identity(request)
    return ok(
        {
            "user": {"id": identity["user_id"], "email": identity["email"], "displayName": identity["display_name"]},
            "workspace": {"id": identity["workspace_id"], "name": identity["workspace_name"]},
        }
    )
