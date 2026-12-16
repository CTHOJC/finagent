# FinAgent 演示脚本（Day 12 版）

> 目标观众：面试官 / 评审。时长约 8–10 分钟。演示股固定用 **600519.SH 贵州茅台**——Day 5–8 所有实测都用它，行为最可预期。最后更新：2026-12-14（Day 12：RAG 受限版 + SSE）。

## 演示前检查（5 分钟）

按顺序确认，任一项不通过先修再演示，不要边演示边排障：

1. `docker compose config`：确认 backend、worker 均已注入 `./backend/.env`（Day 9 补丁），无 `CHANGE_ME` 残留。
2. `docker compose up --build` 后 `curl /health`：四个依赖状态符合预期（本机部署以外的环境 MySQL/Redis 应为 `ok`；MCP 为 `degraded` 即表示只有 Mock 行情——见“诚实口径”）。
3. 打开工作台 `/`，确认“系统状态”区正常显示。
4. 预跑一次 600519.SH 任务走完全流程，确认能出报告（正式演示时再跑一次新的；预跑的任务可留作备用）。

## 演示流程

### 1. 开场（30 秒）

一句话定位：“FinAgent 是 A 股智能金融研究平台：输入一只股票，多 Agent 并行做行情、财务、新闻分析，经确定性 Reviewer + LLM 复核后出一份十节研究报告，全程数字可追溯到证据。”

### 2. 创建任务（1 分钟）

- 先在工作台“公告/财报知识库（RAG）”上传 `samples/rag/` 的合成夹具（选“合成夹具”，代码填演示股）——开场即说明这是合成演示文档、不是真实公告，报告里会保留标注；或上传真实公告 PDF 选“用户上传”。
- 工作台搜索 `600519`，选贵州茅台，创建综合分析任务。
- 指一下任务详情页的步骤状态（中文显示）和 SSE 实时事件：`supervisor → market ∥ financial ∥ news ∥ rag → merge → reviewer → llm_review → report_agent`，事件流里能看到 plan/agent/tool/review 各阶段；断线会自动重连，SSE 不可用时页面会提示并回退轮询。
- 顺带提幂等：重复提交同一 `Idempotency-Key` 返回同一任务，不会重复建任务、重复扣费。

### 3. 看报告（3 分钟，演示核心）

- 任务 `SUCCEEDED` 后点“查看研究报告”，打开 `/reports/:reportId`。
- 逐节过十节结构，重点讲三点：
  1. **证据追溯**：报告每节数字都能在证据区找到来源与取数时间；
  2. **诚实降级**：缺数据的节明确标“暂不可用”，不编数字凑数（Mock 下 financial/news 两节即如此）；
  3. **确定性 Reviewer**：摘要数字与结构化证据逐项比对，误差超 0.5% 即降级/删除，LLM 复核只做补充判断；
  4. **RAG 引用**：第五节引用带出处文件、页码与原文片段，合成夹具带标注；片段里的数字同样过 Reviewer，追溯不到就降级删除。
- 指一下任务详情页的成本行：真实 Token 数与美元成本（未定价模型显示“未计价”；Mock 显示 0 token / `$0.0000`）。

### 4. 可观测性与 Eval（2 分钟）

- 工作台“系统状态”区：MySQL `SELECT 1`、Redis `PING`、Celery Worker、MCP Gateway 四项实查，Mock 永不报 `ok`。
- 打开 `docs/EVAL_REPORT.md`：20 条用例 **20 通过 / 0 失败 / 0 未模拟**（Mock 模式，2026-12-14 复跑；工具成功率 26.03%，P50 0.01s / P95 0.0585s，成本 `$0.00`，Reviewer 拦截率 0/0 是未测得）。live 模式另见 `docs/EVAL_REPORT_LIVE.md`：同样 20/20，P50 16.7s / P95 21.2s，单任务成本均值 $0.001923——演示时若被问 live 数，用这份。
- 提一句 E18/E19/E20 的修复：无效代码直接报 `stock_not_found` 不生成报告；退市股（萃华退 002731.SZ，深交所 2026-10-15 终止上市决定）在报告三节明示退市。

### 5. 架构收尾（1 分钟）

- 一张图讲清：MCP Gateway（A→B→Mock 回退 + 熔断 + 审计）→ LangGraph 多 Agent → Reviewer → Report；Celery + Redis 独立 Worker，不用 FastAPI BackgroundTasks；`docs/adr/` 四份 ADR（MCP 回退、Celery Worker、LangGraph + Reviewer、诚实降级）。
- 收尾数字：pytest **142 passed**（Day 12，连跑 2 次全部通过；Day 11 为 125，新增 RAG 12 项 + SSE 5 项），前端构建通过。

## 诚实口径（演示时主动说，别等被问到）

- **真实行情未接通**：Provider A（Eastmoney）在本机出口被限流，Provider B 仍是存根；演示环境下行情为 Mock，价格为空、成本为 0——这是设计内的降级，不是演示故障。
- **Eval 是 Mock 模式**：演示场本身仍是 Mock（价格为空、成本为 0）；但 live 模式 Eval 已跑过并于 2026-12-14 复跑（`docs/EVAL_REPORT_LIVE.md`，20/20，P50 16.7s，单任务成本均值 $0.001923），5 项人工抽查已做（0 幻化数字）。Mock 数字不冒充 live 结果，live 数字只引用该份报告。
- **E14–E17 已模拟**：超时/降级模拟挂钩已加（Eval runner 侧），Mock 与 live Eval 均为 20/20，不再记 `not_simulated`。
- **RAG 是受限版**：公告/财报上传+切分+向量检索+引用已实现（Qdrant 客户端本地模式 + 本地文件存储，本机实测）；Qdrant 服务端与 MinIO 只做了配置边界、未连真实服务验证；语义 embedding（fastembed BGE）代码已接但模型权重未在本机下载验证，演示机若用词法检索 provider 必须明说“词法检索，不是语义检索”；PDF 只抽文本层，无 OCR。
- **SSE 已实现**：同一 events 端点按 Accept 协商，JSON 轮询契约保留；前端 EventSource 订阅、自动重连、失败回退轮询。
- **MCP 管理页是存根**：`/admin/mcp` 未实现，需先定管理鉴权方案；演示时不要点开它。

## 备用方案

- 若现场 LLM 调用失败：任务仍会走确定性路径出报告（Day 6 已验证：market 草稿未存活时回落确定性摘要），直接说明这是降级设计，并展示报告中的降级标注。
- 若 Docker 环境不可用：用本地后端 + Mock 模式演示，开场即说明“本场为 Mock 模式”，其余流程不变；不要把 Mock 结果说成 live。
- 若时间只剩 3 分钟：只做第 2 步（建任务）+ 第 3 步（看报告摘要与证据区），跳过 Eval 与架构。

## 演示后

- 把演示中跑出的任务 ID、报告 ID 记下来，写入交付说明；若演示中发现新问题，记入 Day 10 收尾清单，19:30 前汇总。
