# ADR-001 — 双 Provider MCP Gateway：A → B → Mock 降级链 + 熔断

- 状态：已接受（Accepted），2026-11-17 落地，2026-11-24 记录
- 相关：PRD V1.1 §7；`backend/app/mcp/gateway.py`；`docs/MCP_INTEGRATION.md`

## 背景

FinAgent 的行情、财务、新闻都来自第三方金融 MCP。单一上游不可靠：Day 2
实测中，东财 push2 在本机共享代理出口 IP 上限流，baostock 兜底登录也被重置，
三次真实调用均无数据；候选之一 cn-financial-mcp 在本机栈上根本无法导入。
同时 ashare 的 `search` 在上游失败时静默返回空列表，与"查无此股"无法区分，
失败一旦被写成空成功，就会污染报告。

## 决定

- 内部工具名与统一返回格式（PRD 7.3/7.4）由 Gateway 拥有；每次调用按
  Provider A（ashare-mcp，Streamable HTTP）→ Provider B（akshare 直调）
  → Mock 的顺序降级，每次降级写入审计日志（最近 100 条：工具名、
  Provider、耗时、错误码、fallback 链）。
- 同一 Provider 连续失败 3 次后熔断 60 秒，期间直接走降级，不再调用它。
- 上游失败（`ok: false`）透传错误码为 `ProviderError`，绝不写成空列表
  成功；`ok: true` 且结果为空才记 `no_match`。Mock 的行情夹具价格刻意
  为 `None`，防止模拟价被当成真实价格。
- `metadata.data_mode`（`real` / `mock`）必须透传到报告。

## 后果

- 好处：单上游故障不阻塞任务；失败与无匹配可区分；Mock 数据永远带标注。
- 代价：工具成功率按每次 Provider 尝试计，降级会拉低该指标（Day 8 Eval：
  21.35%，38/178）；Mock 无财务/新闻夹具时两路只能记 `unavailable`。
- 未解决：Provider B 仍是存根（每次调用报 `provider_unavailable`）；
  截至 2026-11-23 仍未接通任何真实行情数据；若上游失败时也返回
  `ok: true` + 空列表，Gateway 仍无法区分，`no_match` 不得当作"该股
  不存在"的证据。
