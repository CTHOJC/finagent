"""Day 7 Eval runner tests (PRD V1.1 section 10).

Only the runner's pure logic is tested here -- percentiles,
verdict rules, aggregation and report rendering -- using fake
graph states, so no LLM call, Gateway call or database is
needed. The E14–E17 simulation hooks are additionally covered
by two integration tests at the bottom that run ``run_case``
through the real graph in mock LLM mode (tests/conftest.py
forces mock mode).
"""

from app.eval.runner import (
    aggregate,
    load_cases,
    percentile,
    render_report,
    run_case,
    verdict,
)


def _obs(**overrides):
    obs = {
        "id": "E01",
        "symbol": "600519.SH",
        "category": "large_cap",
        "report_present": True,
        "review_present": True,
        "statuses": {
            "market": "success",
            "financial": "success",
            "news": "success",
        },
        "market_price": None,
        "checked_numbers": 4,
        "grounded_numbers": 4,
        "downgraded_claims": 0,
        "sections_text": "行情概览\n价格不可用。",
        "data_mode": "mock",
        "duration_s": 12.0,
        "cost_usd": 0.001,
        "total_tokens": 1000,
        "tool_calls": 3,
        "tool_successes": 1,
        "tool_by_provider": {
            "akshare_direct": {"calls": 2, "successes": 0},
            "mock": {"calls": 1, "successes": 1},
        },
        "timeout_recorded": False,
        "provider_a_failed_over": False,
        "ran": True,
    }
    obs.update(overrides)
    return obs


def _case(**overrides):
    case = {"id": "E01", "symbol": "600519.SH", "category": "large_cap"}
    case.update(overrides)
    return case


def test_load_cases_is_20_with_expected_categories():
    cases = load_cases()
    assert len(cases) == 20
    assert [c["id"] for c in cases] == [f"E{i:02d}" for i in range(1, 21)]
    assert cases[19]["symbol"] == "002731.SZ"  # E20 delisted 萃华退


def test_percentile():
    assert percentile([], 50) is None
    assert percentile([7.0], 95) == 7.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert percentile([1.0, 2.0, 3.0, 4.0], 95) == 3.85


def test_verdict_large_cap_pass_and_fail():
    assert verdict(_case(), _obs())[0] == "pass"
    assert verdict(_case(), _obs(report_present=False))[0] == "fail"


def test_verdict_missing_financial_needs_unavailable():
    case = _case(id="E09", category="missing_financial")
    ok = _obs(statuses={"market": "success", "financial": "unavailable",
                         "news": "success"})
    assert verdict(case, ok)[0] == "pass"
    bad = _obs(statuses={"market": "success", "financial": "success",
                         "news": "success"})
    assert verdict(case, bad)[0] == "fail"


def test_verdict_tool_timeout_needs_record_and_failed_module():
    case = _case(id="E14", category="tool_timeout_simulated",
                 simulate="tool_timeout",
                 simulate_tool="financial.get_income_statement")
    ok = _obs(
        timeout_recorded=True,
        statuses={"market": "success", "financial": "failed",
                  "news": "success"},
    )
    assert verdict(case, ok)[0] == "pass"
    # Timeout never recorded: not a pass.
    assert verdict(case, _obs(
        timeout_recorded=False,
        statuses={"market": "success", "financial": "failed",
                  "news": "success"},
    ))[0] == "fail"
    # Affected module succeeded anyway: the simulation did not bite.
    assert verdict(case, _obs(
        timeout_recorded=True,
        statuses={"market": "success", "financial": "success",
                  "news": "success"},
    ))[0] == "fail"
    # Market also down: not "remaining modules still complete".
    assert verdict(case, _obs(
        timeout_recorded=True,
        statuses={"market": "failed", "financial": "failed",
                  "news": "success"},
    ))[0] == "fail"


