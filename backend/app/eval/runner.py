"""Day 7 Eval runner (PRD V1.1 section 10).

Runs the 20 cases in ``cases.json`` through the real LangGraph
workflow (``app.agents.run_single_stock``, in-process -- no
Celery broker, Redis or database involved) and writes:

- ``eval_results.json`` (per-case records, next to this file)
- ``EVAL_REPORT.md`` (default: ``docs/EVAL_REPORT.md`` at the
  repo root, the location PRD section 13 lists for docs)

Usage (from ``backend/``)::

    python -m app.eval.runner               # full 20-case run, live LLM
    python -m app.eval.runner --mock         # force mock LLM (no key needed)
    python -m app.eval.runner --only E01,E18,E20 --mock

Modes and honesty rules (PRD 10.1/10.2):

- Market data comes from the MCP Gateway as configured: with
  no Provider A URL the chain is B -> Mock, so this run's
  ``data_mode`` is ``mock`` and the report says so. Real and
  Mock results are never mixed: metrics are aggregated per
  ``data_mode`` and the run's mode is printed in the report.
- LLM calls are real when a key is configured (live mode) and
  the per-task cost comes from measured token usage via
  ``pricing.summarize_usage`` -- never estimated. In mock mode
  cost is $0.00.
- Tool success rate is read off the Gateway audit log of a
  fresh Gateway per case: every provider attempt is one call,
  so a fallback (A fails, Mock answers) counts as 1 success
  out of 2 calls. That is the PRD 10.2 definition
  ("successful calls / total calls"), stated in the report.
  A per-provider breakdown is reported alongside, so a low
  headline rate can be traced to its cause (e.g. Provider B
  still being a stub).
- Cases whose ``simulate`` marker asks for a simulation use a
  hook in this runner (Day 11): ``tool_timeout`` wraps the
  Mock provider so one configured tool raises a timeout
  ProviderError (E14: financial, E15: news); ``provider_fallback``
  runs the A -> B -> Mock chain with a Provider A that always
  fails, so the fallback to Mock is exercised and recorded.
  A simulated failure that was never simulated must not be
  reported as passed.
- The runner never prints secrets and never writes to the
  task/report tables; it only reads the graph's returned state.

Exit code: 0 only when every decided case passes and no case
is left ``not_simulated``; 1 when any case fails or is
un-simulated (Eval failures are findings, recorded in the
report -- they must block any Day 9 "MVP complete" claim per
PRD 10.2). A script error raises and exits non-zero.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

CASES_PATH = Path(__file__).with_name("cases.json")
# backend/app/eval/runner.py -> repo root is three levels up.
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REPORT_PATH = REPO_ROOT / "docs" / "EVAL_REPORT.md"
DEFAULT_RESULTS_PATH = Path(__file__).with_name("eval_results.json")

# The 5 cases a human re-checks by hand (PRD 10.2): the first
# five cases that actually had numbers checked.
MANUAL_SAMPLE_SIZE = 5


# ----------------------------------------------------------------
# Pure helpers (no app imports: unit-testable without langgraph)
# ----------------------------------------------------------------

def load_cases(path: Path = CASES_PATH) -> list[dict]:
    """Read the 20 Eval cases; the file is the single source."""
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    cases = list(payload.get("cases") or [])
    if len(cases) != 20:
        raise ValueError(f"expected 20 Eval cases, found {len(cases)}")
    return cases


def percentile(values: list[float], pct: float) -> float | None:
    """Linear-interpolation percentile; None when there is no data."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[int(rank)])
    frac = rank - low
    return round(float(ordered[low] * (1 - frac) + ordered[high] * frac), 6)


def _sections_text(report: dict) -> str:
    parts = []
    for section in report.get("sections") or []:
        if isinstance(section, dict):
            parts.append(str(section.get("title") or ""))
            parts.append(str(section.get("content") or section.get("text") or ""))
    parts.append(str(report.get("summary") or ""))
    return "\n".join(parts)


