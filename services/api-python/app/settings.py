"""Runtime settings loaded from the repo `.env` plus environment overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _pick(env_file: dict[str, str], key: str, default: str = "") -> str:
    return os.environ.get(key) or env_file.get(key) or default


def _pick_int(env_file: dict[str, str], key: str, default: int) -> int:
    raw = _pick(env_file, key, "")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    metadata_db: Path
    storage_root: Path
    secret_master_key: str
    session_secret: str
    public_base_url: str
    registration_mode: str
    session_ttl_seconds: int
    sql_default_limit: int
    sql_max_limit: int
    sql_timeout_ms: int
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_timeout_seconds: int
    env_file: dict[str, str] = field(default_factory=dict)


def load_settings() -> Settings:
    env_file = _read_env_file(REPO_ROOT / ".env")
    storage_root = Path(_pick(env_file, "STORAGE_ROOT_DIR", "storage"))
    if not storage_root.is_absolute():
        storage_root = REPO_ROOT / storage_root
    metadata_db = Path(_pick(env_file, "METADATA_DB_PATH", "storage/metadata/workbench.sqlite"))
    if not metadata_db.is_absolute():
        metadata_db = REPO_ROOT / metadata_db
    return Settings(
        host=_pick(env_file, "PY_API_HOST", "127.0.0.1"),
        port=_pick_int(env_file, "PY_API_PORT", 8790),
        metadata_db=metadata_db,
        storage_root=storage_root,
        secret_master_key=_pick(env_file, "SECRET_MASTER_KEY", ""),
        session_secret=_pick(env_file, "AUTH_SESSION_SECRET", ""),
        public_base_url=_pick(env_file, "AUTH_PUBLIC_BASE_URL", "http://127.0.0.1:3000"),
        registration_mode=_pick(env_file, "AUTH_REGISTRATION_MODE", "open"),
        session_ttl_seconds=_pick_int(env_file, "AUTH_SESSION_TTL_SECONDS", 30 * 24 * 3600),
        sql_default_limit=_pick_int(env_file, "SQL_DEFAULT_LIMIT", 100),
        sql_max_limit=_pick_int(env_file, "SQL_MAX_LIMIT", 1000),
        sql_timeout_ms=_pick_int(env_file, "SQL_TIMEOUT_MS", 10_000),
        llm_api_key=_pick(env_file, "LLM_API_KEY", ""),
        llm_base_url=_pick(env_file, "LLM_BASE_URL", "https://api.deepseek.com"),
        llm_model=_pick(env_file, "LLM_MODEL", "deepseek-chat"),
        llm_timeout_seconds=_pick_int(env_file, "LLM_TIMEOUT_SECONDS", 120),
        env_file=env_file,
    )


settings = load_settings()
