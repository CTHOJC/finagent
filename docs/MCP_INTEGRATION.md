# MCP 集成（Day 2，2026-11-17）

事实口径（截至 2026-11-17 16:00 Asia/Shanghai）：**FinAgent 仍未接通
任何真实行情数据。** 本文件记录结构验证通过的部分与 Gateway
实现；live 契约测试与真实快照仍待定，复测须换出口网络、单次
调用、间隔 ≥10 分钟（见 `MCP_SPIKE_DAY2.md`）。

## 1. Spike 结论（详见 MCP_SPIKE_DAY1.md / MCP_SPIKE_DAY2.md）

| 候选 | 结论 |
| --- | --- |
| CharmYue/ashare-mcp（Provider A） | 结构通过：30/30 工具可导入，Streamable HTTP `/health` 200、`initialize` 200，错误结构规范（`data_source_unavailable` / `bad_request`）。实时数据未通：东财 push2 在本机共享代理出口 IP 上限流，`search` / `get_realtime_quote` / `get_daily_kline` 三次调用均无真实数据；baostock 兜底登录亦被重置。 |
| ccq1/cn-financial-mcp | 本机栈上不可用：mcp 2.x 下 FastMCP 已改名无法导入；mcp 1.9.0 下首个工具注册即 `TypeError` 崩溃。未注册进 Gateway。 |
| Kinneyzhang/a-share-mcp | 备选，仅 stdio，未验证。 |
| Provider B（akshare 直调） | 未接线：与 ashare 共用东财源，同样受本次限流影响；akshare 尚未加入后端依赖。 |

设计风险：ashare 的 `search` 在上游失败时静默返回空列表，与
“查无此股”无法区分。Gateway 的处理见 §3。

## 2. Gateway 实现（`backend/app/mcp/`）

- `types.py` — 内部工具名（PRD 7.3）与统一返回格式（PRD 7.4：
  `success / tool_name / provider / request_id / data / metadata /
  error`，`metadata.data_mode` 为 `real` / `mock`，必须透传到报告）。
- `registry.py` — 内部工具 → ashare 原生工具映射。已验证结构：
  `market.search_stock → search`、`market.get_quote →
  get_realtime_quote`、`market.get_history → get_daily_kline`；
  财务/公告映射为 `partial`（原生工具存在，返回结构未映射）；
  未映射工具返回 `unavailable`，绝不返回空成功。
- `providers.py` — Provider A（`AshareMCPProvider`，Streamable HTTP
  `/mcp`，JSON-RPC `initialize` + `tools/call`，支持 JSON 与 SSE
  响应，ashare 错误码原样透传）、Provider B 存根
  （`AkshareDirectProvider`，每次调用都报 `provider_unavailable`，
  接线是 Day 3 任务）、Mock（`MockProvider`，确定性夹具，
  `data_mode="mock"`，行情夹具的 `price` 刻意为 `None`，防止模拟
  价被当成真实价格写入报告）。
- `gateway.py` — 降级顺序 A → B → Mock，每次降级都写入审计日志
  （`Gateway.audit_log`，最近 100 条；工具名、Provider、耗时、
  成功/失败、错误码、fallback 链）；同一 Provider 连续失败 3 次
  后熔断 60 秒，直接走降级。

## 3. 上游失败 vs 无匹配

- 上游返回 `{"ok": false, "error": <code>, ...}` → `ProviderError`
 （错误码透传），Gateway 继续降级，绝不把失败写成空列表成功。
- 上游返回 `ok: true` 且 `results == []` → 成功，`metadata.match_status
  = "no_match"`。注意：若上游在失败时也返回 `ok: true` + 空列表，
  Gateway 无法再区分——此时 `no_match` 不得被当作“该股不存在”的
  证据，Reviewer 与报告中须按此口径处理。

## 4. 验证（无真实网络）

`backend/tests/test_mcp_gateway.py`：7 项，全部通过（2026-11-17，
临时 venv 按 requirements.txt 安装，`pytest -q` 共 10 passed，
含原有 3 项 health 测试）。

- 降级链 A 失败 → B 不可用 → Mock 成功，且 Mock 被标注 `mock`、
  fallback 链完整记录；
- ashare 上游失败（`ok: false`）透传 `data_source_unavailable`，
  不变成空成功；
- ashare 空搜索结果为 `no_match` 成功；
- 熔断：连续失败 3 次后第 4 次不再调用该 Provider；
- 未映射工具报 `unavailable`；
- Mock 行情不含真实价格。

## 5. 待办（Day 3）

1. 换出口网络单次复测 `get_daily_kline`（优先非 push2 接口），
   成功后补 live 契约测试与真实快照；仍限流则 Day 3 汇报如实
   写“结构通过、数据未通”。
2. 接线 Provider B（akshare 直调，加入依赖、字段校验、快照测试）。
3. 把 Gateway 接到 `GET /api/v1/stocks/search` 与 quote 接口，
   并在响应中透传 `data_mode`（当前接口仍为 Day 1 占位返回空列表，
   未接 Mock，避免无标注的模拟数据外流）。
4. 财务/公告工具的 Schema 映射与快照（当前为 `partial`）。
