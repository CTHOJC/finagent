"""Day 7 prep (landed Day 6 afternoon): LLM token-usage capture.

``draft_prose_with_usage`` / ``draft_observations_with_fallback_and_usage``
return the token counts from every attempt (primary + parse retry +
fallback), so the Day 7 Eval runner can compute per-task cost from
measured usage instead of estimating it. Existing ``draft_prose`` /
``draft_observations_with_fallback`` contracts are unchanged -- these
tests pin that, plus the new usage behaviour.

No live network, no LLM key: fake clients return canned responses
with a ``usage`` object shaped like the OpenAI SDK's.
"""

import json

import pytest

from app.agents.llm import (
    draft_observations_with_fallback,
    draft_observations_with_fallback_and_usage,
    draft_prose,
    draft_prose_with_usage,
)
from app.core.config import get_settings


class _FakeUsage:
    def __init__(self, prompt_tokens, completion_tokens):
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = prompt_tokens + completion_tokens


class _FakeMessage:
    def __init__(self, content):
        self.content = content


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMessage(content)


class _FakeResponse:
    def __init__(self, content, usage=None):
        self.choices = [_FakeChoice(content)]
        self.usage = usage


def _client_with_usage(prompt_tokens=120, completion_tokens=30):
    """Fake client: one successful digit-free draft, fixed usage."""

    class _Completions:
        calls: list[str] = []

        @staticmethod
        def create(*, model, messages, temperature, response_format):
            _Completions.calls.append(model)
            return _FakeResponse(
                json.dumps({"observations": ["行情数据已取到。"]}),
                _FakeUsage(prompt_tokens, completion_tokens),
            )

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

    return _Client()


def _live_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "deepseek")
    monkeypatch.setattr(settings, "llm_model", "deepseek-flash")
    monkeypatch.setattr(settings, "llm_fallback_model", "deepseek-v4-pro")
    monkeypatch.setattr(settings, "llm_api_key", "sk-test-not-a-real-key")
    return settings


def test_draft_prose_with_usage_returns_token_counts(monkeypatch):
    settings = _live_settings(monkeypatch)
    client = _client_with_usage(prompt_tokens=120, completion_tokens=30)
    monkeypatch.setattr(
        "app.agents.llm.get_llm_client", lambda _settings: client
    )
    observations, downgraded, usage = draft_prose_with_usage(
        settings, prompt_name="market", user_payload="test"
    )
    assert observations == ["行情数据已取到。"]
    assert downgraded is False
    assert usage == {
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
        "model": "deepseek-flash",
        "calls": 1,
    }


def test_fallback_usage_sums_both_models(monkeypatch):
    settings = _live_settings(monkeypatch)

    class _FlakyCompletions:
        calls: list[str] = []

        @staticmethod
        def create(*, model, messages, temperature, response_format):
            _FlakyCompletions.calls.append(model)
            if model == "deepseek-flash":
                raise RuntimeError("boom")
            return _FakeResponse(
                json.dumps({"observations": ["行情数据已取到。"]}),
                _FakeUsage(100, 20),
            )

    class _FlakyClient:
        class chat:
            completions = _FlakyCompletions()

    client = _FlakyClient()
    observations, model_used, downgraded, usage = (
        draft_observations_with_fallback_and_usage(
            client, settings=settings,
            system_prompt="test", user_payload="test",
        )
    )
    assert observations == ["行情数据已取到。"]
    assert model_used == "deepseek-v4-pro"
    assert downgraded is True
    # Primary call failed before any response, so only the
    # fallback call's tokens count; both HTTP calls happened.
    assert usage["prompt_tokens"] == 100
    assert usage["total_tokens"] == 120
    assert usage["calls"] == 2


def test_rejected_draft_still_prices_spent_tokens(monkeypatch):
    """Regression (2026-12-11, found by the live Eval smoke run):
    a draft rejected for containing a digit still spent tokens,
    and the usage record must name the model that was actually
    called. Returning model=None used to bucket those tokens
    under "unknown", which made summarize_usage report the whole
    task's cost as unknown (cost_usd None) even though the spend
    was real and priced."""
    settings = _live_settings(monkeypatch)

    class _DigitCompletions:
        @staticmethod
        def create(*, model, messages, temperature, response_format):
            # Valid JSON, but the observation contains a digit:
            # the draft is rejected, the tokens were still spent.
            return _FakeResponse(
                json.dumps({"observations": ["茅台 2026 年营收增长。"]}),
                _FakeUsage(200, 40),
            )

    class _DigitClient:
        class chat:
            completions = _DigitCompletions()

    observations, model_used, downgraded, usage = (
        draft_observations_with_fallback_and_usage(
            _DigitClient(), settings=settings,
            system_prompt="test", user_payload="test",
        )
    )
    assert observations is None
    assert model_used is None
    assert downgraded is False
    assert usage["total_tokens"] == 240
    assert usage["model"] == "deepseek-flash"
    assert usage["calls"] == 1


def test_mock_mode_reports_zero_usage(monkeypatch):
    settings = get_settings()  # conftest forces mock mode
    observations, downgraded, usage = draft_prose_with_usage(
        settings, prompt_name="market", user_payload="test"
    )
    assert observations is None
    assert downgraded is False
    assert usage == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "model": None,
        "calls": 0,
    }


def test_existing_wrappers_keep_their_contracts(monkeypatch):
    settings = _live_settings(monkeypatch)
    client = _client_with_usage()
    monkeypatch.setattr(
        "app.agents.llm.get_llm_client", lambda _settings: client
    )
    assert draft_prose(
        settings, prompt_name="market", user_payload="test"
    ) == (["行情数据已取到。"], False)
    assert draft_observations_with_fallback(
        client, settings=settings,
        system_prompt="test", user_payload="test",
    ) == (["行情数据已取到。"], "deepseek-flash", False)
