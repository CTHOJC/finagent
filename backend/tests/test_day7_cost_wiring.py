"""Day 7 cost wiring: price table, state accumulation, worker persistence.

The Day 6 prep landed token-usage capture in ``llm.py`` only.
This file pins the rest of the wiring: measured usage flows from
the four LLM call sites (market / financial / news / llm_review)
into ``usage_records`` (an ``add`` reducer, so the parallel
fan-out cannot lose a record), ``report_node`` finalizes the
per-task totals + dollar cost, and the Worker persists them on
the ``agent_task`` row (Alembic 006).

Prices are pinned against the rates read 2026-11-22 (see
``app/agents/pricing.py`` for sources): DeepSeek off-peak /
peak, Qwen flat list. No live network, no LLM key: fake clients
return canned responses with a ``usage`` object shaped like the
OpenAI SDK's, following ``test_day7_cost.py``.
"""

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import run_single_stock
from app.agents.pricing import (
    PRICES_AS_OF,
    cost_usd,
    is_deepseek_peak,
    price_for,
    summarize_usage,
    usage_record,
)
from app.agents.state import initial_state
from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.models import AgentTask, Base
from app.worker.tasks import run_analysis

ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(bind=ENGINE, autoflush=False, autocommit=False)


def _override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _db(monkeypatch):
    Base.metadata.drop_all(ENGINE)
    Base.metadata.create_all(ENGINE)
    app.dependency_overrides[get_db] = _override_get_db
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr("app.worker.tasks.SessionLocal", TestingSessionLocal)
    yield
    app.dependency_overrides.pop(get_db, None)
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides.pop(get_db, None)


client = TestClient(app)

_MOCK_GATEWAY = Gateway(providers=[MockProvider()])
_MODULES = ["market", "financial", "news"]

# Eval day is Sunday 2026-11-22: DeepSeek bills off-peak all day.
_SUNDAY = datetime(2026, 11, 22, 2, 0, tzinfo=timezone.utc)
_WEDNESDAY_PEAK = datetime(2026, 11, 25, 2, 0, tzinfo=timezone.utc)
_WEDNESDAY_OFF_PEAK = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)


# --- Price table -------------------------------------------------------


def test_deepseek_flash_off_peak_on_sunday():
    assert is_deepseek_peak(_SUNDAY) is False
    priced = cost_usd("deepseek-flash", 1000, 500, at=_SUNDAY)
    # 1000 * 0.15 + 500 * 0.60, per 1M tokens.
    assert priced["cost_usd"] == 0.00045
    assert "off-peak" in priced["pricing_basis"]
    assert PRICES_AS_OF == "2026-11-22"


def test_deepseek_flash_peak_on_weekday_morning():
    assert is_deepseek_peak(_WEDNESDAY_PEAK) is True
    assert is_deepseek_peak(_WEDNESDAY_OFF_PEAK) is False
    assert is_deepseek_peak(datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)) is False
    priced = cost_usd("deepseek-flash", 1000, 500, at=_WEDNESDAY_PEAK)
    assert priced["cost_usd"] == 0.0009  # peak doubles both rates
    assert "peak" in priced["pricing_basis"]


def test_deepseek_v4_pro_off_peak():
    priced = cost_usd("deepseek-v4-pro", 1000, 500, at=_SUNDAY)
    # 1000 * 0.66 + 500 * 1.98, per 1M tokens.
    assert priced["cost_usd"] == 0.00165


def test_qwen_flat_list_rates():
    assert cost_usd("qwen3.7-plus", 1000, 500)["cost_usd"] == 0.0012
    assert cost_usd("qwen-flash", 1000, 500)["cost_usd"] == 0.00025
    assert cost_usd("qwen-plus", 1000, 500)["cost_usd"] == 0.001


def test_unknown_model_has_no_invented_price():
    assert cost_usd("gpt-99", 1000, 500) is None
    assert price_for("gpt-99") is None
    assert price_for(None) is None


# --- Summarizing usage records -----------------------------------------


def test_summarize_usage_adds_records_across_models():
    summary = summarize_usage(
        [
            usage_record("market", {
                "model": "deepseek-flash", "prompt_tokens": 120,
                "completion_tokens": 30, "total_tokens": 150, "calls": 1,
            }),
            usage_record("llm_review", {
                "model": "deepseek-v4-pro", "prompt_tokens": 200,
                "completion_tokens": 50, "total_tokens": 250, "calls": 1,
            }),
        ],
        at=_SUNDAY,
    )
    assert summary["prompt_tokens"] == 320
    assert summary["completion_tokens"] == 80
    assert summary["total_tokens"] == 400
    assert summary["calls"] == 2
    assert summary["models"]["deepseek-flash"]["total_tokens"] == 150
    assert summary["models"]["deepseek-v4-pro"]["total_tokens"] == 250
    # flash 120*.15+30*.60=36, pro 200*.66+50*1.98=231, per 1M.
    assert summary["cost_usd"] == 0.000267
    assert summary["unpriced_models"] == []


def test_summarize_usage_with_unpriced_model_reports_unknown_cost():
    summary = summarize_usage(
        [usage_record("market", {
            "model": "gpt-99", "prompt_tokens": 100,
            "completion_tokens": 10, "total_tokens": 110, "calls": 1,
        })],
        at=_SUNDAY,
    )
    assert summary["total_tokens"] == 110
    assert summary["cost_usd"] is None
    assert summary["unpriced_models"] == ["gpt-99"]
    assert "gpt-99" in summary["pricing_basis"]


def test_summarize_usage_with_no_calls_is_zero_not_unknown():
    summary = summarize_usage([])
    assert summary["total_tokens"] == 0
    assert summary["calls"] == 0
    assert summary["cost_usd"] == 0.0
    assert summary["unpriced_models"] == []
    assert "no LLM calls" in summary["pricing_basis"]


