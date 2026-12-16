# FinAgent 简历描述（Day 12 版）

> 来源：本仓库实测记录（pytest、Eval 报告、live E2E），非面试包装。所有数字均有出处；标注“勿写”的数字不要上简历。
> 状态：Day 12 版。Day 11 补齐 live Eval 与 5 项人工抽查，Day 12 完成 RAG 受限版 + SSE 并复跑 Eval；“勿写”清单仍然有效。

## 项目一句话

FinAgent — A 股智能金融研究平台（个人项目，2026-11-16 ~ 2026-11-25，10 天交付）：输入一只股票，LangGraph 多 Agent 并行做行情 / 财务 / 新闻 / 公告财报 RAG 分析，经确定性 Reviewer + LLM 复核后生成十节研究报告，全程数字可追溯到证据；FastAPI + Vue 3 前后端分离，Celery + Redis 异步执行。

## 建议写进简历的要点（每条都可被追问、都有证据）

1. **多 Agent 编排**：LangGraph StateGraph `START → supervisor → [market ∥ financial ∥ news ∥ rag] → merge → reviewer → llm_review → report_agent → END`；State 用 `add` reducer 累积证据/警告/错误，禁止覆盖；prompt 版本化（`prompts/v1`）。
2. **诚实降级 / 数字可追溯**：确定性 Reviewer 逐项比对摘要数字与结构化证据，误差超 0.5% 即降级/删除（%↔比率、亿元换算、代码与日期跳过、证据 A–D 分级）；缺数据的章节标“暂不可用”，不编数字；LLM 只起草无数字 prose，含数字草稿直接丢弃。
3. **MCP 双源回退**：MCP Gateway A→B→Mock 三级回退 + 熔断 + 审计日志，上游失败与无匹配分开（`match_status`）；Day 2 发现并修复 httpx 代理环境下 `Client()` 直接崩溃的问题（no_proxy 含 `[::1]` 致 InvalidURL），契约测试用 mock client 未暴露——可讲“测试全绿但请求发不出去”的教训。
4. **异步与幂等**：Celery Worker 独立于 FastAPI（不用 BackgroundTasks）+ Redis；`POST /analysis/tasks` 支持 `Idempotency-Key`，重复键同 payload 返回同一任务、不同 payload 返回 409；600s 超时回收。
5. **可观测与成本**：`GET /health` 实查 MySQL（SELECT 1）、Redis（PING）、Celery Worker、MCP Gateway，Mock 单独永不为“ok”；每任务记 token 与美元成本（DeepSeek/Qwen 价格表，缓存未命中价为保守上限），任务详情页可见。
6. **Eval 与度量**：20 条自建 Eval 用例（大盘/中小盘、财务缺失、新闻缺失、超时/降级模拟、无效代码、退市股），Mock 与 live（真实 DeepSeek、行情 Mock）均为 **20/20**；pytest **142 passed**；live 单任务 P50 约 15–17s、成本均值约 $0.0019（两轮实测）；5 项人工抽查 0 幻化数字。
8. **RAG 受限版（Day 12）**：公告/财报 PDF 上传→切分（保留页码）→Qdrant 向量检索→报告带引用（出处+页码+原文片段），RAG Agent 接入 LangGraph 并行路，引用数字经确定性 Reviewer 核查、追溯不到降级删除；无文档时诚实 unavailable。**限定**：本机实测的是 Qdrant 本地模式 + 本地存储 + 词法 embedding；语义 embedding（fastembed BGE）已接代码但模型未在本机下载验证，Qdrant 服务端/MinIO 未连真实服务——面试须带此限定，不要声称语义检索质量数字。
9. **SSE 实时事件（Day 12）**：任务事件端点内容协商（JSON 轮询保留、SSE 推送 PRD 九类事件、Last-Event-ID 断线续传、心跳、终态关闭），前端 EventSource 订阅、失败回退轮询；事件与轮询读同一张 append-only 事件表。
7. **缺陷修复实例（面试可讲）**：无效代码 999999.SH / 000000.SZ 曾照常生成完整报告——修为 Market Agent 先调 `search_stock` 验存在性，`no_match` 直接报 `stock_not_found`、不生成报告；退市股萃华退 002731.SZ 曾在报告中只字不提——新增已验证的退市登记（深交所 2026-10-15 终止上市决定，最后交易日 2026-11-12），报告三节明示。

## 勿写 / 需加限定再写

- **勿写**工具成功率（Day 8 的 21.35% 或现在的 26.03%）为系统能力——那是 Mock 行情下的 Eval 口径（38/146，仅 Mock 行情成功；26.03% 与 21.35% 不可直接比，分母是审计口径修正）。
- **勿写**“P50 0.01s / 成本 $0.00”为真实性能——同为 Mock 空跑数字；真实单任务耗时/成本以 live Eval 报告为准（P50 14.5–16.7s、均值约 $0.0019）。
- **勿写** Reviewer 拦截率为某个百分比——Eval 路径 0/0 是“未测得”；可讲的是机制与单测覆盖（伪造数字/片段被降级删除）。
- **勿写**“已接通真实行情”——真实行情未接通，Provider B 仍为存根；Docker Compose 验证待 Day 10 在有 Docker 的机器上完成，写简历前须确认结果。
- **勿写**“语义检索已验证 / 接了 Qdrant 集群 / MinIO 对象存储已上线”——语义模型未在本机跑通，Qdrant 服务端与 MinIO 只做了配置边界；可写的是受限版全链路 + 诚实降级设计（见要点 8 限定）。
- E14–E17 已有模拟挂钩（Day 11），Mock 与 live Eval 均为 20/20、0 未模拟。

## 与 han 简历主线的衔接（供参考）

FinAgent 是 Shengqi 四个项目之后、RAG → GraphRAG → 多 Agent 链条的延续证据：同一技术演进线上的独立完整交付（10 天、PRD V1.1、Eval、ADR）。与 Shengqi 项目 3（LangGraph + Agent + A2A + MCP，2025-10 ~ 至今；han 简历正文里的该日期仍待改成至今）并列时，注意区分“公司项目”与“个人项目”，不要把 FinAgent 的数字混进公司项目指标。
