"""Report Agent (PRD V1.1 section 9.2, Day 6).

Assembles the final report from structured data only -- it
never re-reasons and never invents a number. The ten sections
of PRD 9.2 are built from the agent results, the merge
statuses, the deterministic review and the evidence list:

- A number appears only when it is a field of the structured
  ``data`` (e.g. a market price) or a computed count of the
  review itself (e.g. how many numbers were checked).
- Prose (agent summaries / observations / LLM-review notes) is
  included only when the deterministic Reviewer did NOT flag
  it: any text in ``review_result["downgraded_claims"]`` is
  dropped and replaced by a "已降级" notice.
- An unavailable / failed / unimplemented section is kept with
  ``available: False`` and an explicit reason -- never filled
  in with a guess. Section 六 (技术指标) is unavailable by
  design: the Quant Agent is a Day 8 item, not Day 6 scope.
"""

from __future__ import annotations

import uuid

from app.agents.pricing import summarize_usage
from app.agents.state import FinAgentState
from app.schemas.report import DISCLAIMER

_EXCHANGES = {
    "SH": "上海证券交易所",
    "SZ": "深圳证券交易所",
    "BJ": "北京证券交易所",
}

_SECTION_TITLES = [
    "一、报告摘要",
    "二、股票基本信息",
    "三、行情概览",
    "四、财务表现",
    "五、新闻与公告",
    "六、技术指标",
    "七、综合观察",
    "八、主要风险",
    "九、数据来源与时间",
    "十、免责声明",
]


def _safe_text(text: str, downgraded: set[str]) -> str | None:
    """Agent prose, or None when the Reviewer flagged it as an
    ungrounded claim -- the caller then writes a downgrade
    notice instead of the claim."""
    if not text:
        return None
    return None if text in downgraded else text


def _agent_statuses(state: FinAgentState) -> dict[str, str]:
    merge = state.get("merge_result") or {}
    return dict(merge.get("statuses") or {})


def _section(title: str, content: str, available: bool = True,
             reason: str | None = None) -> dict:
    return {
        "title": title,
        "content": content,
        "available": available,
        "unavailable_reason": reason,
    }


def _fmt_ts(value) -> str:
    return str(value) if value else "未记录"


