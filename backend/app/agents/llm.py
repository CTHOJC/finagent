"""LLM access (PRD V1.1 section 8.4).

Two modes, decided only by configuration -- never by a flag in
code that could silently pretend a real call happened:

- ``live``: a real key is configured (``LLM_API_KEY`` set and not
  the ``CHANGE_ME`` placeholder). Qwen and DeepSeek are both
  OpenAI-compatible, so one client covers both providers.
- ``mock``: no key yet (the Day 4 state). No LLM call is made;
  agents fall back to deterministic summaries built from fetched
  data. The graph, Supervisor and Market Agent all run in this
  mode, which is exactly how Day 4 is verified before the key
  arrives.

LLM-drafted prose is accepted only when it contains no digits
(PRD 9.1: every number must trace to evidence). A draft with a
digit is discarded and the deterministic summary is used instead,
so an LLM can never smuggle an invented price into a report.
Structured output is parsed into a Pydantic model with one
retry on parse failure; a second failure marks the node failed.
"""

from __future__ import annotations

import json
import os
import re

from app.core.config import Settings

_DIGITS = re.compile(r"\d")

# OpenAI-compatible chat endpoints.
_PROVIDER_BASE_URLS = {
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "deepseek": "https://api.deepseek.com/v1",
}

_MISSING = {"", "CHANGE_ME"}


def llm_mode(settings: Settings) -> str:
    """``live`` only when provider + model + key are all real."""
    if (
        settings.llm_provider in _PROVIDER_BASE_URLS
        and settings.llm_model not in _MISSING
        and settings.llm_api_key not in _MISSING
    ):
        return "live"
    return "mock"


def _sanitize_no_proxy_for_httpx() -> None:
    """httpx raises InvalidURL on bracketed IPv6 entries in no_proxy
    (e.g. [::1]) -- the Day 2 crash that first surfaced in the MCP
    provider. Drop those entries in place; their unbracketed forms
    (::1, fd8b:...) stay in the list, so the bypass set is
    unchanged. trust_env stays True so the egress proxy URL and
    its custom CA (SSL_CERT_FILE) are still honoured: direct
    egress does not work here, and trust_env=False fails TLS
    verification against the proxy (verified 2026-11-20 night)."""
    for key in ("no_proxy", "NO_PROXY"):
        value = os.environ.get(key)
        if not value or "[" not in value:
            continue
        os.environ[key] = ",".join(
            part for part in value.split(",") if "[" not in part
        )


def get_llm_client(settings: Settings):
    """OpenAI-compatible client, or ``None`` in mock mode.

    Returns ``None`` -- never raises -- when no real key is
    configured, so callers can branch on ``client is None``.
    """
    if llm_mode(settings) != "live":
        return None
    from openai import OpenAI

    _sanitize_no_proxy_for_httpx()
    return OpenAI(
        api_key=settings.llm_api_key,
        base_url=_PROVIDER_BASE_URLS[settings.llm_provider],
        timeout=30,
    )


def _usage_from_response(resp) -> dict:
    """Token usage from one OpenAI-compatible response.

    Returns ints (0 when the provider reports nothing) so callers
    can sum usage across attempts without None checks. A missing
    ``usage`` object -- some proxies strip it -- is 0/0/0, never
    an invented figure: Day 7 cost is computed from these counts,
    so a silent None would understate it."""
    usage = getattr(resp, "usage", None)
    if usage is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    prompt = getattr(usage, "prompt_tokens", 0) or 0
    completion = getattr(usage, "completion_tokens", 0) or 0
    total = getattr(usage, "total_tokens", 0) or (prompt + completion)
    return {
        "prompt_tokens": int(prompt),
        "completion_tokens": int(completion),
        "total_tokens": int(total),
    }


def _add_usage(left: dict, right: dict) -> dict:
    return {
        "prompt_tokens": left["prompt_tokens"] + right["prompt_tokens"],
        "completion_tokens": left["completion_tokens"] + right["completion_tokens"],
        "total_tokens": left["total_tokens"] + right["total_tokens"],
    }