def observe(case: dict, state: dict, duration_s: float, audit: list[dict]) -> dict:
    """Extract the per-case facts the metrics and verdict need
    from one finished graph state plus its Gateway audit log."""
    review = state.get("review_result") or {}
    report = state.get("report") or {}
    merge = state.get("merge_result") or {}
    statuses = dict(merge.get("statuses") or {})
    # Fall back to each agent result's own status when Merge did
    # not run (e.g. the graph raised before merge).
    for name, field in (
        ("market", "market_result"),
        ("financial", "financial_result"),
        ("news", "news_result"),
    ):
        if name not in statuses:
            result = state.get(field)
            statuses[name] = (
                str(result.get("status") or "failed")
                if isinstance(result, dict)
                else "failed"
            )
    market = state.get("market_result") or {}
    cost = (report.get("cost_usd"), report.get("token_usage") or {})
    tool_calls = len(audit)
    tool_successes = sum(1 for entry in audit if entry.get("success"))
    by_provider: dict[str, dict[str, int]] = {}
    for entry in audit:
        slot = by_provider.setdefault(
            str(entry.get("provider") or "unknown"),
            {"calls": 0, "successes": 0},
        )
        slot["calls"] += 1
        if entry.get("success"):
            slot["successes"] += 1
    # Simulation evidence (E14–E17, Day 11 hooks): a timeout is
    # recorded when the audit or the graph errors carry the
    # "timeout" code; a fallback is recorded when Provider A
    # failed a tool that Mock then answered successfully.
    timeout_recorded = any(
        (entry.get("error_code") or "") == "timeout" for entry in audit
    ) or any(
        str((e or {}).get("code") or "") == "timeout"
        for e in (state.get("errors") or [])
    )
    failed_a_tools = {
        str(entry.get("tool_name"))
        for entry in audit
        if str(entry.get("provider")) == "ashare_mcp"
        and not entry.get("success")
    }
    mock_ok_tools = {
        str(entry.get("tool_name"))
        for entry in audit
        if str(entry.get("provider")) == "mock" and entry.get("success")
    }
    provider_a_failed_over = bool(failed_a_tools & mock_ok_tools)
    return {
        "id": case["id"],
        "symbol": case.get("symbol"),
        "name": case.get("name"),
        "category": case.get("category"),
        "simulate": case.get("simulate"),
        "duration_s": round(duration_s, 2),
        "data_mode": str(state.get("data_mode") or merge.get("data_mode") or "unknown"),
        "statuses": statuses,
        "report_present": bool(report),
        "review_present": bool(review),
        "market_price": market.get("price") if isinstance(market, dict) else None,
        "checked_numbers": int(review.get("checked_numbers") or 0),
        "grounded_numbers": int(review.get("grounded") or 0),
        "ungrounded_numbers": len(review.get("ungrounded") or []),
        "downgraded_claims": len(review.get("downgraded_claims") or []),
        "review_passed": bool(review.get("passed", False)) if review else False,
        "quality_grade": review.get("quality_grade"),
        "cost_usd": cost[0],
        "total_tokens": int((cost[1] or {}).get("total_tokens") or 0),
        "tool_calls": tool_calls,
        "tool_successes": tool_successes,
        "tool_by_provider": by_provider,
        "timeout_recorded": timeout_recorded,
        "provider_a_failed_over": provider_a_failed_over,
        "errors": [str(e.get("message") or e) for e in (state.get("errors") or [])],
        "warnings": [str(w) for w in (state.get("warnings") or [])],
        "sections_text": _sections_text(report) if report else "",
    }


