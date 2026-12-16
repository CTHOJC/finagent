# CHANGELOG

API 契约变更记录（PRD V1.1 第 3 章：字段变更必须同步前后端并记录于此）。

## 2026-11-15 — Day 1 骨架（契约冻结 v0.1.0）

- 冻结初始契约：`GET /health`、`GET /api/v1/stocks/search`、`GET /api/v1/stocks/{symbol}/quote` 及任务/报告 Schema 占位定义。
- 后端事实来源：`backend/app/schemas/`；前端对齐类型：`frontend/src/types/`。
- 尚无契约变更。

## 2026-11-17 — Day 2 MCP Gateway（无契约变更）

- 新增内部契约：MCP Gateway 统一返回格式（PRD 7.4，`backend/app/mcp/types.py`），`metadata.data_mode`（real / mock）与 `fallback_chain` 须透传到报告；上游失败与无匹配分开（`match_status`）。
- 新增：`backend/app/mcp/`（Gateway、Tool Registry、ashare Streamable HTTP 客户端、Provider B 存根、Mock）与契约测试 `backend/tests/test_mcp_gateway.py`（7 项，pytest 共 10 passed）。
- 未变：`GET /api/v1/stocks/search` 仍为 Day 1 占位（返回空列表），未接 Mock；live 数据仍未接通，见 `docs/MCP_INTEGRATION.md`。

## 2026-11-18 — Day 3 行情服务 + 任务管理（新增端点）

- 新增端点：`POST /analysis/tasks`（201，`Idempotency-Key`，重复键同 payload 返回同一 task_id，不同 payload 返回 409 `IDEMPOTENCY_KEY_REUSED`）、`GET /tasks/{task_id}`、`GET /tasks/{task_id}/events`（JSON 轮询）。
- `GET /stocks/search` 与 `GET /stocks/{symbol}/quote` 接入 MCP Gateway（A→B→Mock），`data_mode` 与 `retrieved_at` 透传；Mock 行情价格仍为 None；上游失败返回 502 与上游错误码，不再返回空成功。
- 新增 `agent_task` / `agent_task_event` 表（Alembic `002_agent_task`），状态机 PENDING→RUNNING→SUCCEEDED/FAILED/CANCELLED，RUNNING 超时 600 秒可回收为 FAILED；Celery `finagent.run_analysis` 目前只跑 plan + market 两步，financial/news/review/report 待 Day 4 LangGraph，任务完成后停在 RUNNING（30%），不谎报 SUCCEEDED。
- 修复：`ApiError` 处理器此前只注册在外层 app，挂载的 `/api/v1` 子应用内抛出的 `ApiError` 会变成裸 500；现两处都注册。
- 未变：既有字段与响应结构不变；`POST /analysis/tasks` 在 Redis 不可达时不挂起请求，任务保持 PENDING 并记 `dispatch_failed` 事件（实测直接 `.delay()` 会在 kombu 重试里卡约 19 秒）。

## 2026-11-19 — Day 4 补账（晚间）：LangGraph 图 + Supervisor + Market Agent

- 新增 `backend/app/agents/`：PRD 8.3 `FinAgentState`（evidence/warnings/errors 用 `add` reducer 累积，禁止覆盖）、StateGraph `START → supervisor → market → END`、Supervisor 只做计划与路由（未实现模块记 `deferred`，不静默丢弃）、Market Agent 经 MCP Gateway 取行情并输出结构化 `MarketAnalysis`。
- 结构化输出与 Prompt 版本管理：`prompts/v1/supervisor.md`、`prompts/v1/market.md`（文件加载，版本号写入 plan）；LLM 未配 Key 时为 mock 模式，不发任何 LLM 调用，确定性摘要兜底；配 Key 后 LLM 只可起草无数字的 prose，含数字的草稿直接丢弃，数字只来自证据数据。
- Market 结果可持久化：`agent_task` 新增 `market_result_json`（Alembic `003_market_result`）；Celery `run_analysis` 改走图执行，plan/market 步骤照常流转，任务仍停 RUNNING 30%，financial/news/review/report 待 Day 5/6。
- 测试：新增 `backend/tests/test_day4_graph.py`（10 项），pytest 共 **33 passed**；含 Mock 下 price 恒为 None、失败隔离（上游错误码原样透传）、worker 持久化断言。既有 23 项无回退。
- 未变：仍无 LLM Key（`.env` 不存在），真实 LLM 调用未验证；Provider B 仍为存根；真实行情未接通；前端无改动（任务详情页已按步骤通用渲染，轮询展示随步骤更新）。

## 2026-11-20 — Day 5 并行三路 Agent + Merge + 模型降级

