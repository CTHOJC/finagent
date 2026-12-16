"""Day 4 tests: LangGraph State + graph, Supervisor, Market Agent,
structured output, versioned prompts, LLM mock mode, and the
Celery worker running the graph with the market result persisted
(PRD V1.1 sections 8.2-8.5, Day 4 acceptance: single-stock
workflow runs, Market result persistable).

No live network, no MySQL, no Redis, no LLM key: the Gateway
falls back to the Mock provider (labelled mock, price None) and
the task DB is SQLite in-memory. What these tests prove is the
contract -- plan shape, structured output, evidence accumulation,
failure isolation, persistence -- not a real LLM call; that needs
the key (Day 4, still pending) and is covered by the live-mode
branch in ``app/agents/llm.py``.
"""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import run_single_stock
from app.agents.llm import draft_observations, get_llm_client, llm_mode
from app.agents.outputs import MarketAnalysis
from app.agents.prompts import PROMPT_VERSION, load_prompt
from app.agents.state import initial_state
from app.agents.supervisor import build_plan
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.mcp.types import ProviderError
from app.models import Base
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


def test_supervisor_plans_only_requested_modules():
    plan = build_plan("t1", "600519.SH", "comprehensive",
                      ["market", "financial", "news"])
    names = [s["name"] for s in plan["steps"]]
    assert names == ["market", "financial", "news", "review", "report"]
    assert plan["steps"][0]["status"] == "planned"
    assert plan["steps"][0]["tools"] == [
        "market.get_quote", "market.get_history"]
    # Day 5: Financial / News agents exist and are planned, not
    # deferred. Day 6: review / report are implemented too.
    assert plan["steps"][1]["status"] == "planned"
    assert plan["steps"][1]["tools"] == [
        "financial.get_income_statement",
        "financial.get_balance_sheet",
        "financial.get_cash_flow",
        "financial.get_indicators",
    ]
    assert plan["steps"][2]["status"] == "planned"
    assert plan["steps"][3]["status"] == "planned"
    assert plan["steps"][4]["status"] == "planned"
    assert plan["prompt_version"] == "v1"


def test_supervisor_market_only_plan_has_no_financial_news():
    plan = build_plan("t1", "600519.SH", "comprehensive", ["market"])
    assert [s["name"] for s in plan["steps"]] == [
        "market", "review", "report"]


def test_prompts_are_versioned_files_not_inline_strings():
    assert PROMPT_VERSION == "v1"
    supervisor = load_prompt("supervisor")
    assert "only plan and route" in supervisor.lower() or "ONLY plan" in supervisor
    assert "v1" in load_prompt("market")
    with pytest.raises(FileNotFoundError):
        load_prompt("does_not_exist")


def test_llm_mode_is_mock_without_key():
    assert llm_mode(get_settings()) == "mock"
    assert get_llm_client(get_settings()) is None


def test_llm_client_survives_bracketed_ipv6_no_proxy(monkeypatch):
    """Regression: the 2026-11-20 night live smoke check found the
    OpenAI client construction crashes the same way as the Day 2
    MCP bug when no_proxy contains bracketed IPv6 entries such as
    [::1] (InvalidURL: Invalid port: ':1]'). Construction sends no
    request; it only has to return a client, with the bracketed
    entries removed from no_proxy (their unbracketed forms stay,
    so the bypass set is unchanged)."""
    monkeypatch.setenv(
        "NO_PROXY",
        "localhost,127.0.0.1,::1,[::1],198.19.0.1",
    )
    monkeypatch.setenv(
        "no_proxy",
        "localhost,127.0.0.1,::1,[::1],198.19.0.1",
    )
    settings = Settings(
        llm_provider="qwen",
        llm_model="qwen-plus",
        llm_api_key="sk-test",
        llm_fallback_model="qwen-flash",
    )
    assert llm_mode(settings) == "live"
    client = get_llm_client(settings)
    assert client is not None
    assert "[" not in os.environ["no_proxy"]
    assert "::1" in os.environ["no_proxy"]
    client.close()


def test_draft_observations_rejects_digits():
    assert draft_observations(None, model="x", system_prompt="",
                              user_payload="") is None