def test_summarize_usage_with_failed_calls_says_so():
    # Live mode, but every LLM attempt failed before a response:
    # usage records exist (model None, 0 tokens) and cost is $0.00
    # -- the basis must say calls were attempted, not look like
    # mock mode with an empty basis (found by the Eval runner's
    # live smoke test, 2026-11-22).
    summary = summarize_usage([
        {"node": "market", "model": None, "prompt_tokens": 0,
         "completion_tokens": 0, "total_tokens": 0, "calls": 2},
        {"node": "llm_review", "model": None, "prompt_tokens": 0,
         "completion_tokens": 0, "total_tokens": 0, "calls": 2},
    ])
    assert summary["total_tokens"] == 0
    assert summary["calls"] == 4
    assert summary["cost_usd"] == 0.0
    assert "4 LLM call(s) attempted, 0 tokens consumed" in summary[
        "pricing_basis"
    ]


def test_usage_record_keeps_rejected_draft_spend():
    record = usage_record("market", {
        "model": None, "prompt_tokens": 80,
        "completion_tokens": 0, "total_tokens": 80, "calls": 2,
    })
    assert record == {
        "node": "market", "model": None, "prompt_tokens": 80,
        "completion_tokens": 0, "total_tokens": 80, "calls": 2,
    }


# --- State -------------------------------------------------------------


def test_initial_state_has_cost_fields():
    state = initial_state("t1", "600519.SH")
    assert state["usage_records"] == []
    assert state["token_usage"] is None
    assert state["cost_usd"] is None
    assert state["cost_basis"] is None


# --- Graph -------------------------------------------------------------


def test_graph_in_mock_mode_reports_zero_cost():
    state = run_single_stock(
        "t-mock", "600519.SH", "comprehensive", _MODULES,
        gateway=_MOCK_GATEWAY,
    )
    assert state["usage_records"] == []
    assert state["token_usage"]["total_tokens"] == 0
    assert state["token_usage"]["calls"] == 0
    assert state["cost_usd"] == 0.0
    assert state["report"]["cost_usd"] == 0.0
    assert state["report"]["token_usage"]["total_tokens"] == 0
    assert len(state["report"]["sections"]) == 10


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
        @staticmethod
        def create(*, model, messages, temperature, response_format):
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


def test_graph_in_live_mode_accumulates_usage_across_nodes(monkeypatch):
    _live_settings(monkeypatch)
    monkeypatch.setattr(
        "app.agents.llm.get_llm_client",
        lambda _settings: _client_with_usage(120, 30),
    )
    state = run_single_stock(
        "t-live", "600519.SH", "comprehensive", _MODULES,
        gateway=_MOCK_GATEWAY,
    )
    # Mock gateway: market succeeds (1 LLM draft), financial /
    # news are unavailable (no LLM call), llm_review runs live
    # (1 LLM draft). Two calls, 120/30 tokens each.
    assert len(state["usage_records"]) == 2
    assert {r["node"] for r in state["usage_records"]} == {
        "market", "llm_review",
    }
    assert state["token_usage"]["prompt_tokens"] == 240
    assert state["token_usage"]["completion_tokens"] == 60
    assert state["token_usage"]["total_tokens"] == 300
    assert state["token_usage"]["calls"] == 2
    expected_cost = cost_usd("deepseek-flash", 240, 60)["cost_usd"]
    assert state["cost_usd"] == expected_cost
    assert state["cost_usd"] > 0
    assert state["report"]["cost_usd"] == expected_cost
    assert "deepseek-flash" in state["cost_basis"]


# --- Worker persistence ------------------------------------------------


def test_worker_persists_zero_cost_in_mock_mode():
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": "600519.SH", "task_type": "comprehensive",
              "modules": _MODULES},
        headers={"Idempotency-Key": "key-day7-cost-1"},
    )
    assert resp.status_code == 201
    task_id = resp.json()["task_id"]
    result = run_analysis.run(task_id, "600519.SH", "comprehensive", _MODULES)
    assert result["status"] == "SUCCEEDED"

    db = TestingSessionLocal()
    row = db.query(AgentTask).filter(AgentTask.task_id == task_id).first()
    assert row is not None
    assert row.total_tokens == 0
    assert row.prompt_tokens == 0
    assert row.completion_tokens == 0
    assert row.cost_usd == 0.0
    assert row.llm_models_json is None  # no LLM call, no model used
    db.close()


def test_worker_persists_measured_cost_in_live_mode(monkeypatch):
    _live_settings(monkeypatch)
    monkeypatch.setattr(
        "app.agents.llm.get_llm_client",
        lambda _settings: _client_with_usage(120, 30),
    )
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": "600519.SH", "task_type": "comprehensive",
              "modules": _MODULES},
        headers={"Idempotency-Key": "key-day7-cost-2"},
    )
    assert resp.status_code == 201
    task_id = resp.json()["task_id"]
    result = run_analysis.run(task_id, "600519.SH", "comprehensive", _MODULES)
    assert result["status"] == "SUCCEEDED"

    db = TestingSessionLocal()
    row = db.query(AgentTask).filter(AgentTask.task_id == task_id).first()
    assert row is not None
    assert row.total_tokens == 300
    assert row.prompt_tokens == 240
    assert row.completion_tokens == 60
    expected_cost = cost_usd("deepseek-flash", 240, 60)["cost_usd"]
    assert row.cost_usd == expected_cost
    assert row.llm_models_json["deepseek-flash"]["total_tokens"] == 300
    assert "deepseek-flash" in (row.cost_basis or "")
    db.close()