- 图拓扑改为 `START → supervisor → [market ∥ financial ∥ news] → merge → END`；Supervisor 将 financial/news 由 deferred 改为 planned；新增 Financial / News Agent（结构化输出 `FinancialAnalysis` / `NewsAnalysis`，status success/unavailable/failed）与 Merge 节点（失败隔离、各路状态表、`data_mode` 由 Merge 单一写入）。
- 模型降级（PRD 8.4）：主模型调用失败时降级一次到 `llm_fallback_model`，并在 agent warnings 中记录；数字驳回、解析失败不触发降级。
- `agent_task` 新增 `financial_result_json` / `news_result_json`（Alembic `004_financial_news_result`）；Worker 持久化三路结果，unavailable 的步骤记 skipped，任务仍停 RUNNING（进度 65%），review/report 待 Day 6。
- 前端任务详情页：步骤状态中文展示，skipped 步骤显示“数据暂不可用”黄色提示，不用模拟数字补全。
- 测试：新增 `backend/tests/test_day5_graph.py`（8 项），pytest 共 **41 passed**；Day 3/Day 4 测试中已被取代的断言已同步更新。
- 夜间（23:00 后）：收到填好的 .env——实为 DeepSeek Key，修正 `LLM_PROVIDER` qwen→deepseek、`LLM_FALLBACK_MODEL` deepseek-v4-flash（旧名）→deepseek-v4-pro；修复 LLM 客户端构造缺陷（no_proxy 括号 IPv6 致 httpx InvalidURL；清理括号条目、保留代理与自定义 CA，`trust_env=False` 另致 TLS 校验失败）；真实 LLM 调用已验证（主模型起草 11.89s，3 条无数字 observations），降级路径已验证（主模型失败时一次降级到 deepseek-v4-pro，downgraded=True）；新增回归测试与 tests/conftest（测试强制 Mock 模式，不依赖 ambient .env），pytest **42 passed**。
- 未变：Provider B 仍为存根；真实行情未接通。

## 2026-11-21 — Day 6 确定性 Reviewer + LLM 复核 + Report Agent（报告可查询）

- 确定性 Reviewer 上午落地（`backend/app/agents/reviewer.py`，纯 stdlib）：数字接地校验（0.5% 容差、%↔比率、亿元换算）、股票代码与日期跳过、证据 A–D 分级（A 不自动给）、行情超 2 交易日判 stale、未接地数字进 `downgraded_claims`，不改写 Agent 结果；9 项测试。
- 接线发现并修复一个兼容问题：图里存的是 Analysis 模型 dump（`market_result` 无 `data` 字段，价格在顶层），Reviewer 原先只从 `data` 收集证据数字，会把顶层价格误判为未接地；现同时收集结果自身的非 prose 字段数字，补回归测试。
- LLM 复核：`prompts/v1/reviewer.md`（版本化，无数字要求），`llm_review_node` 复用 `draft_prose`（主模型失败降级一次，记录在 warnings）；无 Key 时 `llm_review` 记 available=False，确定性结论独立成立。
- Report Agent：`backend/app/agents/report.py`，按 PRD 9.2 组装 10 节，只用结构化数据与无数字 prose；`downgraded_claims` 的文本整段删除、不在正文复述（第八节只写计数与分类摘要，完整警告仍在报告 warnings 字段）；不可用章节说明原因；第六节技术指标明确标注未实现（Quant Agent，Day 8）。
- 图拓扑补全：`merge → reviewer → llm_review → report_agent → END`（节点名 `report_agent`：LangGraph 禁止节点名与 state 字段 `report` 同名）；Supervisor 的 review/report 步骤由 deferred 改为 planned。
- 持久化与查询：`analysis_report` 表（Alembic `005_analysis_report`，task_id 唯一防重发，SQLite 实测升级到 head 005）；Worker 跑完 review（80）/report（95）后任务改为 SUCCEEDED（100%），review 未通过不判任务失败；`GET /reports/{report_id}`（未知 ID 404 `REPORT_NOT_FOUND`），`GET /tasks/{task_id}` 增加 `report_id` 字段。
- 前端：ReportView.vue 接真实报告渲染（章节可用/不可用、证据、警告、免责声明），任务详情页 SUCCEEDED 后出现“查看研究报告”链接；`npm run build` 通过（chunk > 500 kB 警告仍在）。
- Prompt 语言：四个起草 prompt（market/financial/news/reviewer）加“用简体中文写 observations”，报告不再中英混杂。
- 测试：pytest **59 passed（2.52s）**（42 → 59：Reviewer 10 项、Report 7 项；Day 3/Day 4/Day 5 中已被取代的 worker/计划断言已同步更新为 SUCCEEDED/100）。
- 实测（临时 venv + 真实 DeepSeek Key，600519.SH，Mock 行情）：全流程 18.8s，SUCCEEDED，报告 10 节（财务/新闻/技术指标标注不可用），LLM 复核真实调用成功（deepseek-flash，7 条中文观察，无降级）；`GET /reports/{id}` 200。市场起草本次未存活（数字驳回或调用失败，走确定性摘要兜底——安全路径按设计工作），市场起草本身昨晚已实测通过。
- 未变：真实行情仍未接通；Provider B 仍为存根；真实 Celery Worker + Redis 未独立运行验证；Reviewer 的“致命缺失回退一次到数据获取”未实现（降级并继续已实现，见 PRD 8.2 回退分支，列为已知取舍）。

