"""Deterministic Reviewer (PRD V1.1 section 9.1, Day 6).

The first line of defence is code, not the LLM. This module
checks, without any LLM call, whether every number in an agent's
prose can be traced to a number in the structured evidence data:

1. Extract every number (with an adjacent unit) from the agents'
   ``summary`` / ``observations`` text.
2. Look the value up in the structured ``data`` of the agent
   results, allowing 0.5% relative rounding error (PRD 9.1) and
   the percentage / ratio equivalence (``1.23%`` grounds against
   ``0.0123``) and Chinese large units (``100 亿元`` grounds
   against ``10_000_000_000``).
3. A number with no source is listed in ``ungrounded`` and in
   ``downgraded_claims``: the Report Agent must delete it from
   the report or downgrade it to "未验证". The Reviewer never
   rewrites agent results in place -- evidence stays immutable,
   and the downgrade list is the contract the Report Agent reads.
4. Grade each evidence entry (PRD 9.3) and check market-data
   freshness (older than 2 trading days, counted in weekdays).

Deliberately NOT checked here, to avoid false positives:

- Stock codes (``600519`` / ``600519.SH``) and dates
  (``2026-11-20``, ``2025Q3``): identifiers, not claims.
- Numbers inside structured ``data`` itself: the Report Agent
  only assembles numbers from ``data``, so a number that *is*
  the evidence needs no grounding; only prose claims do.

LLM review is the second line (PRD 9.1: logic consistency,
missing risks, over-confident wording) and is NOT in this
module: ``review_result["llm_review"]`` is ``None`` until the
Day 6 LLM-review step fills it. ``passed`` therefore means
"deterministic checks passed", not "fully reviewed".

Pure standard library: no app imports, so this module can be
unit-tested without the FastAPI / LangGraph environment.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

# PRD 9.1: relative rounding tolerance for a grounded number.
REL_TOLERANCE = 0.005

# PRD 9.1: market data older than this many trading days is stale.
MARKET_STALE_TRADING_DAYS = 2

# Chinese large units, in yuan. "100 亿元" == 10_000_000_000.
_UNIT_MULTIPLIERS = {
    "亿元": 100_000_000,
    "万元": 10_000,
    "万亿": 1_000_000_000_000,
    "亿": 100_000_000,
    "万": 10_000,
    "元": 1,
}

# A 6-digit A-share code, optionally with .SH / .SZ / .BJ.
_STOCK_CODE = re.compile(r"\b\d{6}(?:\.(?:SH|SZ|BJ))?\b")
# Dates and period labels: 2026-11-20, 2026/11/20, 2026年11月20日, 2025Q3.
_DATE = re.compile(
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日|\d{4}Q[1-4]"
)
# A number with an optional adjacent unit: 1,234.56, -1.23%, 100 亿元.
_NUMBER = re.compile(
    r"-?\d[\d,]*(\.\d+)?\s*(%|％|亿元|万元|万亿|亿|万|元|倍)?"
)


def _parse_iso(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _trading_days_between(start: datetime, end: datetime) -> int:
    """Weekdays strictly after ``start`` up to ``end`` (Mon-Fri).

    A trading-calendar approximation: weekends are excluded,
    exchange holidays are not. Good enough for the staleness
    warning; a real trading calendar is a Day 7 Eval refinement.
    """
    if end <= start:
        return 0
    days = 0
    day = start.date()
    end_date = end.date()
    while day < end_date:
        day += timedelta(days=1)
        if day.weekday() < 5:
            days += 1
    return days


def extract_numbers(text: str) -> list[dict]:
    """Numbers in ``text`` that are claims, with their unit.

    Returns ``[{"value": float, "raw": str, "unit": str | None}]``
    in order of appearance. Stock codes and dates are skipped,
    and a number already inside a date / code span is skipped.
    """
    if not text:
        return []
    skip_spans = [
        (m.start(), m.end())
        for m in list(_STOCK_CODE.finditer(text)) + list(_DATE.finditer(text))
    ]

    def _in_skip(start: int, end: int) -> bool:
        # Overlap, not containment: the number regex can match a
        # leading "-" (e.g. the "-20" in 2026-11-20) or a trailing
        # space, so its span may spill just past the date / code.
        return any(s < end and start < e for s, e in skip_spans)

    found: list[dict] = []
    for match in _NUMBER.finditer(text):
        start, end = match.span()
        if _in_skip(start, end):
            continue
        raw = match.group(0).strip()
        number_part = re.match(r"-?[\d,]+(\.\d+)?", raw)
        if not number_part:
            continue
        try:
            value = float(number_part.group(0).replace(",", ""))
        except ValueError:
            continue
        unit = match.group(2) or None
        if unit in _UNIT_MULTIPLIERS:
            value *= _UNIT_MULTIPLIERS[unit]
        found.append({"value": value, "raw": raw, "unit": unit})
    return found


def collect_evidence_numbers(data: object) -> list[float]:
    """Every numeric value inside structured evidence ``data``.

    Walks dicts / lists recursively; numeric strings (``"100.0"``)
    count, booleans do not. ``None`` (e.g. Mock ``price=None``)
    contributes nothing -- a missing price grounds nothing.
    """
    numbers: list[float] = []
    if isinstance(data, bool):
        return numbers
    if isinstance(data, (int, float)):
        numbers.append(float(data))
    elif isinstance(data, str):
        stripped = data.strip().replace(",", "")
        try:
            numbers.append(float(stripped))
        except ValueError:
            pass
    elif isinstance(data, dict):
        for value in data.values():
            numbers.extend(collect_evidence_numbers(value))
    elif isinstance(data, (list, tuple)):
        for value in data:
            numbers.extend(collect_evidence_numbers(value))
    return numbers


def is_grounded(value: float, evidence_numbers: list[float]) -> bool:
    """True when ``value`` matches an evidence number (PRD 9.1).

    Direct match within 0.5% relative error, or the percentage /
    ratio equivalence: a ``1.23%`` claim grounds against an
    evidence ratio of ``0.0123``, and vice versa.
    """
    for evidence in evidence_numbers:
        if evidence == 0:
            if value == 0:
                return True
            continue
        if abs(value - evidence) <= REL_TOLERANCE * abs(evidence):
            return True
        # Percentage <-> ratio: 1.23 (% in prose) == 0.0123 (ratio).
        for candidate in (value / 100.0, value * 100.0):
            if abs(candidate - evidence) <= REL_TOLERANCE * abs(evidence):
                return True
    return False


def grade_evidence(entry: dict) -> str:
    """Data-quality grade for one evidence entry (PRD 9.3).

    - ``D``: no source, or neither a data timestamp nor a
      retrieval time -- nothing can be traced.
    - ``C``: simulated data (``mock`` source / mode), or one of
      the two timestamps missing -- usable only as "未验证".
    - ``B``: a named, non-mock source with both timestamps.
    - ``A`` is never assigned by this deterministic check: A
      means an authoritative disclosure, which needs a source
      allowlist the project has not defined yet. Capping at B
      keeps the grade honest instead of inventing authority.
    """
    source = str(entry.get("source") or "")
    data_timestamp = entry.get("data_timestamp")
    retrieved_at = entry.get("retrieved_at")
    data_mode = str(entry.get("data_mode") or "")
    if not source or (not data_timestamp and not retrieved_at):
        return "D"
    if data_mode == "mock" or source == "mock" or not data_timestamp:
        return "C"
    return "B"


def _check_freshness(
    entry: dict, *, now: datetime, agent: str
) -> list[str]:
    """Staleness warnings for one evidence entry (PRD 9.1.5)."""
    warnings: list[str] = []
    data_timestamp = _parse_iso(entry.get("data_timestamp"))
    if data_timestamp is None:
        return warnings
    if agent == "market":
        stale_after = _trading_days_between(data_timestamp, now)
        if stale_after > MARKET_STALE_TRADING_DAYS:
            warnings.append(
                f"market data stale: data_timestamp "
                f"{entry.get('data_timestamp')} is {stale_after} "
                f"trading days old (> {MARKET_STALE_TRADING_DAYS})"
            )
    elif now - data_timestamp > timedelta(days=365):
        warnings.append(
            f"{agent} data is over a year old "
            f"(data_timestamp {entry.get('data_timestamp')})"
        )
    return warnings


def _agent_texts(result: dict) -> list[str]:
    texts = [str(result.get("summary") or "")]
    for observation in result.get("observations") or []:
        texts.append(str(observation))
    return [t for t in texts if t]


def review_agent_results(
    results: dict[str, dict | None],
    *,
    now: datetime | None = None,
) -> dict:
    """Deterministic review of the three agent results.

    ``results`` maps ``market`` / ``financial`` / ``news`` to
    their structured result dicts (``AgentResult`` shape:
    ``summary``, ``observations``, ``data``, ``evidence``,
    ``status``). Returns the ``review_result`` dict the graph
    stores in state: grounded / ungrounded numbers, evidence
    grades, freshness warnings, the downgrade list for the
    Report Agent, and ``passed``.
    """
    now = now or datetime.now(timezone.utc)
    evidence_numbers: list[float] = []
    evidence_entries: list[dict] = []
    for result in results.values():
        if not isinstance(result, dict):
            continue
        evidence_numbers.extend(collect_evidence_numbers(result.get("data")))
        # Wiring note (Day 6): the graph stores the Analysis
        # model dumps, not the AgentResult envelope, so
        # ``market_result`` has no ``data`` key -- its price
        # lives at the top level. Collect numbers from the
        # result's own non-prose fields too, or a market claim
        # such as "价格 100 元" could never ground against a
        # top-level ``price: 100.0``. Prose fields (summary /
        # observations / warnings / error) are excluded: they are
        # the claims being checked, not the evidence.
        for key, value in result.items():
            if key in ("summary", "observations", "warnings", "error", "data"):
                continue
            evidence_numbers.extend(collect_evidence_numbers(value))
        for entry in result.get("evidence") or []:
            if isinstance(entry, dict):
                evidence_entries.append(entry)
        # MarketAnalysis-style results also carry their own
        # timestamps at the top level; treat them as evidence.
        if result.get("source"):
            evidence_entries.append(
                {
                    "source": result.get("source"),
                    "data_timestamp": result.get("data_timestamp"),
                    "retrieved_at": result.get("retrieved_at"),
                    "data_mode": result.get("data_mode"),
                    "reference": result.get("agent") or "agent_result",
                }
            )

    checked: list[dict] = []
    ungrounded: list[dict] = []
    downgraded_claims: list[str] = []
    warnings: list[str] = []
    for agent, result in results.items():
        if not isinstance(result, dict):
            continue
        if result.get("status") == "unavailable":
            warnings.append(
                f"{agent} unavailable -- its section must say so, "
                "not be filled in."
            )
            continue
        for text in _agent_texts(result):
            for number in extract_numbers(text):
                verdict = {
                    "agent": agent,
                    "value": number["value"],
                    "raw": number["raw"],
                    "text": text,
                    "grounded": is_grounded(
                        number["value"], evidence_numbers
                    ),
                }
                checked.append(verdict)
                if not verdict["grounded"]:
                    ungrounded.append(verdict)
                    downgraded_claims.append(text)
                    warnings.append(
                        f"ungrounded number {number['raw']} in "
                        f"{agent} claim: {text!r} -- downgrade to "
                        "'未验证' or remove from the report"
                    )

    grades = [grade_evidence(e) for e in evidence_entries]
    # Freshness is checked per agent result, using its own
    # timestamps, so a stale market quote is caught even when the
    # evidence list carries no data_timestamp.
    for agent, result in results.items():
        if isinstance(result, dict) and result.get("data_timestamp"):
            warnings.extend(
                _check_freshness(
                    {
                        "data_timestamp": result.get("data_timestamp"),
                        "source": result.get("source"),
                    },
                    now=now,
                    agent=agent,
                )
            )

    quality_grade = "B"
    if "D" in grades:
        quality_grade = "D"
    elif "C" in grades or not grades:
        quality_grade = "C"
    if not grades:
        warnings.append("no evidence entries to grade -- report has no traceable source")

    # A success result backed only by D-grade evidence cannot
    # support a deterministic conclusion (PRD 9.3).
    d_backed = any(
        isinstance(r, dict)
        and r.get("status") == "success"
        and grade_evidence(
            {
                "source": r.get("source"),
                "data_timestamp": r.get("data_timestamp"),
                "retrieved_at": r.get("retrieved_at"),
                "data_mode": r.get("data_mode"),
            }
        )
        == "D"
        for r in results.values()
    )
    passed = not ungrounded and not d_backed
    return {
        "checked_numbers": len(checked),
        "grounded": len(checked) - len(ungrounded),
        "ungrounded": ungrounded,
        "downgraded_claims": sorted(set(downgraded_claims)),
        "evidence_grades": grades,
        "quality_grade": quality_grade,
        "warnings": warnings,
        "llm_review": None,
        "passed": passed,
    }


def reviewer_node(state, *, now: datetime | None = None) -> dict:
    """LangGraph node: deterministic review after Merge (Day 6).

    Reads ``market_result`` / ``financial_result`` /
    ``news_result`` from state and writes ``review_result``.
    Never mutates the agent results; the Report Agent reads
    ``review_result["downgraded_claims"]`` and drops or
    downgrades those claims. LLM review (second line, PRD 9.1)
    fills ``llm_review`` in a later Day 6 step.
    """
    results = {
        "market": state.get("market_result"),
        "financial": state.get("financial_result"),
        "news": state.get("news_result"),
        # Day 12: cited excerpts are prose claims too -- their
        # numbers must ground against data.cited_numbers.
        "rag": state.get("rag_result"),
    }
    review = review_agent_results(results, now=now)
    return {"review_result": review, "warnings": list(review["warnings"])}
