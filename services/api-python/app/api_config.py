"""Workspace configuration API: model profiles, datasources, run defaults."""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from . import datasources
from .agent import AgentError, LlmClient
from .db import db_session, now_iso
from .security import current_identity, read_secret, require_csrf, write_secret

router = APIRouter(prefix="/api/v1", tags=["config"])

RESERVED_KEYS = {"id", "name", "description", "apiKey", "credentials", "revision", "defaultEnabled", "status"}


def ok(data: Any, status: int = 200) -> Any:
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=status, content={"success": True, "data": data})


def fail(status: int, code: str, message: str) -> Any:
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=status, content={"success": False, "error": {"code": code, "message": message}})


def _model_profile_dto(row: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row.get("description") or "",
        "provider": payload.get("provider", "openai-compatible"),
        "modelName": payload.get("modelName") or payload.get("model") or "",
        "baseUrl": payload.get("baseUrl") or payload.get("base_url") or "",
        "timeoutMs": payload.get("timeoutMs", 60000),
        "hasSecret": bool(row.get("secret_ref")),
        "defaultEnabled": bool(row.get("default_enabled")),
        "builtin": bool(row.get("builtin")),
        "connectionStatus": row.get("status") or "untested",
        "revision": row.get("revision", 1),
        "createdAt": row.get("created_at"),
        "updatedAt": row.get("updated_at"),
    }


def _datasource_dto(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "type": row["type"],
        "description": row.get("description") or "",
        "status": row.get("status") or "ready",
        "defaultEnabled": bool(row.get("default_enabled")),
        "builtin": bool(row.get("builtin")),
        "revision": row.get("revision", 1),
        "config": {k: v for k, v in config.items() if k not in {"password", "apiKey"}},
        "createdAt": row.get("created_at"),
        "updatedAt": row.get("updated_at"),
    }


def list_config_resources(conn: Any, user_id: str, kind: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM config_resources WHERE user_id = ? AND kind = ? ORDER BY created_at",
        (user_id, kind),
    ).fetchall()
    return [dict(row) for row in rows]


def active_model_profile(conn: Any, user_id: str) -> dict[str, Any] | None:
    rows = list_config_resources(conn, user_id, "model-profile")
    connected = [row for row in rows if row["status"] == "connected" and row["default_enabled"]]
    if connected:
        return connected[0]
    enabled = [row for row in rows if row["default_enabled"]]
    return enabled[0] if enabled else (rows[0] if rows else None)


@router.get("/workspace-config")
def workspace_config(request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        ds_rows = [dict(r) for r in conn.execute("SELECT * FROM datasources WHERE user_id = ? ORDER BY created_at", (identity["user_id"],))]
        profiles = [
            _model_profile_dto(row, json.loads(row["payload_json"] or "{}"))
            for row in list_config_resources(conn, identity["user_id"], "model-profile")
        ]
    return ok(
        {
            "datasources": [_datasource_dto(row, json.loads(row["config_json"] or "{}")) for row in ds_rows],
            "knowledgeBases": [],
            "mcpServers": [],
            "modelProfiles": profiles,
            "skills": [],
        }
    )


@router.get("/run-defaults")
def run_defaults(request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        ds_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM datasources WHERE user_id = ? AND default_enabled = 1 ORDER BY created_at",
            (identity["user_id"],),
        )]
        profile = active_model_profile(conn, identity["user_id"])
    return ok(
        {
            "enabledDatasourceIds": [row["id"] for row in ds_rows],
            "enabledKnowledgeIds": [],
            "enabledMcpServerIds": [],
            "enabledSkillIds": [],
            "activeDatasourceId": ds_rows[0]["id"] if ds_rows else None,
            "activeLlmProfileId": profile["id"] if profile else None,
        }
    )


# ---------------------------------------------------------------- model profiles


