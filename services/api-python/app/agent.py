"""Minimal Data Agent loop: schema -> read-only SQL -> answer."""

from __future__ import annotations

import json
import re
from typing import Any, AsyncIterator

import httpx

from . import datasources
from .settings import settings

SYSTEM_PROMPT = """你是 DataFoundry 的数据分析 Agent。
规则：
1. 只能生成只读 SELECT 查询，禁止 INSERT/UPDATE/DELETE/DDL。
2. 必须严格使用给定的表和字段，不要臆造字段。
3. 先输出一个 JSON 对象，格式为 {"sql": "<一条 SQL>", "reasoning": "<一句话思路>"}，不要输出其它内容。
"""

ANSWER_PROMPT = """你是数据分析师。基于 SQL 查询结果，用中文简洁回答用户的问题，指出关键数字和结论，不要编造数据。
"""


class AgentError(RuntimeError):
    pass


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AgentError(f"模型未返回合法 JSON: {text[:300]}") from exc


class LlmClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: int | None = None) -> None:
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = api_key or settings.llm_api_key
        self.model = model or settings.llm_model
        self.timeout = timeout or settings.llm_timeout_seconds

    def _assert_ready(self) -> None:
        if not self.api_key:
            raise AgentError("未配置模型 API Key：请在「模型」中创建 OpenAI-compatible 配置")

    async def chat(self, messages: list[dict[str, str]], temperature: float = 0.1) -> str:
        self._assert_ready()
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
            )
        if response.status_code >= 400:
            raise AgentError(f"模型调用失败 HTTP {response.status_code}: {response.text[:300]}")
        data = response.json()
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise AgentError(f"模型响应格式异常: {str(data)[:300]}") from exc


async def run_agent(
    question: str,
    datasource_type: str,
    datasource_config: dict[str, Any],
    llm: LlmClient,
    limit: int | None = None,
) -> dict[str, Any]:
    schema = datasources.schema_prompt(datasource_type, datasource_config)
    plan_text = await llm.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"可用的表结构：\n{schema}\n\n用户问题：{question}"},
        ]
    )
    plan = _extract_json(plan_text)
    sql = str(plan.get("sql") or "").strip()
    if not sql:
        raise AgentError("模型没有生成 SQL")

    try:
        result = datasources.execute_query(datasource_type, datasource_config, sql, limit)
    except (datasources.DatasourceError, ValueError) as exc:
        raise AgentError(f"SQL 执行失败: {exc}") from exc

    preview_rows = result["rows"][:20]
    answer_text = await llm.chat(
        [
            {"role": "system", "content": ANSWER_PROMPT},
            {
                "role": "user",
                "content": (
                    f"用户问题：{question}\n\n执行的 SQL：\n{result['sql']}\n\n"
                    f"返回 {result['rowCount']} 行，前 {len(preview_rows)} 行数据：\n"
                    f"{json.dumps(preview_rows, ensure_ascii=False)}"
                ),
            },
        ],
        temperature=0.3,
    )

    return {
        "sql": result["sql"],
        "reasoning": plan.get("reasoning") or "",
        "columns": result["columns"],
        "rows": result["rows"],
        "rowCount": result["rowCount"],
        "durationMs": result["durationMs"],
        "answer": answer_text.strip(),
        "events": [
            {"type": "run.started", "data": {"question": question}},
            {"type": "schema.inspected", "data": {"tables": schema.count("\n") + 1}},
            {"type": "sql.generated", "data": {"sql": result["sql"], "reasoning": plan.get("reasoning") or ""}},
            {
                "type": "sql.executed",
                "data": {
                    "rowCount": result["rowCount"],
                    "durationMs": result["durationMs"],
                    "columns": result["columns"],
                },
            },
            {"type": "answer.delta", "data": {"text": answer_text.strip()}},
            {"type": "run.finished", "data": {"status": "succeeded"}},
        ],
    }


async def stream_agent_events(
    question: str,
    datasource_type: str,
    datasource_config: dict[str, Any],
    llm: LlmClient,
    limit: int | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield AG-UI-ish events; the expensive work runs once, events are replayed in order."""
    try:
        result = await run_agent(question, datasource_type, datasource_config, llm, limit)
    except AgentError as exc:
        yield {"type": "run.error", "data": {"message": str(exc)}}
        return
    for event in result["events"]:
        yield event
