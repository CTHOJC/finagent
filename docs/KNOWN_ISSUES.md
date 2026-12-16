# FinAgent 已知问题清单（Day 12 版）

> 最后更新：2026-12-14（Day 12：RAG 受限版 + SSE）。来源：各文件实测记录，非推测。
> 状态：Day 10 交付后收尾（Phase 1：评测与实测验证）已完成——测试套件恢复全绿且稳定、E14–E17 模拟挂钩已加、Mock 与 live 模式 Eval 均为 20/20 通过、5 项人工抽查已做。Docker 验证、真实行情、真实 Worker+Redis 仍待有相应环境的机器补验；RAG 受限版与 SSE 已实现（新限制见 Day 12 一节）。
> 口径：Mock 模式下的数字（工具成功率、耗时、成本）不冒充 live 结果；未实现的功能不声称已实现；live 与 Mock 分开算、绝不混用。

## Day 11 收尾结果（2026-12-11，Phase 1：评测与实测验证）

- **测试套件**：pytest **125 passed**（Day 10 的 119 项 + 6 项净新增：Mock 断路器回归 2 项、E14/E17 模拟挂钩 4 项、被拒草稿计价回归 1 项，减 1 项被新规则替代的旧断言）。稳定性：断路器修复后 31 次连续全量运行全部通过（当时 121 项）；最终 125 项又连跑 2 次全部通过。
- **Mock 模式 Eval**：`docs/EVAL_REPORT.md`，2026-12-11 22:20 UTC，**20/20 通过、0 失败、0 未模拟**。工具成功率 26.03%（38/146）、耗时 P50 0.01s / P95 0.026s、成本 $0.00、Reviewer 拦截率 0/0（0 个数字被核查——见下）。
- **live 模式 Eval**：`docs/EVAL_REPORT_LIVE.md`，2026-12-11 22:27 UTC，真实 DeepSeek（deepseek-flash，`backend/.env`），市场数据仍走 Mock（明确标注，价格均为 None），**20/20 通过、0 失败、0 未模拟**。工具成功率 26.03%（38/146，与 Mock 相同——工具行为不受 LLM 影响）、耗时 P50 14.465s / P95 19.832s、单任务成本均值 $0.001848 / 最高 $0.002933（E03 600036.SH）、总 Token 80,729、未知成本用例 0、Reviewer 拦截率 0/0（同 Mock，0 个数字被核查）。
- **live 与 Mock 的差异**：只有耗时与成本不同（LLM 调用所致）；工具成功率、通过情况完全相同。Mock 的 P50 0.01s 不是产品速度，是无 LLM 调用的空跑；live 的 P50 14.5s 才是真实单任务耗时（含 2 次 LLM 调用：市场草稿 + LLM 复核）。
- **5 项人工抽查**（live 路径，SQLite 临时库，Celery 任务直接调用——本机无 Redis/broker；任务/报告 ID 见下表）：5 个任务全部 SUCCEEDED，报告均有数字幻觉检查通过——**0 个幻化数字**。报告中出现的数字只有股票代码、交易所名称、抓取时间戳与“核查 0 个数字”的诚实计数；价格一律“不可用”，未做任何估值/涨跌推断。唯一措辞瑕疵（000001.SZ，LLM 复核自己指出）：“结构化字段中的全部数值均取自工具返回结果”——本轮实际核查数字为 0，该句易误导读者以为已有量化结论，建议后续改写。

| 股票 | 任务状态 | 报告 ID | Token | 成本 | 价格 |
|---|---|---|---|---|---|
| 600519.SH | SUCCEEDED | a9315dde-f744-4336-bad0-7089fdcf86f1 | 3,988 | $0.001789 | None（Mock） |
| 601318.SH | SUCCEEDED | 320a0930-527b-4ff4-bea8-48b964273e71 | 4,293 | $0.001972 | None（Mock） |
| 000001.SZ | SUCCEEDED | 4262a099-e9ed-4aaf-aa02-02e465b2f2aa | 3,462 | $0.001606 | None（Mock） |
| 000858.SZ | SUCCEEDED | 62ea560b-fd77-4582-b318-89603711a52e | 4,213 | $0.001924 | None（Mock） |
| 002415.SZ | SUCCEEDED | 438712e5-2794-45a6-9501-50c561b7b951 | 4,384 | $0.002154 | None（Mock） |

## Day 12 结果（2026-12-14，RAG 受限版 + SSE）