## 2026-11-22 — Day 7 成本统计接线（Eval 日上半场）

- 新增 `backend/app/agents/pricing.py`（纯 stdlib）：LLM 价格表 + 单任务成本换算。DeepSeek 官方价（2026-11-22 读取）：`deepseek-flash` 非高峰 $0.15/$0.60、高峰 $0.30/$1.20，`deepseek-v4-pro` 非高峰 $0.66/$1.98、高峰 $1.32/$3.96（高峰为工作日 01:00–04:00 与 06:00–10:00 UTC，周末全天非高峰）；Qwen 阿里云 Model Studio 新加坡价：`qwen3.7-plus` $0.40/$1.60、`qwen-flash` $0.05/$0.40、`qwen-plus` $0.40/$1.20（≤256K 输入）。
- 成本按实测用量算，不估算：四处 LLM 调用点（market/financial/news/`llm_review`）改用 `draft_prose_with_usage`，每次调用的 token 数（含被驳回的草稿、降级调用）以 `usage_records`（`add` reducer，并行三路不丢记录）累积进图状态；`report_node`（最后节点）汇总为 `token_usage` / `cost_usd` / `cost_basis`，报告顶层同步带 `token_usage` / `cost_usd` / `cost_basis` 三个字段（PRD 9.2 十节不变）。
- 诚实口径：用量对象不分缓存命中/未命中，按未命中价算，为保守上限；降级调用的汇总 token 按产出草稿的模型计价；价格表无此模型时 `cost_usd` 为 NULL 并在 `cost_basis` 注明，不编价格。价格以 2026-11-22 读取为准，引用前请复核，供应商 7 月以来已调价两次。
- 持久化：`agent_task` 新增 `prompt_tokens` / `completion_tokens` / `total_tokens` / `cost_usd` / `cost_basis` / `llm_models_json`（Alembic `006_cost_statistics`，SQLite 实测升级/降级/再升级到 head 006）；Worker 从 usage 记录重算后持久化，报告前失败的任务也记录已花费用；Mock 模式无 LLM 调用时 token 为 0、`cost_usd` 为 0.0。
- 测试：新增 `backend/tests/test_day7_cost_wiring.py`（14 项：价格表高峰/非高峰数学、汇总与未定价模型、Mock 图零成本、Fake 客户端 live 图累计 2 次调用 300 token、Worker 持久化零成本与实测成本），pytest 共 **77 passed（2.54s）**；前端 `npm run build` 通过。
- 待办：20 条 Eval 用例尚未跑，EVAL_REPORT（含工具成功率、耗时 P50/P95、单任务成本、Reviewer 拦截率）待 Eval 运行后出；任务详情 API 暂未返回成本字段（成本在任务行与报告 JSON 内）。
- 评测脚本已落地（下午）：`backend/app/eval/runner.py`，一键运行 20 条用例（`python -m app.eval.runner`，`--only` 可单测、`--mock` 强制 Mock LLM），输出 `eval_results.json` + `docs/EVAL_REPORT.md`，含 PRD 10.2 四项指标（工具成功率按 Gateway 审计统计、耗时 P50/P95、单任务成本均值/最大值、Reviewer 拦截率）与人工抽查 5 条样例；模拟类用例（E14–E17）无实现挂钩，不伪造模拟结果，记为 `not_simulated` 并列入已知问题。纯逻辑测试 9 项（`tests/test_day7_eval_runner.py`），pytest 共 **87 passed**（77 → 87，含下述定价修正测试 1 项）。
- 冒烟验证（Mock 模式，E01/E18/E20）：E01 通过；E18 失败——无效代码 999999.SH 仍生成了完整报告（Mock 行情对任意代码返回 success，图内无代码有效性校验）；E20 失败——报告未提及退市（图内无退市信息源）。两项均为真实待修问题，已记入 runner 的已知问题口径，19:30 全量 Eval 会复核。
- 顺带修了一个定价口径缺口：`summarize_usage` 在“有调用记录但 0 token”（如 LLM 调用全部因传输失败未返回响应）时返回空 `cost_basis`，$0.00 会被误读为 Mock 模式；现返回“*N* LLM call(s) attempted, 0 tokens consumed (no response received; …)”。另发现：本研究环境的出站调用被拒，DeepSeek 实时调用在此无法验证，19:30 全量 Eval 须在主会话环境跑 live 模式并以报告中的成本数字为准；若同样出现 “0 tokens consumed”，即 LLM 出口未通。
- 未变：真实行情仍未接通；Provider B 仍为存根；真实 Celery Worker + Redis 未独立运行验证。
- 全量 Eval 已跑（19:30，Mock 模式，`python -m app.eval.runner --mock`，独立复核环境）：20 条用例 13 通过 / 3 失败 / 4 未模拟（已裁决通过率 13/16 = 81.25%），产物 `docs/EVAL_REPORT.md` + `backend/app/eval/eval_results.json`。四项指标（均为 Mock 模式，见下条诚实口径）：工具成功率 0.125（20/160；分 Provider：akshare_direct 0/60、gateway 0/40、mock 20/60——仅 Mock 行情成功，财务/新闻无 Mock 夹具）；耗时 P50 0.01s / P95 0.0255s（无 LLM 调用，近乎空跑）；单任务成本均值/最大值均为 $0.00（0 token）；Reviewer 拦截率无法度量（0/0，Mock 报告无数字可查，人工抽查 0 条）。
- 失败与未模拟（真实问题，已入报告已知问题）：E18（999999.SH）与 E19（000000.SZ）——无效代码仍生成完整报告，图内无代码有效性校验；E20（002731.SZ 萃华退）——报告未提及退市，图内无退市信息源；E14–E17（工具超时/Provider 降级模拟）——图/Gateway 无模拟挂钩，记为 `not_simulated`，不算通过。按 PRD 10.2，这些失败在修复前会挡住 Day 9 的“MVP 完成”结论。
- 诚实口径：本次为 Mock 模式全量 Eval，耗时与成本数字不能当作真实任务指标引用（Day 6 真实 LLM 的单股 E2E 为 18.8s）；live 模式 Eval 仍待在主会话环境跑（本研究环境出站调用被拒，DeepSeek 实时调用无法验证），以 live 报告中的成本数字为准。前端 Day 7 交付（报告联调、图表空数据处理）今日无代码改动，任务详情 API 仍未返回成本字段。
- 独立复核（19:30）：pytest **87 passed（2.93s）**，与下午记录一致；前端 `npm run build` 通过（11.53s，chunk > 500 kB 警告仍在）。

