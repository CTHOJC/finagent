# FinAgent API 接口文档

> 生成方式：对照 `backend/app/main.py` 与 `backend/app/api/*.py`、各 `schemas/*.py` 手写整理，与代码同源（注意：`/api/v1` 路由挂在子应用上，FastAPI 自动生成的顶层 `/openapi.json` 不含它们，以本文件和各路由源码为准）。API 版本 `0.1.0`（`main.py`）。最后更新：2026-11-24（Day 9）。

## 约定

- Base URL：`http://<host>:<port>`；业务路由全部挂在 `/api/v1` 下（`main.py` 的 `api_v1` 子应用），唯一例外是顶层 `GET /health`。
- 响应均为 JSON；后端不渲染 HTML、不托管前端静态文件（PRD V1.1 §3.1）。
- 每个响应都带 `X-Request-Id` 响应头（未传则由中间件生成 `req_<12位hex>`）；错误体里也含 `request_id`，排障时按它查日志。
- 允许的请求头：`Content-Type`、`Authorization`、`Idempotency-Key`、`X-Request-Id`；允许的方法：`GET`、`POST`（CORS 配置，见 `main.py`）。
- 错误体（`schemas/common.py` 的 `ApiErrorBody`）：`{ "code", "message", "request_id" }`。已知错误码：`TASK_NOT_FOUND`（404，未知 task_id）、`REPORT_NOT_FOUND`（404，未知 report_id）、上游失败时行情接口返回 502 并透传上游错误码。`Idempotency-Key` 复用但请求体不同时返回 409。

## 接口一览

| 方法 | 路径 | 用途 | 落地 |
| --- | --- | --- | --- |
| GET | `/health` | 存活 + 依赖状态 | Day 8 实查依赖 |
| GET | `/api/v1/stocks/search?q=` | 按代码/名称搜股 | Day 3，接 MCP Gateway |
| GET | `/api/v1/stocks/{symbol}/quote` | 单股最新行情 | Day 3，接 MCP Gateway |
| POST | `/api/v1/analysis/tasks` | 创建分析任务 | Day 3，Celery 执行 |
| GET | `/api/v1/tasks/{task_id}` | 任务状态（含成本） | Day 3 / Day 7–8 成本字段 |
| GET | `/api/v1/tasks/{task_id}/events` | 任务事件（JSON 轮询 / SSE 内容协商） | Day 3 / Day 12 SSE |
| POST | `/api/v1/rag/documents` | 上传公告/财报并索引（multipart） | Day 12 |
| GET | `/api/v1/rag/documents?symbol=` | 列出已索引文档 | Day 12 |
| DELETE | `/api/v1/rag/documents/{document_id}` | 删除文档与向量 | Day 12 |
| POST | `/api/v1/rag/search` | 检索引用片段 | Day 12 |
| GET | `/api/v1/reports/{report_id}` | 取研究报告 | Day 6 |
| — | `/api/v1/admin/mcp/*` | MCP 管理端点 | 存根，未实现（见末节） |

## GET /health

依赖实查（Day 8，`app/core/health.py`）：MySQL 跑 `SELECT 1`、Redis 发 `PING`、Celery 看 Worker 是否应答、MCP 看 Gateway 聚合状态。每个依赖取值为 `ok / degraded / unknown / down`；Mock 单独永远不是 `ok`，未配真实 Provider A 时 MCP 为 `degraded`。`/health` 本身不报 500——依赖失败只降级为状态值。

响应示例（本机无 MySQL/Redis 时的 Day 8 实测形态）：

```json
{
  "status": "ok",
  "app": "finagent",
  "dependencies": {
    "mysql": "down",
    "redis": "down",
    "celery_worker": "unknown",
    "mcp_provider": "degraded"
  }
}
```

## GET /api/v1/stocks/search

- 查询参数：`q`（必填，1–50 字符），按代码或名称搜索。
- 响应 `StockSearchResponse`：`{ "items": [{ "symbol": "600519.SH", "name": "贵州茅台", "exchange": "SSE" }] }`。
- 真实无匹配返回空列表；**上游失败返回 502，绝不返回空列表冒充无匹配**（Day 3 语义，见 `stocks.py`）。

