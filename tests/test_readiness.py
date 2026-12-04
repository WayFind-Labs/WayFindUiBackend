import pytest
from base64 import b64encode
from unittest.mock import AsyncMock, MagicMock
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


@pytest.mark.asyncio
async def test_gateway_readiness_requires_authenticated_agent_readiness(monkeypatch):
    settings = Settings(
        _env_file=None,
        secret_key="synthetic-jwt-secret",
        shelter_backend_api_key="synthetic-internal-key",
        agent_service_url="http://agent.internal",
        database_url="postgresql://synthetic.invalid/db",
        redis_url="redis://synthetic.invalid:6379/0",
    )
    app = create_app(settings)
    readiness = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/ready")

    database = MagicMock(fetchval=AsyncMock(return_value=3), close=AsyncMock())
    monkeypatch.setattr("asyncpg.connect", AsyncMock(return_value=database))
    redis = MagicMock(ping=AsyncMock(return_value=True), aclose=AsyncMock())
    monkeypatch.setattr("redis.asyncio.Redis.from_url", lambda *args, **kwargs: redis)
    agent_response = MagicMock()
    agent_response.raise_for_status = MagicMock()
    http_client = MagicMock()
    http_client.__aenter__ = AsyncMock(return_value=http_client)
    http_client.__aexit__ = AsyncMock(return_value=None)
    http_client.get = AsyncMock(return_value=agent_response)
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: http_client)

    ready = await readiness()
    assert ready.status_code == 200
    http_client.get.assert_awaited_once_with(
        "http://agent.internal/ready",
        headers={"X-Internal-Key": "synthetic-internal-key"},
    )

    agent_response.raise_for_status.side_effect = RuntimeError("agent not ready")
    not_ready = await readiness()
    assert not_ready.status_code == 503

    agent_response.raise_for_status.side_effect = None
    database.fetchval.return_value = 2
    missing_migration = await readiness()
    assert missing_migration.status_code == 503


@pytest.mark.asyncio
async def test_media_readiness_rejects_retiring_key_while_active_assets_need_it(monkeypatch):
    valid_key = b64encode(bytes(range(32))).decode()
    settings = Settings(
        _env_file=None, secret_key="synthetic-jwt", shelter_backend_api_key="synthetic-internal",
        agent_service_url="http://agent.internal", database_url="postgresql://synthetic.invalid/db",
        redis_url="redis://synthetic.invalid:6379/0", enable_private_media_uploads=True,
        media_encryption_key=valid_key, media_encryption_key_id="current",
        media_s3_endpoint="https://example.invalid", media_s3_bucket="private",
        media_s3_access_key="synthetic", media_s3_secret_key="synthetic",
    )
    app = create_app(settings)
    readiness = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/ready")
    async def fetchval(query, **_kwargs):
        return 3 if "found_child_reports" in query else True
    database = MagicMock(fetchval=AsyncMock(side_effect=fetchval),
                         fetch=AsyncMock(return_value=[{"key_id": "old"}]), close=AsyncMock())
    monkeypatch.setattr("asyncpg.connect", AsyncMock(return_value=database))
    redis = MagicMock(ping=AsyncMock(return_value=True), aclose=AsyncMock())
    monkeypatch.setattr("redis.asyncio.Redis.from_url", lambda *args, **kwargs: redis)
    agent_response = MagicMock(raise_for_status=MagicMock())
    http_client = MagicMock()
    http_client.__aenter__ = AsyncMock(return_value=http_client)
    http_client.__aexit__ = AsyncMock(return_value=None)
    http_client.get = AsyncMock(return_value=agent_response)
    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: http_client)

    assert (await readiness()).status_code == 503
    settings.media_decryption_keys = {"old": "invalid"}
    assert (await readiness()).status_code == 503
    settings.media_decryption_keys = {"old": valid_key}
    assert (await readiness()).status_code == 200