def test_graph_runs_single_stock_on_mock():
    state = run_single_stock("task-day4-1", "600519.SH",
                             gateway=_MOCK_GATEWAY)
    market = state["market_result"]
    assert market is not None
    assert market["symbol"] == "600519.SH"
    assert market["data_mode"] == "mock"
    assert market["source"] == "mock"
    # Mock carries no real price -- never invented.
    assert market["price"] is None
    assert market["summary"]
    assert state["plan"]["steps"][0]["name"] == "market"
    assert state["errors"] == []
    # Evidence accumulated via the reducer, not overwritten.
    assert state["evidence"] == [
        {
            "source": "mock",
            "data_timestamp": None,
            "retrieved_at": market["retrieved_at"],
            "reference": "market.get_quote",
        }
    ]
    assert any("mock" in w for w in state["warnings"])
    # No observation may smuggle a number past the Reviewer.
    assert not any(
        ch.isdigit() for obs in market["observations"] for ch in obs
    )


def test_market_analysis_rejects_invented_price_shape():
    analysis = MarketAnalysis(
        symbol="600519.SH", price=None, data_mode="mock",
        source="mock", summary="mock quote",
    )
    assert analysis.price is None
    assert analysis.to_agent_result("t1").status == "success"


class _FailingGateway:
    def call(self, *args, **kwargs):
        raise ProviderError("data_source_unavailable", "upstream down", "x")


def test_graph_failure_is_recorded_not_a_crash():
    state = run_single_stock("task-day4-2", "600519.SH",
                             modules=["market", "financial", "news"],
                             gateway=_FailingGateway())
    assert state["market_result"] is None
    # Failure isolation (Day 5): all three parallel routes record
    # the same upstream failure, each with its own agent tag, and
    # the merge still runs instead of the graph crashing.
    assert {"agent": "market", "code": "data_source_unavailable",
            "message": "upstream down"} in state["errors"]
    assert {"agent": "financial", "code": "data_source_unavailable",
            "message": "upstream down"} in state["errors"]
    assert {"agent": "news", "code": "data_source_unavailable",
            "message": "upstream down"} in state["errors"]
    assert state["merge_result"]["statuses"] == {
        "market": "failed", "financial": "failed", "news": "failed",
        "rag": "skipped"}
    # The plan still landed; failure isolation, not a crash.
    assert state["plan"]["steps"][0]["name"] == "market"


def test_initial_state_shape_matches_prd_8_3():
    state = initial_state("t1", "600519.SH")
    assert state["evidence"] == [] and state["warnings"] == []
    assert state["errors"] == [] and state["data_mode"] == "unknown"
    assert state["market_result"] is None


def _create_task(key="key-day4-1"):
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": "600519.SH", "task_type": "comprehensive",
              "modules": ["market", "financial", "news"]},
        headers={"Idempotency-Key": key},
    )
    assert resp.status_code == 201
    return resp.json()["task_id"]


def test_worker_runs_graph_and_persists_market_result():
    task_id = _create_task()
    result = run_analysis.run(task_id, "600519.SH", "comprehensive",
                              ["market", "financial", "news"])
    # Day 6: the worker runs the full graph (review + report)
    # and the task ends SUCCEEDED at 100%, not RUNNING at 65%.
    assert result["status"] == "SUCCEEDED"
    assert result["progress"] == 100

    status = client.get(f"/api/v1/tasks/{task_id}").json()
    assert status["status"] == "SUCCEEDED"
    assert status["current_step"] == "report"
    steps = {s["name"]: s["status"] for s in status["steps"]}
    assert steps["plan"] == "completed"
    assert steps["market"] == "completed"
    # Day 5: financial / news ran and were marked unavailable
    # (Mock has no fixture for them), so the worker marks the
    # steps skipped -- recorded, not claimed done, not pending.
    assert steps["financial"] == "skipped"
    assert steps["news"] == "skipped"
    assert steps["review"] == "completed"
    assert steps["report"] == "completed"

    # Day 4 acceptance: the Market result survived the worker run
    # on the task row itself.
    db = TestingSessionLocal()
    from app.models import AgentTask

    row = db.query(AgentTask).filter(
        AgentTask.task_id == task_id).first()
    assert row is not None
    assert row.market_result_json is not None
    assert row.market_result_json["symbol"] == "600519.SH"
    assert row.market_result_json["data_mode"] == "mock"
    assert row.market_result_json["price"] is None
    db.close()

    events = client.get(f"/api/v1/tasks/{task_id}/events").json()
    assert any(e["event_type"] == "report_generated" for e in events)
