# AGENT_DESIGN.md — FinAgent 多 Agent 设计（PRD V1.1 第 8 章）

## 图拓扑

Day 4 已落地：

```text
START → supervisor → market → END
```

Day 5 扩展为并行扇出（`market ∥ financial ∥ news` + Merge，失败隔离），
Day 6 接 Reviewer（确定性校验 + LLM 复核）与 Report（结构化组装）。
Supervisor 只做计划与路由，不直接做分析。

## State（PRD 8.3）

`backend/app/agents/state.py` 的 `FinAgentState`：`task_id / symbol /
task_type / modules / plan / market_result / financial_result /
news_result / evidence / warnings / review_result / report /
errors / data_mode`。`evidence`、`warnings`、`errors` 用 `add`
reducer 累积——后写节点不得覆盖先写节点的证据，报告里的每个数字
都能追溯到取到它的 Agent。

## Agent 职责与输出

每个 Agent 统一输出 `{task_id, symbol, status, summary, data,
evidence, warnings, error}`（`app/agents/outputs.py`），`status` 为
`success / unavailable / failed`。无数据时返回 `unavailable` 并
说明原因，不得补造数字。

| Agent | 状态 | 说明 |
|---|---|---|
| Supervisor | Day 4 已实现 | 按请求模块生成有序 plan；未实现的模块记 `deferred` 并写明原因，不静默丢弃 |
| Market | Day 4 已实现 | 经 MCP Gateway 取 `market.get_quote`，输出结构化 `MarketAnalysis` |
| Financial / News | Day 5 | 并行接入 + Merge 失败隔离 |
| Reviewer | Day 6 | 确定性数字接地校验 + LLM 复核 |
| Report | Day 6 | 只组装结构化报告，不新增数字 |

## LLM 接入与成本（PRD 8.4）

- 未配 Key 时为 mock 模式：不发任何 LLM 调用，Agent 用确定性摘要；
  图、Supervisor、Market Agent 在该模式下已可验证（Day 4 即如此）。
- 配 Key 后：Qwen / DeepSeek 均为 OpenAI 兼容接口（见
  `app/agents/llm.py` 的 base URL），结构化输出解析失败重试一次，
  仍失败则节点标记 `failed`。Temperature：分析 0.2。
- 数字安全：LLM 只可起草**无数字**的 prose observations；含数字的
  草稿直接丢弃，改用确定性摘要。价格等数字只来自 Gateway 返回的
  证据数据，Mock 模式下 price 恒为 `None`。
- Prompt 全部集中在 `app/agents/prompts/v1/*.md`，版本号写入 plan，
  禁止散落在代码字符串中。

## 持久化

Market 结果由 Celery Worker 存入 `agent_task.market_result_json`
（Alembic `003_market_result`），任务在 market 步后仍停 RUNNING
30%，不谎报 SUCCEEDED。Reviewer / Report 的持久化（`analysis_report`
表）随 Day 6 落地。

## 验证（截至 2026-11-19 晚间）

`backend/tests/test_day4_graph.py`（10 项）+ 既有测试共 33 passed：
单股工作流可运行、Mock 下 price 为 None、Gateway 失败时错误码原样
透传且图不崩溃、worker 持久化断言通过。真实 LLM 调用尚未验证，
待 LLM Key 到位后补测。
