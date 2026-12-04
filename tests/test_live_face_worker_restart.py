"""Opt-in durable retry rehearsal with synthetic media and controlled model responses."""

import os
from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from app.config import Settings
from schemas.report_intake import MissingChildReportV1
from services.face_embedding_repository import FaceEmbeddingRepository, MODEL_ID, VECTOR_FORMAT
from services.face_embedding_worker import FaceEmbeddingWorker
from services.private_media import S3EncryptedImageStore, encrypt_image
from services.private_media_repository import PrivateMediaRepository
from services.report_intake_repository import ReportIntakeRepository


@pytest.mark.asyncio
async def test_live_worker_recovers_pending_job_after_restart():
    if os.environ.get("WAYFIND_RUN_R2_BIOMETRIC_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_R2_BIOMETRIC_TESTS=1 for real R2/Neon retry check")
    settings = Settings(
        enable_biometric_embeddings=True,
        biometric_service_url="http://synthetic-model.test",
        biometric_api_key="synthetic-key",
    )
    assert all((settings.database_url, settings.media_s3_endpoint,
                settings.media_s3_bucket, settings.media_s3_access_key,
                settings.media_s3_secret_key, settings.media_encryption_key,
                settings.media_encryption_key_id))
    reports = ReportIntakeRepository(settings.database_url)
    media = PrivateMediaRepository(settings.database_url)
    embeddings = FaceEmbeddingRepository(settings)
    store = S3EncryptedImageStore(
        endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
        access_key=settings.media_s3_access_key, secret_key=settings.media_s3_secret_key,
    )
    asset_id = str(uuid4())
    object_key = f"synthetic-retry/{asset_id}.bin"
    reference = None
    uploaded = recorded = False
    try:
        pool = await embeddings._db()
        async with pool.acquire() as conn:
            pending = await conn.fetchval(
                """SELECT COUNT(*) FROM private_face_embedding_jobs
                   WHERE status='pending' AND next_attempt_at<=NOW()
                     AND (leased_until IS NULL OR leased_until<NOW())"""
            )
        if pending:
            pytest.skip("Existing pending jobs must not be processed by a test")
        receipt = await reports.submit_missing(MissingChildReportV1(
            submission_id=f"synthetic-retry-{uuid4()}",
            reporter_name="Synthetic Guardian", reporter_phone="+92 300 1234567",
            relationship_to_child="guardian", child_name="Synthetic Test Record",
            last_seen_location="Synthetic Test Park", last_seen_time_unknown=True,
            confirmation=True,
        ))
        reference = receipt.case_reference
        source = BytesIO()
        Image.new("RGB", (80, 80), color="blue").save(source, format="PNG")
        encrypted = encrypt_image(source.getvalue(), settings.media_encryption_key, asset_id)
        store.put(object_key, encrypted)
        uploaded = True
        await media.record(
            asset_id=asset_id, case_kind="missing", case_reference=reference,
            image_kind="face", object_key=object_key,
            encryption_version=encrypted.version, key_id=settings.media_encryption_key_id,
            nonce=encrypted.nonce, width=encrypted.width, height=encrypted.height,
            schedule_embedding=True,
        )
        recorded = True

        def failing_model(_request):
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(failing_model)) as client:
            assert await FaceEmbeddingWorker(settings, media, embeddings, store, client).process_one()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT status, attempts, error_code, next_attempt_at>NOW() AS delayed
                   FROM private_face_embedding_jobs WHERE asset_id=$1::uuid""",
                asset_id,
            )
            assert row["status"] == "pending" and row["attempts"] == 1
            assert row["error_code"] == "model" and row["delayed"]
        await media.close()
        await embeddings.close()

        # Advance only the test job's timer to avoid waiting 30 seconds.
        media = PrivateMediaRepository(settings.database_url)
        embeddings = FaceEmbeddingRepository(settings)
        pool = await embeddings._db()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE private_face_embedding_jobs SET next_attempt_at=NOW() WHERE asset_id=$1::uuid",
                asset_id,
            )

        def working_model(request):
            assert request.headers["x-internal-key"] == "synthetic-key"
            assert request.headers["content-type"] == "image/jpeg"
            return httpx.Response(200, json={
                "model_id": MODEL_ID, "vector_format": VECTOR_FORMAT,
                "values": [1.0] + [0.0] * 127,
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(working_model)) as client:
            assert await FaceEmbeddingWorker(settings, media, embeddings, store, client).process_one()
        assert len(await embeddings.candidates([asset_id])) == 1
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT status, attempts FROM private_face_embedding_jobs WHERE asset_id=$1::uuid",
                asset_id,
            )
        assert row["status"] == "done" and row["attempts"] == 2
    finally:
        if uploaded:
            store.delete(object_key)
        if recorded:
            await media.mark_deleted(asset_id)
        if reference:
            pool = await reports._db()
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM missing_child_reports WHERE case_reference=$1", reference)
                await conn.execute(
                    "DELETE FROM case_status_events WHERE case_kind='missing' AND case_reference=$1", reference,
                )
        await reports.close()
        await media.close()
        await embeddings.close()
