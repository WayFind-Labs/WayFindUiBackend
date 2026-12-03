from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_admin_can_list_and_read_report_only_intakes():
    app = create_app(Settings(_env_file=None, admin_api_key="synthetic-admin-key"))
    app.state.report_intake_repository.list_active = AsyncMock(return_value=[{
        "case_reference": "WF-MISSING-TEST", "status": "recorded",
        "submitted_at": "2026-12-04T00:00:00+00:00",
    }])
    app.state.report_intake_repository.readback = AsyncMock(return_value={
        "case_reference": "WF-MISSING-TEST",
        "report": {"child_name": "Synthetic Child", "reporter_phone": "private"},
        "status": "recorded", "submitted_at": "2026-12-04T00:00:00+00:00",
    })
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/admin/intake/missing")).status_code == 403
        headers = {"X-Admin-Key": "synthetic-admin-key"}
        listed = await client.get("/api/admin/intake/missing", headers=headers)
        assert listed.status_code == 200
        assert "reporter_phone" not in listed.text
        detail = await client.get("/api/admin/intake/missing/WF-MISSING-TEST", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["report"]["reporter_phone"] == "private"
        assert (await client.get("/api/admin/intake/other", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_admin_only_case_history_contains_status_not_child_details():
    app = create_app(Settings(_env_file=None, admin_api_key="synthetic-admin-key"))
    app.state.report_intake_repository.status_history = AsyncMock(return_value=[{
        "status": "recorded", "occurred_at": "2026-12-04T00:00:00+00:00",
    }])
    path = "/api/admin/cases/missing/WF-MISSING-TEST/history"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(path)).status_code == 403
        response = await client.get(path, headers={"X-Admin-Key": "synthetic-admin-key"})
        assert response.status_code == 200
        assert response.json()["events"][0]["status"] == "recorded"
        assert "phone" not in response.text


@pytest.mark.asyncio
async def test_admin_report_access_and_resolution():
    app = create_app(Settings(admin_api_key="private-test-admin-key"))
    app.state.child_repository.list_found_reports = AsyncMock(return_value=[{
        "case_reference": "WF-FOUND-TEST", "report": {"found_location": "Market"},
        "submitted_at": "2026-11-17T00:00:00Z", "status": "recorded",
    }])
    app.state.child_repository.close_found_report = AsyncMock(return_value=True)
    app.state.child_repository.begin_found_closure = AsyncMock(return_value=True)
    app.state.private_media_repository.list_active_for_case = AsyncMock(return_value=[])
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
        app.state.child_repository.begin_found_closure.assert_awaited_once_with("WF-FOUND-TEST")
        app.state.private_media_repository.list_active_for_case.assert_awaited_once_with("found", "WF-FOUND-TEST")
        app.state.child_repository.close_found_report.assert_awaited_once_with("WF-FOUND-TEST", "reunited")


@pytest.mark.asyncio
async def test_closure_deletes_private_images_before_child_report(monkeypatch):
    app = create_app(Settings(
        _env_file=None, admin_api_key="synthetic-admin-key",
        media_s3_endpoint="https://example.invalid", media_s3_bucket="private",
        media_s3_access_key="test", media_s3_secret_key="test",
    ))
    app.state.child_repository.begin_found_closure = AsyncMock(return_value=True)
    app.state.child_repository.close_found_report = AsyncMock(return_value=True)
    app.state.private_media_repository.list_active_for_case = AsyncMock(return_value=[
        {"asset_id": "00000000-0000-0000-0000-000000000001", "object_key": "private-media/v1/one"},
    ])
    app.state.private_media_repository.mark_deleted = AsyncMock()
    deleted = []

    class FakeStore:
        def __init__(self, **_kwargs):
            pass
        def delete(self, key):
            deleted.append(key)

    monkeypatch.setattr("app.routes.admin_reports.S3EncryptedImageStore", FakeStore)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(
            "DELETE", "/api/admin/reports/WF-FOUND-TEST",
            headers={"X-Admin-Key": "synthetic-admin-key"}, json={"outcome": "reunited"},
        )
    assert response.status_code == 200
    assert deleted == ["private-media/v1/one"]
    app.state.private_media_repository.mark_deleted.assert_awaited_once()
    app.state.child_repository.close_found_report.assert_awaited_once()


@pytest.mark.asyncio
async def test_closure_waits_when_private_object_cleanup_fails(monkeypatch):
    app = create_app(Settings(
        _env_file=None, admin_api_key="synthetic-admin-key",
        media_s3_endpoint="https://example.invalid", media_s3_bucket="private",
        media_s3_access_key="test", media_s3_secret_key="test",
    ))
    app.state.child_repository.begin_found_closure = AsyncMock(return_value=True)
    app.state.child_repository.close_found_report = AsyncMock(return_value=True)
    app.state.private_media_repository.list_active_for_case = AsyncMock(return_value=[
        {"asset_id": "00000000-0000-0000-0000-000000000001", "object_key": "private-media/v1/one"},
    ])

    class FailingStore:
        def __init__(self, **_kwargs):
            pass
        def delete(self, _key):
            raise RuntimeError("storage unavailable")

    monkeypatch.setattr("app.routes.admin_reports.S3EncryptedImageStore", FailingStore)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(
            "DELETE", "/api/admin/reports/WF-FOUND-TEST",
            headers={"X-Admin-Key": "synthetic-admin-key"}, json={"outcome": "reunited"},
        )
    assert response.status_code == 503
    app.state.child_repository.close_found_report.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,outcome", [("missing", "reunited"), ("registration", "withdrawn")])
async def test_report_only_closure_purges_images_before_record(kind, outcome, monkeypatch):
    app = create_app(Settings(
        _env_file=None, admin_api_key="synthetic-admin-key",
        media_s3_endpoint="https://example.invalid", media_s3_bucket="private",
        media_s3_access_key="test", media_s3_secret_key="test",
    ))
    app.state.report_intake_repository.begin_closure = AsyncMock(return_value=True)
    app.state.report_intake_repository.finish_closure = AsyncMock(return_value=True)
    app.state.private_media_repository.list_active_for_case = AsyncMock(return_value=[
        {"asset_id": "00000000-0000-0000-0000-000000000003", "object_key": "private-media/v1/three"},
    ])
    app.state.private_media_repository.mark_deleted = AsyncMock()
    calls = []

    class FakeStore:
        def __init__(self, **_kwargs):
            pass
        def delete(self, key):
            calls.append(key)

    monkeypatch.setattr("app.routes.admin_reports.S3EncryptedImageStore", FakeStore)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.request(
            "DELETE", f"/api/admin/intake/{kind}/WF-TEST-1", json={"outcome": outcome},
        )).status_code == 403
        response = await client.request(
            "DELETE", f"/api/admin/intake/{kind}/WF-TEST-1",
            headers={"X-Admin-Key": "synthetic-admin-key"}, json={"outcome": outcome},
        )
    assert response.status_code == 200
    assert calls == ["private-media/v1/three"]
    app.state.report_intake_repository.begin_closure.assert_awaited_once_with(kind, "WF-TEST-1")
    app.state.report_intake_repository.finish_closure.assert_awaited_once_with(kind, "WF-TEST-1", outcome)


@pytest.mark.asyncio
async def test_registration_closure_rejects_wrong_outcome():
    app = create_app(Settings(_env_file=None, admin_api_key="synthetic-admin-key"))
    app.state.report_intake_repository.begin_closure = AsyncMock(return_value=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(
            "DELETE", "/api/admin/intake/registration/WF-TEST-1",
            headers={"X-Admin-Key": "synthetic-admin-key"}, json={"outcome": "reunited"},
        )
    assert response.status_code == 422
    app.state.report_intake_repository.begin_closure.assert_not_awaited()
