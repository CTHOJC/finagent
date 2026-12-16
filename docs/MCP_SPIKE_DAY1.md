# MCP Spike 结论（Day 1，文档调查）

调查日期：2026-11-15（调查时以公开 README 页面为准，抓取时间 2026-11-15 15:53 UTC）。
调查方式：只读查阅三个候选仓库的公开说明（工具列表、传输方式、许可证、数据源声明）。**本次调查没有安装、启动或调用任何 MCP 服务，没有接通真实数据。** README 声称的工具数量不等于已验证可用能力，真实验证需在 Day 2 用最小脚本完成（1 个搜索工具 + 1 个行情工具 + 返回快照）。

结论总览：三个候选均为“待验证”。Day 2 优先验证候选 2（CharmYue/ashare-mcp，唯一在 README 中明确支持 Streamable HTTP），同时并行验证候选 1 的搜索与行情工具；候选 3 仅支持 stdio，作为备选。

## 1. ccq1/cn-financial-mcp — 待验证

- 仓库：https://github.com/ccq1/cn-financial-mcp
- 许可证：Apache-2.0（仓库页面标注）。
- 语言/框架：Python，基于 AKShare；仓库创建时间 2026-03-14，抓取时 4 个提交、46 stars、21 forks、0 releases。
- 工具数量（README 声称）：42 个，分 8 组：公司信息 4、行情数据 4、财务报表 8、估值分析 4、行业板块 5、市场总览 5、新闻公告 4、宏观与衍生 8。
- 与 FinAgent 内部契约相关的工具（README 名称）：`search_stock`（按名称/代码模糊搜索）、`get_realtime_quote`（实时行情）、`get_historical_price`（历史 K 线，日/周/月，支持前复权/后复权）、`get_income_statement` / `get_balance_sheet` / `get_cash_flow_statement` / `get_financial_indicators`（财务）、`get_stock_news` / `get_company_announcements` / `search_news`（新闻公告）。
- 传输方式（README）：stdio 模式（Claude Code / Cursor），以及 HTTP/SSE 模式（`--http`，端点为 `http://<ip>:8000/sse`）；另有 Docker 部署方式。**README 未提及 Streamable HTTP（`/mcp` 端点）**，Day 2 需确认官方 MCP Python SDK 是否能以 Streamable HTTP 或 SSE 客户端接入，否则只能走受控 stdio 子进程。
- 数据源声明：AKShare，内置多源 fallback（东方财富优先，失败切换新浪 / 腾讯 / 同花顺）；声称无需 API Key。
- 风险点：提交数很少（4 个），README 安装示例中克隆地址为占位符 `<your-username>`（疑似模板未替换）；工具数量与返回结构均未验证；HTTP 模式为旧式 SSE 而非 Streamable HTTP，需在 Day 2 明确接入路径。
- 结论：**待验证**。Day 2 Spike 目标：`search_stock` + `get_realtime_quote`，记录真实返回结构、耗时与字段缺失。

## 2. CharmYue/ashare-mcp — 待验证（Day 2 优先验证）

- 仓库：https://github.com/CharmYue/ashare-mcp
- 许可证：MIT（仓库页面标注，README 第 13 节亦称 MIT）。
- 语言/框架：Python，基于 FastMCP 3.x + akshare；仓库创建时间 2026-06-02，抓取时 1 个提交、10 stars、7 forks、0 releases；README 称实测环境为 fastmcp 3.3.1、akshare 1.18.64、baostock 0.9.10、Python 3.11.15。
- 工具数量（README 声称）：30 个，分组：行情、资金流向、龙虎榜、融资融券、沪深港通、筹码分布、财报与公告、元数据与情绪、ChatGPT 兼容 `search` / `fetch`。
- 与 FinAgent 内部契约相关的工具（README 名称）：`get_realtime_quote`、`get_daily_kline`、`get_minute_kline`、`get_stock_info`（行情/个股资料）、`get_financial_report`（财报）、`get_earnings_forecast` / `get_announcements` / `get_research_reports`（公告/研报）。**注意：README 工具清单中未见独立的“按名称搜索股票”工具**，`search` / `fetch` 为 ChatGPT 兼容接口，股票搜索能力需在 Day 2 单独确认（可能需要用 `get_stock_info` 或 Provider B 补齐 `market.search_stock`）。
- 传输方式（README）：同一份代码同时支持 stdio 与 Streamable HTTP（`--transport http --port 9876`，HTTP 端点 `/mcp`，健康检查 `/health`，HTTP 模式可选 Bearer 鉴权 `MCP_AUTH_TOKEN`）。这是三个候选中唯一在 README 中明确支持 Streamable HTTP 的，与 PRD V1.1 第 7.5 节“优先 Streamable HTTP”最匹配。
- 数据源声明：主源 akshare（东方财富等），K 线/财报失败自动降级 baostock，可选 tushare（需 `TUSHARE_TOKEN`）；失败重试（指数退避）→ 降级 → 结构化错误；SQLite 分级 TTL 缓存；DataFrame 转 `list[dict]`，中文列名映射为英文 snake_case。
- 数据可靠性声明（README 明确标注，需在 Reviewer 与报告中沿用）：北向资金自 2024-08-19 起官方取消盘中/日频明细，相关实时工具返回“已停用”错误；主力资金流向、筹码分布、千股千评为软指标/概率模型，不得当作确定性结论。
- 风险点：仅 1 个提交，文档以 macOS（Mac Mini M4、launchd、cloudflared）为中心，Linux/Docker 下的启动方式未在 README 中说明，需在 Day 2 验证；无股票搜索工具的明确说明；社区规模小。
- 结论：**待验证**。Day 2 优先 Spike 目标：以 Streamable HTTP 方式连接，验证 `get_realtime_quote` + `get_daily_kline`，并确认股票搜索的等价路径；同时记录 Linux 下的启动命令与依赖。

