"""Day 6 tests: LLM review (second line of PRD 9.1), Report
Agent (PRD 9.2 ten sections), report persistence (Alembic 005)
and GET /reports/{report_id} (PRD 11.3).

No live network, no MySQL, no Redis: the Gateway falls back to
the Mock provider, and tests/conftest.py forces mock LLM mode,
so the LLM review records ``available: False`` in the graph
runs here. The live-mode review path is covered with a fake
OpenAI client; the real DeepSeek call is verified separately
by the Day 6 live script (see CHANGELOG). What these tests
prove is the contract -- review fills llm_review, the report
assembles ten honest sections, downgraded claims are dropped,
and a finished task is SUCCEEDED with a queryable report.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import run_single_stock
from app.agents.llm_review import llm_review_node
from app.agents.report import build_report
from app.agents.reviewer import review_agent_results, reviewer_node
from app.agents.state import initial_state
from app.core.config import Settings
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.models import AgentTask, AnalysisReport, Base
from app.schemas.report import DISCLAIMER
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
_SECTION_TITLES = [
    "一、报告摘要", "二、股票基本信息", "三、行情概览", "四、财务表现",
    "五、新闻与公告", "六、技术指标", "七、综合观察", "八、主要风险",
    "九、数据来源与时间", "十、免责声明",
]


def _mock_state():
    """Real Day 6 Mock run: market mock (price None), financial /
    news unavailable, deterministic review + report assembled."""
    return run_single_stock(
        "task-day6-1", "600519.SH", modules=_MODULES, gateway=_MOCK_GATEWAY
    )


# --- LLM review node -------------------------------------------------


def test_llm_review_node_mock_mode_keeps_deterministic_review():
    review = review_agent_results(
        {"market": {
            "symbol": "600519.SH", "price": None, "data_mode": "mock",
            "source": "mock", "data_timestamp": None,
            "retrieved_at": "2026-11-21T10:00:00+08:00",
            "summary": "600519.SH 行情取自模拟数据，未接通真实行情，价格不可用。",
            "observations": ["行情数据为模拟数据，不可作为真实价格使用。"],
            "warnings": [],
        }},
    )
    state = initial_state("task-day6-2", "600519.SH", modules=_MODULES)
    state["review_result"] = review
    update = llm_review_node(state)
    llm_review = update["review_result"]["llm_review"]
    assert llm_review["available"] is False
    assert "mock" in llm_review["reason"]
    # The deterministic verdict is untouched by the second line.
    assert update["review_result"]["passed"] is review["passed"]
    assert update["review_result"]["checked_numbers"] == review["checked_numbers"]


class _FakeMessage:
    def __init__(self, content):
        self.content = content


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMessage(content)


class _FakeResponse:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


class _FlakyCompletions:
    """Raises on the primary model, succeeds on the fallback."""

    def __init__(self):
        self.calls: list[str] = []

    def create(self, *, model, messages, temperature, response_format):
        self.calls.append(model)
        if model == "deepseek-flash":
            raise RuntimeError("primary model 500")
        return _FakeResponse(
            '{"observations": ["行情数据为模拟数据，结论不确定性较高。"]}'
        )


class _FlakyChat:
    def __init__(self):
        self.completions = _FlakyCompletions()


class _FlakyClient:
    def __init__(self):
        self.chat = _FlakyChat()


def _live_settings() -> Settings:
    return Settings(
        llm_provider="deepseek",
        llm_model="deepseek-flash",
        llm_api_key="sk-test",
        llm_fallback_model="deepseek-v4-pro",
    )


def _review_state() -> dict:
    state = initial_state("task-day6-3", "600519.SH", modules=_MODULES)
    state["review_result"] = review_agent_results(
        {"market": {
            "symbol": "600519.SH", "price": None, "data_mode": "mock",
            "source": "mock", "data_timestamp": None,
            "retrieved_at": "2026-11-21T10:00:00+08:00",
            "summary": "600519.SH 行情取自模拟数据，未接通真实行情，价格不可用。",
            "observations": [],
            "warnings": [],
        }},
    )
    return state


def test_llm_review_node_live_mode_falls_back_once(monkeypatch):
    monkeypatch.setattr(
        "app.agents.llm_review.get_settings", lambda: _live_settings()
    )
    flaky = _FlakyClient()
    monkeypatch.setattr(
        "app.agents.llm.get_llm_client", lambda settings: flaky
    )
    update = llm_review_node(_review_state())
    llm_review = update["review_result"]["llm_review"]
    assert llm_review["available"] is True
    assert llm_review["observations"] == ["行情数据为模拟数据，结论不确定性较高。"]
    assert llm_review["model"] == "deepseek-flash"
    assert llm_review["downgraded"] is True
    assert any("downgraded" in w for w in update.get("warnings") or [])


# --- Report Agent ----------------------------------------------------


def test_report_has_ten_sections_and_marks_missing_honestly():
    state = _mock_state()
    report = state["report"]
    assert report is not None
    assert [s["title"] for s in report["sections"]] == _SECTION_TITLES
    assert len(report["sections"]) == 10
    by_title = {s["title"]: s for s in report["sections"]}
    # Mock market: no price -- said so, not invented.
    market_section = by_title["三、行情概览"]
    assert market_section["available"] is True
    assert "价格不可用" in market_section["content"]
    assert "100" not in market_section["content"]
    # Financial / news unavailable: kept, with reasons.
    assert by_title["四、财务表现"]["available"] is False
    assert by_title["四、财务表现"]["unavailable_reason"]
    assert by_title["五、新闻与公告"]["available"] is False
    # Tech indicators are a Day 8 item, not Day 6 scope.
    assert by_title["六、技术指标"]["available"] is False
    assert "Day 8" in by_title["六、技术指标"]["unavailable_reason"]
    assert report["disclaimer"] == DISCLAIMER
    assert report["summary"]
    assert report["report_id"]
    assert report["task_id"] == "task-day6-1"


def test_report_drops_downgraded_claims():
    """A summary with an ungrounded number must not reach any
    report section; the downgrade notice takes its place."""
    state = initial_state("task-day6-4", "600519.SH", modules=_MODULES)
    state["market_result"] = {
        "symbol": "600519.SH", "name": "贵州茅台", "price": 100.0,
        "data_mode": "real", "source": "ashare_mcp",
        "data_timestamp": "2026-11-20T15:00:00+08:00",
        "retrieved_at": "2026-11-20T15:05:00+08:00",
        "summary": "价格 100 元，营收增长 25%。",
        "observations": ["行情数据已取到。"],
        "warnings": [],
    }
    state["financial_result"] = {
        "symbol": "600519.SH", "status": "unavailable",
        "summary": "600519.SH 财务数据暂不可用",
        "observations": [], "data": {}, "error": "unavailable",
    }
    state["news_result"] = {
        "symbol": "600519.SH", "status": "unavailable",
        "summary": "600519.SH 新闻数据暂不可用",
        "observations": [], "data": {}, "error": "unavailable",
    }
    state["merge_result"] = {
        "statuses": {"market": "success", "financial": "unavailable",
                     "news": "unavailable"},
        "data_mode": "real",
    }
    state["data_mode"] = "real"
    state["evidence"] = [{
        "source": "ashare_mcp", "data_timestamp": "2026-11-20T15:00:00+08:00",
        "retrieved_at": "2026-11-20T15:05:00+08:00",
        "reference": "market.get_quote",
    }]
    review = reviewer_node(state)["review_result"]
    assert review["passed"] is False  # 25% has no source
    # The whole claim text is downgraded, not just the number.
    assert "价格 100 元，营收增长 25%。" in review["downgraded_claims"]
    state["review_result"] = review
    report = build_report(state)
    for section in report["sections"]:
        assert "25%" not in section["content"]
        assert "营收增长" not in section["content"]
    assert any("ungrounded" in w for w in report["warnings"])
    # The grounded price itself survives: it is evidence, not prose.
    assert "100" in report["sections"][2]["content"]


def test_graph_runs_reviewer_llm_review_and_report():
    state = _mock_state()
    review = state["review_result"]
    assert review is not None
    assert review["passed"] is True
    assert review["checked_numbers"] == 0  # digit-free prose, price None
    assert review["llm_review"]["available"] is False  # mock mode
    assert state["report"] is not None
    assert len(state["report"]["sections"]) == 10


# --- Persistence + API -------------------------------------------------


def test_worker_completes_task_and_persists_report():
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": "600519.SH", "task_type": "comprehensive",
              "modules": _MODULES},
        headers={"Idempotency-Key": "key-day6-1"},
    )
    assert resp.status_code == 201
    task_id = resp.json()["task_id"]
    result = run_analysis.run(task_id, "600519.SH", "comprehensive", _MODULES)
    assert result["status"] == "SUCCEEDED"
    assert result["progress"] == 100
    report_id = result["report_id"]

    db = TestingSessionLocal()
    row = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.task_id == task_id)
        .first()
    )
    assert row is not None
    assert row.report_id == report_id
    assert row.symbol == "600519.SH"
    assert len(row.content_json["sections"]) == 10
    assert row.review_json["passed"] is True
    db.close()

    got = client.get(f"/api/v1/reports/{report_id}")
    assert got.status_code == 200
    body = got.json()
    assert body["report_id"] == report_id
    assert body["task_id"] == task_id
    assert body["symbol"] == "600519.SH"
    assert len(body["sections"]) == 10
    assert body["disclaimer"] == DISCLAIMER
    assert body["warnings"] == row.warnings_json

    status = client.get(f"/api/v1/tasks/{task_id}").json()
    assert status["status"] == "SUCCEEDED"
    assert status["report_id"] == report_id


def test_get_report_404():
    resp = client.get("/api/v1/reports/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["code"] == "REPORT_NOT_FOUND"