## 2026-11-22 — Day 8 前置（晚间）：E18/E19/E20 修复 + 任务详情成本字段

- 修复 E18/E19（无效代码仍生成报告）：Market Agent 在取行情前先调 `market.search_stock` 做存在性校验，明确 `no_match` 时以 `stock_not_found` 失败，`report_node` 遇此错误不组装报告；Worker 收到无报告状态时任务 FAILED 且不写 `analysis_report` 行，错误信息透传原文（“no stock matches …”），不再是通用文本。上游失败、搜不到工具的网关等“查不出来”的情况不判无效，照常走行情路径（上游失败 ≠ 无匹配，PRD 7.4）。
- Mock `search_stock` 夹具扩到 Eval 全部 9 个真实代码（600519/601318/600036/000001/000858/002415/002230/300059/002731，含裸码、带后缀、中文名三种查法），其余一律 `no_match`，不编造公司；`GET /stocks/search` 与既有测试口径不变（名称仍带“（模拟数据）”）。
- 修复 E20（退市未提及）：新增 `backend/app/agents/known_events.py` 静态退市登记，只有一条已验证记录——002731.SZ 萃华退（深交所终止上市决定 2026-10-15，最后交易日 2026-11-12，来源：公司公告 2026-11-11，经 21 财经/新浪财经报道）；Market Agent 将该记录写入 `MarketAnalysis.delisting_notice`，报告摘要、行情章节与主要风险三处明示退市与来源日期，价格恒为 None，退市记录本身作为证据条目可追溯。登记规则写在模块注释里：无交易所决定或公司公告的条目不许入库，缺行情不得推断为退市。
- 任务详情 API 补成本字段：`GET /tasks/{task_id}` 现返回 `total_tokens` / `cost_usd` / `cost_basis`（取自任务行 Alembic 006 字段，Worker 已持久化），前端任务详情页可直接展示单任务成本，无需另调报告接口。
- 测试：新增 `backend/tests/test_day8_eval_fixes.py` 25 项（Mock 搜索 16 项、无效代码无报告、退市报告断言、搜索不可用时行情兜底、Worker FAILED 无报告行、任务详情成本字段），pytest 共 **112 passed（2.90s）**，87 项旧测试无回退。
- 全量 Eval 复跑（Mock 模式，`python -m app.eval.runner --mock`，产物写 /tmp，不覆盖 Day 7 官方报告）：20 条用例 **16 通过 / 0 失败 / 4 未模拟**，E18/E19/E20 全部通过；工具成功率 0.2135（38/178，分 Provider：akshare_direct 0/60、gateway 0/40、mock 38/78）——较 Day 7 的 0.125 上升，只因每例新增一次成功的 Mock 搜索调用，口径未变；耗时 P50 0.01s / P95 0.0255s、成本 $0.00、Reviewer 拦截率 0/0，均与 Day 7 一致（仍为 Mock 口径）。Day 8 的 19:30 晚报须以官方路径重跑一次，把这份结果落到 `docs/EVAL_REPORT.md`。
- 未变：E14–E17（超时/降级模拟）仍无模拟挂钩，记 `not_simulated`；live 模式 Eval 与 5 项人工抽查仍待主会话环境补跑；真实行情、Provider B、真实 Worker+Redis 未验证；前端报告联调与图表空数据处理未动。

