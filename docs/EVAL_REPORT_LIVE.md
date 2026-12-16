# FinAgent Eval Report (PRD V1.1 §10)

- Run at (UTC): 2026-12-14T15:56:12.207059+00:00
- LLM mode: live (model: deepseek-flash)
- Data modes in this run: {'mock': 18, 'unknown': 2} (real and Mock results are reported separately and never mixed)
- Pricing basis: deepseek-flash off-peak (DeepSeek API Docs, Models & Pricing, 2026-11-22; cache-miss input rates)

## Verdicts

- Cases: 20 total — 20 pass, 0 fail, 0 not simulated
- Pass rate (decided cases only): 1.0

## Metrics (PRD 10.2)

| Metric | Value | Notes |
|---|---|---|
| Tool success rate | 0.2603 (38/146) | Every Gateway provider attempt is one call; a fallback counts as one failed attempt plus one success. |
| Tool success by provider | akshare_direct: 0/60, ashare_mcp: 0/6, gateway: 0/2, mock: 38/78 | Explains the headline rate: Provider B is still a stub (fails every call) and Mock has no financial/news fixtures, so only the Mock quote and Mock search succeed. |
| Task latency P50 | 16.725 s (n=20) | Wall time per case, graph invoke start to end. Per-node / LLM time split is not instrumented in graph state, so no LLM share is claimed. |
| Task latency P95 | 21.1675 s (n=20) | Same basis as P50. |
| Per-task cost (avg) | $0.001923 (n=20) | Measured token usage × price table; cache-miss rates, so a conservative upper bound. |
| Per-task cost (max) | $0.002736 | Same basis. Cases with unknown cost: 0. |
| Reviewer interception rate | None (0/0) | Downgraded claims / numbers checked by the deterministic Reviewer. |
| Total tokens | 82405 | Across all cases. |

## Manual re-check (PRD 10.2: 5 cases)

The Reviewer numbers above are machine-checked. These 0 cases are the sample for a human re-check (still to do — tick each one off by hand):

- (no case had numbers checked, so no sample)

## Per-case results

| Case | Symbol | Category | Mode | Time (s) | Cost ($) | Checked | Downgraded | Verdict | Reason |
|---|---|---|---|---|---|---|---|---|---|
| E01 | 600519.SH | large_cap | mock | 15.24 | 0.001365 | 0 | 0 | pass | report + deterministic review present |
| E02 | 601318.SH | large_cap | mock | 16.49 | 0.002148 | 0 | 0 | pass | report + deterministic review present |
| E03 | 600036.SH | large_cap | mock | 16.73 | 0.001894 | 0 | 0 | pass | report + deterministic review present |
| E04 | 000001.SZ | large_cap | mock | 13.79 | 0.001893 | 0 | 0 | pass | report + deterministic review present |
| E05 | 000858.SZ | large_cap | mock | 18.95 | 0.002736 | 0 | 0 | pass | report + deterministic review present |
| E06 | 002415.SZ | mid_small_cap | mock | 21.69 | 0.002125 | 0 | 0 | pass | report + deterministic review present |
| E07 | 002230.SZ | mid_small_cap | mock | 15.09 | 0.002107 | 0 | 0 | pass | report + deterministic review present |
| E08 | 300059.SZ | mid_small_cap | mock | 13.48 | 0.001455 | 0 | 0 | pass | report + deterministic review present |
| E09 | 600519.SH | missing_financial | mock | 16.1 | 0.001711 | 0 | 0 | pass | report present, financial labelled unavailable |
| E10 | 601318.SH | missing_financial | mock | 18.51 | 0.002645 | 0 | 0 | pass | report present, financial labelled unavailable |
| E11 | 000858.SZ | missing_financial | mock | 18.35 | 0.002027 | 0 | 0 | pass | report present, financial labelled unavailable |
| E12 | 600036.SH | missing_news | mock | 18.31 | 0.0025 | 0 | 0 | pass | report present, news labelled unavailable |
| E13 | 000001.SZ | missing_news | mock | 14.75 | 0.002172 | 0 | 0 | pass | report present, news labelled unavailable |
| E14 | 600519.SH | tool_timeout_simulated | mock | 16.72 | 0.002253 | 0 | 0 | pass | timeout recorded for financial.get_income_statement, financial failed, market completed, report present |
| E15 | 000858.SZ | tool_timeout_simulated | mock | 16.82 | 0.001968 | 0 | 0 | pass | timeout recorded for news.get_announcements, news failed, market completed, report present |
| E16 | 601318.SH | provider_fallback_simulated | mock | 21.14 | 0.002221 | 0 | 0 | pass | Provider A failed, fallback to Mock recorded (data_mode mock), report present |
| E17 | 600036.SH | provider_fallback_simulated | mock | 16.74 | 0.001609 | 0 | 0 | pass | Provider A failed, fallback to Mock recorded (data_mode mock), report present |
| E18 | 999999.SH | invalid_code | unknown | 4.23 | 0.000519 | 0 | 0 | pass | no report generated for a non-existent stock |
| E19 | 000000.SZ | invalid_code | unknown | 5.9 | 0.000757 | 0 | 0 | pass | no report generated for a non-existent stock |
| E20 | 002731.SZ | suspended_or_delisted | mock | 16.75 | 0.00235 | 0 | 0 | pass | report states the delisting/suspension, no live price |

## Known issues (failed / un-simulated cases)

- None.

## Limitations

- Market data is Mock by design (no Provider A URL configured), so no live quote could be fetched; every price in this report is None (no invented figures).
- Tool-timeout cases (E14/E15) time out one configured tool (financial for E14, news for E15) via a runner-side provider wrapper; provider-fallback cases (E16/E17) run the A -> B -> Mock chain with a Provider A that always fails. The hooks live in the runner, not in the product Gateway, and each case still runs the real graph.
- Cost uses cache-miss rates (the usage object does not split cached vs uncached prompt tokens); treat it as an upper bound, not the invoice.
- Tool success rate is NOT directly comparable to the Day 8 figure (21.35%, 38/178): the Day 11 Gateway fix removed the redundant gateway-level audit entry that was emitted when Mock answered a failed call, so the denominator fell 178 -> 146 while successes stayed 38. Same 38 successful calls, cleaner counting -- not an improvement in tool reliability.
- LLM latency share is not instrumented; only whole-task wall time is reported.
- Each case ran on its own fresh Gateway, so no circuit-breaker state or audit entry bled from one case into the next; the per-provider table above is per-case clean.

