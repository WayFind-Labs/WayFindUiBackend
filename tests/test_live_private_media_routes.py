"""Opt-in synthetic HTTP route check with real R2 and Neon, no child photo."""

import os
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.routes.messages import get_current_session
from schemas.report_intake import MissingChildReportV1
from services.private_media import S3EncryptedImageStore
from services.report_intake_repository import ReportIntakeRepository


@pytest.mark.asyncio
async def test_live_private_media_upload_readback_and_delete_routes():
    if os.environ.get("WAYFIND_RUN_R2_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_R2_TESTS=1 for real R2/Neon route check")
    settings = Settings(enable_private_media_uploads=True,
                        enable_biometric_embeddings=False,
                        admin_api_key="synthetic-admin-key")
    assert all((settings.database_url, settings.media_s3_endpoint,
                settings.media_s3_bucket, settings.media_s3_access_key,
                settings.media_s3_secret_key, settings.media_encryption_key))
    reports = ReportIntakeRepository(settings.database_url)
    app = create_app(settings)
    reference = None
    asset_ids = []
    try:
        receipt = await reports.submit_missing(MissingChildReportV1(
            submission_id=f"synthetic-http-image-{uuid4()}",
            reporter_name="Synthetic Guardian", reporter_phone="+92 300 1234567",
            relationship_to_child="guardian", child_name="Synthetic Test Record",
            last_seen_location="Synthetic Test Park", last_seen_time_unknown=True,
            confirmation=True,
        ))
        reference = receipt.case_reference
        session_id = f"synthetic-session-{uuid4()}"
        app.dependency_overrides[get_current_session] = lambda: session_id
        app.state.session_store = SimpleNamespace(
            exists=AsyncMock(return_value=True), touch=AsyncMock(return_value=True),
        )
        app.state.rate_limiter.check_image = AsyncMock()
        app.state.agent_client.get_snapshot = AsyncMock(return_value=[SimpleNamespace(
            type="submission_complete", record_id=reference,
            schema_version="MissingChildReportV1",
        )])
        source = BytesIO()
        Image.new("RGB", (80, 80), color="blue").save(source, format="PNG")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            base_path = f"/api/sessions/{session_id}/private/images?case_reference={reference}"
            face_path = f"{base_path}&image_kind=face"
            assert (await client.post(f"{base_path}&image_kind=finger", content=source.getvalue(), headers={
                "Content-Type": "image/png", "X-Privacy-Acknowledged": "true",
            })).status_code == 422
            assert (await client.post(face_path, content=source.getvalue(),
                                      headers={"Content-Type": "image/png"})).status_code == 422
            for kind in ("face", "left_hand", "right_hand"):
                uploaded = await client.post(
                    f"{base_path}&image_kind={kind}", content=source.getvalue(),
                    headers={"Content-Type": "image/png", "X-Privacy-Acknowledged": "true"},
                )
                assert uploaded.status_code == 200
                assert uploaded.json()["status"] == "stored_encrypted"
                asset_ids.append(uploaded.json()["asset_id"])
            slots = await client.get(base_path)
            assert slots.status_code == 200
            assert slots.headers["cache-control"] == "no-store"
            assert set(slots.json()["stored"]) == {"face", "left_hand", "right_hand"}
            assert (await client.post(face_path, content=source.getvalue(), headers={
                "Content-Type": "image/png", "X-Privacy-Acknowledged": "true",
            })).status_code == 409
            for asset_id in asset_ids:
                admin_path = f"/api/admin/private-media/{asset_id}"
                assert (await client.get(admin_path)).status_code == 403
                image = await client.get(admin_path, headers={"X-Admin-Key": "synthetic-admin-key"})
                assert image.status_code == 200
                assert image.headers["cache-control"] == "no-store"
                with Image.open(BytesIO(image.content)) as restored:
                    assert restored.size == (80, 80)
                deleted = await client.delete(admin_path, headers={"X-Admin-Key": "synthetic-admin-key"})
                assert deleted.status_code == 200
                assert (await client.get(admin_path, headers={"X-Admin-Key": "synthetic-admin-key"})).status_code == 404
            assert (await client.get(base_path)).json()["stored"] == []
    finally:
        for asset_id in asset_ids:
            asset = await app.state.private_media_repository.get_active(asset_id)
            if asset:
                store = S3EncryptedImageStore(
                    endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
                    access_key=settings.media_s3_access_key, secret_key=settings.media_s3_secret_key,
                )
                store.delete(asset["object_key"])
                await app.state.private_media_repository.mark_deleted(asset_id)
        if reference:
            pool = await reports._db()
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM missing_child_reports WHERE case_reference=$1", reference)
                await conn.execute(
                    "DELETE FROM case_status_events WHERE case_kind='missing' AND case_reference=$1", reference,
                )
        await reports.close()
        await app.state.private_media_repository.close()
