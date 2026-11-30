"""Datasource adapters. The MVP supports SQLite; other engines plug in here."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from .settings import settings
from .sql_guard import validate_readonly_sql

MAX_CELL_CHARS = 500


class DatasourceError(RuntimeError):
    pass


def _sqlite_path(config: dict[str, Any]) -> str:
    raw = str(config.get("path") or config.get("database") or "").strip()
    if not raw:
        raise DatasourceError("缺少 sqlite 数据库路径（config.path）")
    path = Path(raw)
    if not path.is_absolute():
        path = settings.storage_root / path
    if not path.exists():
        raise DatasourceError(f"数据库文件不存在: {path}")
    return str(path)


def connect_readonly(datasource_type: str, config: dict[str, Any]) -> sqlite3.Connection:
    if datasource_type != "sqlite":
        raise DatasourceError(f"当前 Python 后端仅支持 sqlite，收到: {datasource_type}")
    path = _sqlite_path(config)
    uri = f"file:{Path(path).as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=settings.sql_timeout_ms / 1000)
    conn.row_factory = sqlite3.Row
    return conn


def test_connection(datasource_type: str, config: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    conn = connect_readonly(datasource_type, config)
    try:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    finally:
        conn.close()
    return {
        "status": "connected",
        "latencyMs": int((time.perf_counter() - started) * 1000),
        "tableCount": len(tables),
    }


def introspect(datasource_type: str, config: dict[str, Any], max_tables: int = 40) -> list[dict[str, Any]]:
    conn = connect_readonly(datasource_type, config)
    try:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name LIMIT ?",
            (max_tables,),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for table in tables:
            name = table["name"]
            columns = conn.execute(f'PRAGMA table_info("{name}")').fetchall()
            count_row = conn.execute(f'SELECT COUNT(*) AS c FROM "{name}"').fetchone()
            result.append(
                {
                    "name": name,
                    "rowCount": int(count_row["c"]) if count_row else 0,
                    "columns": [
                        {"name": col["name"], "type": col["type"] or "TEXT", "nullable": not col["notnull"]}
                        for col in columns
                    ],
                }
            )
        return result
    finally:
        conn.close()


def schema_prompt(datasource_type: str, config: dict[str, Any]) -> str:
    tables = introspect(datasource_type, config)
    lines: list[str] = []
    for table in tables:
        cols = ", ".join(f'{c["name"]} {c["type"]}' for c in table["columns"])
        lines.append(f'- {table["name"]} ({table["rowCount"]} 行): {cols}')
    return "\n".join(lines)


def execute_query(
    datasource_type: str,
    config: dict[str, Any],
    sql: str,
    limit: int | None = None,
    raw: bool = False,
) -> dict[str, Any]:
    guarded = validate_readonly_sql(sql, limit)
    started = time.perf_counter()
    conn = connect_readonly(datasource_type, config)
    conn.execute(f"PRAGMA busy_timeout = {int(settings.sql_timeout_ms)}")
    try:
        rows = conn.execute(guarded).fetchmany(settings.sql_max_limit)
    except sqlite3.Error as exc:
        raise DatasourceError(str(exc)) from exc
    finally:
        conn.close()

    duration_ms = int((time.perf_counter() - started) * 1000)
    columns = list(rows[0].keys()) if rows else []
    data = [
        {
            col: (
                row[col]
                if raw
                else (str(row[col])[:MAX_CELL_CHARS] if row[col] is not None else None)
            )
            for col in columns
        }
        for row in rows
    ]
    return {
        "sql": guarded,
        "columns": columns,
        "rows": data,
        "rowCount": len(data),
        "durationMs": duration_ms,
    }
