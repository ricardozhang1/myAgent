import asyncio

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from psycopg import OperationalError

from app.core.config import Settings
from app.core.dependencies import get_health_service
from app.main import create_app
from app.services.health_service import HealthService


def test_health_without_storage_or_model_keys():
    with TestClient(create_app(Settings(_env_file=None))) as client:
        assert client.get("/health").json() == {"status": "ok"}
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {
            "status": "not_ready",
            "checks": dict.fromkeys(("postgres", "checkpoint", "milvus"), "not_configured"),
        }
        schema = client.get("/openapi.json").json()
        assert "503" in schema["paths"]["/health/ready"]["get"]["responses"]


class StorageProbe:
    """模拟存储边界，HTTP 路由和就绪 Service 使用实际实现。"""

    pool = object()
    milvus = object()

    def __init__(self, failure=None):
        self.failure = failure

    async def check_postgres(self):
        if self.failure:
            raise self.failure

    async def check_checkpoint(self):
        pass

    async def check_milvus(self):
        pass


@pytest.mark.parametrize("failure", [None, OperationalError("secret://credential")])
async def test_readiness_success_and_storage_failure(failure, caplog):
    app = create_app(Settings(_env_file=None))
    service = HealthService(StorageProbe(failure), 0.1)
    app.dependency_overrides[get_health_service] = lambda: service
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health/ready")
    assert response.status_code == (503 if failure else 200)
    assert response.json()["checks"]["postgres"] == ("unavailable" if failure else "ok")
    assert "credential" not in response.text + caplog.text


async def test_storage_timeout_is_bounded_and_cancellation_propagates():
    class SlowStorage(StorageProbe):
        async def check_postgres(self):
            await asyncio.Event().wait()

    service = HealthService(SlowStorage(), 0.02)
    result = await asyncio.wait_for(service.readiness(), timeout=0.5)
    assert result.checks["postgres"] == "unavailable"
    task = asyncio.create_task(service.readiness())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_configured_but_unreachable_storage_keeps_liveness():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://test:test@127.0.0.1:1/test",
        milvus_uri="http://127.0.0.1:1",
        storage_timeout_seconds=0.1,
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert set(response.json()["checks"].values()) == {"unavailable"}
        assert client.get("/health").status_code == 200