_EMPTY_USAGE = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _draft_once(
    client,
    *,
    model: str,
    system_prompt: str,
    user_payload: str,
) -> tuple[list[str] | None, str | None, dict]:
    """One LLM call. Returns (observations, failure, usage) where failure
    is None on success, ``"call"`` on a transport / 5xx / timeout
    error, ``"parse"`` on unparseable or wrong-shaped JSON, and
    ``"digit"`` when a draft contains a digit (content rejection,
    not a model failure -- a fallback model must not be tried for
    it, it would draft the same kind of prose). ``usage`` is the
    token count for this one call (0/0/0 when the call never
    returned a response); callers sum it across attempts so a
    retried or downgraded draft is still fully billed."""
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
    except Exception:
        return None, "call", dict(_EMPTY_USAGE)
    usage = _usage_from_response(resp)
    try:
        parsed = json.loads(resp.choices[0].message.content or "{}")
    except Exception:
        return None, "parse", usage
    observations = parsed.get("observations")
    if not isinstance(observations, list) or not all(
        isinstance(o, str) for o in observations
    ):
        return None, "parse", usage
    if any(_DIGITS.search(o) for o in observations):
        return None, "digit", usage
    return observations, None, usage


def _draft_with_parse_retry(
    client,
    *,
    model: str,
    system_prompt: str,
    user_payload: str,
) -> tuple[list[str] | None, str | None, dict, int]:
    """Up to two attempts; only a parse failure is retried (PRD
    8.4: one retry on JSON parse failure). A call or digit failure
    returns immediately. Usage is summed across attempts, so the
    retried call is billed too. Returns (observations, failure,
    usage, attempts)."""
    failure: str | None = None
    usage = dict(_EMPTY_USAGE)
    attempts = 0
    for _attempt in range(2):
        attempts += 1
        observations, failure, attempt_usage = _draft_once(
            client,
            model=model,
            system_prompt=system_prompt,
            user_payload=user_payload,
        )
        usage = _add_usage(usage, attempt_usage)
        if observations is not None:
            return observations, None, usage, attempts
        if failure != "parse":
            return None, failure, usage, attempts
    return None, failure, usage, attempts


def draft_observations_with_fallback(
    client,
    *,
    settings: Settings,
    system_prompt: str,
    user_payload: str,
) -> tuple[list[str] | None, str | None, bool]:
    """Draft prose observations with the primary model, falling
    back once to ``llm_fallback_model`` on a call failure only
    (PRD 8.4: timeout / 5xx -> downgrade once, and record it).

    Returns (observations, model_used, downgraded). ``model_used``
    is None when nothing was drafted. A digit rejection or parse
    failure never triggers the fallback: the fallback model would
    face the same content / format problem, and spending a call on
    it would only burn budget. Callers record ``downgraded`` in
    the agent warnings so the downgrade is visible, never silent.

    Token usage for this call is available from
    ``draft_observations_with_fallback_and_usage`` (same behaviour,
    plus a usage dict); this wrapper keeps the original 3-tuple
    contract so existing callers and tests are untouched.
    """
    observations, model_used, downgraded, _usage = (
        draft_observations_with_fallback_and_usage(
            client,
            settings=settings,
            system_prompt=system_prompt,
            user_payload=user_payload,
        )
    )
    return observations, model_used, downgraded


