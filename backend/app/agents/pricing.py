"""LLM price table + per-task cost (PRD V1.1 Day 7).

Per-task cost is computed from *measured* token usage, never
estimated: every LLM call returns its prompt / completion counts
(``app.agents.llm.draft_prose_with_usage``), the graph accumulates
them in ``usage_records``, and this module turns them into dollars.

Rates (USD per 1M tokens, read 2026-11-22):

- DeepSeek, official "Models & Pricing" page
  (https://api-docs.deepseek.com/quick_start/pricing/):
  ``deepseek-flash`` (V4.1-Flash-1017) off-peak $0.15 in / $0.60
  out, peak $0.30 / $1.20; ``deepseek-v4-pro`` (V4-Pro-0813)
  off-peak $0.66 / $1.98, peak $1.32 / $3.96. Peak is Monday to
  Friday 01:00-04:00 and 06:00-10:00 UTC; weekends and Chinese
  public holidays are off-peak. Which tier applies is decided
  from the call time (UTC), so a Sunday Eval run bills off-peak.
- Qwen, Alibaba Cloud Model Studio price list (Singapore region),
  re-read 2026-11-20 by the pricing trackers: ``qwen3.7-plus``
  $0.40 in / $1.60 out (up to 256K input tokens), ``qwen-flash``
  $0.05 / $0.40, ``qwen-plus`` $0.40 / $1.20. Qwen has no
  peak / off-peak split; the tiered rates above 256K input are
  not modelled -- our prompts are far below that.

Two honest limitations, stated here so no one mistakes the
number for a bill:

- Cache-hit input is billed cheaper by both providers, but the
  usage object returned by the OpenAI-compatible APIs does not
  split cached vs uncached prompt tokens, so cost is computed
  at cache-miss rates. It is a conservative upper bound, not
  the exact invoice.
- When a call downgrades to the fallback model, the summed
  tokens are priced at the model that produced the accepted
  draft (``usage["model"]``). A failed primary attempt normally
  consumes no tokens; if it did, those tokens are priced at
  the fallback rate too. The error is bounded by one failed
  attempt and is noted in the pricing basis, not hidden.

An unknown model never gets an invented price: ``cost_usd``
returns ``None`` and the model is listed under
``unpriced_models`` in the summary, so the Eval report shows
"cost unknown" instead of a made-up number. Re-check the
rates before quoting cost externally -- both providers have
changed them twice since July 2026.
"""

from __future__ import annotations

from datetime import datetime, timezone

# USD per 1M tokens. "peak_*" only for providers with a peak /
# off-peak split (DeepSeek); the rest bill one flat rate.
_PRICES = {
    "deepseek-flash": {
        "input_per_mtok": 0.15,
        "output_per_mtok": 0.60,
        "peak_input_per_mtok": 0.30,
        "peak_output_per_mtok": 1.20,
        "peak": "deepseek",
        "source": "DeepSeek API Docs, Models & Pricing",
    },
    "deepseek-v4-pro": {
        "input_per_mtok": 0.66,
        "output_per_mtok": 1.98,
        "peak_input_per_mtok": 1.32,
        "peak_output_per_mtok": 3.96,
        "peak": "deepseek",
        "source": "DeepSeek API Docs, Models & Pricing",
    },
    "qwen3.7-plus": {
        "input_per_mtok": 0.40,
        "output_per_mtok": 1.60,
        "source": "Alibaba Cloud Model Studio price list (Singapore), <=256K input",
    },
    "qwen-flash": {
        "input_per_mtok": 0.05,
        "output_per_mtok": 0.40,
        "source": "Alibaba Cloud Model Studio price list (Singapore), <=256K input",
    },
    "qwen-plus": {
        "input_per_mtok": 0.40,
        "output_per_mtok": 1.20,
        "source": "Alibaba Cloud Model Studio price list (Singapore), <=256K input",
    },
}

PRICES_AS_OF = "2026-11-22"


def is_deepseek_peak(at: datetime | None = None) -> bool:
    """DeepSeek peak hours: Mon-Fri 01:00-04:00 and 06:00-10:00 UTC.

    Weekends are always off-peak. Chinese public holidays are
    also off-peak per DeepSeek's docs, but they are not modelled
    here -- a holiday Eval run would overstate cost by up to 2x
    for DeepSeek calls, and the pricing basis says so.
    """
    moment = at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    if moment.weekday() >= 5:  # Saturday / Sunday
        return False
    hour = moment.hour + moment.minute / 60
    return (1.0 <= hour < 4.0) or (6.0 <= hour < 10.0)