## 2026-11-23 — Day 8（下午）：/health 依赖实查 + 工作台状态展示

- 后端 `GET /health` 不再全报 "unknown"：新增 `backend/app/core/health.py`，四项依赖实查——MySQL `SELECT 1`（2s 连接超时）、Redis `PING`（2s）、Celery Worker（broker 不通时报 "unknown" 而非误判，通时 `inspect ping` 有 worker 回应为 "ok"、无为 "down"）、MCP（共享 Gateway 的 per-provider 健康聚合；Mock 单独永不为 "ok"，无真实 Provider A 时为 "degraded"，A 正常为 "ok"、A 故障为 "degraded"）。所有检查异常都收敛为一个状态值，/health 本身永不因此 500；Provider A 已配时其健康探针（5s）是 /health 的唯一可能网络等待，未配时无网络调用。
- 前端工作台“系统状态”接上 `GET /health`：新增 `frontend/src/api/health.ts`（/health 在 /api/v1 之外，单独实例；生产 nginx 已代理 /health，开发 vite proxy 补上同一条），挂载时拉取、四项依赖中文展示（正常/降级/不可用/未知），MCP 降级时注明“当前只有 Mock 数据，无真实行情”，后端未启动时显示 fallback 行。`HealthResponse` 类型是 Day 1 已冻结的契约，无需改动。
- 测试：`tests/test_health.py` 的 "unknown" 断言改为形状 + 允许值断言；新增 `tests/test_day8_health.py` 7 项（Mock-only 下 mcp_provider 为 "degraded"、SQLite SELECT 1 为 ok、不可达 MySQL/Redis 为 down、broker 不通时 worker 为 "unknown"、非 redis broker 为 "unknown"）。后端 pytest 在本环境无法跑（无后端依赖），待 19:30 在主会话环境复核；前端构建待跑。
- 未变：MCP 管理页（/admin/mcp）仍是 Day 2 TODO 存根（需先定最小 admin 鉴权，不在此次顺手做）；官方 `docs/EVAL_REPORT.md` 仍为 Day 7 的 13/3/4，待今晚 19:30 重跑后更新为 16/0/4；live 模式 Eval 与 5 项人工抽查仍待补。

## 2026-11-23 — Day 8（上午）：任务详情页成本展示 + Eval 报告措辞修正

- 前端任务详情页接上成本字段：`TaskStatusResponse` 新增 `total_tokens` / `cost_usd` / `cost_basis`（与后端 `GET /tasks/{task_id}` 契约对齐，见 `backend/app/schemas/task.py`），任务详情页在状态行下方展示“Token：N　成本：$X.XXXX（计价口径）”；`cost_usd` 为 NULL（未定价模型）时显示“未计价”，Mock 模式显示 0 token / $0.0000。前端 `npm run build` 通过（vue-tsc + vite，11.08s；chunk > 500 kB 警告为既有）。
- Eval 报告措辞修正：`backend/app/eval/runner.py` 的 Limitations 首条原写“Sunday run：周末休市所以拿不到实时行情”，今天是周一、A 股开市，该说法为假；改为“Market data is Mock by design（未配 Provider A URL），所以无实时行情”。今晚 19:30 以官方路径重跑 Eval 时，报告不再带这句错误陈述。`python -m py_compile` 通过；Eval 全量重跑仍待今晚 19:30（本环境无后端依赖，无法本地跑 `python -m app.eval.runner --mock`）。
- 未变：官方 `docs/EVAL_REPORT.md` 仍为 Day 7 的 13/3/4，待今晚重跑后更新为 16/0/4；E14–E17 仍无模拟挂钩；live 模式 Eval 与 5 项人工抽查仍待补；真实行情、Provider B、真实 Worker+Redis 未验证；前端无图表组件（echarts 虽在依赖中但无任何组件引用，Day 7“图表空数据处理”无对应物，报告页以分节“暂不可用”提示覆盖空数据情形）。

