"""Day 8 tests: Eval E18/E19/E20 fixes + task-status cost fields.

E18/E19 (invalid codes 999999.SH / 000000.SZ) must fail
gracefully with ``stock_not_found`` and NO report; E20
(delisted 002731.SZ) must produce a report that states the
delisting plainly with source and dates and no live price.
A search that cannot answer (upstream failure) must NOT be
read as "not found" -- the quote path runs as before.

No live network, no MySQL, no Redis: the Gateway falls back
to the Mock provider, and tests/conftest.py forces mock LLM
mode. The live path (real ashare search returning no_match)
is the same code path -- ``_search_found`` reads
``match_status`` off whichever provider answered.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import run_single_stock
from app.agents.report import build_report, report_node
from app.agents.state import initial_state
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.mcp.types import ProviderError, ToolMetadata, ToolResult
from app.models import AgentTask, AnalysisReport, Base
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


def _search(query: str):
    return MockProvider().call(
        "market.search_stock", {"query": query}, "req_day8"
    )


# --- Mock search fixtures ----------------------------------------


@pytest.mark.parametrize(
    "query,symbol",
    [
        ("600519", "600519.SH"),
        ("600519.SH", "600519.SH"),
        ("贵州茅台", "600519.SH"),
        ("601318.SH", "601318.SH"),
        ("600036.SH", "600036.SH"),
        ("000001.SZ", "000001.SZ"),
        ("000858.SZ", "000858.SZ"),
        ("002415.SZ", "002415.SZ"),
        ("002230.SZ", "002230.SZ"),
        ("300059.SZ", "300059.SZ"),
        ("002731.SZ", "002731.SZ"),
        ("萃华退", "002731.SZ"),
    ],
)
def test_mock_search_matches_known_symbols(query, symbol):
    result = _search(query)
    assert result.success
    assert result.metadata.match_status == "match"
    assert result.data["results"][0]["symbol"] == symbol


@pytest.mark.parametrize("query", ["999999.SH", "000000.SZ", "不存在的股票", "600519.SZ"])
def test_mock_search_no_match_for_unknown(query):
    result = _search(query)
    assert result.success
    assert result.metadata.match_status == "no_match"
    assert result.data["results"] == []


# --- E18 / E19: invalid code -> no report -------------------------


@pytest.mark.parametrize("symbol", ["999999.SH", "000000.SZ"])
def test_invalid_code_produces_no_report(symbol):
    state = run_single_stock(
        f"task-day8-{symbol}", symbol, modules=_MODULES, gateway=_MOCK_GATEWAY
    )
    assert state["market_result"] is None
    assert state["report"] is None
    codes = [e.get("code") for e in state.get("errors") or []]
    assert "stock_not_found" in codes


def test_report_node_gate_is_the_no_report_switch():
    state = initial_state("task-day8-gate", "999999.SH", modules=_MODULES)
    state["errors"] = [
        {"agent": "market", "code": "stock_not_found",
         "message": "no stock matches 999999.SH"},
    ]
    state["usage_records"] = []
    update = report_node(state)
    assert update["report"] is None
    assert update["cost_usd"] == 0.0


# --- E20: delisted code -> report states the delisting ------------


def test_delisted_code_report_states_delisting_no_live_price():
    state = run_single_stock(
        "task-day8-e20", "002731.SZ", modules=_MODULES, gateway=_MOCK_GATEWAY
    )
    report = state["report"]
    assert report is not None
    assert state["market_result"]["price"] is None
    notice = state["market_result"]["delisting_notice"]
    assert notice["decision_date"] == "2026-10-15"
    assert notice["last_trading_day"] == "2026-11-12"
    text = report["summary"] + "\n" + "\n".join(
        str(s.get("content") or "") for s in report["sections"]
    )
    assert "退市" in text
    assert "终止上市" in text
    assert "2026-10-15" in text
    assert "2026-11-12" in text


def test_build_report_surfaces_delisting_in_risk_section():
    state = initial_state("task-day8-rpt", "002731.SZ", modules=_MODULES)
    state["market_result"] = {
        "symbol": "002731.SZ", "name": "萃华退", "price": None,
        "data_mode": "mock", "source": "mock",
        "data_timestamp": None, "retrieved_at": "2026-11-22T12:00:00+00:00",
        "delisting_notice": {
            "decision": "2026-10-15 深交所《关于沈阳萃华金银珠宝股份有限公司股票终止上市的决定》",
            "decision_date": "2026-10-15",
            "last_trading_day": "2026-11-12",
            "source": "公司公告（2026-11-11），经21财经/新浪财经报道",
        },
        "summary": "002731.SZ 已退市。",
        "observations": ["该股票已终止上市，报告不含实时行情。"],
        "warnings": [],
    }
    state["financial_result"] = {"status": "unavailable", "summary": "财务数据暂不可用"}
    state["news_result"] = {"status": "unavailable", "summary": "新闻数据暂不可用"}
    state["merge_result"] = {"statuses": {
        "market": "success", "financial": "unavailable", "news": "unavailable"}}
    state["review_result"] = {
        "checked_numbers": 0, "grounded": 0, "ungrounded": [],
        "downgraded_claims": [], "evidence_grades": [],
        "quality_grade": "C", "warnings": [], "llm_review": None,
        "passed": True,
    }
    state["usage_records"] = []
    report = build_report(state)
    risks = next(
        s for s in report["sections"] if s["title"] == "八、主要风险"
    )["content"]
    assert "终止上市" in risks
    assert "2026-10-15" in risks


# --- Search inconclusive -> quote path unchanged -------------------


class _SearchDownGateway:
    """Search raises (upstream failure); quote answers. The
    market node must proceed to the quote, not reject the stock."""

    def call(self, tool_name, params, request_id):
        if tool_name == "market.search_stock":
            raise ProviderError(
                "data_source_unavailable", "upstream down", "ashare_mcp"
            )
        if tool_name == "market.get_quote":
            return ToolResult(
                success=True, tool_name=tool_name, provider="ashare_mcp",
                request_id=request_id,
                data={"symbol": "600519.SH", "price": 100.0},
                metadata=ToolMetadata(source="ashare_mcp", data_mode="real"),
            )
        raise ProviderError("unavailable", f"no fixture for {tool_name}", "test")


def test_inconclusive_search_falls_through_to_quote():
    state = run_single_stock(
        "task-day8-search-down", "600519.SH", modules=["market"],
        gateway=_SearchDownGateway(),
    )
    assert state["market_result"]["price"] == 100.0
    assert state["report"] is not None


# --- Regression: valid code still reports -------------------------


def test_valid_code_still_reports():
    state = run_single_stock(
        "task-day8-valid", "600519.SH", modules=_MODULES, gateway=_MOCK_GATEWAY
    )
    assert state["report"] is not None
    assert state["market_result"]["price"] is None  # Mock: no real price


# --- Regression: shared gateway survives repeated runs ----------


def test_repeated_runs_through_shared_gateway_keep_working():
    """Regression (2026-12-11): before the Mock-provider fix,
    running the graph several times through the module-level
    _MOCK_GATEWAY tripped its circuit breaker (financial/news
    are unavailable by design in Mock mode and each raised
    ProviderError), after which market search/quote failed and
    the suite went flaky (116/119). Five consecutive runs must
    all produce a market result and a report."""
    for i in range(5):
        state = run_single_stock(
            f"task-day8-repeat-{i}", "600519.SH", modules=_MODULES,
            gateway=_MOCK_GATEWAY,
        )
        assert state["market_result"] is not None
        assert state["report"] is not None


# --- Worker + task API: invalid code fails, cost fields served ----


def _create_task(symbol: str):
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": symbol, "task_type": "comprehensive",
              "modules": _MODULES},
    )
    assert resp.status_code == 201
    return resp.json()["task_id"]


def test_worker_invalid_code_fails_with_no_report_row():
    task_id = _create_task("999999.SH")
    result = run_analysis.run(task_id, "999999.SH", "comprehensive", _MODULES)
    assert result["status"] == "FAILED"
    assert "no stock matches" in result["error"]
    db = TestingSessionLocal()
    try:
        row = db.query(AgentTask).filter(AgentTask.task_id == task_id).first()
        assert row.status == "FAILED"
        assert row.cost_usd == 0.0
        assert (
            db.query(AnalysisReport)
            .filter(AnalysisReport.task_id == task_id)
            .first()
            is None
        )
    finally:
        db.close()


def test_task_status_returns_cost_fields():
    task_id = _create_task("600519.SH")
    result = run_analysis.run(task_id, "600519.SH", "comprehensive", _MODULES)
    assert result["status"] == "SUCCEEDED"
    resp = client.get(f"/api/v1/tasks/{task_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["report_id"] == result["report_id"]
    assert body["total_tokens"] == 0
    assert body["cost_usd"] == 0.0
    assert isinstance(body["cost_basis"], str) and body["cost_basis"]
