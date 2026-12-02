from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app
from schemas.report_intake import AdvanceChildRegistrationV1, MissingChildReportV1
from services.report_intake_repository import ReportIntakeRepository


MISSING = {
    "submission_id": "missing-synthetic-001",
    "reporter_name": "Synthetic Guardian",
    "reporter_phone": "+92 300 1234567",
    "relationship_to_child": "guardian",
    "child_name": "Synthetic Child",
    "last_seen_location": "Synthetic Karachi park",
    "last_seen_time_unknown": True,
    "confirmation": True,
}

REGISTRATION = {
    "submission_id": "register-synthetic-001",
    "guardian_name": "Synthetic Guardian",
    "guardian_phone": "+92 300 1234567",
    "child_name": "Synthetic Child",
    "child_age": 7,
    "confirmation": True,
}


def test_report_contracts_require_confirmed_meaningful_data():
    assert MissingChildReportV1(**MISSING).last_seen_time_unknown
    assert MissingChildReportV1(**{**MISSING, "last_seen_time_unknown": False, "last_seen_time_description": "about an hour ago"}).last_seen_time_description == "about an hour ago"
    assert AdvanceChildRegistrationV1(**REGISTRATION).child_age == 7
    for payload in (
        {**MISSING, "confirmation": False},
        {**MISSING, "child_name": None},
        {**MISSING, "last_seen_time_unknown": False},
        {**MISSING, "reporter_phone": "123"},
    ):
        with pytest.raises(ValidationError):
            MissingChildReportV1(**payload)
    with pytest.raises(ValidationError):
        AdvanceChildRegistrationV1(**{**REGISTRATION, "child_age": None})


@pytest.mark.asyncio
async def test_internal_routes_require_key_and_never_echo_private_data():
    app = create_app(Settings(_env_file=None, shelter_backend_api_key="synthetic-private-key"))
    now = datetime.now(UTC)
    app.state.report_intake_repository.submit_missing = AsyncMock(return_value={
        "case_reference": "WF-MISSING-12345678", "submitted_at": now.isoformat(),
        "status": "recorded", "message": "Recorded.",
    })
    app.state.report_intake_repository.submit_registration = AsyncMock(return_value={
        "case_reference": "WF-REGISTER-12345678", "submitted_at": now.isoformat(),
        "status": "registered_safe", "message": "Recorded.",
    })
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/internal/intake/missing", json=MISSING)).status_code == 403
        missing = await client.post("/api/internal/intake/missing", json=MISSING, headers={"X-Internal-Key": "synthetic-private-key"})
        registered = await client.post("/api/internal/intake/registration", json=REGISTRATION, headers={"X-Internal-Key": "synthetic-private-key"})
        assert missing.status_code == registered.status_code == 200
        assert missing.json()["case_reference"] == "WF-MISSING-12345678"
        assert registered.json()["case_reference"] == "WF-REGISTER-12345678"
        assert "reporter_phone" not in missing.text
        assert "guardian_phone" not in registered.text
        assert (await client.get("/api/internal/intake/missing/WF-MISSING-12345678")).status_code == 403
        assert (await client.post("/api/guardians/register-child", json=REGISTRATION)).status_code == 404


class _Acquire:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, *_):
        return False


class _Pool:
    def __init__(self):
        self.rows = {}
        self.queries = []

    def acquire(self):
        return _Acquire(self)

    async def fetchrow(self, query, *args):
        self.queries.append(query)
        if query.lstrip().startswith("INSERT"):
            reference, submission_id, payload, submitted_at, status = args
            if submission_id in self.rows and self.rows[submission_id]["payload"] != payload:
                return None
            return self.rows.setdefault(submission_id, {
                "case_reference": reference, "payload": payload,
                "submitted_at": submitted_at, "status": status,
            })
        reference = args[0]
        return next((row for row in self.rows.values() if row["case_reference"] == reference), None)


@pytest.mark.asyncio
async def test_retry_returns_one_receipt_and_private_readback():
    repo = ReportIntakeRepository("synthetic-database")
    repo.pool = _Pool()
    report = MissingChildReportV1(**MISSING)
    first = await repo.submit_missing(report)
    second = await repo.submit_missing(report)
    assert first.case_reference == second.case_reference
    assert len(repo.pool.rows) == 1
    readback = await repo.readback("missing", first.case_reference)
    assert readback["report"]["reporter_phone"] == MISSING["reporter_phone"]
    assert "missing_child_reports" in repo.pool.queries[0]
    assert "advance_child_registrations" not in repo.pool.queries[0]
    with pytest.raises(ValueError, match="different report details"):
        await repo.submit_missing(report.model_copy(update={"clothing": "blue shirt"}))