def build_report(state: FinAgentState) -> dict:
    """Pure assembly: state in, report dict out (ReportResponse
    shape). No LLM call, no I/O -- unit-testable on a plain
    dict."""
    symbol = str(state.get("symbol") or "")
    task_id = str(state.get("task_id") or "")
    market = state.get("market_result") if isinstance(
        state.get("market_result"), dict) else {}
    financial = state.get("financial_result") if isinstance(
        state.get("financial_result"), dict) else {}
    news = state.get("news_result") if isinstance(
        state.get("news_result"), dict) else {}
    rag = state.get("rag_result") if isinstance(
        state.get("rag_result"), dict) else {}
    review = state.get("review_result") or {}
    statuses = _agent_statuses(state)
    data_mode = str(state.get("data_mode") or "unknown")
    downgraded = set(review.get("downgraded_claims") or [])
    llm_review = review.get("llm_review") or {}
    # Day 7 cost summary, from the per-call usage records the
    # agents appended (report_node also writes it to state, so
    # the worker can persist it on the task row).
    _cost = summarize_usage(state.get("usage_records") or [])

    # --- 一、报告摘要 ---
    checked = review.get("checked_numbers", 0)
    grounded = review.get("grounded", 0)
    ungrounded = len(review.get("ungrounded") or [])
    unavailable = [n for n, s in statuses.items() if s == "unavailable"]
    failed = [n for n, s in statuses.items() if s == "failed"]
    summary_parts = [
        f"{symbol} 综合研究完成，数据模式：{data_mode}。",
        f"确定性校验核查 {checked} 个数字，{grounded} 个可追溯，"
        f"{ungrounded} 个未接地已降级；数据质量 {review.get('quality_grade', '未知')} 级。",
    ]
    # Day 8: a delisted stock is stated in the summary itself,
    # with the decision and last trading day, so the report can
    # never be read as a live quote.
    notice = market.get("delisting_notice")
    if not isinstance(notice, dict):
        notice = None
    if notice:
        summary_parts.append(
            f"{symbol} 已退市：{notice.get('decision')}，最后交易日"
            f"{notice.get('last_trading_day')}，本报告不含实时行情。"
        )
    if unavailable:
        summary_parts.append(
            f"{'、'.join(unavailable)} 数据暂不可用，相关章节已标注缺失。"
        )
    if failed:
        summary_parts.append(f"{'、'.join(failed)} 获取失败，相关章节已标注。")
    if not review.get("passed", True):
        summary_parts.append("存在未通过校验的数字，报告已按降级处理。")
    summary = "".join(summary_parts)

    sections: list[dict] = []

    # --- 一、报告摘要 ---
    sections.append(_section(_SECTION_TITLES[0], summary))

    # --- 二、股票基本信息 ---
    name = str(market.get("name") or "")
    suffix = symbol.rsplit(".", 1)[-1] if "." in symbol else ""
    exchange = _EXCHANGES.get(suffix, "")
    basic_lines = [f"股票代码：{symbol}。"]
    basic_lines.append(
        f"股票名称：{name}。" if name else "股票名称：未提供（上游未返回名称）。"
    )
    if exchange:
        basic_lines.append(f"交易所：{exchange}。")
    sections.append(_section(
        _SECTION_TITLES[1], "".join(basic_lines)))

    # --- 三、行情概览 ---
    price = market.get("price")
    market_summary = _safe_text(str(market.get("summary") or ""), downgraded)
    if statuses.get("market") == "success" and market:
        if isinstance(price, (int, float)):
            market_lines = [
                f"最新价 {price}（来源：{market.get('source') or '未记录'}，"
                f"数据时间 {_fmt_ts(market.get('data_timestamp'))}，"
                f"抓取时间 {_fmt_ts(market.get('retrieved_at'))}）。"
            ]
        else:
            reason = (
                "行情取自模拟数据，未接通真实行情"
                if data_mode == "mock"
                else "上游未返回可用价格"
            )
            market_lines = [f"价格不可用：{reason}。"]
        if notice:
            market_lines.insert(
                0,
                f"该股票已退市：{notice.get('decision')}，最后交易日"
                f"{notice.get('last_trading_day')}。来源："
                f"{notice.get('source')}。",
            )
        if market_summary:
            market_lines.append(market_summary)
        elif market.get("summary"):
            market_lines.append("行情结论包含未验证数字，已降级处理，详见警告。")
        sections.append(_section(_SECTION_TITLES[2], "".join(market_lines)))
    else:
        sections.append(_section(
            _SECTION_TITLES[2], "",
            available=False,
            reason=f"行情获取失败（{statuses.get('market', 'unknown')}），"
            "上游未返回可用数据。",
        ))

    # --- 四、财务表现 ---
    for title, result, agent in (
        (_SECTION_TITLES[3], financial, "financial"),
    ):
        status = str(result.get("status") or statuses.get(agent, "unknown"))
        agent_summary = _safe_text(str(result.get("summary") or ""), downgraded)
        if status == "success":
            lines = []
            if agent_summary:
                lines.append(agent_summary)
            elif result.get("summary"):
                lines.append("该路结论包含未验证数字，已降级处理，详见警告。")
            data = result.get("data") or {}
            if isinstance(data, dict):
                period = data.get("period")
                if period is None and isinstance(data.get("report"), dict):
                    period = data["report"].get("period")
                if period:
                    lines.append(f"报告期：{period}。")
                announcements = data.get("announcements")
                if isinstance(announcements, list) and announcements:
                    titles = [
                        str(a.get("title") or "")
                        for a in announcements
                        if isinstance(a, dict) and a.get("title")
                    ]
                    if titles:
                        lines.append("公告：" + "；".join(titles) + "。")
            if not lines:
                lines.append("已取到数据，结构化字段尚未映射，详见证据数据。")
            sections.append(_section(title, "".join(lines)))
        else:
            reason = str(
                result.get("error") or result.get("summary")
                or f"{agent} {status}"
            )
            sections.append(_section(
                title, "", available=False,
                reason=f"数据暂不可用：{reason}。",
            ))

    # --- 五、新闻与公告（含 Day 12 RAG 引用） ---
    # News-agent announcements and RAG cited chunks share this
    # section: both are "what the company disclosed". Citations
    # render title + page + verbatim excerpt; an excerpt the
    # Reviewer downgraded (ungrounded number) is dropped with a
    # notice, exactly like agent prose. Synthetic-fixture
    # citations keep their label in the report body.
    news_status = str(news.get("status") or statuses.get("news", "unknown"))
    rag_status = str(rag.get("status") or statuses.get("rag", "unknown"))
    section5_lines: list[str] = []
    if news_status == "success":
        news_summary = _safe_text(str(news.get("summary") or ""), downgraded)
        if news_summary:
            section5_lines.append(news_summary)
        elif news.get("summary"):
            section5_lines.append("公告结论包含未验证数字，已降级处理，详见警告。")
        announcements = (news.get("data") or {}).get("announcements")
        if isinstance(announcements, list) and announcements:
            titles = [
                str(a.get("title") or "")
                for a in announcements
                if isinstance(a, dict) and a.get("title")
            ]
            if titles:
                section5_lines.append("公告：" + "；".join(titles) + "。")
    citations = (rag.get("data") or {}).get("citations") or []
    if rag_status == "success" and citations:
        section5_lines.append("公告/财报知识库引用：")
        for citation in citations:
            if not isinstance(citation, dict):
                continue
            excerpt = str(citation.get("excerpt") or "")
            label = (
                "合成夹具，非真实公告"
                if citation.get("source_label") == "synthetic_fixture"
                else "用户上传文档"
            )
            head = (
                f"《{citation.get('title') or citation.get('filename')}》"
                f"第{citation.get('page')}页（{label}）"
            )
            # The observation form is what the Reviewer checked;
            # if that exact text was downgraded, drop the excerpt.
            observation = f"引用{head}：{excerpt}"
            if observation in downgraded or excerpt in downgraded:
                section5_lines.append(
                    f"{head}：引用片段包含未验证数字，已降级处理，详见警告。"
                )
            else:
                section5_lines.append(f"{head}：{excerpt}")
    if section5_lines:
        sections.append(_section(_SECTION_TITLES[4], "".join(section5_lines)))
    else:
        reasons = []
        if news_status != "success":
            reasons.append(
                f"公告数据暂不可用："
                f"{news.get('error') or news.get('summary') or news_status}"
            )
        if rag_status != "success":
            reasons.append(
                f"知识库引用暂不可用："
                f"{rag.get('error') or rag.get('summary') or rag_status}"
            )
        sections.append(_section(
            _SECTION_TITLES[4], "", available=False,
            reason="；".join(reasons) + "。" if reasons else "无公告数据。",
        ))

    # --- 六、技术指标 ---
    sections.append(_section(
        _SECTION_TITLES[5], "", available=False,
        reason="技术指标计算尚未实现（Quant Agent，Day 8 计划），本节暂无内容。",
    ))

    # --- 七、综合观察 ---
    kept: list[str] = []
    for agent in ("market", "financial", "news"):
        result = state.get(f"{agent}_result")  # type: ignore[literal-required]
        if not isinstance(result, dict):
            continue
        if str(result.get("status") or "success") == "unavailable":
            continue
        for obs in result.get("observations") or []:
            text = str(obs)
            if _safe_text(text, downgraded) is not None:
                kept.append(text)
    if kept:
        sections.append(_section(_SECTION_TITLES[6], "".join(kept)))
    else:
        sections.append(_section(
            _SECTION_TITLES[6], "", available=False,
            reason="综合观察暂无可验证内容：各路观察为空或未通过数字接地校验。",
        ))

    # --- 八、主要风险 ---
    risks: list[str] = []
    if llm_review.get("available"):
        risks.extend(str(o) for o in llm_review.get("observations") or [])
    # Deterministic warnings become risk notes, but never by
    # pasting the raw text: a warning quotes the ungrounded
    # claim (including its number), and restating it in a
    # section would put the number back into the report body.
    # The full warning text stays in the report's warnings
    # list, where it is explicitly labelled as a warning.
    ungrounded_count = len(review.get("ungrounded") or [])
    if ungrounded_count:
        risks.append(
            f"确定性校验发现 {ungrounded_count} 个未接地数字，"
            "已从结论中删除或降级为'未验证'。"
        )
    for warning in review.get("warnings") or []:
        text = str(warning)
        if "stale" in text:
            risks.append("行情数据时效警告：数据超过 2 个交易日未更新。")
        elif "unavailable" in text:
            agent = text.split()[0]
            risks.append(f"{agent} 数据暂不可用，相关章节已标注缺失。")
        elif "no evidence" in text:
            risks.append("报告无可追溯的证据条目。")
    if data_mode == "mock":
        risks.append("行情数据为模拟数据，价格不可用，结论不确定性较高。")
    if notice:
        risks.append(
            f"该股票已终止上市（{notice.get('decision_date')}决定，"
            f"最后交易日{notice.get('last_trading_day')}），无实时行情，"
            "报告结论不适用于交易决策。"
        )
    if review.get("quality_grade") in ("C", "D"):
        risks.append(
            f"数据质量为 {review.get('quality_grade')} 级，结论仅供参考，"
            "不得作为确定性依据。"
        )
    risks = list(dict.fromkeys(risks))
    sections.append(_section(
        _SECTION_TITLES[7],
        "".join(risks) if risks else "未识别到主要风险（数据缺失较多，风险判断受限）。",
    ))

    # --- 九、数据来源与时间 ---
    evidence = state.get("evidence") or []
    if evidence:
        lines = []
        grades = review.get("evidence_grades") or []
        for i, entry in enumerate(evidence):
            if not isinstance(entry, dict):
                continue
            grade = f"，质量 {grades[i]} 级" if i < len(grades) else ""
            lines.append(
                f"{entry.get('source') or '未记录'}"
                f"（{entry.get('reference') or ''}）"
                f"：数据时间 {_fmt_ts(entry.get('data_timestamp'))}，"
                f"抓取时间 {_fmt_ts(entry.get('retrieved_at'))}{grade}。"
            )
        lines.append(f"整体数据质量：{review.get('quality_grade', '未知')} 级；"
                     f"数据模式：{data_mode}。")
        sections.append(_section(_SECTION_TITLES[8], "".join(lines)))
    else:
        sections.append(_section(
            _SECTION_TITLES[8], "", available=False,
            reason="无可追溯的证据条目，报告无来源可列。",
        ))

    # --- 十、免责声明 ---
    sections.append(_section(_SECTION_TITLES[9], DISCLAIMER))

    # Warnings: state warnings + review warnings, de-duplicated
    # in order. They name ungrounded claims explicitly -- that is
    # their job (a warning is not an asserted fact).
    warnings: list[str] = []
    for w in list(state.get("warnings") or []) + list(review.get("warnings") or []):
        text = str(w)
        if text not in warnings:
            warnings.append(text)

    evidence_items = [
        {
            "source": str(e.get("source") or ""),
            "data_timestamp": e.get("data_timestamp"),
            "retrieved_at": e.get("retrieved_at"),
            "reference": e.get("reference"),
        }
        for e in evidence
        if isinstance(e, dict)
    ]

    return {
        "report_id": str(uuid.uuid4()),
        "task_id": task_id,
        "symbol": symbol,
        "title": f"{symbol} 综合研究报告",
        "summary": summary,
        "sections": sections,
        "evidence": evidence_items,
        "warnings": warnings,
        "disclaimer": DISCLAIMER,
        # Day 7: per-task LLM cost, computed from the measured
        # token usage in state (never estimated). The ten PRD 9.2
        # sections are untouched -- cost rides as top-level
        # metadata, so the persisted report carries it and the
        # Eval runner can read it off the report row.
        "token_usage": {
            "prompt_tokens": _cost["prompt_tokens"],
            "completion_tokens": _cost["completion_tokens"],
            "total_tokens": _cost["total_tokens"],
            "calls": _cost["calls"],
            "models": _cost["models"],
        },
        "cost_usd": _cost["cost_usd"],
        "cost_basis": _cost["pricing_basis"],
    }


