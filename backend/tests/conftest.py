import pytest
from httpx import ASGITransport, AsyncClient

from app import routes
from app.main import app


@pytest.fixture(autouse=True)
def _isolate_logs(tmp_path, monkeypatch):
    # Real backend/logs/*.jsonl is usage data (feedback, review events, backtest source)
    monkeypatch.setattr(routes, "LOGS_DIR", tmp_path)
    # Job history / request logs written by app.jobs go to data_dir(): keep them out of backend/logs too
    from app import jobs
    from app.config import settings
    monkeypatch.setattr(settings, "echovault_data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(jobs, "manager", None)
    # No LLM calls from tests: the distractor agent is switched on explicitly where it's tested
    monkeypatch.setattr(settings, "distractor_agent", False)
    monkeypatch.setattr(settings, "paper_insight", False)


@pytest.fixture
def client():
    """Synchronous test client via httpx."""
    from starlette.testclient import TestClient

    return TestClient(app)


@pytest.fixture
async def async_client():
    """Async test client for async endpoint tests."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