def draft_observations_with_fallback_and_usage(
    client,
    *,
    settings: Settings,
    system_prompt: str,
    user_payload: str,
) -> tuple[list[str] | None, str | None, bool, dict]:
    """Same as ``draft_observations_with_fallback`` plus token
    usage: returns (observations, model_used, downgraded, usage),
    where usage is {"prompt_tokens", "completion_tokens",
    "total_tokens", "model", "calls"} summed over every attempt
    (primary + parse retry + fallback), so Day 7 cost is the full
    spend, not just the winning call's tokens."""
    if client is None:
        return None, None, False, {
            **_EMPTY_USAGE,
            "model": None,
            "calls": 0,
        }
    usage = dict(_EMPTY_USAGE)
    calls = 0
    # Which model the spent tokens belong to. A rejected draft
    # (digit / parse failure) still spent tokens, and the cost
    # must be priced against the model that was actually called:
    # returning model=None here used to bucket those tokens under
    # "unknown", which made summarize_usage report the whole
    # task's cost as unknown (found by the live Eval smoke run,
    # 2026-12-11). At most one model can have spent tokens: the
    # fallback only runs after a primary *call* failure, and a
    # failed call returns zero usage.
    spent_model: str | None = None
    observations, failure, attempt_usage, attempts = _draft_with_parse_retry(
        client,
        model=settings.llm_model,
        system_prompt=system_prompt,
        user_payload=user_payload,
    )
    usage = _add_usage(usage, attempt_usage)
    calls += attempts
    if attempt_usage.get("total_tokens"):
        spent_model = settings.llm_model
    if observations is not None:
        return observations, settings.llm_model, False, {
            **usage,
            "model": settings.llm_model,
            "calls": calls,
        }
    fallback = settings.llm_fallback_model
    if (
        failure == "call"
        and fallback not in _MISSING
        and fallback != settings.llm_model
    ):
        observations, _failure, attempt_usage, attempts = _draft_with_parse_retry(
            client,
            model=fallback,
            system_prompt=system_prompt,
            user_payload=user_payload,
        )
        usage = _add_usage(usage, attempt_usage)
        calls += attempts
        if attempt_usage.get("total_tokens"):
            spent_model = fallback
        if observations is not None:
            return observations, fallback, True, {
                **usage,
                "model": fallback,
                "calls": calls,
            }
    return None, None, False, {
        **usage,
        "model": spent_model,
        "calls": calls,
    }


def draft_prose(
    settings: Settings,
    *,
    prompt_name: str,
    user_payload: str,
) -> tuple[list[str] | None, bool]:
    """Digit-free LLM prose for one agent, with model fallback.

    Returns (observations, downgraded). In mock mode (no key)
    returns (None, False) without any LLM call. Loading the
    versioned prompt here keeps the prompt version in the run.
    Callers keep their deterministic summary when this returns
    None, and record ``downgraded`` in their warnings.

    Token usage is available from ``draft_prose_with_usage``
    (same behaviour, plus a usage dict); this wrapper keeps the
    original 2-tuple contract so existing agents are untouched.
    """
    observations, downgraded, _usage = draft_prose_with_usage(
        settings, prompt_name=prompt_name, user_payload=user_payload
    )
    return observations, downgraded


def draft_prose_with_usage(
    settings: Settings,
    *,
    prompt_name: str,
    user_payload: str,
) -> tuple[list[str] | None, bool, dict]:
    """Same as ``draft_prose`` plus token usage: returns
    (observations, downgraded, usage), where usage is
    {"prompt_tokens", "completion_tokens", "total_tokens",
    "model", "calls"} summed over every attempt. In mock mode
    (no key) returns (None, False, zero usage) without any LLM
    call. Day 7 wiring: agents call this, add the usage to
    state, and the worker persists the per-task total."""
    from app.agents.prompts import load_prompt

    if llm_mode(settings) != "live":
        return None, False, {**_EMPTY_USAGE, "model": None, "calls": 0}
    observations, _model_used, downgraded, usage = (
        draft_observations_with_fallback_and_usage(
            get_llm_client(settings),
            settings=settings,
            system_prompt=load_prompt(prompt_name),
            user_payload=user_payload,
        )
    )
    return observations, downgraded, usage


def draft_observations(
    client,
    *,
    model: str,
    system_prompt: str,
    user_payload: str,
) -> list[str] | None:
    """Ask the LLM for digit-free prose observations.

    Returns ``None`` when the call fails, the JSON does not parse
    after one retry, or any observation contains a digit -- the
    caller then uses its deterministic summary. Temperature 0.2
    (PRD 8.4: analysis output must not be creative).
    """
    if client is None:
        return None
    observations, _failure, _usage, _attempts = _draft_with_parse_retry(
        client,
        model=model,
        system_prompt=system_prompt,
        user_payload=user_payload,
    )
    return observations
