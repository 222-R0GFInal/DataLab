"""Read-only SQL policy: single statement, SELECT-only, forced row cap."""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from .settings import settings

WRITE_KEYWORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|attach|detach|replace|vacuum|reindex|grant|revoke)\b",
    re.IGNORECASE,
)

ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Subquery)
DISALLOWED_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,
)


class SqlGuardError(ValueError):
    """Raised when SQL violates the read-only contract."""


def validate_readonly_sql(sql: str, limit: int | None = None) -> str:
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise SqlGuardError("SQL 为空")
    if WRITE_KEYWORDS.search(text):
        raise SqlGuardError("只允许只读查询（检测到写入关键字）")
    try:
        statements = sqlglot.parse(text, read="sqlite")
    except ParseError as exc:
        raise SqlGuardError(f"SQL 解析失败: {exc}") from exc

    statements = [stmt for stmt in statements if stmt is not None]
    if len(statements) != 1:
        raise SqlGuardError("一次只能执行一条 SQL 语句")

    statement = statements[0]
    if not isinstance(statement, ALLOWED_ROOTS):
        raise SqlGuardError("只允许 SELECT / WITH 查询")
    if any(statement.find(node_type) is not None for node_type in DISALLOWED_NODES):
        raise SqlGuardError("只允许只读查询")

    cap = min(limit or settings.sql_default_limit, settings.sql_max_limit)
    has_limit = statement.args.get("limit") is not None
    if not has_limit:
        return f"SELECT * FROM ({text}) AS _guarded_subquery LIMIT {cap}"
    return text