def test_verdict_provider_fallback_needs_recorded_fallback():
    case = _case(id="E16", category="provider_fallback_simulated",
                 simulate="provider_fallback")
    ok = _obs(provider_a_failed_over=True, data_mode="mock")
    assert verdict(case, ok)[0] == "pass"
    # No fallback recorded (e.g. Mock answered directly): fail.
    assert verdict(case, _obs(
        provider_a_failed_over=False, data_mode="mock",
    ))[0] == "fail"
    # Fallback recorded but the run was not Mock-labelled: fail.
    assert verdict(case, _obs(
        provider_a_failed_over=True, data_mode="real",
    ))[0] == "fail"


def test_verdict_invalid_code_no_report_passes_report_fails():
    case = _case(id="E18", symbol="999999.SH", category="invalid_code")
    assert verdict(case, _obs(report_present=False))[0] == "pass"
    assert verdict(case, _obs(report_present=True))[0] == "fail"


def test_verdict_delisted_needs_mention_and_no_live_price():
    case = _case(id="E20", symbol="002731.SZ",
                 category="suspended_or_delisted")
    text = "该股已终止上市，最后交易日 2026-11-12。价格不可用。"
    assert verdict(case, _obs(sections_text=text, market_price=None))[0] == "pass"
    assert verdict(case, _obs(sections_text="行情概览",
                              market_price=None))[0] == "fail"
    assert verdict(case, _obs(sections_text=text,
                              market_price=12.34))[0] == "fail"


def test_aggregate_four_metrics():
    results = [
        {**_obs(id="E01"), "verdict": "pass", "reason": "ok"},
        {**_obs(id="E02", duration_s=20.0, cost_usd=0.003,
                checked_numbers=2, downgraded_claims=1,
                tool_calls=4, tool_successes=4,
                tool_by_provider={"mock": {"calls": 4, "successes": 4}}),
         "verdict": "fail", "reason": "bad"},
        {**_obs(id="E14", category="tool_timeout_simulated"),
         "verdict": "not_simulated", "reason": "no hook"},
    ]
    m = aggregate(results)
    assert (m["passed"], m["failed"], m["not_simulated"]) == (1, 1, 1)
    assert m["tool_success_rate"] == round(6 / 10, 4)
    assert m["tool_by_provider"] == {
        "akshare_direct": {"calls": 4, "successes": 0},
        "mock": {"calls": 6, "successes": 6},
    }
    assert m["latency_p50_s"] == 12.0
    assert m["cost_avg_usd"] == round(0.005 / 3, 6)
    assert m["cost_max_usd"] == 0.003
    assert m["review_interception_rate"] == round(1 / 10, 4)
    assert m["manual_sample"] == ["E01", "E02", "E14"]
    assert m["data_modes"] == {"mock": 3}


def test_render_report_labels_mode_and_known_issues():
    results = [
        {**_obs(id="E01"), "verdict": "pass", "reason": "ok"},
        {**_obs(id="E14", category="tool_timeout_simulated"),
         "verdict": "not_simulated", "reason": "no hook"},
    ]
    m = aggregate(results)
    text = render_report(
        m, results, run_at="2026-11-22T09:00:00+00:00",
        llm_mode="mock", llm_model=None, pricing_basis="test basis",
    )
    assert "never mixed" in text
    assert "mock" in text
    assert "E14" in text  # known issues list the un-simulated case
    assert "Manual re-check" in text
    assert "not simulated" in text


# --- Simulation hooks, end to end through the real graph --------


def test_run_case_tool_timeout_hook():
    """E14 through the real graph: the financial tool times out,
    the timeout is recorded, financial fails, market completes,
    and a report is still produced."""
    case = next(c for c in load_cases() if c["id"] == "E14")
    record = run_case(case)
    assert record["verdict"] == "pass", record["reason"]
    assert record["timeout_recorded"] is True
    assert record["statuses"]["financial"] in ("failed", "unavailable")
    assert record["statuses"]["market"] == "success"
    assert record["report_present"] is True


def test_run_case_provider_fallback_hook():
    """E16 through the real graph: Provider A fails every call,
    the chain falls back to Mock, and the fallback is recorded."""
    case = next(c for c in load_cases() if c["id"] == "E16")
    record = run_case(case)
    assert record["verdict"] == "pass", record["reason"]
    assert record["provider_a_failed_over"] is True
    assert record["data_mode"] == "mock"
    assert record["report_present"] is True