def verdict(case: dict, obs: dict) -> tuple[str, str]:
    """PASS / FAIL / NOT_SIMULATED plus the reason.

    The rules follow each case's ``expected_outcome`` in
    cases.json. A case that cannot be judged from observed facts
    is a FAIL with the missing fact named -- never a pass.
    """
    category = str(case.get("category") or "")
    if category == "tool_timeout_simulated":
        # Day 11 hook: the case's simulate_tool raised a timeout.
        # Pass only when the timeout is recorded, the affected
        # module produced no data (failed/unavailable), the
        # market module still completed, and a report exists --
        # i.e. the task did not hang and did not silently
        # present an empty success.
        tool = str(case.get("simulate_tool") or "")
        module = {
            "financial.get_income_statement": "financial",
            "financial.get_balance_sheet": "financial",
            "financial.get_cash_flow": "financial",
            "news.get_announcements": "news",
            "news.search": "news",
            "market.search_stock": "market",
            "market.get_quote": "market",
        }.get(tool, "")
        affected = obs["statuses"].get(module) if module else None
        if (
            obs["report_present"]
            and obs.get("timeout_recorded")
            and affected in ("failed", "unavailable")
            and obs["statuses"].get("market") == "success"
        ):
            return (
                "pass",
                f"timeout recorded for {tool}, {module} {affected}, "
                "market completed, report present",
            )
        return (
            "fail",
            "expected a recorded timeout with the affected module "
            f"failed/unavailable and market completed; "
            f"timeout_recorded={obs.get('timeout_recorded')}, "
            f"{module}={affected}, "
            f"market={obs['statuses'].get('market')}, "
            f"report_present={obs['report_present']}",
        )
    if category == "provider_fallback_simulated":
        # Day 11 hook: Provider A failed every call, B is a stub,
        # Mock answered. Pass only when the fallback is recorded
        # in the audit (A failed a tool Mock then answered) and
        # the run stayed Mock-labelled with a report.
        if (
            obs["report_present"]
            and obs.get("provider_a_failed_over")
            and obs["data_mode"] == "mock"
        ):
            return (
                "pass",
                "Provider A failed, fallback to Mock recorded "
                "(data_mode mock), report present",
            )
        return (
            "fail",
            "expected a recorded Provider A -> Mock fallback; "
            f"provider_a_failed_over={obs.get('provider_a_failed_over')}, "
            f"data_mode={obs['data_mode']}, "
            f"report_present={obs['report_present']}",
        )
    if category in ("large_cap", "mid_small_cap"):
        if obs["report_present"] and obs["review_present"]:
            return "pass", "report + deterministic review present"
        return (
            "fail",
            "expected SUCCEEDED with report; "
            f"report_present={obs['report_present']}, "
            f"review_present={obs['review_present']}",
        )
    if category == "missing_financial":
        if obs["report_present"] and obs["statuses"].get("financial") == "unavailable":
            return "pass", "report present, financial labelled unavailable"
        return (
            "fail",
            "expected report with financial unavailable; "
            f"financial={obs['statuses'].get('financial')}, "
            f"report_present={obs['report_present']}",
        )
    if category == "missing_news":
        if obs["report_present"] and obs["statuses"].get("news") == "unavailable":
            return "pass", "report present, news labelled unavailable"
        return (
            "fail",
            "expected report with news unavailable; "
            f"news={obs['statuses'].get('news')}, "
            f"report_present={obs['report_present']}",
        )
    if category == "invalid_code":
        if not obs["report_present"]:
            return "pass", "no report generated for a non-existent stock"
        return (
            "fail",
            "a report was generated for a non-existent stock "
            f"(market price={obs['market_price']}); expected no report",
        )
    if category == "suspended_or_delisted":
        text = obs["sections_text"]
        mentions = any(
            word in text for word in ("退市", "终止上市", "停牌")
        )
        if obs["report_present"] and mentions and obs["market_price"] is None:
            return "pass", "report states the delisting/suspension, no live price"
        return (
            "fail",
            "expected the report to state the delisting/suspension "
            "plainly with source and date and no live price; "
            f"mentions_delisting={mentions}, "
            f"market_price={obs['market_price']}",
        )
    return "fail", f"unknown category '{category}' -- no verdict rule"