## 2026-11-25 — Day 10 交付日（最终交付）

- 交付状态定稿：README“当前状态”更新为 Day 10 已交付；`docs/KNOWN_ISSUES.md` 与 `docs/RESUME_BULLETS.md` 由草稿定为 Day 10 终版——Day 10 未产生新的 live 指标，草稿数字即终版数字。
- 独立复核（19:30，临时 venv，用后删除）：pytest **119 passed（3.39s）**，与 Day 8 末一致，无新增测试，无回退；前端 `npm run build` 通过（11.82s，chunk > 500 kB 警告仍在）；SQLite 冒烟（Alembic 升级到 head 006）：`GET /health` 200（redis down、celery_worker unknown、mcp_provider degraded，符合本机环境预期）、`POST /analysis/tasks` 201（PENDING，6 步）、`GET /stocks/search?q=600519` 返回 Mock 条目、`GET /stocks/600519.SH/quote` 价格 None、标注模拟数据。
- 未完成 / 仍待验证：Docker Compose 验证仍未做（本机无 docker 命令，`docker compose config` / `up --build` / live 600519.SH 任务均未跑，须在有 Docker 的机器上补验）；live 模式 Eval 与 5 项人工抽查仍待补；演示脚本已备好（`docs/DEMO_SCRIPT.md`），但未做实际演练、无截图/录屏；真实行情未接通、Provider B 仍为存根、RAG/SSE 未做、E14–E17 无模拟挂钩、MCP 管理端点仍为存根（均见 `docs/KNOWN_ISSUES.md`）。
- 排期结论：10 天排期今日结束。核心闭环（任务创建 → LangGraph 三路并行 → Reviewer → 报告 → 前端展示）可运行、可测试、可演示；Docker 验证与 live Eval 为交付后待补项，不再计入本次 10 天排期。

## 2026-11-24 — Day 9 回归 + 文档交付（Docker 验证待 Day 10）

- Docker 清障落地：`docker-compose.yml` 的 backend 与 worker 服务均加 `env_file: ./backend/.env`（原有 `environment` 块不动、优先级更高）；`.gitignore` 早已排除 `backend/.env`，Key 不进镜像或提交。此前无 `env_file` 时 `config.py` 默认 Key/模型为 CHANGE_ME，`llm_mode()` 会静默走 Mock——直接 `docker compose up` 也能跑通、`/health` 也报 degraded，是“假通过”隐患（与 Day 2 httpx 代理坑同类：测试全绿、请求发不出去）。
- README 过期状态已更新为 Day 8 实测状态；`docs/adr/` 从空到 4 份（ADR-001 MCP Gateway 回退、ADR-002 Celery Worker、ADR-003 LangGraph + Reviewer、ADR-004 诚实降级与 Eval），PRD 要求的至少 4 份已满足。
- 新增 `docs/API.md`：7 条 live 路由均以 `backend/app/main.py` 与 `api/stocks.py`、`analysis.py`、`tasks.py`、`reports.py`、`mcp_admin.py` 及 schemas 为据（`/health` 实查四项依赖、Mock 永不为 ok；行情 502 上游失败、Mock 标明价格 None；`POST /analysis/tasks` 201 + `Idempotency-Key`、409 复用；任务详情含 token/成本；报告 10 节；`/admin/mcp/*` 明确标为 Day 2 TODO 存根；`/api/v1` 路由挂在子应用上，顶层 `/openapi.json` 不列出）。
- 新增 `docs/DEMO_SCRIPT.md`：8–10 分钟 Day 10 交付演示脚本，演示股固定 600519.SH，5 步（建任务 → 看报告 → 可观测/Eval → 架构），诚实口径与兜底写在前（无真实行情、Provider B 存根、Eval 为 Mock 16/0/4、E14–E17 未模拟、RAG/SSE 未做、`/admin/mcp` 存根）。
- 验证：pytest **119 passed（3.02s）**，112 项旧测试无回退，前端构建通过（8.48s）。
- 未变 / 待 Day 10：本机无 docker 命令，`docker compose config` / `up --build` / `curl /health` / live 600519.SH 任务均未跑，须在有 Docker 的机器上验证（任务详情须看到真实 token/成本，而非 0 token / $0.0000）；此前任何 Docker 结论仍按“Mock 模式，未验证 live”算。E14–E17 仍无模拟挂钩；live 模式 Eval 与 5 项人工抽查仍待补。

## 2026-12-11 — Day 11 收尾（Phase 1：评测与实测验证）

