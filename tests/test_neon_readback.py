"""Opt-in live storage check using only synthetic data."""

from uuid import uuid4
import json
import os

import pytest

from app.config import get_settings
from schemas.child import FoundChildReport
from services.child_repository import ChildRepository


@pytest.mark.asyncio
async def test_live_report_readback_and_idempotency():
    if os.environ.get("WAYFIND_RUN_LIVE_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_LIVE_TESTS=1 for live Neon checks")
    settings = get_settings()
    if not settings.database_url:
        pytest.skip("DATABASE_URL is not configured")

    repo = ChildRepository(settings.database_url)
    second_repo = ChildRepository(settings.database_url)
    submission_id = f"synthetic-test-{uuid4()}"
    first = None
    try:
        report = FoundChildReport(
            found_location="Synthetic test location",
            approx_age={"min": 5, "max": 7},
            height={"min_cm": 95, "max_cm": 110},
            gender="female",
            hair_color="black",
            clothing=["red shirt"],
            identifying_features=["glasses"],
            found_at="2026-11-17T10:00:00Z",
            current_circumstances="safe with finder",
            authorities_contacted=False,
            reporter_name="Synthetic Finder",
            reporter_contact="+1 202 555 0131",
            jurisdiction="Example region",
            submission_id=submission_id,
            description="Automated synthetic storage check; no real child",
        )
        first = await repo.submit_found_child(report)
        duplicate = await second_repo.submit_found_child(report)
        status = await second_repo.get_case_status(first.case_reference)
        assert duplicate.case_reference == first.case_reference
        assert status.status == "recorded"
        async with second_repo._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT payload FROM found_child_reports WHERE case_reference=$1", first.case_reference
            )
            stored = json.loads(row["payload"])
            assert stored["received_at"] == first.submitted_at
            assert {**stored, "received_at": None} == report.model_dump(mode="json")
        assert await second_repo.close_found_report(first.case_reference, "reunited")
        assert (await repo.get_case_status(first.case_reference)).status == "not_found"
    finally:
        if second_repo._pool is not None:
            async with second_repo._pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM found_child_reports WHERE submission_id=$1", submission_id
                )
                if first is not None:
                    await conn.execute(
                        "DELETE FROM found_report_closures WHERE case_reference=$1", first.case_reference
                    )
                    await conn.execute(
                        "DELETE FROM case_status_events WHERE case_kind='found' AND case_reference=$1",
                        first.case_reference,
                    )
        await repo.close()
        await second_repo.close()
