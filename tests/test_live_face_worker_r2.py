"""Opt-in adult sample rehearsal across R2, Neon, worker and private model HTTP."""

import os
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from schemas.report_intake import MissingChildReportV1
from services.face_embedding_repository import FaceEmbeddingRepository
from services.face_embedding_worker import FaceEmbeddingWorker
from services.private_media import S3EncryptedImageStore, encrypt_image
from services.private_media_repository import PrivateMediaRepository
from services.report_intake_repository import ReportIntakeRepository


@pytest.mark.asyncio
async def test_live_face_worker_from_encrypted_r2_to_private_vector():
    if os.environ.get("WAYFIND_RUN_R2_BIOMETRIC_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_R2_BIOMETRIC_TESTS=1 with adult sample and private model")
    image_path = os.environ.get("WAYFIND_TEST_ADULT_FACE_PATH", "")
    service_url = os.environ.get("WAYFIND_TEST_BIOMETRIC_SERVICE_URL", "")
    service_key = os.environ.get("WAYFIND_TEST_BIOMETRIC_API_KEY", "")
    if not all((image_path, service_url, service_key)):
        pytest.skip("Adult sample, private model URL and key are required")
    from pathlib import Path
    settings = Settings(
        enable_biometric_embeddings=True, biometric_service_url=service_url,
        biometric_api_key=service_key,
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
    object_key = f"synthetic-worker/{asset_id}.bin"
    reference = None
    uploaded = False
    recorded = False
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
            submission_id=f"synthetic-worker-{uuid4()}",
            reporter_name="Synthetic Guardian", reporter_phone="+92 300 1234567",
            relationship_to_child="guardian", child_name="Synthetic Test Record",
            last_seen_location="Synthetic Test Park", last_seen_time_unknown=True,
            confirmation=True,
        ))
        reference = receipt.case_reference
        encrypted = encrypt_image(Path(image_path).read_bytes(), settings.media_encryption_key, asset_id)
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
        async with httpx.AsyncClient(timeout=30) as client:
            worker = FaceEmbeddingWorker(settings, media, embeddings, store, client)
            assert await worker.process_one()
        vectors = await embeddings.candidates([asset_id])
        assert len(vectors) == 1 and len(vectors[0]["values"]) == 128
        assert abs(sum(value * value for value in vectors[0]["values"]) - 1) < 0.02
        async with pool.acquire() as conn:
            status = await conn.fetchval(
                "SELECT status FROM private_face_embedding_jobs WHERE asset_id=$1::uuid", asset_id,
            )
        assert status == "done"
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