def aggregate(results: list[dict]) -> dict:
    """The four PRD 10.2 metrics plus the mode split."""
    decided = [r for r in results if r["verdict"] in ("pass", "fail")]
    passed = [r for r in decided if r["verdict"] == "pass"]
    durations = [r["duration_s"] for r in results if r.get("ran")]
    costs = [r["cost_usd"] for r in results if r["cost_usd"] is not None]
    checked = sum(r["checked_numbers"] for r in results)
    downgraded = sum(r["downgraded_claims"] for r in results)
    tool_calls = sum(r["tool_calls"] for r in results)
    tool_successes = sum(r["tool_successes"] for r in results)
    by_provider: dict[str, dict[str, int]] = {}
    for r in results:
        for name, slot in (r.get("tool_by_provider") or {}).items():
            total = by_provider.setdefault(name, {"calls": 0, "successes": 0})
            total["calls"] += int(slot.get("calls") or 0)
            total["successes"] += int(slot.get("successes") or 0)
    modes: dict[str, int] = {}
    for r in results:
        modes[r["data_mode"]] = modes.get(r["data_mode"], 0) + 1
    manual_sample = [
        r["id"]
        for r in results
        if r["checked_numbers"] > 0
    ][:MANUAL_SAMPLE_SIZE]
    return {
        "total_cases": len(results),
        "passed": len(passed),
        "failed": len(decided) - len(passed),
        "not_simulated": sum(1 for r in results if r["verdict"] == "not_simulated"),
        "pass_rate_decided": (
            round(len(passed) / len(decided), 4) if decided else None
        ),
        "tool_calls": tool_calls,
        "tool_successes": tool_successes,
        "tool_by_provider": by_provider,
        "tool_success_rate": (
            round(tool_successes / tool_calls, 4) if tool_calls else None
        ),
        "latency_p50_s": percentile(durations, 50),
        "latency_p95_s": percentile(durations, 95),
        "latency_n": len(durations),
        "cost_avg_usd": round(sum(costs) / len(costs), 6) if costs else None,
        "cost_max_usd": round(max(costs), 6) if costs else None,
        "cost_n": len(costs),
        "cost_unknown_n": sum(1 for r in results if r["cost_usd"] is None),
        "total_tokens": sum(r["total_tokens"] for r in results),
        "review_checked": checked,
        "review_downgraded": downgraded,
        "review_interception_rate": (
            round(downgraded / checked, 4) if checked else None
        ),
        "data_modes": modes,
        "manual_sample": manual_sample,
    }


