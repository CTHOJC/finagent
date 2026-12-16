# FinAgent — A股智能金融研究平台

前后端分离的 A 股智能金融研究平台（PRD V1.1，10 天 MVP）。后端只提供 JSON API，前端只通过 `/api/v1` 调用后端，不直连数据库、Redis、MCP 或 LLM。

本报告仅用于信息整理与研究演示，不构成投资建议。

## 仓库结构

```text
finagent/
├── frontend/   # Vue 3 + TypeScript + Vite，独立构建/部署
├── backend/    # FastAPI + Celery Worker，独立运行
├── docs/       # Spike 结论、ADR（Day 2 起补全）
├── docker-compose.yml  # frontend + backend + worker + mysql + redis
└── README.md
```

## 独立启动（开发）

### 后端（单独启动，不依赖前端）

```bash
cd backend
cp .env.example .env   # 填写本地占位值，不要提交 .env
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
# 验证：curl http://localhost:8000/health
# 搜索占位：curl "http://localhost:8000/api/v1/stocks/search?q=茅台"
```

Worker（单独进程，需要 Redis）：

```bash
cd backend
celery -A app.worker.celery_app.celery_app worker --loglevel=info
```

### 前端（单独启动/构建，不依赖后端构建产物）

```bash
cd frontend
cp .env.example .env
npm install
npm run dev      # http://localhost:5173，/api 代理到本地后端
npm run build    # 独立构建产物 dist/
```

### Docker Compose（一键启动 5 个服务）

```bash
docker compose up --build
# 前端 http://localhost:8080，后端 http://localhost:8000/health
# backend / worker 通过 docker-compose.yml 的 env_file 读取 ./backend/.env
# （LLM / MCP 变量）；先确认 .env 已填好，up 后用任务详情的真实 Token/成本
# （而非 0 token / $0.0000）确认不是 Mock 模式。
```

## 前后端分离验证方法

1. **独立构建**：前端 `npm run build` 成功，后端 `pytest -q`（Day 3 起）通过，二者互不依赖对方产物。
2. **停前端，后端仍可用**：停止 frontend 容器后，`curl http://localhost:8000/health` 仍返回 200。
3. **停后端，前端不白屏**：停止 backend 后，前端应展示可理解的错误提示（见工作台搜索的错误态），而不是空白页。
4. **无直连**：前端代码中不得出现数据库连接串、MCP 地址、LLM API Key；所有请求必须经过 `frontend/src/api/client.ts`。可用 `grep -r "mcp\|DATABASE_URL\|sk-" frontend/src` 自查（应无命中）。

## API 契约（Day 1 冻结）

统一前缀 `/api/v1`，错误体 `{code, message, request_id}`，时间均为 ISO 8601 + 时区。契约唯一事实来源是后端 Pydantic Schema（`backend/app/schemas/`），前端类型在 `frontend/src/types/` 中对齐。字段变更必须同步两端并记录在 `CHANGELOG.md`。

- `GET /health` — 健康检查（依赖状态：ok / degraded / unknown / down）
- `GET /api/v1/stocks/search?q=茅台` — 股票搜索（Day 1 为占位实现，返回空列表）
- `GET /api/v1/stocks/{symbol}/quote` — 行情（Day 2/3 接入）
- `POST /api/v1/analysis/tasks` — 创建任务（Day 3，支持 `Idempotency-Key`）
- `GET /api/v1/tasks/{task_id}` — 任务状态（Day 3）
- `GET /api/v1/reports/{report_id}` — 报告（Day 6）
- `GET /api/v1/admin/mcp/*` — MCP 管理（Day 2，需鉴权）

## 当前状态（Day 12 完成，2026-12-14：RAG 受限版 + SSE）

- 已完成：LangGraph 多 Agent（Market / Financial / News / RAG 并行 + Merge）、公告/财报 RAG 知识库（上传+切分+向量检索+报告引用，Qdrant 本地模式 + 本地存储实测；语义 embedding 模型未在本机下载验证、Qdrant 服务端/MinIO 未连真实服务，见 `docs/KNOWN_ISSUES.md`）、SSE 实时事件（同一 events 端点内容协商，JSON 轮询保留；前端 EventSource + 失败回退轮询）、确定性 Reviewer + LLM 复核、报告生成（十节）与报告页、任务成本统计（Token / 成本，任务详情页可见）、`/health` 实查 MySQL / Redis / Celery Worker / MCP Gateway、工作台系统状态展示、Eval 全量复跑（Mock 与 live 均为 20/20）、接口文档与演示脚本（`docs/API.md`、`docs/DEMO_SCRIPT.md`）、4 篇 ADR（`docs/adr/` ADR-001~004）、已知问题清单与简历要点（`docs/KNOWN_ISSUES.md`，Day 11 收尾版；`docs/RESUME_BULLETS.md`，Day 10 终版）。验证：pytest **142 passed**（2026-12-14，连跑 2 次全部通过；125 + RAG 12 + SSE 5），前端构建通过。
- Eval（2026-12-14 复跑）：Mock 模式 20 条 **20 通过 / 0 失败 / 0 未模拟**，工具成功率 26.03%（38/146），耗时 P50 0.01s / P95 0.0585s，成本 $0.00，Reviewer 拦截率 0/0（未测得），详见 `docs/EVAL_REPORT.md`；live 模式（真实 DeepSeek deepseek-flash，市场数据仍为 Mock）同样 **20/20**，P50 16.725s / P95 21.1675s，单任务成本均值 $0.001923 / 最高 $0.002736，详见 `docs/EVAL_REPORT_LIVE.md`。5 项人工抽查（Day 11）全部通过、0 幻化数字。Mock 数字只代表 Mock 模式，不可当作 live 结果引用；26.03% 与 Day 8 的 21.35% 不可直接比（成功数同为 38，分母变化是 Gateway 审计口径修正）。
- LLM：Key 已于 2026-11-20 提供并实测通过（DeepSeek；live 单股 600519.SH 18.8s，真实 LLM 复核 7 条观察、无降级）。Docker Compose 已为 backend / worker 加 `env_file: ./backend/.env`（2026-11-24），但 `docker compose config` 与 `up --build` 后验证在本机环境（无 docker 命令）仍未完成，需在有 Docker 的机器上补验。
- 未完成 / 待验证：真实行情未接通；Provider B 仍为存根；真实 Celery Worker + Redis 待 Docker 验证；RAG 语义 embedding 模型待批准下载后本机验证、Qdrant 服务端/MinIO 待真实服务验证；MCP 管理端点仍为存根；演示脚本已备好（`docs/DEMO_SCRIPT.md`，8–10 分钟），但未做实际演练、无截图/录屏。完整清单见 `docs/KNOWN_ISSUES.md`。
