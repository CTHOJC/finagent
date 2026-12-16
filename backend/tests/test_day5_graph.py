"""Day 5 tests: Financial / News Agents in parallel with Market,
Merge node (failure isolation + data_mode), LLM model fallback,
and the Celery worker persisting all three results (PRD V1.1
sections 8.2-8.5, Day 5 acceptance: parallel three routes run,
unavailable routes are marked unavailable).

No live network, no MySQL, no Redis, no LLM key: the Gateway
falls back to the Mock provider, which has no financial / news
fixture, so those two routes return ``unavailable`` -- recorded
as such, with no invented figures. The success path for those
agents is covered with a fake gateway returning a real-shaped
payload. What these tests prove is the contract -- fan-out,
merge, isolation, fallback, persistence -- not live data; that
still needs a working egress network and the key.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import run_single_stock
from app.agents.llm import draft_observations_with_fallback
from app.agents.merge import merge_node
from app.agents.state import initial_state
from app.core.config import get_settings
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.mcp.types import ProviderError, ToolMetadata, ToolResult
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


def _result(tool, data, provider="ashare_mcp", data_mode="real"):
    return ToolResult(
        success=True,
        tool_name=tool,
        provider=provider,
        request_id="test",
        data=data,
        metadata=ToolMetadata(source=provider, data_mode=data_mode),
    )


class _MixedGateway:
    """Market + News succeed, Financial raises an upstream error:
    the merge must keep the two successes and record the one
    failure, not crash the graph."""

    def call(self, tool_name, params, request_id):
        if tool_name == "market.get_quote":
            return _result(tool_name, {"symbol": "600519.SH", "price": 100.0})
        if tool_name == "news.get_announcements":
            return _result(tool_name, {"announcements": [{"title": "公告"}]})
        if tool_name == "financial.get_income_statement":
            raise ProviderError(
                "data_source_unavailable", "upstream down", "ashare_mcp"
            )
        raise ProviderError("unavailable", f"no fixture for {tool_name}", "test")


class _AllSuccessGateway:
    def call(self, tool_name, params, request_id):
        if tool_name == "market.get_quote":
            return _result(tool_name, {"symbol": "600519.SH", "price": 100.0})
        if tool_name == "financial.get_income_statement":
            return _result(tool_name, {"report": {"period": "2025Q3"}})
        if tool_name == "news.get_announcements":
            return _result(tool_name, {"announcements": [{"title": "公告"}]})
        raise ProviderError("unavailable", f"no fixture for {tool_name}", "test")


def test_parallel_three_routes_on_mock_mark_unavailable():
    state = run_single_stock(
        "task-day5-1", "600519.SH", modules=_MODULES, gateway=_MOCK_GATEWAY
    )
    assert state["market_result"] is not None
    assert state["market_result"]["data_mode"] == "mock"
    assert state["market_result"]["price"] is None
    # Mock has no financial / news fixture: unavailable, recorded.
    assert state["financial_result"]["status"] == "unavailable"
    assert state["financial_result"]["error"] == "unavailable"
    assert state["news_result"]["status"] == "unavailable"
    assert state["news_result"]["error"] == "unavailable"
    # No invented figures: unavailable results carry no data.
    assert state["financial_result"]["data"] == {}
    assert state["news_result"]["data"] == {}
    # Unavailable is not an error: the graph did not fail.
    assert state["errors"] == []
    merge = state["merge_result"]
    assert merge["statuses"] == {
        "market": "success",
        "financial": "unavailable",
        "news": "unavailable",
        "rag": "skipped",
    }
    assert merge["data_mode"] == "mock"
    assert state["data_mode"] == "mock"
    assert merge["unavailable"] == ["financial", "news"]
    assert any("financial unavailable" in w for w in state["warnings"])
    assert any("news unavailable" in w for w in state["warnings"])
    # Only the Market evidence accumulated.
    assert len(state["evidence"]) == 1
    assert state["evidence"][0]["reference"] == "market.get_quote"


def test_merge_isolates_one_failed_route():
    state = run_single_stock(
        "task-day5-2", "600519.SH", modules=_MODULES, gateway=_MixedGateway()
    )
    assert state["market_result"]["price"] == 100.0
    assert state["news_result"]["status"] == "success"
    assert state["financial_result"]["status"] == "failed"
    merge = state["merge_result"]
    assert merge["statuses"] == {
        "market": "success",
        "financial": "failed",
        "news": "success",
        "rag": "skipped",
    }
    # Real + real -> real (no mock in this run).
    assert merge["data_mode"] == "real"
    assert state["data_mode"] == "real"
    assert {"agent": "financial", "code": "data_source_unavailable",
            "message": "upstream down"} in state["errors"]
    # The two successes kept their evidence.
    assert len(state["evidence"]) == 2


def test_all_three_success_merge_mixed_modes():
    state = run_single_stock(
        "task-day5-3", "600519.SH", modules=_MODULES,
        gateway=_AllSuccessGateway(),
    )
    assert state["financial_result"]["status"] == "success"
    assert state["news_result"]["status"] == "success"
    assert state["merge_result"]["statuses"] == {
        "market": "success", "financial": "success", "news": "success",
        "rag": "skipped"}
    # No financial figure was parsed out of the unmapped payload:
    # the raw payload is kept in data for the Reviewer.
    assert state["financial_result"]["data"] == {"report": {"period": "2025Q3"}}
    assert not any(
        ch.isdigit()
        for obs in state["financial_result"]["observations"]
        for ch in obs
    )


def test_unrequested_modules_are_skipped_not_unavailable():
    state = run_single_stock(
        "task-day5-4", "600519.SH", modules=["market"], gateway=_MOCK_GATEWAY
    )
    assert state["financial_result"] is None
    assert state["news_result"] is None
    assert state["merge_result"]["statuses"] == {
        "market": "success", "financial": "skipped", "news": "skipped",
        "rag": "skipped"}
    assert state["errors"] == []


def test_merge_node_computes_mixed_data_mode():
    state = initial_state("t1", "600519.SH", modules=_MODULES)
    state["market_result"] = {"data_mode": "real"}
    state["financial_result"] = {
        "status": "unavailable", "data_mode": "unknown", "error": "unavailable"}
    state["news_result"] = {"status": "success", "data_mode": "mock"}
    merged = merge_node(state)
    assert merged["data_mode"] == "mixed"
    assert merged["merge_result"]["statuses"]["financial"] == "unavailable"


class _FlakyCompletions:
    """Raises on the primary model, succeeds on the fallback."""

    def __init__(self):
        self.calls: list[str] = []

    def create(self, *, model, messages, temperature, response_format):
        self.calls.append(model)
        if model == "qwen3.7-plus":
            raise RuntimeError("primary model 500")
        return _FakeResponse('{"observations": ["财务数据已取到。"]}')


class _FakeResponse:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMessage(content)


class _FakeMessage:
    def __init__(self, content):
        self.content = content


class _FlakyClient:
    def __init__(self):
        self.chat = _FlakyChat()


class _FlakyChat:
    def __init__(self):
        self.completions = _FlakyCompletions()


def test_llm_fallback_fires_once_on_primary_call_failure(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_model", "qwen3.7-plus")
    monkeypatch.setattr(settings, "llm_fallback_model", "qwen-flash")
    client = _FlakyClient()
    observations, model_used, downgraded = draft_observations_with_fallback(
        client, settings=settings,
        system_prompt="test", user_payload="test",
    )
    assert observations == ["财务数据已取到。"]
    assert model_used == "qwen-flash"
    assert downgraded is True
    assert client.chat.completions.calls == ["qwen3.7-plus", "qwen-flash"]


def test_llm_fallback_does_not_fire_on_digit_rejection(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_model", "qwen3.7-plus")
    monkeypatch.setattr(settings, "llm_fallback_model", "qwen-flash")

    class _DigitClient:
        class chat:
            class completions:
                calls: list[str] = []

                @staticmethod
                def create(*, model, messages, temperature, response_format):
                    _DigitClient.chat.completions.calls.append(model)
                    return _FakeResponse('{"observations": ["价格 100 元。"]}')

    client = _DigitClient()
    observations, model_used, downgraded = draft_observations_with_fallback(
        client, settings=settings,
        system_prompt="test", user_payload="test",
    )
    assert observations is None
    assert downgraded is False
    assert _DigitClient.chat.completions.calls == ["qwen3.7-plus"]


def test_worker_persists_all_three_results():
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": "600519.SH", "task_type": "comprehensive",
              "modules": _MODULES},
        headers={"Idempotency-Key": "key-day5-1"},
    )
    assert resp.status_code == 201
    task_id = resp.json()["task_id"]
    result = run_analysis.run(task_id, "600519.SH", "comprehensive", _MODULES)
    # Day 6: the full graph runs (review + report) and the task
    # ends SUCCEEDED at 100%, not RUNNING at 65%.
    assert result["status"] == "SUCCEEDED"
    assert result["progress"] == 100
    assert result["report_id"]

    db = TestingSessionLocal()
    row = db.query(AgentTask).filter(AgentTask.task_id == task_id).first()
    assert row is not None
    assert row.market_result_json["data_mode"] == "mock"
    assert row.financial_result_json["status"] == "unavailable"
    assert row.news_result_json["status"] == "unavailable"
    db.close()

    status = client.get(f"/api/v1/tasks/{task_id}").json()
    steps = {s["name"]: s["status"] for s in status["steps"]}
    assert steps["market"] == "completed"
    assert steps["financial"] == "skipped"
    assert steps["news"] == "skipped"
    assert steps["review"] == "completed"
    assert steps["report"] == "completed"
    assert status["report_id"] == result["report_id"]