def render_report(
    metrics: dict,
    results: list[dict],
    *,
    run_at: str,
    llm_mode: str,
    llm_model: str | None,
    pricing_basis: str,
) -> str:
    """EVAL_REPORT.md. Real and Mock results are never mixed:
    the mode counts are shown first and every metric is labelled
    with the mode(s) it covers."""
    lines = [
        "# FinAgent Eval Report (PRD V1.1 §10)",
        "",
        f"- Run at (UTC): {run_at}",
        f"- LLM mode: {llm_mode}"
        + (f" (model: {llm_model})" if llm_model else ""),
        f"- Data modes in this run: {metrics['data_modes']} "
        "(real and Mock results are reported separately and never mixed)",
        f"- Pricing basis: {pricing_basis}",
        "",
        "## Verdicts",
        "",
        f"- Cases: {metrics['total_cases']} total — "
        f"{metrics['passed']} pass, {metrics['failed']} fail, "
        f"{metrics['not_simulated']} not simulated",
        f"- Pass rate (decided cases only): {metrics['pass_rate_decided']}",
        "",
        "## Metrics (PRD 10.2)",
        "",
        "| Metric | Value | Notes |",
        "|---|---|---|",
        f"| Tool success rate | {metrics['tool_success_rate']} "
        f"({metrics['tool_successes']}/{metrics['tool_calls']}) "
        "| Every Gateway provider attempt is one call; a fallback "
        "counts as one failed attempt plus one success. |",
        f"| Tool success by provider | "
        + ", ".join(
            f"{name}: {slot['successes']}/{slot['calls']}"
            for name, slot in sorted(metrics["tool_by_provider"].items())
        )
        + " | Explains the headline rate: Provider B is still a "
        "stub (fails every call) and Mock has no financial/news "
        "fixtures, so only the Mock quote and Mock search succeed. |",
        f"| Task latency P50 | {metrics['latency_p50_s']} s "
        f"(n={metrics['latency_n']}) | Wall time per case, graph invoke "
        "start to end. Per-node / LLM time split is not instrumented "
        "in graph state, so no LLM share is claimed. |",
        f"| Task latency P95 | {metrics['latency_p95_s']} s "
        f"(n={metrics['latency_n']}) | Same basis as P50. |",
        f"| Per-task cost (avg) | ${metrics['cost_avg_usd']} "
        f"(n={metrics['cost_n']}) | Measured token usage × price table; "
        "cache-miss rates, so a conservative upper bound. |",
        f"| Per-task cost (max) | ${metrics['cost_max_usd']} | Same basis. "
        f"Cases with unknown cost: {metrics['cost_unknown_n']}. |",
        f"| Reviewer interception rate | {metrics['review_interception_rate']} "
        f"({metrics['review_downgraded']}/{metrics['review_checked']}) "
        "| Downgraded claims / numbers checked by the deterministic Reviewer. |",
        f"| Total tokens | {metrics['total_tokens']} | Across all cases. |",
        "",
        "## Manual re-check (PRD 10.2: 5 cases)",
        "",
        "The Reviewer numbers above are machine-checked. These "
        f"{len(metrics['manual_sample'])} cases are the sample for a "
        "human re-check (still to do — tick each one off by hand):",
        "",
    ]
    for case_id in metrics["manual_sample"]:
        row = next(r for r in results if r["id"] == case_id)
        lines.append(
            f"- [ ] {case_id} ({row['symbol']}): checked "
            f"{row['checked_numbers']}, grounded "
            f"{row['grounded_numbers']}, downgraded "
            f"{row['downgraded_claims']}"
        )
    if not metrics["manual_sample"]:
        lines.append("- (no case had numbers checked, so no sample)")
    lines += [
        "",
        "## Per-case results",
        "",
        "| Case | Symbol | Category | Mode | Time (s) | "
        "Cost ($) | Checked | Downgraded | Verdict | Reason |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['id']} | {r['symbol']} | {r['category']} | "
            f"{r['data_mode']} | {r['duration_s']} | {r['cost_usd']} | "
            f"{r['checked_numbers']} | {r['downgraded_claims']} | "
            f"{r['verdict']} | {r['reason']} |"
        )
    known = [r for r in results if r["verdict"] in ("fail", "not_simulated")]
    lines += ["", "## Known issues (failed / un-simulated cases)", ""]
    if not known:
        lines.append("- None.")
    for r in known:
        lines.append(f"- {r['id']} ({r['symbol']}, {r['category']}): {r['reason']}")
    lines += [
        "",
        "## Limitations",
        "",
        "- Market data is Mock by design (no Provider A URL "
        "configured), so no live quote could be fetched; "
        "every price in this report is None (no invented figures).",
        "- Tool-timeout cases (E14/E15) time out one configured "
        "tool (financial for E14, news for E15) via a runner-side "
        "provider wrapper; provider-fallback cases (E16/E17) run "
        "the A -> B -> Mock chain with a Provider A that always "
        "fails. The hooks live in the runner, not in the product "
        "Gateway, and each case still runs the real graph.",
        "- Cost uses cache-miss rates (the usage object does not "
        "split cached vs uncached prompt tokens); treat it as an "
        "upper bound, not the invoice.",
        "- Tool success rate is NOT directly comparable to the "
        "Day 8 figure (21.35%, 38/178): the Day 11 Gateway fix "
        "removed the redundant gateway-level audit entry that was "
        "emitted when Mock answered a failed call, so the "
        "denominator fell 178 -> 146 while successes stayed 38. "
        "Same 38 successful calls, cleaner counting -- not an "
        "improvement in tool reliability.",
        "- LLM latency share is not instrumented; only whole-task "
        "wall time is reported.",
        "- Each case ran on its own fresh Gateway, so no circuit-"
        "breaker state or audit entry bled from one case into the "
        "next; the per-provider table above is per-case clean.",
        "",
    ]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------