@router.post("/model-profiles", status_code=201)
def create_model_profile(request: Request, body: dict[str, Any]) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    name = str(body.get("name") or "").strip()
    if not name:
        return fail(400, "BAD_REQUEST", "name is required")
    profile_id = str(body.get("id") or "").strip() or name.lower().replace(" ", "-")
    payload = {k: v for k, v in body.items() if k not in RESERVED_KEYS}
    api_key = str(body.get("apiKey") or body.get("api_key") or "").strip()
    secret_ref = None
    if api_key:
        secret_ref = write_secret(identity["user_id"], identity["workspace_id"], f"secret://model-profile/{identity['user_id']}/{profile_id}", {"apiKey": api_key})
    ts = now_iso()
    with db_session() as conn:
        if conn.execute("SELECT 1 FROM config_resources WHERE id = ? AND user_id = ?", (profile_id, identity["user_id"])).fetchone():
            return fail(409, "RESOURCE_EXISTS", f"model profile {profile_id} already exists")
        conn.execute(
            """
            INSERT INTO config_resources
              (id, user_id, workspace_id, kind, name, description, payload_json, secret_ref,
               default_enabled, builtin, status, revision, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                profile_id,
                identity["user_id"],
                identity["workspace_id"],
                "model-profile",
                name,
                str(body.get("description") or ""),
                json.dumps(payload, ensure_ascii=False),
                secret_ref,
                1 if body.get("defaultEnabled", True) else 0,
                0,
                "untested",
                1,
                ts,
                ts,
            ),
        )
        row = dict(conn.execute("SELECT * FROM config_resources WHERE id = ?", (profile_id,)).fetchone())
    return ok(_model_profile_dto(row, json.loads(row["payload_json"])), 201)


@router.patch("/model-profiles/{profile_id}")
def update_model_profile(profile_id: str, request: Request, body: dict[str, Any]) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    with db_session() as conn:
        current = conn.execute(
            "SELECT * FROM config_resources WHERE id = ? AND user_id = ? AND kind = 'model-profile'",
            (profile_id, identity["user_id"]),
        ).fetchone()
        if not current:
            return fail(404, "RESOURCE_NOT_FOUND", f"model profile {profile_id} not found")
        payload = json.loads(current["payload_json"] or "{}")
        payload.update({k: v for k, v in body.items() if k not in RESERVED_KEYS})
        secret_ref = current["secret_ref"]
        api_key = str(body.get("apiKey") or body.get("api_key") or "").strip()
        if api_key:
            secret_ref = write_secret(identity["user_id"], identity["workspace_id"], f"secret://model-profile/{identity['user_id']}/{profile_id}", {"apiKey": api_key})
        conn.execute(
            """
            UPDATE config_resources
               SET name = ?, description = ?, payload_json = ?, secret_ref = ?, default_enabled = ?,
                   revision = revision + 1, updated_at = ?
             WHERE id = ? AND user_id = ?
            """,
            (
                str(body.get("name") or current["name"]),
                str(body.get("description") or current["description"] or ""),
                json.dumps(payload, ensure_ascii=False),
                secret_ref,
                1 if body.get("defaultEnabled", bool(current["default_enabled"])) else 0,
                now_iso(),
                profile_id,
                identity["user_id"],
            ),
        )
        row = dict(conn.execute("SELECT * FROM config_resources WHERE id = ?", (profile_id,)).fetchone())
    return ok(_model_profile_dto(row, json.loads(row["payload_json"])))


@router.delete("/model-profiles/{profile_id}")
def delete_model_profile(profile_id: str, request: Request) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    with db_session() as conn:
        conn.execute(
            "DELETE FROM config_resources WHERE id = ? AND user_id = ? AND kind = 'model-profile'",
            (profile_id, identity["user_id"]),
        )
        conn.execute("DELETE FROM secrets WHERE ref = ? AND user_id = ?", (f"secret://model-profile/{identity['user_id']}/{profile_id}", identity["user_id"]))
    return ok({"deleted": True, "id": profile_id})


@router.post("/model-profiles/{profile_id}/test")
async def test_model_profile(profile_id: str, request: Request) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM config_resources WHERE id = ? AND user_id = ? AND kind = 'model-profile'",
            (profile_id, identity["user_id"]),
        ).fetchone()
        if not row:
            return fail(404, "RESOURCE_NOT_FOUND", f"model profile {profile_id} not found")
        payload = json.loads(row["payload_json"] or "{}")
        secret = read_secret(identity["user_id"], row["secret_ref"])
    started = time.perf_counter()
    client = LlmClient(
        base_url=payload.get("baseUrl") or payload.get("base_url") or "",
        api_key=secret.get("apiKey", ""),
        model=payload.get("modelName") or payload.get("model") or "",
        timeout=int(payload.get("timeoutMs") or 60000) // 1000,
    )
    try:
        text = await client.chat([{"role": "user", "content": "reply with OK only"}], temperature=0)
    except AgentError as exc:
        with db_session() as conn:
            conn.execute("UPDATE config_resources SET status = 'failed' WHERE id = ?", (profile_id,))
        return fail(502, "PROVIDER_TEST_FAILED", str(exc))
    latency = int((time.perf_counter() - started) * 1000)
    with db_session() as conn:
        conn.execute(
            "UPDATE config_resources SET status = 'connected', revision = revision + 1, updated_at = ? WHERE id = ?",
            (now_iso(), profile_id),
        )
    return ok(
        {
            "id": profile_id,
            "latencyMs": latency,
            "model": client.model,
            "response": text.strip()[:200],
            "status": "connected",
            "reason": f'Model "{client.model}" responded successfully.',
        }
    )


# ---------------------------------------------------------------- datasources


@router.post("/datasources", status_code=201)
def create_datasource(request: Request, body: dict[str, Any]) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    name = str(body.get("name") or "").strip()
    if not name:
        return fail(400, "BAD_REQUEST", "name is required")
    ds_type = str(body.get("type") or "sqlite")
    config = body.get("config") if isinstance(body.get("config"), dict) else {}
    ds_id = str(body.get("id") or "").strip() or name.lower().replace(" ", "-")
    ts = now_iso()
    with db_session() as conn:
        if conn.execute("SELECT 1 FROM datasources WHERE id = ? AND user_id = ?", (ds_id, identity["user_id"])).fetchone():
            return fail(409, "RESOURCE_EXISTS", f"datasource {ds_id} already exists")
        conn.execute(
            """
            INSERT INTO datasources
              (id, user_id, workspace_id, name, type, config_json, description, status,
               default_enabled, builtin, revision, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                ds_id,
                identity["user_id"],
                identity["workspace_id"],
                name,
                ds_type,
                json.dumps(config, ensure_ascii=False),
                str(body.get("description") or ""),
                "ready",
                1,
                0,
                1,
                ts,
                ts,
            ),
        )
        row = dict(conn.execute("SELECT * FROM datasources WHERE id = ?", (ds_id,)).fetchone())
    return ok(_datasource_dto(row, config), 201)


