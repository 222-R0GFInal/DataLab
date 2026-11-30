# DataFoundry Python 后端

用 Python（FastAPI）重建 DataFoundry 后端：认证、工作区配置、只读 SQL 执行、审计留痕、以及「自然语言 → SQL → 回答」的最小 Agent 闭环。

与现有 TypeScript 后端**并存**，不替换、不共享数据库文件，可并行启动对比。

## 快速开始

```bash
# 1. 创建虚拟环境（仓库根目录）
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r services/api-python/requirements.txt

# 2. 启动（默认 8790，使用 storage/metadata/workbench.sqlite）
cd services/api-python
..\..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8790

# 3. 健康检查
curl http://127.0.0.1:8790/health
```

独立端口 + 独立库的本地开发方式：

```bash
cd services/api-python
..\..\.venv\Scripts\python.exe devserver.py   # 8791 + storage/metadata/py-workbench.sqlite
```

## 冒烟测试

```bash
cd services/api-python
..\..\.venv\Scripts\python.exe tests\smoke_python_api.py             # 认证 + 数据源 + SQL 守卫
..\..\.venv\Scripts\python.exe tests\smoke_python_api.py --with-llm  # 额外验证模型连接与完整问答
```

`--with-llm` 会从本机 WorkBuddy 配置中读取已有的 DeepSeek Key（不会落盘、不会打印）。

## 已实现接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| GET | `/api/v1/auth/status` | 注册开关 / 公开地址 |
| POST | `/api/v1/auth/register` | 注册（返回邮箱验证 token） |
| POST | `/api/v1/auth/verify-email` | 验证邮箱 |
| POST | `/api/v1/auth/login` | 登录（写 `df_session` / `df_csrf` Cookie） |
| POST | `/api/v1/auth/logout` | 登出 |
| GET | `/api/v1/me` | 当前用户与工作区 |
| GET | `/api/v1/workspace-config` | 数据源 / 模型 / 知识库 / 工具 |
| GET | `/api/v1/run-defaults` | 默认启用的资源 |
| POST/PATCH/DELETE | `/api/v1/model-profiles[/{id}]` | 模型配置（Key 加密存储） |
| POST | `/api/v1/model-profiles/{id}/test` | 模型连通性测试 |
| POST | `/api/v1/datasources` | 新建数据源 |
| POST | `/api/v1/datasources/{id}/test` | 数据源连通性测试 |
| GET | `/api/v1/datasources/{id}/schema` | 表结构内省 |
| POST | `/api/v1/sql/execute` | 只读 SQL 执行（带守卫与行数上限） |
| POST/GET | `/api/v1/sessions[/{id}/messages]` | 会话与消息 |
| POST | `/api/v1/sessions/{id}/messages/stream` | SSE 事件流 |
| GET | `/api/v1/runs/{id}` | 运行详情 + SQL 审计 |
| GET | `/api/v1/audit/sql` | 审计流水 |

## 融入运行时（与 Node 栈共存）

Python 服务是**可选侧车**，不替换也不阻塞现有 TypeScript 栈：

```bash
# .env
PY_API_ENABLED=1
PY_API_PORT=8790
METADATA_DB_PATH=storage/metadata/py-workbench.sqlite
```

`npm run start` 会：

1. 拉起 Node API（:8787）与 Web（:3000）——行为不变
2. 检测到 `PY_API_ENABLED=1` 后追加拉起 Python 服务，自动探测 `.venv` 解释器
3. 轮询 `/health` 最多 30 秒并打印就绪地址
4. 任一进程退出时统一向下游发送信号，避免孤儿进程

设计约束：

| 关注点 | 做法 | 原因 |
| --- | --- | --- |
| 端口 | 独立 `PY_API_PORT`，默认 8790 | 不与 Node API 抢端口 |
| 元数据库 | 独立 `py-workbench.sqlite` | 两边表名重叠，共库会互相破坏 schema |
| 前端复用 | `API_PROXY_TARGET=http://127.0.0.1:8790` | 现有 Next UI 直接指向 Python 服务即可试用 |
| 进程模型 | sidecar，非 worker | 保持单一职责，便于独立升级/重启 |
| 打包 | 桌面壳用 PyInstaller/Nuitka 单文件 | 与 Rust/Go 壳的 sidecar 方案一致 |

## Python 生态能力

| 能力 | 依赖 | 状态 |
| --- | --- | --- |
| 表格分析（groupby/pivot/清洗） | pandas + numpy | ✅ 已接入 `/api/v1/analytics/run` |
| 统计与预测（回归、季节性、异常检测） | statsmodels / scikit-learn | 规划中 |
| 语义检索（知识库向量化） | sentence-transformers + sqlite-vec/FAISS | 规划中 |
| 多引擎 SQL | SQLAlchemy + duckdb | 规划中 |
| 长任务队列 | arq（Redis 可选） | 规划中 |

`/api/v1/analytics/run` 的工作方式：先执行只读 SQL 取数（保留原生类型），再在**子进程**中把结果装载成 DataFrame 执行用户代码，超时默认 30 秒，stdout 截断 20k 字符。示例：

```json
{
  "datasourceId": "dtc-growth-demo",
  "sql": "SELECT channel, COUNT(*) AS orders, SUM(gross_revenue) AS revenue FROM orders GROUP BY channel",
  "code": "result = df.assign(share=(df['revenue'] / df['revenue'].sum()).round(3))"
}
```

返回：

```json
{"stdout": "   channel  orders   revenue  share\n0     ebay     265  23617.44  0.299...", "rowCount": 4}
```

## 安全边界

- **只读 SQL**：`sqlglot` 解析 AST，仅允许单条 `SELECT/WITH`，命中写关键字或 DML/DDL 节点直接拒绝。
- **强制行数上限**：未写 `LIMIT` 的查询自动包裹 `SELECT * FROM (...) LIMIT N`。
- **只读连接**：SQLite 以 `mode=ro` URI 打开，物理层禁止写入。
- **凭据加密**：模型 API Key 用 `SECRET_MASTER_KEY` 派生密钥加密后存库，接口只返回 `hasSecret`。
- **CSRF**：写操作必须携带 `X-CSRF-Token`，与会话内 token 比对。

## 目录结构

```
services/api-python/
├── app/
│   ├── main.py          # FastAPI 入口、统一错误包装
│   ├── settings.py      # 读取根目录 .env + 环境变量
│   ├── db.py            # SQLite 元数据库、schema、演示数据播种
│   ├── security.py      # Argon2 密码、会话、CSRF、Fernet 加密
│   ├── sql_guard.py     # 只读 SQL 策略
│   ├── datasources.py   # 数据源适配器（当前 SQLite）
│   ├── agent.py         # Schema → SQL → 回答 的最小 Agent
│   ├── api_auth.py      # 认证路由
│   ├── api_config.py    # 工作区配置路由
│   └── api_runs.py      # 会话 / 运行 / 审计路由
├── tests/smoke_python_api.py
├── devserver.py
└── requirements.txt
```

## 后续路线

1. 补齐数据源适配器：PostgreSQL / MySQL / DuckDB / CSV（`datasources.py` 单点扩展）
2. 把 Agent 从「一次性生成 SQL」升级为多步：Schema 校验 → 试算 → 自我修正
3. 与前端 `/data-tasks` 对接：通过 `API_PROXY_TARGET` 指向 Python 服务即可复用现有 UI
4. 迁移知识库与 MCP：Python 侧已有成熟 SDK，可平滑补齐
