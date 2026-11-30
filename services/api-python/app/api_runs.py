"""Sessions, runs, and read-only SQL audit trail."""

from __future__ import annotations

import json
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import datasources
from .agent import AgentError, LlmClient, run_agent, stream_agent_events
from .api_config import active_model_profile, fail, ok
from .db import db_session, now_iso
from .security import current_identity, read_secret, require_csrf

router = APIRouter(prefix="/api/v1", tags=["runs"])


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _resolve_run_config(conn: Any, user_id: str, datasource_id: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if datasource_id:
        ds = conn.execute(
            "SELECT * FROM datasources WHERE id = ? AND user_id = ?", (datasource_id, user_id)
        ).fetchone()
    else:
        ds = conn.execute(
            "SELECT * FROM datasources WHERE user_id = ? AND default_enabled = 1 ORDER BY created_at LIMIT 1",
            (user_id,),
        ).fetchone()
    if not ds:
        raise HTTPException(status_code=404, detail={"code": "DATASOURCE_NOT_FOUND", "message": "No datasource configured."})
    profile = active_model_profile(conn, user_id)
    if not profile:
        raise HTTPException(status_code=404, detail={"code": "MODEL_NOT_CONFIGURED", "message": "No model profile configured."})
    payload = json.loads(profile["payload_json"] or "{}")
    secret = read_secret(user_id, profile["secret_ref"])
    return dict(ds), {
        "base_url": payload.get("baseUrl") or payload.get("base_url") or "",
        "model": payload.get("modelName") or payload.get("model") or "",
        "api_key": secret.get("apiKey", ""),
        "timeout_ms": int(payload.get("timeoutMs") or 60000),
    }


@router.post("/sessions", status_code=201)
def create_session(request: Request, body: dict[str, Any] | None = None) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    session_id = _new_id("ses")
    ts = now_iso()
    title = str((body or {}).get("title") or "新数据任务")
    with db_session() as conn:
        conn.execute(
            "INSERT INTO sessions (id, user_id, workspace_id, title, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (session_id, identity["user_id"], identity["workspace_id"], title, ts, ts),
        )
    return ok({"id": session_id, "title": title, "createdAt": ts})


@router.get("/sessions")
def list_sessions(request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM sessions WHERE user_id = ? ORDER BY updated_at DESC LIMIT 50",
            (identity["user_id"],),
        )]
    return ok(
        [
            {"id": row["id"], "title": row["title"], "createdAt": row["created_at"], "updatedAt": row["updated_at"]}
            for row in rows
        ]
    )


@router.get("/sessions/{session_id}/messages")
def list_messages(session_id: str, request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM conversation_messages WHERE session_id = ? AND user_id = ? ORDER BY created_at",
            (session_id, identity["user_id"]),
        )]
    return ok([{"id": r["id"], "role": r["role"], "content": r["content"], "createdAt": r["created_at"]} for r in rows])


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ? AND user_id = ?", (run_id, identity["user_id"])).fetchone()
        if not row:
            return fail(404, "RUN_NOT_FOUND", f"run {run_id} not found")
        audit = [dict(r) for r in conn.execute("SELECT * FROM sql_audit_logs WHERE run_id = ?", (run_id,))]
    run = dict(row)
    run["sqlAudit"] = [
        {"sql": item["sql_text"], "status": item["status"], "rowCount": item["row_count"], "durationMs": item["duration_ms"]}
        for item in audit
    ]
    return ok(run)


def _persist_message(conn: Any, session_id: str, user_id: str, role: str, content: str) -> str:
    message_id = _new_id("msg")
    conn.execute(
        "INSERT INTO conversation_messages (id, session_id, user_id, role, content, created_at) VALUES (?,?,?,?,?,?)",
        (message_id, session_id, user_id, role, content, now_iso()),
    )
    return message_id


