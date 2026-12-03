"""Opt-in synthetic Neon check; no child image or real biometric is used."""

import os
from base64 import b64encode
from uuid import uuid4

import pytest

from app.config import Settings, get_settings
from schemas.report_intake import MissingChildReportV1
from services.face_embedding_repository import FaceEmbeddingRepository, MODEL_ID, VECTOR_FORMAT
from services.private_media_repository import PrivateMediaRepository
from services.report_intake_repository import ReportIntakeRepository


@pytest.mark.asyncio
async def test_live_synthetic_face_vector_encryption_and_deletion():
    if os.environ.get("WAYFIND_RUN_LIVE_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_LIVE_TESTS=1 for synthetic Neon storage")
    database_url = get_settings().database_url
    if not database_url:
        pytest.skip("DATABASE_URL is not configured")
    settings = Settings(
        _env_file=None, database_url=database_url,
        media_encryption_key=b64encode(bytes(range(32))).decode(),
        media_encryption_key_id="synthetic-key",
    )
    reports = ReportIntakeRepository(database_url)
    media = PrivateMediaRepository(database_url)
    embeddings = FaceEmbeddingRepository(settings)
    asset_id = str(uuid4())
    submission_id = f"synthetic-vector-{uuid4()}"
    reference = None
    try:
        receipt = await reports.submit_missing(MissingChildReportV1(
            submission_id=submission_id, reporter_name="Synthetic Guardian",
            reporter_phone="+92 300 1234567", relationship_to_child="guardian",
            child_name="Synthetic Child", last_seen_location="Synthetic Test Park",
            last_seen_time_unknown=True, confirmation=True,
        ))
        reference = receipt.case_reference
        await media.record(
            asset_id=asset_id, case_kind="missing", case_reference=reference,
            image_kind="face", object_key=f"synthetic-test/{asset_id}",
            encryption_version=1, key_id="synthetic-key", nonce=b"123456789012",
            width=100, height=100, schedule_embedding=True,
        )
        job = await embeddings.claim_job()
        assert job and job["asset_id"] == asset_id and job["attempts"] == 1
        values = [0.0] * 127 + [1.0]
        await embeddings.save(asset_id, MODEL_ID, VECTOR_FORMAT, values)
        assert await embeddings.finish_job(asset_id, job["lease_token"], success=True)
        result = await embeddings.candidates([asset_id])
        assert len(result) == 1 and result[0]["values"] == values
        pool = await embeddings._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT ciphertext FROM private_face_embeddings WHERE asset_id=$1::uuid", asset_id,
            )
            assert row and bytes(row["ciphertext"]) != bytes(128 * 4)
        await media.mark_deleted(asset_id)
        assert await embeddings.candidates([asset_id]) == []
        async with pool.acquire() as conn:
            assert not await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM private_face_embedding_jobs WHERE asset_id=$1::uuid)", asset_id,
            )
    finally:
        pool = await reports._db()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM private_face_embeddings WHERE asset_id=$1::uuid", asset_id)
            await conn.execute("DELETE FROM private_media_assets WHERE asset_id=$1::uuid", asset_id)
            if reference:
                await conn.execute("DELETE FROM missing_child_reports WHERE case_reference=$1", reference)
                await conn.execute("DELETE FROM case_status_events WHERE case_kind='missing' AND case_reference=$1", reference)
        await reports.close()
        await media.close()
        await embeddings.close()