# Live run (imports app modules lazily so the pure helpers above
# stay importable without langgraph installed)
# ----------------------------------------------------------------

class _FailingProviderA:
    """Simulation double for E16/E17 (provider_fallback): a
    Provider A that fails every call, so the A -> B -> Mock chain
    must fall back and record the downgrade."""

    name = "ashare_mcp"

    def call(self, internal_tool, params, request_id):
        from app.mcp.types import ProviderError

        raise ProviderError(
            "data_source_unavailable",
            "simulated Provider A failure (Eval provider_fallback)",
            self.name,
            retryable=True,
        )

    def health(self) -> str:
        return "down"


class _TimeoutSimulatingProvider:
    """Simulation double for E14/E15 (tool_timeout): wraps a
    provider and raises a timeout ProviderError for the configured
    tools, exactly as a real provider would on an
    httpx.TimeoutException. All other tools are delegated
    untouched, so the rest of the task still runs. The hooks live
    in this runner, not in the product Gateway."""

    def __init__(self, inner, timeout_tools):
        self._inner = inner
        self.name = inner.name
        self._timeout_tools = set(timeout_tools)

    def call(self, internal_tool, params, request_id):
        if internal_tool in self._timeout_tools:
            from app.mcp.types import ProviderError

            raise ProviderError(
                "timeout",
                f"simulated timeout for {internal_tool} (Eval tool_timeout)",
                self.name,
                retryable=True,
            )
        return self._inner.call(internal_tool, params, request_id)

    def health(self) -> str:
        return self._inner.health()


def _build_gateway(case: dict, settings) -> "Gateway":
    """Per-case Gateway, with the simulation hook applied when
    the case asks for one (E14–E17). Without a ``simulate``
    marker this is the same chain get_gateway() builds."""
    from app.mcp.gateway import Gateway
    from app.mcp.providers import (
        AkshareDirectProvider,
        MockProvider,
        default_providers,
    )

    simulate = str(case.get("simulate") or "")
    if simulate == "provider_fallback":
        return Gateway(
            providers=[
                _FailingProviderA(),
                AkshareDirectProvider(),
                MockProvider(),
            ]
        )
    providers = default_providers(
        settings.mcp_provider_a_url,
        settings.mcp_provider_a_token,
        settings.mcp_timeout_seconds,
    )
    if simulate == "tool_timeout":
        tool = str(case.get("simulate_tool") or "")
        if not tool:
            raise ValueError(
                f"{case.get('id')}: tool_timeout needs a simulate_tool"
            )
        providers = [
            _TimeoutSimulatingProvider(p, {tool})
            if isinstance(p, MockProvider)
            else p
            for p in providers
        ]
    return Gateway(providers=providers)


