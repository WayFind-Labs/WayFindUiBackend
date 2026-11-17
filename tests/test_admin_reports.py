from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_admin_report_access_and_resolution():
    app = create_app(Settings(admin_api_key="private-test-admin-key"))
    app.state.child_repository.list_found_reports = AsyncMock(return_value=[{
        "case_reference": "WF-FOUND-TEST", "report": {"found_location": "Market"},
        "submitted_at": "2026-11-17T00:00:00Z", "status": "recorded",
    }])
    app.state.child_repository.close_found_report = AsyncMock(return_value=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/admin/reports")).status_code == 403
        assert (await client.get("/api/admin/reports", headers={"X-Admin-Key": "wrong"})).status_code == 403
        response = await client.get("/api/admin/reports", headers={"X-Admin-Key": "private-test-admin-key"})
        assert response.status_code == 200
        assert response.json()[0]["report"]["found_location"] == "Market"
        assert (await client.request(
            "DELETE", "/api/admin/reports/WF-FOUND-TEST",
            headers={"X-Admin-Key": "private-test-admin-key"},
            json={"outcome": "lost"},
        )).status_code == 422
        closed = await client.request(
            "DELETE", "/api/admin/reports/WF-FOUND-TEST",
            headers={"X-Admin-Key": "private-test-admin-key"},
            json={"outcome": "reunited"},
        )
        assert closed.status_code == 200
        app.state.child_repository.close_found_report.assert_awaited_once_with("WF-FOUND-TEST", "reunited")
