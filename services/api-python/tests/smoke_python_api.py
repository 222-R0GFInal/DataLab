"""End-to-end smoke test for the Python backend.

Usage:
  python tests/smoke_python_api.py            # auth + datasource + SQL only
  python tests/smoke_python_api.py --with-llm # also create/test a model profile and run one question
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

import os

BASE = os.environ.get("PY_API_BASE", "http://127.0.0.1:8790")
WORKBUDDY_CONFIG = Path.home() / ".workbuddy" / "storage"


def find_workbuddy_deepseek_key() -> str | None:
    for path in WORKBUDDY_CONFIG.rglob("wb-product-config.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        models = (data.get("product-config-snapshot", {}).get("data", {}) or {}).get("models", []) or []
        for model in models:
            if str(model.get("vendor", "")).lower() == "deepseek" and model.get("apiKey"):
                return str(model["apiKey"])
    return None


def expect(response: httpx.Response, label: str) -> dict:
    try:
        body = response.json()
    except Exception:
        raise SystemExit(f"[FAIL] {label}: HTTP {response.status_code} non-JSON: {response.text[:200]}")
    if response.status_code >= 400 or not body.get("success", False):
        raise SystemExit(f"[FAIL] {label}: HTTP {response.status_code} {body}")
    print(f"[ok] {label}")
    return body["data"]


def main() -> int:
    with_llm = "--with-llm" in sys.argv
    client = httpx.Client(base_url=BASE, timeout=120)

    health = client.get("/health")
    if health.status_code != 200:
        raise SystemExit(f"[FAIL] health: {health.status_code}")
    print("[ok] health")

    email = f"smoke{int(time.time())}@local.test"
    password = "Smoke12345"
    registered = expect(
        client.post("/api/v1/auth/register", json={"email": email, "password": password, "displayName": "Smoke"}),
        "register",
    )
    expect(client.post("/api/v1/auth/verify-email", json={"token": registered["verificationToken"]}), "verify-email")

    login = expect(client.post("/api/v1/auth/login", json={"email": email, "password": password}), "login")
    assert login["workspace"]["id"], "workspace missing"

    me = expect(client.get("/api/v1/me"), "me")
    assert me["user"]["email"] == email, "me mismatch"

    csrf = client.cookies.get("df_csrf")
    assert csrf, "csrf cookie missing"
    client.headers["x-csrf-token"] = csrf

    config = expect(client.get("/api/v1/workspace-config"), "workspace-config")
    datasource_id = config["datasources"][0]["id"]
    print(f"     datasource = {datasource_id}")

    defaults = expect(client.get("/api/v1/run-defaults"), "run-defaults")
    assert defaults["activeDatasourceId"] == datasource_id, "default datasource mismatch"

    expect(client.post(f"/api/v1/datasources/{datasource_id}/test"), "datasource test")
    schema = expect(client.get(f"/api/v1/datasources/{datasource_id}/schema"), "schema")
    print(f"     tables = {[t['name'] for t in schema['tables']]}")

    sql = "SELECT channel, COUNT(*) AS orders, ROUND(SUM(gross_revenue), 2) AS revenue FROM orders GROUP BY channel ORDER BY revenue DESC"
    result = expect(client.post("/api/v1/sql/execute", json={"datasourceId": datasource_id, "sql": sql}), "sql execute")
    print(f"     rows = {result['rowCount']} in {result['durationMs']}ms")

    analytics = expect(
        client.post(
            "/api/v1/analytics/run",
            json={
                "datasourceId": datasource_id,
                "sql": sql,
                "code": "result = df.assign(share=(df['revenue'] / df['revenue'].sum()).round(3))",
            },
        ),
        "analytics run (pandas)",
    )
    print(f"     pandas output: {analytics['stdout'].splitlines()[:2]}")

    rejected = client.post(
        "/api/v1/sql/execute",
        json={"datasourceId": datasource_id, "sql": "DELETE FROM orders"},
    )
    if rejected.status_code == 400:
        print("[ok] write statement rejected")
    else:
        raise SystemExit(f"[FAIL] write statement was not rejected: {rejected.status_code} {rejected.text[:200]}")

    if with_llm:
        key = find_workbuddy_deepseek_key()
        if not key:
            print("[skip] no WorkBuddy DeepSeek key found")
            return 0
        profile = expect(
            client.post(
                "/api/v1/model-profiles",
                json={
                    "id": "smoke-deepseek",
                    "name": "Smoke DeepSeek",
                    "provider": "openai-compatible",
                    "modelName": "deepseek-chat",
                    "baseUrl": "https://api.deepseek.com",
                    "apiKey": key,
                    "defaultEnabled": True,
                },
            ),
            "create model profile",
        )
        tested = expect(client.post(f"/api/v1/model-profiles/{profile['id']}/test"), "model test")
        print(f"     model replied: {tested['response'][:40]!r} in {tested['latencyMs']}ms")

        session = expect(client.post("/api/v1/sessions", json={"title": "smoke"}), "create session")
        run = expect(
            client.post(
                f"/api/v1/sessions/{session['id']}/messages",
                json={"content": "各渠道的订单量和销售额分别多少？"},
            ),
            "agent run",
        )
        print(f"     sql = {run['sql']}")
        print(f"     rows = {run['rowCount']}")
        print(f"     answer = {run['answer'][:160].replace(chr(10), ' ')}")

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