def _persist_run(conn: Any, session_id: str, user_id: str, question: str, result: dict[str, Any], datasource_id: str) -> str:
    run_id = _new_id("run")
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO runs (id, session_id, user_id, question, status, answer, sql_text, created_at, finished_at)
        VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (run_id, session_id, user_id, question, "succeeded", result["answer"], result["sql"], ts, ts),
    )
    conn.execute(
        """
        INSERT INTO sql_audit_logs
          (id, run_id, user_id, datasource_id, sql_text, status, row_count, duration_ms, created_at)
        VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (f"aud-{uuid.uuid4().hex[:12]}", run_id, user_id, datasource_id, result["sql"], "succeeded", result["rowCount"], result["durationMs"], ts),
    )
    return run_id


@router.post("/sessions/{session_id}/messages")
async def post_message(session_id: str, request: Request, body: dict[str, Any]) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    question = str(body.get("content") or body.get("question") or "").strip()
    if not question:
        return fail(400, "BAD_REQUEST", "content is required")

    with db_session() as conn:
        session = conn.execute(
            "SELECT * FROM sessions WHERE id = ? AND user_id = ?", (session_id, identity["user_id"])
        ).fetchone()
        if not session:
            return fail(404, "SESSION_NOT_FOUND", f"session {session_id} not found")
        ds, model = _resolve_run_config(conn, identity["user_id"], body.get("datasourceId"))
        _persist_message(conn, session_id, identity["user_id"], "user", question)

    llm = LlmClient(model["base_url"], model["api_key"], model["model"], model["timeout_ms"] // 1000)
    try:
        result = await run_agent(question, ds["type"], json.loads(ds["config_json"] or "{}"), llm)
    except AgentError as exc:
        with db_session() as conn:
            run_id = _new_id("run")
            conn.execute(
                "INSERT INTO runs (id, session_id, user_id, question, status, error, created_at, finished_at) VALUES (?,?,?,?,?,?,?,?)",
                (run_id, session_id, identity["user_id"], question, "failed", str(exc), now_iso(), now_iso()),
            )
        return fail(502, "RUN_FAILED", str(exc))

    with db_session() as conn:
        run_id = _persist_run(conn, session_id, identity["user_id"], question, result, ds["id"])
        _persist_message(conn, session_id, identity["user_id"], "assistant", result["answer"])
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now_iso(), session_id))

    return ok({"runId": run_id, "sessionId": session_id, **result})


@router.post("/sessions/{session_id}/messages/stream")
async def stream_message(session_id: str, request: Request, body: dict[str, Any]) -> Any:
    identity = current_identity(request)
    require_csrf(request, identity)
    question = str(body.get("content") or body.get("question") or "").strip()
    if not question:
        return fail(400, "BAD_REQUEST", "content is required")

    with db_session() as conn:
        session = conn.execute(
            "SELECT * FROM sessions WHERE id = ? AND user_id = ?", (session_id, identity["user_id"])
        ).fetchone()
        if not session:
            return fail(404, "SESSION_NOT_FOUND", f"session {session_id} not found")
        ds, model = _resolve_run_config(conn, identity["user_id"], body.get("datasourceId"))
        _persist_message(conn, session_id, identity["user_id"], "user", question)

    llm = LlmClient(model["base_url"], model["api_key"], model["model"], model["timeout_ms"] // 1000)

    async def event_stream() -> AsyncIterator[str]:
        async for event in stream_agent_events(question, ds["type"], json.loads(ds["config_json"] or "{}"), llm):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/audit/sql")
def list_audit(request: Request) -> Any:
    identity = current_identity(request)
    with db_session() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM sql_audit_logs WHERE user_id = ? ORDER BY created_at DESC LIMIT 100",
            (identity["user_id"],),
        )]
    return ok(
        [
            {
                "id": row["id"],
                "runId": row["run_id"],
                "datasourceId": row["datasource_id"],
                "sql": row["sql_text"],
                "status": row["status"],
                "rowCount": row["row_count"],
                "durationMs": row["duration_ms"],
                "createdAt": row["created_at"],
            }
            for row in rows
        ]
    )
