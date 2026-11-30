"""SQLite metadata store: schema bootstrap, connections, and demo data seeding."""

from __future__ import annotations

import json
import random
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

from .settings import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  display_name TEXT,
  email_verified_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_password_credentials (
  user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  password_hash TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
  token_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf_token TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_tokens (
  token_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  used_at TEXT
);

CREATE TABLE IF NOT EXISTS secrets (
  ref TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  workspace_id TEXT NOT NULL,
  ciphertext TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS datasources (
  id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  workspace_id TEXT NOT NULL,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  config_json TEXT NOT NULL,
  credential_ref TEXT,
  description TEXT,
  status TEXT NOT NULL DEFAULT 'ready',
  default_enabled INTEGER NOT NULL DEFAULT 1,
  builtin INTEGER NOT NULL DEFAULT 0,
  revision INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, id)
);

CREATE TABLE IF NOT EXISTS config_resources (
  id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  workspace_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  payload_json TEXT NOT NULL,
  secret_ref TEXT,
  default_enabled INTEGER NOT NULL DEFAULT 1,
  builtin INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'untested',
  revision INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, id)
);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  workspace_id TEXT NOT NULL,
  title TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_messages (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  question TEXT NOT NULL,
  status TEXT NOT NULL,
  answer TEXT,
  sql_text TEXT,
  error TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE IF NOT EXISTS sql_audit_logs (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  datasource_id TEXT NOT NULL,
  sql_text TEXT NOT NULL,
  status TEXT NOT NULL,
  row_count INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON conversation_messages(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_runs_session ON runs(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_run ON sql_audit_logs(run_id);
CREATE INDEX IF NOT EXISTS idx_config_kind ON config_resources(user_id, kind);
"""


def now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or settings.metadata_db
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    with db_session() as conn:
        conn.executescript(SCHEMA)


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


DEMO_DATASOURCE_ID = "dtc-growth-demo"


def seed_demo_datasource(user_id: str, workspace_id: str) -> None:
    """Create a small but realistic DTC dataset so the workbench is usable on first run."""
    demo_dir = settings.storage_root / "demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    demo_db = demo_dir / "dtc_growth.sqlite"

    if not demo_db.exists():
        rng = random.Random(20260817)
        conn = sqlite3.connect(demo_db)
        try:
            conn.executescript(
                """
                CREATE TABLE customers (
                  customer_id TEXT PRIMARY KEY,
                  country TEXT NOT NULL,
                  first_order_date TEXT NOT NULL
                );
                CREATE TABLE products (
                  product_id TEXT PRIMARY KEY,
                  product_name TEXT NOT NULL,
                  category TEXT NOT NULL,
                  unit_cost REAL NOT NULL
                );
                CREATE TABLE orders (
                  order_id TEXT PRIMARY KEY,
                  order_date TEXT NOT NULL,
                  customer_id TEXT NOT NULL,
                  product_id TEXT NOT NULL,
                  channel TEXT NOT NULL,
                  market TEXT NOT NULL,
                  units INTEGER NOT NULL,
                  gross_revenue REAL NOT NULL,
                  discount_amount REAL NOT NULL,
                  refund_amount REAL NOT NULL,
                  status TEXT NOT NULL
                );
                """
            )
            countries = ["US", "DE", "GB", "FR", "JP", "CA", "AU"]
            channels = ["amazon", "shopify", "tiktok", "ebay"]
            markets = ["na", "eu", "apac"]
            categories = {
                "Home": ["Ceramic Mug", "Linen Throw", "Scented Candle"],
                "Beauty": ["Vitamin C Serum", "Clay Mask", "Lip Balm"],
                "Outdoor": ["Trail Bottle", "Camp Lantern", "Dry Bag"],
            }
            customers = []
            for i in range(180):
                cid = f"C{i:04d}"
                customers.append((cid, rng.choice(countries), (date(2025, 1, 1) + timedelta(days=rng.randint(0, 300))).isoformat()))
            conn.executemany("INSERT INTO customers VALUES (?,?,?)", customers)

            products = []
            pid = 0
            for category, names in categories.items():
                for name in names:
                    pid += 1
                    products.append((f"P{pid:03d}", name, category, round(rng.uniform(4, 22), 2)))
            conn.executemany("INSERT INTO products VALUES (?,?,?,?)", products)

            orders = []
            start = date(2025, 11, 1)
            for i in range(900):
                order_date = start + timedelta(days=rng.randint(0, 270))
                product = rng.choice(products)
                units = rng.randint(1, 4)
                unit_price = round(product[3] * rng.uniform(2.2, 3.8), 2)
                gross = round(unit_price * units, 2)
                discount = round(gross * rng.choice([0, 0, 0.05, 0.1, 0.15]), 2)
                refunded = rng.random() < 0.07
                refund = gross - discount if refunded else 0.0
                orders.append(
                    (
                        f"O{i:05d}",
                        order_date.isoformat(),
                        rng.choice(customers)[0],
                        product[0],
                        rng.choice(channels),
                        rng.choice(markets),
                        units,
                        gross,
                        discount,
                        round(refund, 2),
                        "refunded" if refunded else "completed",
                    )
                )
            conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)", orders)
            conn.commit()
        finally:
            conn.close()

    with db_session() as conn:
        existing = conn.execute(
            "SELECT id FROM datasources WHERE id = ? AND user_id = ?",
            (DEMO_DATASOURCE_ID, user_id),
        ).fetchone()
        if existing:
            return
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO datasources
              (id, user_id, workspace_id, name, type, config_json, description, status,
               default_enabled, builtin, revision, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                DEMO_DATASOURCE_ID,
                user_id,
                workspace_id,
                "DTC Growth Review",
                "sqlite",
                json.dumps({"path": str(demo_db), "mode": "readonly"}, ensure_ascii=False),
                "内置演示数据源：订单、商品、客户三张表",
                "ready",
                1,
                1,
                1,
                ts,
                ts,
            ),
        )