## GET /api/v1/stocks/{symbol}/quote

- 响应 `QuoteResponse`：`{ "symbol", "name", "quote": {...}, "metadata": {...} }`。
- `metadata`（`QuoteMetadata`）：`source`、`data_timestamp`、`retrieved_at`、`is_delayed`（默认 `true`）、`data_mode`（`real / mock / mixed`）。
- 诚实口径：Mock 答案会标注 `data_mode: "mock"`，且行情价为 `None`；上游失败返回 502 并透传上游错误码。

## POST /api/v1/analysis/tasks

创建分析任务（PRD §11.3）。成功返回 **201**。

请求体 `CreateTaskRequest`：

```json
{
  "symbol": "600519.SH",
  "task_type": "comprehensive",
  "modules": ["market", "financial", "news"]
}
```

- `symbol`：必填，1–20 字符；`task_type` 默认 `"comprehensive"`；`modules` 默认 `["market", "financial", "news"]`。
- 幂等：`Idempotency-Key` 请求头。同一 key + 同一请求体重放返回同一个 `task_id`；同一 key + 不同请求体返回 **409**。
- 执行不在接口内完成：只建 `agent_task` 行（`PENDING`）并派给独立 Celery Worker，**不用 FastAPI BackgroundTasks**（PRD V1.1，`analysis.py`）。

响应 `CreateTaskResponse`：`{ "task_id", "status": "PENDING", "created_at": "<ISO 8601 带时区>" }`。

## GET /api/v1/tasks/{task_id}

响应 `TaskStatusResponse`：

```json
{
  "task_id": "...",
  "status": "RUNNING",
  "progress": 65,
  "current_step": "merge",
  "steps": [
    { "name": "market", "status": "succeeded", "started_at": "...", "finished_at": "..." }
  ],
  "report_id": "...",
  "total_tokens": 1234,
  "cost_usd": 0.0012,
  "cost_basis": "deepseek-flash off-peak"
}
```

- `status` 取值：`PENDING / RUNNING / SUCCEEDED / FAILED / CANCELLED`。
- `progress`：0–100 的整数；Day 6 图执行到 report 时约 95，`SUCCEEDED` 为 100。
- `report_id`：任务完成并生成报告后才有值，前端凭它跳“查看研究报告”。
- 成本字段（Day 7–8）：`total_tokens` / `cost_usd` / `cost_basis`。未定价模型显示成本为 `null`（前端显示“未计价”）；Mock 模式记 0 token / `$0.0000`。
- 未知 `task_id` 返回 404 `TASK_NOT_FOUND`。
- 前端以 SSE 订阅下面的 events 接口（Day 12）；SSE 不可用时回退到轮询本接口 + events 接口。

## GET /api/v1/tasks/{task_id}/events

Day 12 起按 `Accept` 内容协商，同一路径两种形态，读同一张 append-only 事件表：

- 默认（无 `text/event-stream`）：返回事件列表 `TaskEventResponse[]`：`{ "id", "event_type", "step", "message", "created_at" }`，按时间顺序。Day 3 轮询契约不变，仅新增 `id` 字段。
- `Accept: text/event-stream`（浏览器 `EventSource` 自动发送）：SSE 推送。`id:` 为事件行 id，断线重连带 `Last-Event-ID` 时从该 id 之后续传（不重放、不丢）；`event:` 为事件类型——PRD §11.3 九类 `task_started / plan_created / agent_started / tool_called / tool_completed / agent_completed / review_completed / report_generated / task_failed`，旧事件（`task_created / status_changed / step_*` 等）同名推送；`data:` 为 JSON（事件字段 + 发送时任务 `status / progress / current_step`）。每 15 秒发 `: heartbeat` 注释；任务终态且事件刷完后服务端关闭流，前端须在终态主动关闭、不再重连。未知任务返回 404 JSON，不开空流。

