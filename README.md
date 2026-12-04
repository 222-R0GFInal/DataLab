# DataLab

DataLab 是一个可自托管的 AI 数据分析工作台。用自然语言提出业务问题后，系统会读取表结构和可用的指标口径，执行多表、多步骤的只读查询，并把结果整理成表格、图表或报告。每次分析都保留 SQL、工具调用和执行记录，便于复核。

[业务演示](#业务演示) · [快速开始](#快速开始) · [技术栈](#技术栈) · [支持的数据源](docs/zh/reference/supported-datasources.md) · [项目文档](#项目文档)

<p align="center">
  <img alt="Next.js 15" height="24" src="https://img.shields.io/badge/Next.js-15-171717?style=flat&amp;logo=nextdotjs&amp;logoColor=white" />
  <img alt="React 19" height="24" src="https://img.shields.io/badge/React-19-087E9B?style=flat&amp;logo=react&amp;logoColor=61DAFB" />
  <img alt="TypeScript 5" height="24" src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat&amp;logo=typescript&amp;logoColor=white" />
  <img alt="Node.js 22 或以上" height="24" src="https://img.shields.io/badge/Node.js-22%2B-43853D?style=flat&amp;logo=nodedotjs&amp;logoColor=8CC84B" />
  <img alt="Tailwind CSS 4" height="24" src="https://img.shields.io/badge/Tailwind%20CSS-4-007D9C?style=flat&amp;logo=tailwindcss&amp;logoColor=38BDF8" />
  <br />
  <img alt="SQLite" height="24" src="https://img.shields.io/badge/SQLite-176794?style=flat&amp;logo=sqlite&amp;logoColor=white" />
  <img alt="DuckDB" height="24" src="https://img.shields.io/badge/DuckDB-FFF000?style=flat&amp;logo=duckdb&amp;logoColor=black" />
  <img alt="Python" height="24" src="https://img.shields.io/badge/Python-3776AB?style=flat&amp;logo=python&amp;logoColor=white" />
  <img alt="FastAPI 0.115" height="24" src="https://img.shields.io/badge/FastAPI-0.115-007C70?style=flat&amp;logo=fastapi&amp;logoColor=white" />
  <img alt="pandas 2.2" height="24" src="https://img.shields.io/badge/pandas-2.2-150458?style=flat&amp;logo=pandas&amp;logoColor=white" />
</p>

## 业务演示

用一段完整操作看看 DataLab 怎么做网店退款排查。演示保留左侧工作区、中间对话和右侧控制台，录下新建任务、填写问题、查看表结构与只读查询、核对结果的过程。等待时间已剪短。

> 我是网店运营，想先弄清退的钱主要出在哪个渠道。用全部示例订单比较退款最多的两个渠道。请列商品名、退款金额和订单数，最后用一句大白话告诉我先查哪笔退款。退款原因请以记录为准。

[![DataLab 全页操作演示，展示退款提问、工具追踪、查询详情和业务结果](docs/assets/readme/datalab-refunds-walkthrough.gif)](docs/assets/readme/datalab-refunds-walkthrough.mp4)

在内置示例的 32 笔订单中，天猫「修护护肤套装」退款 399 元，抖音「高浓度精华 A」退款 299 元，各涉及一笔订单。可以先查天猫这笔退款工单。控制台的「追踪」和「详情」会展示 DataLab 为得出结论实际调用了哪些工具。

## 核心能力

- **接入已有数据源**。支持 PostgreSQL、MySQL、Snowflake、BigQuery、ClickHouse 等数据库和数仓，也可读取 CSV、Excel 等本地文件。内置直营电商增长复盘案例可用于试用。
- **分析多表业务问题**。结合表结构、指标定义和字段关系，分步骤查询与验证。可选接入 DataLink，补充业务实体、表关联路径和关系置信度。
- **控制数据访问**。主运行路径通过数据网关执行只读查询，提供凭据隔离、行数限制、超时、字段脱敏和 SQL 审计。
- **保留分析证据**。支持并行会话、从历史步骤创建分支，以及引用已有的表格或文本片段继续提问。分析产出可以预览、导出和复用。
- **自托管并配置模型**。提供网页工作台、终端界面和 API。可配置兼容 OpenAI 接口的模型服务，例如通义千问、DeepSeek 或 GPT。

## 技术栈

| 模块 | 技术 | 用途 |
| --- | --- | --- |
| 网页工作台 | Next.js 15、React 19、TypeScript 5、Tailwind CSS 4、Recharts 3 | 网页界面、同源 API 代理和数据可视化 |
| 主后端 | Node.js 22 或以上、TypeScript 5、npm 工作区 | 提供认证、工作区配置、数据访问和任务 API |
| 分析智能体 | Mastra、CopilotKit、AG-UI、MCP | 组织模型和工具调用，通过事件流同步执行进度 |
| 数据网关与存储 | SQLite、libSQL、DuckDB | 保存工作区元数据和智能体状态，并按需查询本地分析数据 |
| 终端界面 | React、Ink 7 | 在终端中提问、查看运行过程和导出结果 |
| 可选 Python 服务 | FastAPI 0.115、Uvicorn、pandas 2.2、NumPy 2.2、SQLGlot | 提供独立的只读 SQL 和表格分析接口 |
| 可选语义服务 | DataLink、Python、MCP | 通过独立部署的服务提供表、字段与业务概念的关系 |
| 测试 | Vitest、Node.js 测试运行器、pytest | 验证前端、接口、数据网关和 Python 服务 |

默认启动的是 Node.js 后端和网页工作台。Python 服务与 DataLink 都可按需接入，配置见 [Python 服务说明](services/api-python/README.md) 和 [DataLink 中文说明](services/datalink/README_zh.md)。

## 分析流程

1. 在工作区选择数据源和模型，用自然语言提出问题。
2. 智能体检查表结构，结合可用的指标定义和字段关系确定查询步骤。
3. 数据网关执行只读查询，并保存 SQL 和审计信息。
4. 在工作台查看表格、图表或报告，按需导出，或引用结果继续提问。

## 快速开始

先克隆代码并进入仓库根目录。

```bash
git clone https://github.com/222-R0GFInal/DataLab.git
cd DataLab
```

### Ubuntu 或 Debian 一键部署

```bash
./deploy.sh
```

脚本安装依赖、生成配置、构建项目，并在后台启动网页和 API。需要终端界面时，在另一个终端运行 `./deploy.sh tui`。

### Windows、macOS 或 Linux 手动启动

请安装 Node.js 22 或以上版本，然后安装依赖。

```bash
npm install
```

macOS 或 Linux 用户可复制配置样例。

```bash
cp .env.example .env
cp apps/web/.env.example apps/web/.env.local
```

Windows PowerShell 对应命令如下。

```powershell
Copy-Item .env.example .env
Copy-Item apps/web/.env.example apps/web/.env.local
```

在 `.env` 中设置至少 32 个字符的随机 `AUTH_SESSION_SECRET`，并将 `AUTH_PUBLIC_BASE_URL` 设为实际访问地址。本地试用可使用样例中的测试邮件模式，正式部署的邮件与反向代理配置见[快速开始指南](docs/zh/quick-start.md)。

```bash
npm run build
npm run build:web
npm run start
```

网页默认监听 `3000` 端口，主 API 默认监听 `8787` 端口。打开 [本地登录页](http://127.0.0.1:3000/login)，注册或登录后配置模型，选择内置直营电商增长复盘数据源，再试问「请列出当前数据源中的数据表和主要字段」。

## 项目文档

| 目标 | 文档 |
| --- | --- |
| 了解功能和版本 | [产品概览](docs/zh/overview.md) · [能力全览](docs/zh/capabilities.md) · [v0.2.0 发布说明](docs/zh/releases/v0.2.0.md) |
| 使用网页或终端 | [网页工作台](docs/zh/guides/web-workbench.md) · [终端界面](docs/zh/guides/tui.md) |
| 配置数据源 | [数据源指南](docs/zh/guides/data-sources.md) · [支持的数据源](docs/zh/reference/supported-datasources.md) |
| 集成接口 | [REST API](docs/zh/reference/rest-api.md) · [运行时与 AG-UI](docs/zh/reference/agent-runtime.md) |
| 了解架构与安全 | [架构概览](docs/zh/architecture/overview.md) · [安全说明](docs/zh/security.md) |

## 路线图

- 完善统一语义层，支持持续维护指标、实体、关系、数据血缘和访问策略。
- 扩充分析流程的评测，覆盖自然语言转 SQL、检索、工具调用和端到端任务。
- 完善企业治理能力，包括角色权限、审批、审计导出和成本控制。

## 参与贡献

欢迎在本仓库提交问题或改进建议。提交代码前请运行 `npm run build`，并执行改动所涉及的测试。网页测试可用 `npm run test:web`，数据网关可用 `npm run smoke:data-gateway`。涉及部署、接口或可见功能的改动，请同步更新文档。详见[贡献指南](CONTRIBUTING.md)。

## 来源与许可证

DataLab 基于[上游开源项目](https://github.com/datagallery-lab/datafoundry)继续开发，加入了可选的 Python 后端和 pandas 分析。上游贡献者署名保留在 Git 提交历史和 [Apache 2.0 许可证](LICENSE)中。

感谢 LINUX DO 社区，以及 Mastra、AG-UI、CopilotKit、Ink 和 MCP 等开源项目。
