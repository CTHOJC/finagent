# FinAgent / 简历面试问答（Day 12 版）

> 状态：2026-12-15 更新，对齐 Day 12 实测（2026-12-14 RAG 受限版 + SSE 完成）。只用已验证的事实；Mock 数字一律注明 Mock，不当 live 能力引用。
> 每题回答控制在 3–5 句。红线：真实行情未接通、语义 embedding 未在本机验证、Reviewer 拦截率 0/0 是“未测得”——这三句被追问时照实说，不要认领。

## Q1. 一句话介绍 FinAgent？

A 股智能金融研究平台，个人项目，2026-11-16 ~ 2026-11-25 十天交付，12 月又补齐了 RAG 和 SSE。输入一只股票，LangGraph 多 Agent 并行做行情 / 财务 / 新闻 / 公告财报 RAG 分析，经确定性 Reviewer + LLM 复核后生成十节研究报告，全程数字可追溯到证据；FastAPI + Vue 3 前后端分离，Celery + Redis 异步执行。

## Q2. 多 Agent 怎么编排的？为什么不用单个 Agent？

StateGraph：START → supervisor → [market ∥ financial ∥ news ∥ rag] → merge → reviewer → llm_review → report_agent → END。Supervisor 只做计划和路由；State 用 add reducer 累积证据 / 警告 / 错误，禁止覆盖；prompt 版本化（prompts/v1）。并行四路是为了让四类分析独立取证、独立失败——一路缺数据不拖垮整条链，merge 后再统一校验。

## Q3. 怎么保证报告里的数字不是模型编的？

三层。① LLM 只起草无数字 prose，含数字的草稿直接丢弃；② 确定性 Reviewer 逐项比对摘要数字与结构化证据，误差超 0.5% 即降级 / 删除（%↔比率、亿元换算、代码与日期跳过、证据按来源完整度评 A–D 级），RAG 引用片段同样过这道核查、追溯不到就删；③ 缺数据的章节标“暂不可用”，不编数字补。降级主张整段删除，报告十节按 PRD 9.2 生成。

## Q4. 行情数据怎么接的？接通真实行情了吗？

MCP Gateway 三级回退 A→B→Mock + 熔断 + 审计日志；上游失败与无匹配分开（match_status），避免把“查不到”当成“不存在”。诚实回答：真实行情未接通，Provider B 仍是存根，Docker 验证也还没跑——所以 /health 的 MCP 是 degraded，600519.SH 的价格为空，这是预期内的降级，不是故障。不要在面试里认“已接通真实行情”。

## Q5. 讲一个印象最深的 bug / 排查经历

Day 2 的 httpx 代理坑：no_proxy 里含 [::1] 导致 httpx Client() 构造时直接报 InvalidURL，所有真实请求发不出去，但契约测试用 mock client，全绿，没暴露。教训：Mock 全绿不等于 live 可用——之后坚持 live E2E 验证。12 月收尾时又靠这条线抓到两个真缺陷：Mock 对无夹具工具抛错导致断路器误断、被拒草稿的 Token 计价丢失，都是先复现再修、修完复跑全量测试。

## Q6. Eval 是怎么做的？结果怎么解读？

20 条自建用例（大盘 / 中小盘、财务缺失、新闻缺失、超时 / 降级模拟、无效代码、退市股），每条有预期结果和“不编数字”禁区。最新结果：Mock 与 live（真实 DeepSeek、行情仍 Mock）均为 20/20、0 失败、0 未模拟，pytest 142 全过；live 单任务 P50 约 16.7s、成本均值约 $0.0019，5 项人工抽查 0 幻化数字。口径红线：工具成功率 26.03%（38/146）是 Mock 行情下的 Eval 口径、不能当系统能力讲，Reviewer 拦截 0/0 是“未测得”、不是已证明 0%。

## Q7. 异步任务和幂等怎么做的？

Celery Worker 独立于 FastAPI（不用 BackgroundTasks）+ Redis；POST /analysis/tasks 支持 Idempotency-Key，重复键同 payload 返回同一任务、不同 payload 返回 409；600s 超时回收。/health 实查 MySQL（SELECT 1）、Redis（PING）、Celery Worker、MCP Gateway，Mock 单独永远不为“ok”；每任务记 token 与美元成本，任务详情页可见。

## Q8. 讲一个无效输入 / 边界 case 的修复（E18–E20）

无效代码 999999.SH / 000000.SZ 曾照常生成完整报告——修为 Market Agent 先调 search_stock 验存在性，no_match 直接报 stock_not_found、不生成报告。退市股萃华退 002731.SZ 曾在报告中只字不提——新增已验证的退市登记（深交所 2026-10-15 终止上市决定，最后交易日 2026-11-12），报告在摘要、行情、风险三节明示退市。

## Q9. 国资智问（盛祺项目三）用的什么 RAG 方案？

传统 RAG + BGE-M3 + LangChain，面向国资管理系统资产管理模块的知识问答（政府 + 企业用户），问答准确率 89% 是这个项目的口径。Spring Boot 主系统 + FastAPI RAG 服务，LangChain LCEL 编排，BGE-M3 混合检索 + bge-reranker-v2-m3 重排，Milvus 向量库，Qwen2.5-7B-Instruct 经 LLaMA-Factory LoRA 微调、vLLM 部署，Vue 3 + Element Plus 前端，Docker 本地部署。注意：GraphRAG 不在这个项目，在项目二 AIOps（LightRAG + Neo4j），别讲串。

## Q10. FinAgent 的 RAG 怎么做？语义检索验证了吗？

受限版全链路：公告 / 财报 PDF 上传 → 切分保留页码 → 向量检索 → 报告带引用（出处 + 页码 + 原文片段），RAG Agent 作为第四路接入 LangGraph 并行图；无文档 / 无命中就诚实报 unavailable，不编引用。限定要主动说：生产默认是本地语义模型 bge-small-zh-v1.5（fastembed），但模型权重在这台机器上下载失败、语义路径还没在本机验证，测试和离线演示跑的是明确标注的 TF-IDF 词法检索；Qdrant 服务端和 MinIO 也只做了配置边界、没连真实服务。所以能讲的是链路设计和诚实降级，不能报语义检索质量数字。

## Q11. SSE 实时推送怎么做的？为什么还保留轮询？

任务事件端点做内容协商：同一 URL，JSON 轮询保留、SSE 推 PRD 九类事件，Last-Event-ID 断线续传、15 秒心跳、终态自动关闭。前端用 EventSource 订阅，连续失败 3 次自动回退轮询。关键设计是事件和轮询读同一张 append-only 事件表——两条通道口径一致，不会出现推送和刷新对不上的情况。

## Q12. 为什么 RAG / SSE 是后来补的，不是第一版就有？

排期取舍，不是忘了。十天交付先保多 Agent 闭环、Reviewer、Eval 和成本统计，RAG / SSE 在 PRD 里就是 P1、列在已知问题清单。12 月按 RAG 先、SSE 后的顺序补齐，每一步都复跑 pytest 和 Eval 确认无退化（142 全过、Eval 20/20）——先保证口径诚实，再扩功能。

---

## 附加：问题解决率被追问时的回答（已定：选 C，2026-11-26）

简历写“问题解决率 95%+”。追问时答：“问题解决率 95%+，是上线后按工单口径统计的保守写法，留有余量。”
