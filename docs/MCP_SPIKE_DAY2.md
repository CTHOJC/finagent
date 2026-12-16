# MCP Spike 结论（Day 2，实测 2026-11-17）

实测时间：2026-11-17 09:01–09:12 Asia/Shanghai（01:01–01:12 UTC），A 股开盘前/开盘初。
实测环境：本机 Linux，Python 3.12.3，无 uv、无 docker。ashare-mcp 源码取自
codeload tarball（`main` HEAD，2026-11-17 01:01 UTC 下载；本机 `git clone` 返回
HTTP 403，故无 commit hash，请以 tarball 下载时间为准）。依赖实测版本：
fastmcp 4.2.0、akshare 1.20.65（README 称 1.18.64，新版可导入）。

**总结论：结构验证通过，真实行情数据未接通。** ashare-mcp 的 30 个工具可导入、
Streamable HTTP 可用、错误结构规范；但东财实时行情在本机出口 IP 上被限流，
且 baostock 兜底登录也被重置，`get_realtime_quote` / `search` / `get_daily_kline`
三次调用均未拿到真实数据。cn-financial-mcp 在本机栈上连注册都失败。
Day 2 的 Gateway 代码仍可按已验证的工具 Schema 与错误结构先写， live
契约测试必须标为待定，19:30 汇报不得写成“已接通”。

## 1. CharmYue/ashare-mcp — 结构通过，实时数据未通

### 已验证通过

- 导入 + 工具注册：30/30，与 `verify.sh` 的期望清单完全一致，无缺失、无多余。
  含 `get_realtime_quote`、`get_daily_kline`、`get_minute_kline`、`get_stock_info`、
  `get_financial_report`、`get_announcements`、`search`、`fetch` 等。
- Streamable HTTP：`--transport http --port 9899` 启动后 `/health` 返回 200
  `{"status":"ok","service":"ashare-mcp","version":"0.1.0"}`；无 Bearer 调
  `/mcp` 返回 401；带 Bearer 的 `initialize`（protocolVersion `2025-06-18`）
  返回 200，`serverInfo.name = "ashare-mcp"`。与 PRD V1.1 §7.5“优先
  Streamable HTTP”匹配。
- 错误结构规范：失败时返回 `{"ok": false, "error": <code>, "detail": ...,
  "suggestion": ...}`。实测见到的 code：`data_source_unavailable`、
  `bad_request`（后者是我第一次调 `get_daily_kline` 漏传 `start_date` /
  `end_date` 所致，签名要求 `symbol, start_date, end_date, adjust="qfq"`，
  属调用方错误，也反向验证了参数校验在工作）。

### 未通过：实时数据（东财限流 + baostock 兜底失败）

- 09:05 首次调用 `search("贵州茅台")` 与 `get_realtime_quote(["600519"])`：
  东财 push2 行情服务器断开连接，akshare 报错“当前 IP 被临时限流，
  首次限流一般约 5 分钟后恢复，反复触发后可能需要 40 分钟以上”。
  本机出口经共享代理，限流很可能针对出口 IP 而非代码问题。
- 09:11–09:12（冷却约 6 分钟后）单次重试：`get_daily_kline("600519",
  "2026-11-10", "2026-11-16")` 0.43s 失败——akshare 主源失败后 baostock
  兜底登录亦失败（`baostock login failed: 网络接收错误`，连接被重置）；
  `get_realtime_quote` 仍限流；`search` 返回空结果。
- **到此为止，不再重复调用东财接口。** 19:30 前如需复测，只做单次调用，
  且先测 `get_daily_kline`（走 baostock 兜底的链路价值最大），不要连续
  刷 `search` / `quote`。
- 设计风险（代码审阅，非推测）：`search` 内部用 `stock_zh_a_spot_em`
  全市场快照（6000 行）做匹配，失败时静默返回 `{"results": []}`，
  与“查无此股”无法区分。FinAgent 内部契约 `market.search_stock`
  必须把“上游失败”与“无匹配”区分开，不能直接透传空列表。
  `get_realtime_quote` 同样依赖 `stock_zh_a_spot_em`，无 baostock 兜底；
  只有 K 线/财报类工具有 baostock 降级。

## 2. ccq1/cn-financial-mcp — 本机栈上不可用（注册即失败）

- 仓库现状（GitHub API，2026-11-17 01:05 UTC）：默认分支是 `master`
  （不是 `main`，tarball 须用 `refs/heads/master`），最后 push
  2026-03-15，46 stars / 21 forks。静态统计 `@mcp.tool` 共 42 个，
  含 `search_stock` 与 `get_realtime_quote`，与 README 声称一致。
- 运行时失败（两档 SDK 均试过）：
  - fastmcp 4.2.0 / mcp 2.x：`from mcp.server.fastmcp import FastMCP`
    直接 ImportError（FastMCP 已改名 MCPServer），因其 `pyproject`
    只写 `mcp>=1.0.0` 未设上界。
  - mcp==1.9.0 + pydantic==2.10.4（FinAgent 自身的锁定版本）：
    首个工具 `search_stock` 注册时 `TypeError: issubclass() arg 1
    must be a class`（`from __future__ import annotations` 下字符串
    注解未被解析）。`import cn_financial_mcp.server` 即崩溃，42 个
    工具一个也注册不上。
- 结论：候选 1 在本机栈上**不可用**，除非打补丁（去掉 future 注解
  或锁定更老的 mcp）或换 Python/SDK 环境。Day 2 不再以它作为
  Provider A 的并行验证对象；其 42 工具清单仅作参考。
  Provider A 暂定 ashare-mcp 单一候选；Provider B（akshare 直调）
  与 ashare 共用东财源，同样受本次限流影响，需另找非东财验证点
  （如 baostock 直调登录本身在本机亦被重置，见 §1）。

## 3. 对 Day 2 剩余工作的影响

- 可继续做（不依赖实时数据）：MCP Gateway 骨架、Provider 接口与
  ashare 工具 Schema 映射、错误码透传（`data_source_unavailable`
  / `bad_request`）、契约测试的 Schema 部分、快照格式（空快照占位，
  明确标注“未取得真实数据”）。
- 必须待定：任何 live 契约测试、真实行情快照、延迟数字。复测安排：
  单次调用、间隔 ≥10 分钟、优先非 push2 接口；若 19:30 前仍限流，
  Day 2 汇报如实写“结构通过、数据未通”，并把“换出口网络复测”
  列为 Day 3 前置风险。
- 不做：不要为绕过限流而改 akshare 源码、换代理或高频重试；
  不要把 `search` 的空结果当作“无此股”写入快照或简历。

## 事实口径

截至 2026-11-17 09:12，FinAgent 仍未接通任何真实行情数据。
本文档的“通过”仅指导入、工具注册、HTTP 传输与错误结构；
“未通过”指三次真实调用均未返回数据。复测结果以新文档或
progress.md 为准，本文档不再修改。
