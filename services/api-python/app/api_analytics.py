"""Analytics endpoints that expose the Python ecosystem (pandas/numpy/…) to the workbench."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request

from . import datasources
from .analytics import AnalyticsError, run_analysis
from .api_config import fail, ok
from .db import db_session
from .security import current_identity, require_csrf

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.post("/run")
def analytics_run(request: Request, body: dict) -> object:
    identity = current_identity(request)
    require_csrf(request, identity)
    code = str(body.get("code") or "")
    sql = str(body.get("sql") or "").strip()
    datasource_id = str(body.get("datasourceId") or "").strip()
    limit = int(body.get("limit") or 5000)

    rows: list[dict[str, object]] = []
    if sql:
        with db_session() as conn:
            if datasource_id:
                ds = conn.execute(
                    "SELECT * FROM datasources WHERE id = ? AND user_id = ?", (datasource_id, identity["user_id"])
                ).fetchone()
            else:
                ds = conn.execute(
                    "SELECT * FROM datasources WHERE user_id = ? AND default_enabled = 1 ORDER BY created_at LIMIT 1",
                    (identity["user_id"],),
                ).fetchone()
        if not ds:
            return fail(404, "DATASOURCE_NOT_FOUND", "No datasource available")
        try:
            result = datasources.execute_query(
                ds["type"], json.loads(ds["config_json"] or "{}"), sql, limit, raw=True
            )
        except (datasources.DatasourceError, ValueError) as exc:
            return fail(400, "SQL_REJECTED", str(exc))
        rows = result["rows"]

    try:
        outcome = run_analysis(code, rows)
    except AnalyticsError as exc:
        return fail(400, "ANALYTICS_FAILED", str(exc))
    return ok({**outcome, "inputRows": len(rows)})