- 测试套件恢复全绿且稳定：pytest **125 passed**（断路器修复后 31 次连续全量运行全部通过，当时 121 项；最终 125 项又连跑 2 次全部通过）。根因是真缺陷而非测试问题——`MockProvider` 对无夹具工具抛 `ProviderError`，Gateway 断路器把每次抛错计为连续失败，三路并行下约 3 次图运行后断路器打开、连带拖垮市场查询（表现为 116/3 失败、失败用例每次不同）。修法：`backend/app/mcp/providers.py` 改为返回失败 `ToolResult`；`backend/app/mcp/gateway.py` 审计记录真实 `success` 值（否则 Eval 工具成功率虚抬）。新增回归测试 2 项（`tests/test_mcp_gateway.py`、`tests/test_day8_eval_fixes.py`）。
- E14–E17 模拟挂钩落地：`backend/app/eval/runner.py` 加 runner 侧模拟（不改产品 Gateway）——E14/E15 包装 Mock Provider 对配置工具抛超时 `ProviderError`（`cases.json` 新增 `simulate_tool` 字段：E14 财务、E15 公告），E16/E17 用恒失败 Provider A 跑 A→B→Mock 全链；`observe()` 新增 `timeout_recorded` / `provider_a_failed_over` 证据，`verdict()` 要求超时/降级被记录、受影响模块无数据、其余模块完成、报告仍在。新增回归测试 4 项（2 纯逻辑 + 2 真实图跑通）。
- Mock 模式 Eval 全量重跑：`docs/EVAL_REPORT.md`，**20/20 通过、0 失败、0 未模拟**；工具成功率 26.03%（38/146）、P50 0.01s / P95 0.026s、成本 $0.00、Reviewer 拦截率 0/0。注意 26.03% 与 Day 8 的 21.35%（38/178）不可直接比：成功数同为 38，分母下降是 Gateway 修掉的冗余审计条目，报告 Limitations 已写明。
- live 模式 Eval 全量跑通：`docs/EVAL_REPORT_LIVE.md`（新文件，`backend/app/eval/eval_results_live.json`），真实 DeepSeek deepseek-flash，市场数据仍走 Mock（价格均为 None），**20/20 通过、0 失败、0 未模拟**；工具成功率 26.03%（38/146，与 Mock 相同）、P50 14.465s / P95 19.832s、单任务成本均值 $0.001848 / 最高 $0.002933、总 Token 80,729、未知成本用例 0。live 与 Mock 的差异只有耗时与成本（LLM 调用所致）。
- live Eval 发现并修掉一个计价缺陷：LLM 草稿因含数字被拒时 usage 里 `model` 为 None，`summarize_usage` 把这批 Token 归入 "unknown"，整任务成本变 NULL（live E01 首跑 4,201 Token 实测花了却报 cost $None）。修法：`backend/app/agents/llm.py` 记录实际花 Token 的模型；新增回归测试 1 项（`tests/test_day7_cost.py`）。修后 live E01 成本 $0.001917。
- 5 项人工抽查（live 路径，SQLite 临时库，Celery 任务直接调用——本机无 Redis/broker）：600519.SH、601318.SH、000001.SZ、000858.SZ、002415.SZ 各一任务，全部 SUCCEEDED，报告 0 幻化数字；Token 3,462–4,384，成本 $0.001606–$0.002154，价格均为 None（Mock）。任务/报告 ID 与逐项结果见 `docs/KNOWN_ISSUES.md`。唯一措辞瑕疵：000001.SZ 报告中“结构化字段中的全部数值均取自工具返回结果”一句易误导（本轮核查数字为 0），LLM 复核已指出，建议后续改写。
- 文档同步：`docs/KNOWN_ISSUES.md` 改为 Day 11 收尾版（划掉已解决项，仍待验证的只剩 Docker、真实行情、真实 Worker+Redis、RAG/SSE、MCP 管理端点）；`docs/DEMO_SCRIPT.md` 数字同步为 Day 11（Eval 20/20、live 报告、pytest 124）；README 状态行更新为 Day 11 收尾。前端 `npm run build` 重新验证通过。
- 未变 / 仍待验证：Docker Compose 验证（本机无 docker 命令）、真实行情接入（本地出口被限流，不重试）、真实 Celery Worker + Redis 联调、RAG/SSE 未做、MCP 管理端点存根、demo 实际演练未做。小观察（未修）：无效代码用例 E18/E19 在报告门控丢弃报告前仍跑一次 LLM 复核（约 1,500 Token、约 $0.0006/任务），见 `docs/KNOWN_ISSUES.md`。

## 2026-12-14 — Day 12 RAG 受限版 + SSE（PRD V1.1 P1）

