import pytest
from httpx import ASGITransport, AsyncClient
from app.main import create_app
from app.config import Settings


@pytest.fixture
def app():
    settings = Settings(
        secret_key="test-secret",
        shelter_backend_api_key="test-dev-secret",
        redis_url="redis://localhost:6379",
        agent_service_url="http://localhost:8000",
    )
    return create_app(settings)


@pytest.mark.asyncio
async def test_search_children(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/children/search",
            json={
                "criteria": {
                    "gender": "male",
                    "age": {"exact": 7},
                    "last_seen_location": "Saddar",
                },
                "max_results": 10,
            },
        )
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_submit_found_child(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/children/found",
            json={
                "estimated_age": 6,
                "gender": "female",
                "found_location": "Liberty Market",
                "clothing": "Red shirt",
                "finder_contact": "+92 300 1234567",
            },
        )
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_case_status(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/cases/WF-CASE-2026-00412")
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_guardian_register_and_list_children(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Register a child
        reg_response = await client.post(
            "/api/guardians/register-child",
            json={
                "guardian_name": "Farhan Ali",
                "guardian_phone": "+92 321 9876543",
                "child_name": "Bilal Ali",
                "age": 8,
                "gender": "male",
                "hair_color": "black",
            },
        )
        assert reg_response.status_code == 404
        list_response = await client.get("/api/guardians/demo-guardian-1/children")
        assert list_response.status_code == 404


@pytest.mark.asyncio
async def test_internal_report_requires_service_identity(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/internal/children/found",
                json={"found_location": "Market", "reporter_name": "Synthetic Finder", "reporter_contact": "+1 202 555 0131", "schema_version": "FoundChildIntakeV1"},
        )
        assert response.status_code == 403
        default_key_response = await client.post(
            "/api/internal/children/found",
            headers={"X-Internal-Key": "changeme-dev-secret"},
                json={"found_location": "Market", "reporter_name": "Synthetic Finder", "reporter_contact": "+1 202 555 0131"},
        )
        assert default_key_response.status_code == 403