## 3. Kinneyzhang/a-share-mcp — 待验证（备选）

- 仓库：https://github.com/Kinneyzhang/a-share-mcp
- 许可证：MIT（仓库页面标注）。
- 语言/框架：Python；仓库创建时间 2026-05-11，抓取时 14 个提交、3 stars、1 fork、12 releases/tags；README 含 DESIGN.md、CHANGELOG.md、MIGRATION.md，并声明自 v1.0.0 起工具名与已有参数名视为稳定（补丁版不删字段、小版本可加字段、破坏性变更需新主版本）。
- 工具数量（README 与冒烟测试输出声称）：34 个。包括 `a_share_healthcheck`（AkShare/东方财富可达性检查）、`search_stock`（按中文名或代码搜索）、`get_stock_profile`、`get_realtime_quote`、`get_daily_history`（日 OHLCV，`none/qfq/hfq` 复权选项）、`get_financial_indicators` / `get_financial_summary`、`get_business_composition`、`search_announcements` / `get_announcement_detail`（CNINFO/东方财富公告，含 PDF 链接）、`search_research_reports`、`get_company_snapshot` / `get_research_pack`（组合数据包，含来源清单）、行业/板块/事件包、批量与对比工具、缓存管理工具。
- 传输方式（README）：**仅 stdio**（本地优先，`a-share-mcp` 命令或 `scripts/a_share_mcp_server.py`），未提及 HTTP 或 Streamable HTTP。接入 FinAgent 时需按 PRD V1.1 第 7.5 节走受控子进程，并设启动超时。
- 数据源声明：东方财富公开端点（行情与日 K 线）+ AkShare 封装（股票列表、财务指标、业务构成、CNINFO 公告、研报）；无需 Token（MVP）；每个工具返回 `source` 元数据，便于审计与引用；本地 JSON 缓存（默认 `~/.cache/a-share-mcp/`）。
- 风险点：社区规模最小（3 stars）；仅 stdio，部署与多客户端复用不如 HTTP 模式；公告 PDF 文本抽取为 best-effort，`text_status=poor_quality` 时文本不可靠；README 明确提醒盘外时间的零值不得当作真实价格、财务字段口径需核对报告期。
- 结论：**待验证**。作为备选，Day 2 仅在候选 1/2 验证受阻时启动 Spike：以 stdio 子进程验证 `search_stock` + `get_realtime_quote`，并确认 `source` 元数据字段是否可直接映射为 FinAgent 证据格式。

## Day 2 Spike 计划（基于本文档）

1. 优先验证候选 2 的 Streamable HTTP 连接与 2 个工具；并行验证候选 1 的 2 个工具；候选 3 备选。
2. 每个工具记录：真实返回结构（脱敏快照）、耗时、字段缺失、错误形态、与内部契约的映射差异。
3. 同步启动 Provider B（akshare / tushare 直调适配）的最小验证，确保降级链路 A → B → Mock 可测试。
4. Spike 结论更新至 `docs/MCP_INTEGRATION.md`（Day 2），本文档不再修改，作为 Day 1 调查快照保留。

## 事实口径

本文档中所有工具数量、传输方式与数据源描述均来自各仓库 README 的公开说明，未经实际运行验证。**截至 2026-11-15，FinAgent 尚未接通任何真实数据源**，后端搜索接口为占位实现（返回空列表），不得在汇报或简历中写成“已接通”。
