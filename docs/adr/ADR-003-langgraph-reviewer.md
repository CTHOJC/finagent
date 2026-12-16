# ADR-003 — LangGraph 多 Agent + 确定性 Reviewer，LLM 只起草无数字文本

- 状态：已接受（Accepted），2026-11-19 至 2026-11-21 落地，2026-11-24 记录
- 相关：PRD V1.1 §8；`backend/app/agents/`；`docs/AGENT_DESIGN.md`

## 背景

报告里的每个数字都必须能追溯到证据，否则面试与演示都站不住。LLM
直接写带数字的分析最容易编造数字；而纯规则系统又写不出可读的观察。
同时图执行必须可测试、可持久化、可在无 Key 时仍验证通路。

## 决定

- 图拓扑：`START → supervisor → [market ∥ financial ∥ news] → merge →
  reviewer → llm_review → report_agent → END`。Supervisor 只做计划与
  路由；各 Agent 统一输出 `{status, summary, data, evidence, warnings,
  error}`，无数据时返回 `unavailable` 并说明原因，不补造数字；
  `evidence` / `warnings` / `errors` 用 `add` reducer 累积，后写节点
  不得覆盖先写节点的证据。
- 确定性 Reviewer 先行：校验 Agent 摘要里的数字能否在结构化证据里找到
  出处，误差超 0.5% 即降级（%↔比率、亿元换算，股票代码与日期不算数字）；
  证据按来源完整度评 A–D 级；被降级的 claim 从报告中删除或标注。
- LLM 只起草**无数字**的 prose observations，含数字的草稿直接丢弃，改用
  确定性摘要；价格等数字只来自 Gateway 返回的证据数据，Mock 下恒为
  `None`。主模型失败时只降级一次到 fallback，并记入 warnings。
- Prompt 全部集中在 `app/agents/prompts/v1/*.md` 并写版本号进 plan，
  禁止散落在代码字符串中。

## 后果

- 好处：数字可追溯、可证伪；Mock 模式下不发任何 LLM 调用仍可验证全图；
  Day 6 live 单股 600519.SH 在 18.8s 内跑通，LLM 复核 7 条中文观察、
  无降级。
- 代价：LLM 的表达能力被有意限制；Reviewer 拦截率在 Mock Eval 中不可
  测（0/0，无数字可拦）。
- 未解决：Reviewer"致命缺数据时重试一次"未实现（PRD 8.2 的已知取舍）；
  market 草稿在 Day 6 的 live E2E 中未存活，走确定性摘要兜底（设计内的
  安全路径，但草稿存活率本身待观察）。
