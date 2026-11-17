import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_readiness_rejects_missing_storage_and_default_secrets():
    app = create_app(Settings(
        secret_key="changeme-jwt-secret",
        shelter_backend_api_key="changeme-dev-secret",
        database_url="",
        redis_url="memory://demo",
    ))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        health = await client.get("/health")
        ready = await client.get("/ready")
    assert health.status_code == 200
    assert ready.status_code == 503
    assert "DATABASE_URL" in ready.json()["missing"]
    assert "REDIS_URL" in ready.json()["missing"]