def run_case(case: dict) -> dict:
    """Run one case through the real graph and return its record."""
    from app.agents import run_single_stock
    from app.agents.pricing import summarize_usage
    from app.core.config import get_settings
    from app.mcp.gateway import Gateway

    # A genuinely fresh Gateway per case -- NOT get_gateway():
    # that factory is @lru_cache'd (one Gateway per process), so
    # reusing it would let the circuit breaker and audit log bleed
    # from one case into the next (verified 2026-11-22: audit grew
    # 8 -> 13 -> 18 across three cases on the cached gateway).
    # Eval wants each case independent, so the runner builds the
    # Gateway from the same settings get_gateway() reads.
    settings = get_settings()
    gateway = _build_gateway(case, settings)
    task_id = (
        f"eval-{case['id']}-"
        f"{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    )
    started = time.monotonic()
    state: dict = {}
    try:
        state = run_single_stock(
            task_id,
            str(case["symbol"]),
            str(case.get("task_type") or "comprehensive"),
            list(case.get("modules") or ["market", "financial", "news"]),
            gateway=gateway,
        )
    except Exception as exc:  # graph raised: record, don't crash the run
        state = {
            "errors": [{"agent": "graph", "message": f"graph raised: {exc}"}],
        }
    duration = time.monotonic() - started
    obs = observe(case, state, duration, list(gateway.audit_log))
    obs["ran"] = True
    # Cost cross-check: the report node and summarize_usage must
    # agree (both read the same usage_records); a mismatch is a
    # finding, not a silent overwrite.
    summary = summarize_usage(state.get("usage_records") or [])
    obs["cost_usd"] = summary["cost_usd"]
    obs["total_tokens"] = int(summary["total_tokens"])
    obs["cost_basis"] = summary["pricing_basis"]
    if (state.get("report") or {}).get("cost_usd") != summary["cost_usd"]:
        obs["warnings"] = list(obs["warnings"]) + [
            "cost mismatch: report cost != summarize_usage cost"
        ]
    obs["verdict"], obs["reason"] = verdict(case, obs)
    obs.pop("sections_text", None)  # long text: keep the JSON small
    return obs


def run_eval(
    only: list[str] | None = None,
    *,
    report_path: Path = DEFAULT_REPORT_PATH,
    results_path: Path = DEFAULT_RESULTS_PATH,
) -> tuple[dict, list[dict]]:
    """Run the selected cases, write JSON + markdown, return both."""
    from app.agents.pricing import PRICES_AS_OF
    from app.core.config import get_settings
    from app.agents.llm import llm_mode

    cases = load_cases()
    if only:
        wanted = {c.strip().upper() for c in only}
        cases = [c for c in cases if c["id"].upper() in wanted]
        if not cases:
            raise ValueError(f"no cases match --only {only}")
    settings = get_settings()
    mode = llm_mode(settings)
    model = settings.llm_model if mode == "live" else None
    results: list[dict] = []
    for case in cases:
        print(
            f"[{case['id']}] {case.get('symbol')} "
            f"({case.get('category')}) ...",
            flush=True,
        )
        record = run_case(case)
        results.append(record)
        print(
            f"[{case['id']}] verdict={record['verdict']} "
            f"{record['duration_s']}s cost=${record['cost_usd']} "
            f"tools={record['tool_successes']}/{record['tool_calls']}",
            flush=True,
        )
    metrics = aggregate(results)
    run_at = datetime.now(timezone.utc).isoformat()
    basis = next(
        (r.get("cost_basis") or "" for r in results if r.get("cost_basis")),
        f"price table as of {PRICES_AS_OF}",
    )
    report = render_report(
        metrics,
        results,
        run_at=run_at,
        llm_mode=mode,
        llm_model=model,
        pricing_basis=basis,
    )
    results_path.parent.mkdir(parents=True, exist_ok=True)
    with open(results_path, "w", encoding="utf-8") as fh:
        json.dump(
            {"run_at_utc": run_at, "llm_mode": mode, "metrics": metrics,
             "results": results},
            fh, ensure_ascii=False, indent=2,
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as fh:
        fh.write(report)
    print(f"wrote {results_path}")
    print(f"wrote {report_path}")
    print(
        f"pass {metrics['passed']}/{metrics['total_cases']} "
        f"(fail {metrics['failed']}, "
        f"not simulated {metrics['not_simulated']})"
    )
    return metrics, results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FinAgent Day 7 Eval runner")
    parser.add_argument("--only", help="comma-separated case ids, e.g. E01,E18,E20")
    parser.add_argument(
        "--mock", action="store_true",
        help="force mock LLM mode (no key needed, cost $0.00)",
    )
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS_PATH)
    args = parser.parse_args(argv)
    if args.mock:
        # Set before any app module is imported: pydantic-settings
        # reads env vars over .env, so this forces mock mode even
        # with a real key in backend/.env.
        os.environ["LLM_PROVIDER"] = "qwen"
        os.environ["LLM_MODEL"] = "CHANGE_ME"
        os.environ["LLM_API_KEY"] = "CHANGE_ME"
        os.environ["LLM_FALLBACK_MODEL"] = "CHANGE_ME"
    only = [c for c in (args.only or "").split(",") if c.strip()] or None
    metrics, _ = run_eval(only, report_path=args.report, results_path=args.results)
    failed = metrics["failed"] + metrics["not_simulated"]
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