## RAG 知识库（Day 12，受限版 PRD §6.1 / §8.5）

- `POST /api/v1/rag/documents`（multipart：`file` + `symbol` + 可选 `title` + `source_label=user_upload|synthetic_fixture`）→ 201 `RagDocumentResponse`（含 `page_count / chunk_count / embedding_model / embedding_kind / storage_backend`）。支持 PDF（文本层）/ `.txt` / `.md`，上限 10 MB；扫描件无文本层返回 422 `RAG_INGEST_REJECTED`（无 OCR）；embedding/向量库不可用返回 503 `RAG_UNAVAILABLE` 并说明原因，不静默降级换向量空间。
- `GET /api/v1/rag/documents?symbol=600519.SH` → 已索引文档列表。
- `DELETE /api/v1/rag/documents/{document_id}` → 204，同时删向量与原文件；不存在返回 404 `RAG_DOCUMENT_NOT_FOUND`。
- `POST /api/v1/rag/search`（`{symbol, query, top_k}`）→ `RagSearchResponse`，引用含出处文件、页码、原文片段、分数、`source_label` 与 `embedding_kind`。合成夹具在报告与接口里始终带标注，不冒充真实公告。
- 任务 `modules` 新增可选 `rag`（默认包含）：RAG Agent 与 market/financial/news 并行检索，报告第五节带引用（出处 + 页码 + 原文片段）；无文档/无命中时该路 `unavailable` 并说明原因，不编造引用。引用片段中的数字经确定性 Reviewer 核查，追溯不到即降级删除。

## GET /api/v1/reports/{report_id}

响应 `ReportResponse`（PRD §9.2 十节结构，§11.3）：

```json
{
  "report_id": "...",
  "task_id": "...",
  "symbol": "600519.SH",
  "title": "...",
  "summary": "...",
  "sections": [
    { "title": "...", "content": "...", "available": true, "unavailable_reason": null }
  ],
  "evidence": [
    { "source": "...", "data_timestamp": "...", "retrieved_at": "...", "reference": "..." }
  ],
  "warnings": ["..."],
  "disclaimer": "..."
}
```

- `sections`：十节；某节无数据时 `available: false` 并给 `unavailable_reason`，不编数字凑数。
- `evidence`：每条证据带来源与取数时间；报告数字须能追溯到证据，否则确定性 Reviewer 会降级/删除（Day 6）。
- 未知 `report_id` 返回 404 `REPORT_NOT_FOUND`。

## 未实现：/api/v1/admin/mcp/*

`app/api/mcp_admin.py` 仍是 Day 2 的 TODO 存根：`GET /admin/mcp/servers`、`GET /admin/mcp/tools`、`POST /admin/mcp/servers/{id}/health-check`、`POST /admin/mcp/tools/{tool}/test` 均未实现。按文件内注释，开放前须先定最小管理鉴权方案，且绝不返回密钥或 token。Day 9–10 不做，留待后续。

## 快速验证（curl）

```bash
# 1. 健康检查
curl -s http://localhost:8000/health

# 2. 搜股
curl -s "http://localhost:8000/api/v1/stocks/search?q=600519"

# 3. 建任务（幂等键可自选）
curl -s -X POST http://localhost:8000/api/v1/analysis/tasks \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-600519-001" \
  -d '{"symbol": "600519.SH"}'

# 4. 轮询状态（把 TASK_ID 换成上一步返回的）
curl -s http://localhost:8000/api/v1/tasks/<TASK_ID>

# 5. 取报告（report_id 在任务 SUCCEEDED 后的状态响应里）
curl -s http://localhost:8000/api/v1/reports/<REPORT_ID>
```

注意：Docker 部署时 backend 与 worker 须通过 `env_file: ./backend/.env` 注入真实 LLM/MCP 配置（Day 9 已修），否则服务会静默走 Mock——`data_mode: "mock"`、价格 `None`、成本 0 token / `$0.0000`，即为 Mock 模式的表征。