@router.post("/datasources/{datasource_id}/test")
def test_datasource(datasource_id: str, request: Request) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM datasources WHERE id = ? AND user_id = ?", (datasource_id, identity["user_id"])
        ).fetchone()
    if not row:
        return fail(404, "DATASOURCE_NOT_FOUND", f"datasource {datasource_id} not found")
    config = json.loads(row["config_json"] or "{}")
    try:
        result = datasources.test_connection(row["type"], config)
    except (datasources.DatasourceError, ValueError) as exc:
        return fail(502, "DATASOURCE_TEST_FAILED", str(exc))
    return ok({"id": datasource_id, **result})


@router.get("/datasources/{datasource_id}/schema")
def datasource_schema(datasource_id: str, request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM datasources WHERE id = ? AND user_id = ?", (datasource_id, identity["user_id"])
        ).fetchone()
    if not row:
        return fail(404, "DATASOURCE_NOT_FOUND", f"datasource {datasource_id} not found")
    try:
        tables = datasources.introspect(row["type"], json.loads(row["config_json"] or "{}"))
    except (datasources.DatasourceError, ValueError) as exc:
        return fail(502, "INTROSPECTION_FAILED", str(exc))
    return ok({"datasourceId": datasource_id, "tables": tables})


@router.post("/sql/execute")
def execute_sql(request: Request, body: dict[str, Any]) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    sql_text = str(body.get("sql") or "").strip()
    datasource_id = str(body.get("datasourceId") or "").strip()
    limit = body.get("limit")
    with db_session() as conn:
        if datasource_id:
            row = conn.execute(
                "SELECT * FROM datasources WHERE id = ? AND user_id = ?", (datasource_id, identity["user_id"])
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM datasources WHERE user_id = ? AND default_enabled = 1 ORDER BY created_at",
                (identity["user_id"],),
            ).fetchone()
    if not row:
        return fail(404, "DATASOURCE_NOT_FOUND", "No datasource available")
    try:
        result = datasources.execute_query(
            row["type"], json.loads(row["config_json"] or "{}"), sql_text, int(limit) if limit else None
        )
    except (datasources.DatasourceError, ValueError) as exc:
        return fail(400, "SQL_REJECTED", str(exc))
    return ok(result)
