import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_local_frontend_origin_can_create_session():
    origin = "http://127.0.0.1:3000"
    app = create_app(Settings(_env_file=None, redis_url="memory://demo"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        preflight = await client.options(
            "/api/sessions",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        created = await client.post("/api/sessions", headers={"Origin": origin})

    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == origin
    assert created.status_code == 200
    assert created.headers["access-control-allow-origin"] == origin