def price_for(model: str | None, at: datetime | None = None) -> dict | None:
    """Per-1M-token rates for one model, or None if unpriced.

    Returns {"input_per_mtok", "output_per_mtok", "basis"} where
    basis names the tier and source, e.g. "deepseek-flash
    off-peak (DeepSeek API Docs, Models & Pricing, 2026-11-22)".
    """
    if not model:
        return None
    entry = _PRICES.get(model)
    if entry is None:
        return None
    if entry.get("peak") == "deepseek" and is_deepseek_peak(at):
        return {
            "input_per_mtok": entry["peak_input_per_mtok"],
            "output_per_mtok": entry["peak_output_per_mtok"],
            "basis": (
                f"{model} peak "
                f"({entry['source']}, {PRICES_AS_OF}; "
                "cache-miss input rates)"
            ),
        }
    tier = "off-peak" if entry.get("peak") == "deepseek" else "list"
    return {
        "input_per_mtok": entry["input_per_mtok"],
        "output_per_mtok": entry["output_per_mtok"],
        "basis": (
            f"{model} {tier} "
            f"({entry['source']}, {PRICES_AS_OF}; "
            "cache-miss input rates)"
        ),
    }


def cost_usd(
    model: str | None,
    prompt_tokens: int,
    completion_tokens: int,
    at: datetime | None = None,
) -> dict | None:
    """Cost of one LLM call in USD, or None if the model is unpriced.

    Returns {"model", "prompt_tokens", "completion_tokens",
    "total_tokens", "cost_usd", "pricing_basis"}. Cost is rounded
    to 6 decimals (a single call is a fraction of a cent).
    """
    price = price_for(model, at=at)
    if price is None:
        return None
    cost = (
        prompt_tokens * price["input_per_mtok"]
        + completion_tokens * price["output_per_mtok"]
    ) / 1_000_000
    return {
        "model": model,
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "total_tokens": int(prompt_tokens) + int(completion_tokens),
        "cost_usd": round(cost, 6),
        "pricing_basis": price["basis"],
    }


def usage_record(node: str, usage: dict) -> dict:
    """One per-call record for ``FinAgentState["usage_records"]``.

    ``usage`` is the dict ``draft_prose_with_usage`` returns
    (prompt / completion / total tokens, model, calls). A record
    is appended even when the draft itself was rejected -- the
    tokens were still spent. In mock mode usage is all zeros
    with model None; nodes only call this in live mode, so a
    zero-token record here means the call never happened.
    """
    return {
        "node": node,
        "model": usage.get("model"),
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
        "calls": int(usage.get("calls") or 0),
    }


def summarize_usage(records: list[dict] | None, at: datetime | None = None) -> dict:
    """Sum per-call usage records into one per-task cost summary.

    Each record is {"node", "model", "prompt_tokens",
    "completion_tokens", "total_tokens", "calls"} as the graph
    nodes append them. Returns {"prompt_tokens",
    "completion_tokens", "total_tokens", "calls", "models",
    "cost_usd", "pricing_basis", "unpriced_models"}.

    - "models" maps model name to its summed tokens (None model
      with tokens goes under "unknown").
    - "cost_usd" is None when any record with tokens has no price
      on file; the priced part is still in "models", so the
      Eval report can say which spend is known and which is not.
    - With no records, cost is 0.0: no LLM call, no spend.
    """
    records = list(records or [])
    prompt = sum(int(r.get("prompt_tokens") or 0) for r in records)
    completion = sum(int(r.get("completion_tokens") or 0) for r in records)
    calls = sum(int(r.get("calls") or 0) for r in records)
    models: dict[str, dict] = {}
    for record in records:
        name = str(record.get("model") or "unknown")
        entry = models.setdefault(
            name, {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        )
        entry["prompt_tokens"] += int(record.get("prompt_tokens") or 0)
        entry["completion_tokens"] += int(record.get("completion_tokens") or 0)
        entry["total_tokens"] += int(record.get("total_tokens") or 0)
    unpriced: list[str] = []
    bases: list[str] = []
    total_cost = 0.0
    for name, tokens in models.items():
        if tokens["total_tokens"] == 0:
            continue
        priced = cost_usd(
            None if name == "unknown" else name,
            tokens["prompt_tokens"],
            tokens["completion_tokens"],
            at=at,
        )
        if priced is None:
            unpriced.append(name)
            continue
        total_cost += priced["cost_usd"]
        if priced["pricing_basis"] not in bases:
            bases.append(priced["pricing_basis"])
    if not records:
        bases.append(f"no LLM calls (price table as of {PRICES_AS_OF})")
    elif not bases:
        # Calls were attempted but consumed no tokens -- every
        # attempt failed before a response (transport / 5xx /
        # timeout), so there is nothing to price. Say so: a bare
        # $0.00 with an empty basis would look like mock mode.
        bases.append(
            f"{calls} LLM call(s) attempted, 0 tokens consumed "
            f"(no response received; price table as of {PRICES_AS_OF})"
        )
    if unpriced:
        bases.append(
            "cost unknown for model(s): " + ", ".join(sorted(unpriced))
        )
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "calls": calls,
        "models": models,
        "cost_usd": None if unpriced else round(total_cost, 6),
        "pricing_basis": "; ".join(bases),
        "unpriced_models": sorted(unpriced),
    }