def report_node(state: FinAgentState) -> dict:
    """LangGraph node: assemble the report after Reviewer + LLM
    review. Pure assembly -- no LLM call, no I/O.

    Also finalizes the Day 7 cost fields in state: this node runs
    last, so every usage record (market / financial / news /
    llm_review) is already accumulated. ``build_report`` carries
    the same numbers as report metadata.

    Day 8: when the Market Agent proved the stock does not
    exist (``stock_not_found``), no report is assembled at all
    -- a non-existent stock gets a failed task and a clear
    error, never a report row (Eval E18/E19). The cost fields
    are still finalized, so the worker can persist the spend.
    """
    errors = state.get("errors") or []
    if any(
        isinstance(e, dict) and e.get("code") == "stock_not_found"
        for e in errors
    ):
        _cost = summarize_usage(state.get("usage_records") or [])
        return {
            "report": None,
            "token_usage": {
                "prompt_tokens": _cost["prompt_tokens"],
                "completion_tokens": _cost["completion_tokens"],
                "total_tokens": _cost["total_tokens"],
                "calls": _cost["calls"],
                "models": _cost["models"],
            },
            "cost_usd": _cost["cost_usd"],
            "cost_basis": _cost["pricing_basis"],
        }
    report = build_report(state)
    return {
        "report": report,
        "token_usage": report["token_usage"],
        "cost_usd": report["cost_usd"],
        "cost_basis": report["cost_basis"],
    }