- **测试套件**：pytest **142 passed**，连跑 2 次全部通过（Day 11 的 125 + RAG 12 项 + SSE 5 项）。前端 `npm run build` 通过。Alembic `007_rag_documents` 在临时 SQLite 上 upgrade→downgrade→re-upgrade 实测通过。
- **Eval 无退化**（用例 modules 不含 rag）：Mock **20/20**，工具成功率 26.03%（38/146，与 Day 11 相同）、P50 0.01s / P95 0.0585s、成本 $0.00；live（真实 DeepSeek deepseek-flash，行情仍 Mock）**20/20**，P50 16.725s / P95 21.1675s、单任务成本均值 $0.001923 / 最高 $0.002736、总 Token 82,405。Reviewer 拦截率仍 0/0——Eval 路径无可核查数字，是“未测得”；RAG 引用路径的数字核查由 Day 12 单元测试覆盖（引用数字被核查且 grounded、伪造片段被降级删除）。
- **RAG 本机验证过的**：Qdrant 客户端本地磁盘模式（建集合/写入/按 symbol 过滤检索/删除/维度不一致报错）、本地文件存储、PDF 文本层抽取与切分（页码保留）、词法 embedding（hashing TF-IDF）检索、上传→索引→图内 RAG Agent→报告第五节引用全链路、合成夹具标注贯穿接口与报告、无文档时诚实 unavailable。
- **RAG 未验证 / 新限制**：
  - **语义 embedding 模型未在本机跑通**：默认 provider 是 fastembed BAAI/bge-small-zh-v1.5，但模型权重下载需批准、本次未获批且未重试，语义检索质量无本机实测数字。模型加载失败时 RAG 报不可用，不静默回退词法（防混用向量空间）。现有 DeepSeek Key 无 embeddings 接口（实测 404）。
  - **词法 provider 不是语义检索**：字 n-gram 关键词重叠，同义改写查不到（实测“分红派息方案”查“现金红利”低于阈值）。接口/报告/UI 均标注 `lexical` / “词法检索”。
  - **Qdrant 服务端、MinIO 真实服务未验证**：只做了配置边界（MinIO 用假 client 测接口）。Qdrant 本地模式有目录文件锁——API 与 Worker 分进程时必须配 `RAG_QDRANT_URL` 指向 Qdrant 服务端，否则 Worker 侧 RAG 会报不可用（诚实降级，不编造）。
  - PDF 只抽文本层，扫描件无 OCR，上传直接 422 说明原因。
- **SSE 本机验证过的**：图 stream 事件顺序（plan→agent_started→tool→agent_completed→review）、worker 事件落库含 PRD 九类中的八类（task_failed 由状态机迁移写入，失败路径同理）、SSE 帧格式与 `Last-Event-ID` 续传、心跳、终态关闭、未知任务 404 JSON、JSON 轮询契约不变。**未验证**：真实浏览器 EventSource 连运行中服务端的长连接表现（前端只做了构建验证 + 契约测试）；反向代理下的缓冲行为靠 `X-Accel-Buffering: no` 头，未实测。

## Day 11 修掉的两个真缺陷（面试可讲）

1. **Mock Provider 误触发断路器（测试 flaky 根因）**：`MockProvider.call` 对无夹具的工具（财务/公告）抛 `ProviderError`，Gateway 断路器把每次抛错计为该 Provider 的一次连续失败；三路并行下约 3 次图运行后断路器打开，连带拖垮同 Provider 负责的市场查询——表现为 pytest 116/3 失败、失败用例每次不同。修法：`MockProvider` 对无夹具工具返回失败 `ToolResult` 而非抛错（Agent 本就按 `result.success` 分支，行为不变）；Gateway 审计改为记录真实 `success` 值，否则 Eval 工具成功率会被虚抬。回归测试 2 项。
2. **被拒草稿的 Token 计价丢失（live Eval 发现）**：LLM 草稿因含数字被拒时，`draft_observations_with_fallback_and_usage` 返回的 usage 里 `model` 为 None，`summarize_usage` 把这批 Token 归入 "unknown"，整任务成本变 NULL（live E01 首跑：4,201 Token 实测花了，却报 cost $None）。修法：记录实际花 Token 的模型（主模型或 fallback，至多一个有花费）。回归测试 1 项；修后 live E01 成本 $0.001917（4,201 Token）。

## 仍待验证（需相应环境，本机无法做）

| # | 问题 | 现状 | 影响 |
|---|------|------|------|
| 1 | Docker Compose 验证未做 | 本机无 docker 命令，`docker compose config` / `up --build` / `curl /health` / live 600519.SH 任务均未跑 | 未跑通前，任何 Docker 结论按“Mock 模式，未验证 live”算；任务详情须看到真实 token/成本，而非 0 token / $0.0000 才算通过 |
| 2 | 真实行情未接通 | Provider A（Eastmoney）在本机出口被限流；Provider B 仍为存根 | 演示环境下行情为 Mock，价格为空——设计内的降级，不是故障 |
| 3 | 真实 Celery Worker + Redis 未验证 | 与 #1 同源，需 Docker 环境验证 | 本地跑的任务走的是同一 Worker 代码，但真实 Worker + Redis 联调未验证 |

