"""Opt-in synthetic Neon verification for the two report-only journeys."""

import os
from uuid import uuid4

import pytest

from app.config import get_settings
from schemas.report_intake import AdvanceChildRegistrationV1, MissingChildReportV1
from services.report_intake_repository import ReportIntakeRepository


@pytest.mark.asyncio
async def test_live_neon_report_only_intakes_survive_new_repository():
    if os.environ.get("WAYFIND_RUN_LIVE_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_LIVE_TESTS=1 for live Neon checks")
    database_url = get_settings().database_url
    if not database_url:
        pytest.skip("DATABASE_URL is not configured")

    first_repo = ReportIntakeRepository(database_url)
    second_repo = ReportIntakeRepository(database_url)
    unique = uuid4().hex
    missing_id = f"synthetic-missing-{unique}"
    registration_id = f"synthetic-registration-{unique}"
    missing_receipt = registration_receipt = None
    try:
        missing = MissingChildReportV1(
            submission_id=missing_id,
            reporter_name="Synthetic Guardian",
            reporter_phone="+92 300 1234567",
            relationship_to_child="guardian",
            child_name="Synthetic Child",
            last_seen_location="Synthetic Karachi park",
            last_seen_time_unknown=True,
            confirmation=True,
        )
        registration = AdvanceChildRegistrationV1(
            submission_id=registration_id,
            guardian_name="Synthetic Guardian",
            guardian_phone="+92 300 1234567",
            child_name="Synthetic Child",
            child_age=7,
            confirmation=True,
        )
        missing_receipt = await first_repo.submit_missing(missing)
        registration_receipt = await first_repo.submit_registration(registration)
        assert (await second_repo.submit_missing(missing)).case_reference == missing_receipt.case_reference
        assert (await second_repo.submit_registration(registration)).case_reference == registration_receipt.case_reference

        saved_missing = await second_repo.readback("missing", missing_receipt.case_reference)
        saved_registration = await second_repo.readback("registration", registration_receipt.case_reference)
        assert any(row["case_reference"] == missing_receipt.case_reference
                   for row in await second_repo.list_active("missing"))
        assert any(row["case_reference"] == registration_receipt.case_reference
                   for row in await second_repo.list_active("registration"))
        assert saved_missing["report"]["reporter_phone"] == missing.reporter_phone
        assert saved_registration["report"]["guardian_phone"] == registration.guardian_phone
        assert saved_missing["status"] == "recorded"
        assert saved_registration["status"] == "registered_safe"
    finally:
        pool = await first_repo._db()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM missing_child_reports WHERE submission_id=$1", missing_id)
            await conn.execute("DELETE FROM advance_child_registrations WHERE submission_id=$1", registration_id)
            await conn.execute("DELETE FROM case_status_events WHERE case_reference=ANY($1::text[])",
                               [receipt.case_reference for receipt in (missing_receipt, registration_receipt)
                                if receipt is not None])
        await first_repo.close()
        await second_repo.close()


@pytest.mark.asyncio
async def test_live_neon_report_only_closure_removes_child_details():
    if os.environ.get("WAYFIND_RUN_LIVE_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_LIVE_TESTS=1 for live Neon checks")
    database_url = get_settings().database_url
    if not database_url:
        pytest.skip("DATABASE_URL is not configured")
    repo = ReportIntakeRepository(database_url)
    unique = uuid4().hex
    refs = []
    try:
        missing = await repo.submit_missing(MissingChildReportV1(
            submission_id=f"synthetic-close-missing-{unique}",
            reporter_name="Synthetic Guardian", reporter_phone="+92 300 1234567",
            relationship_to_child="guardian", child_name="Synthetic Child",
            last_seen_location="Synthetic Karachi park", last_seen_time_unknown=True,
            confirmation=True,
        ))
        refs.append(("missing", missing.case_reference))
        registration = await repo.submit_registration(AdvanceChildRegistrationV1(
            submission_id=f"synthetic-close-register-{unique}",
            guardian_name="Synthetic Guardian", guardian_phone="+92 300 1234567",
            child_name="Synthetic Child", child_age=7, confirmation=True,
        ))
        refs.append(("registration", registration.case_reference))
        for kind, reference in refs:
            assert await repo.begin_closure(kind, reference)
            assert await repo.begin_closure(kind, reference)  # retry after a cleanup interruption
            assert await repo.finish_closure(kind, reference, "withdrawn" if kind == "registration" else "reunited")
            assert await repo.readback(kind, reference) is None
        pool = await repo._db()
        async with pool.acquire() as conn:
            count = await conn.fetchval(
                "SELECT COUNT(*) FROM report_only_closures WHERE case_reference=ANY($1::text[])",
                [reference for _, reference in refs],
            )
        assert count == 2
    finally:
        pool = await repo._db()
        async with pool.acquire() as conn:
            for kind, reference in refs:
                table = "missing_child_reports" if kind == "missing" else "advance_child_registrations"
                await conn.execute(f"DELETE FROM {table} WHERE case_reference=$1", reference)
                await conn.execute(
                    "DELETE FROM report_only_closures WHERE case_kind=$1 AND case_reference=$2",
                    kind, reference,
                )
                await conn.execute(
                    "DELETE FROM case_status_events WHERE case_kind=$1 AND case_reference=$2",
                    kind, reference,
                )
        await repo.close()
