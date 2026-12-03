"""Opt-in Neon check with synthetic records and mandatory cleanup."""

import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.config import get_settings
from services.matching_candidate_repository import MatchingCandidateRepository


@pytest.mark.asyncio
async def test_live_active_candidate_page_excludes_closed_and_registrations():
    if os.environ.get("WAYFIND_RUN_LIVE_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_LIVE_TESTS=1 for live Neon checks")
    database_url = get_settings().database_url
    if not database_url:
        pytest.skip("DATABASE_URL is not configured")
    repo = MatchingCandidateRepository(database_url)
    suffix = uuid4().hex[:8].upper()
    missing_ref = f"WF-MISSING-{suffix}"
    found_refs = [f"WF-FOUND-{uuid4().hex[:8].upper()}" for _ in range(3)]
    future = datetime.now(UTC) + timedelta(days=365)
    pool = None
    try:
        pool = await repo._db()
        async with pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO missing_child_reports(case_reference,submission_id,payload,submitted_at,status)
                   VALUES($1,$2,$3::jsonb,$4,'recorded')""",
                missing_ref, f"synthetic-{suffix}",
                json.dumps({"child_name": "Synthetic Child", "reporter_phone": "SECRET"}), future,
            )
            for index, reference in enumerate(found_refs):
                await conn.execute(
                    """INSERT INTO found_child_reports(case_reference,submission_id,payload,submitted_at,status)
                       VALUES($1,$2,$3::jsonb,$4,$5)""",
                    reference, f"synthetic-{reference}",
                    json.dumps({"found_location": "Synthetic Karachi park", "reporter_contact": "SECRET"}),
                    future - timedelta(seconds=index), "closing" if index == 2 else "recorded",
                )
        first = await repo.page_for_missing(missing_ref, limit=1)
        assert first["found_candidates"][0]["case_reference"] == found_refs[0]
        assert first["next_cursor"] is not None
        assert "SECRET" not in str(first)
        second = await repo.page_for_missing(
            missing_ref, limit=1,
            after_submitted_at=datetime.fromisoformat(first["next_cursor"]["submitted_at"]),
            after_reference=first["next_cursor"]["case_reference"],
        )
        assert second["found_candidates"][0]["case_reference"] == found_refs[1]
        assert found_refs[2] not in str(first) + str(second)
        evaluations = await repo.evaluate(missing_ref, found_refs[:2])
        assert len(evaluations) == 2
        assert all(item["evidence"]["calibrated_probability"] is None for item in evaluations)
        assert "SECRET" not in str(evaluations)
        async with pool.acquire() as conn:
            persisted = await conn.fetchval(
                "SELECT COUNT(*) FROM private_match_evaluations WHERE missing_reference=$1", missing_ref,
            )
        assert persisted == 2
        pending = await repo.list_review("pending")
        assert any(item["found_reference"] == found_refs[0] for item in pending)
        decided = await repo.decide(missing_ref, found_refs[0], "triage-v1", "potential")
        assert decided["identity_verified"] is False
        assert decided["contacts_released"] is False
        assert await repo.decide(missing_ref, found_refs[0], "triage-v1", "dismissed") is None
        async with pool.acquire() as conn:
            audit_count = await conn.fetchval(
                "SELECT COUNT(*) FROM private_match_review_events WHERE missing_reference=$1",
                missing_ref,
            )
        assert audit_count == 1
        with pytest.raises(ValueError):
            await repo.evaluate(missing_ref, [found_refs[2]])
        async with pool.acquire() as conn:
            await conn.execute("UPDATE missing_child_reports SET status='closing' WHERE case_reference=$1", missing_ref)
        assert await repo.page_for_missing(missing_ref) is None
        assert await repo.decide(missing_ref, found_refs[1], "triage-v1", "potential") is None
        from services.report_intake_repository import ReportIntakeRepository
        history_repo = ReportIntakeRepository(database_url)
        try:
            history = await history_repo.status_history("missing", missing_ref)
            assert [entry["status"] for entry in history] == ["recorded", "closing"]
        finally:
            await history_repo.close()
    finally:
        if pool is not None:
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM found_child_reports WHERE case_reference=ANY($1::text[])", found_refs)
                await conn.execute("DELETE FROM missing_child_reports WHERE case_reference=$1", missing_ref)
                await conn.execute(
                    "DELETE FROM case_status_events WHERE (case_kind='missing' AND case_reference=$1)"
                    " OR (case_kind='found' AND case_reference=ANY($2::text[]))",
                    missing_ref, found_refs,
                )
        await repo.close()