Day 9 已排除的假通过隐患：`docker-compose.yml` 的 backend 与 worker 服务均已加 `env_file: ./backend/.env`（`.gitignore` 已排除该文件，Key 不进镜像）；未加之前 `config.py` 默认 Key/模型为 CHANGE_ME，`llm_mode()` 会静默走 Mock。

## 已确认未实现（按 PRD 弹性范围，不挡交付）

| # | 问题 | 说明 |
|---|------|------|
| 4 | MCP 管理端点是存根 | `/admin/mcp/*` 仍为 Day 2 TODO 存根，需先定管理鉴权方案；演示时不要点开 |

## 已解决（Day 11 收尾，勿再列为待办）

- **E14–E17 已模拟**：Eval runner 侧加了模拟挂钩（`backend/app/eval/runner.py`，不改产品 Gateway）：E14/E15 用包装 Provider 对配置的工具抛超时 `ProviderError`（财务 / 公告），E16/E17 用恒失败的 Provider A 跑 A→B→Mock 全链；判定规则要求超时/降级被记录、受影响模块无数据、其余模块完成、报告仍在。Mock 与 live Eval 均为 20/20。
- **live 模式 Eval 已跑**：见 `docs/EVAL_REPORT_LIVE.md`（上表数字）。注意 Mock 工具成功率 26.03%（38/146）与 Day 8 的 21.35%（38/178）**不可直接比**：成功数同为 38，分母下降是 Day 11 Gateway 修掉的冗余审计条目（Mock 应答失败调用时不再多记一条 gateway 级条目），不是工具变好了。
- **5 项人工抽查已做**：见上表，0 幻化数字。
- **Reviewer 拦截率 0/0 的真实含义**：两轮 Eval 均未核查到任何数字——Mock 价格为 None、LLM 草稿强制无数字，所以拦截率是“未测得”，不是“已证明为 0%”。等真实行情接通、报告出现可核查数字后，该指标才有意义。
- **小观察（未修，成本极低，留待后续）**：无效代码用例 E18/E19 在报告门控丢弃报告之前，仍会跑一次 LLM 复核调用（约 1,500 Token、约 $0.0006/任务）。不影响正确性，只浪费一次调用；修法是让图在 `stock_not_found` 时跳过 LLM 复核节点。
- E18/E19：无效代码 999999.SH / 000000.SZ 曾照常生成完整报告——已修为 Market Agent 先调 `search_stock` 验存在性，`no_match` 直接报 `stock_not_found`、不生成报告（pytest 112 passed 时验证，Eval 复跑 16/0/4）。
- E20：退市股萃华退 002731.SZ 曾在报告中只字不提——已新增已验证的退市登记（深交所 2026-10-15 终止上市决定，最后交易日 2026-11-12），报告三节明示。

## 计价口径（写简历 / 演示前须知）

- 成本按缓存未命中价计算（用量对象不区分缓存命中），是保守上限，不是账单价。
- 未定价模型成本记 NULL，任务详情页显示“未计价”，不编价格。
- LLM 耗时占比未单独统计，只有整任务耗时；真实单任务耗时以 live Eval 为准（Day 12 复跑 P50 **16.7s** / P95 **21.2s**，20 用例实测；Day 11 为 14.5s / 19.8s，波动来自 LLM 服务端）；Mock 的 0.01s 是无 LLM 空跑，不可引用为产品速度。
- 单任务 live 成本均值 **$0.001848**（最高 $0.002933），均为实测 Token × 价目表。

## 与其它文档的关系

- 演示诚实口径见 `docs/DEMO_SCRIPT.md`“诚实口径”一节；演示股固定 600519.SH。DEMO_SCRIPT.md 已按 Day 11 数字同步（Eval 20/20、live 报告、pytest 124）。
- Eval 完整结果见 `docs/EVAL_REPORT.md`（Mock，20/20）与 `docs/EVAL_REPORT_LIVE.md`（live，20/20）。
- 简历要点与“勿写”清单见 `docs/RESUME_BULLETS.md`（Day 10 终版）——其“勿写”清单仍有效：Mock 工具成功率/耗时/成本不可当 live 结果引用；真实行情未接通、Provider B 存根、RAG/SSE 未做仍成立。
- README 第 82 行有本清单的 condensed 版；两者口径一致，改动时同步。