- RAG（公告/财报知识库）：新增 `backend/app/rag/`（embedding / 切分 / 文件存储 / 向量库 / 服务层）、`backend/app/api/rag.py`、`backend/app/schemas/rag.py`、`backend/app/agents/rag_agent.py`。端点 `POST/GET/DELETE /api/v1/rag/documents`、`POST /api/v1/rag/search`；上传 PDF（文本层，pypdf）/ `.txt` / `.md`，按句段切分（600 字、80 字重叠，保留页码），引用带出处文件 + 页码 + 原文片段 + `source_label`（`user_upload` / `synthetic_fixture`，合成夹具始终带标注）。新增表 `rag_document` 与 `agent_task.rag_result_json`（Alembic `007_rag_documents`，upgrade/downgrade/re-upgrade 已在临时 SQLite 实测）。
- 向量库/存储边界按 PRD：Qdrant 客户端（`RAG_QDRANT_URL` 配服务端，留空走本地磁盘模式）、文件存储本地目录或 MinIO（`RAG_STORAGE_BACKEND=minio`），切换只改配置。**本机验证**：Qdrant 本地模式 + 本地文件存储全链路（上传→索引→检索→删除、维度不一致报错）；**未验证**：Qdrant 服务端、MinIO 真实服务（只用假 client 测了接口边界）。注意 Qdrant 本地模式有目录文件锁，API 与 Worker 分进程部署必须配 Qdrant 服务端。
- Embedding 双 provider、绝不静默混用向量空间：默认 `fastembed`（BAAI/bge-small-zh-v1.5，语义检索，`kind=semantic`），模型加载失败时 RAG 明确报不可用（503 / 章节标注），不回退词法；`hashing_tfidf` 为纯标准库词法向量（字 n-gram 哈希，`kind=lexical`），供离线/测试，接口与报告中明示“词法检索”。**未验证**：语义模型权重未在本机下载跑通（下载需批准，未获批，未重试），语义检索质量无本机实测数字；现有 DeepSeek Key 无 embeddings 接口（实测 404）。词法检索实测局限：同义改写（如“分红派息方案”查“现金红利”）分数低于阈值、无命中。
- 图拓扑：`START → supervisor → [market ∥ financial ∥ news ∥ rag] → merge → reviewer → llm_review → report_agent → END`；任务 `modules` 默认新增 `rag`，步骤新增 `rag`（共 7 步）。RAG Agent 不调 LLM，观察为原文引用片段；片段数字经确定性 Reviewer 核查（证据引用 `rag:{document_id}#p{page}`，合成夹具证据等级 C、用户上传 B 上限），追溯不到的片段降级删除。无文档/无命中/服务不可用时该路 `unavailable` 并说明原因，不编造引用。示例夹具：`samples/rag/` 两份明确标注的合成文档。
- SSE（PRD §11.3 九类事件）：`GET /tasks/{task_id}/events` 按 `Accept` 内容协商——`text/event-stream` 走 SSE（`id/event/data` 帧、`Last-Event-ID` 续传、15 秒心跳、终态刷完关闭），默认仍返回原 JSON 列表（仅新增 `id` 字段，向后兼容）。事件写同一张 append-only 事件表：worker 记 `task_started/report_generated/task_failed`，图 stream 模式记 `plan_created/agent_started/agent_completed/review_completed`，Gateway 可选 sink 记 `tool_called/tool_completed`（无 sink 时行为不变，Eval 不受影响）。前端任务详情页改 EventSource 订阅（自动重连、终态关闭、连续失败 3 次回退 2.5 秒轮询）；工作台新增知识库上传/列表/删除，建任务 modules 含 `rag`。
- 验证：pytest **142 passed**（连跑 2 次；125 + RAG 12 + SSE 5），前端 `npm run build` 通过。Eval 复跑无退化：Mock **20/20**（工具成功率 26.03% 38/146、P50 0.01s / P95 0.0585s、成本 $0.00、Reviewer 0/0）；live（真实 DeepSeek deepseek-flash，行情仍 Mock、价格 None）**20/20**（P50 16.725s / P95 21.1675s、单任务成本均值 $0.001923 / 最高 $0.002736、总 Token 82,405、Reviewer 0/0 仍是“未测得”）。Eval 用例 modules 不含 rag，RAG 不改变 Eval 口径。
- 新依赖（`backend/requirements.txt` 已钉版）：qdrant-client 1.20.1、fastembed 0.10.0、onnxruntime 1.32.0、pypdf 7.3.1、python-multipart 0.0.34、minio 7.2.20（仅配置 MinIO 时才导入）。
- 未变 / 仍待验证：Docker Compose（本机无 docker，未尝试）、真实行情（本地出口限流，未重试东财/baostock）、Provider B 存根、真实 Celery Worker + Redis 联调、MCP 管理端点存根、demo 实际演练、语义 embedding 模型本机验证（待批准下载）、Qdrant 服务端 / MinIO 真实服务验证。
