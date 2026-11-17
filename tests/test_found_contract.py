from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from schemas.child import FoundChildReport
from services.child_repository import ChildRepository


def test_found_intake_rejects_legacy_and_unknown_fields():
    report = FoundChildReport(found_location="Market", approx_age={"min": 5, "max": 7})
    assert report.model_dump()["approx_age"] == {"exact": None, "min": 5, "max": 7}
    with pytest.raises(ValidationError):
        FoundChildReport(found_location="Market", estimated_age=6)
    with pytest.raises(ValidationError):
        FoundChildReport(found_location="Market", schema_version="FutureVersion")


@pytest.mark.asyncio
async def test_database_failure_never_returns_receipt():
    repo = ChildRepository()
    repo._db = AsyncMock(side_effect=ConnectionError("database unavailable"))
    with pytest.raises(ConnectionError):
        await repo.submit_found_child(FoundChildReport(found_location="Market"))
    assert not any(ref.startswith("WF-FOUND-") for ref in repo._cases)


@pytest.mark.asyncio
async def test_unconfigured_database_never_returns_receipt():
    repo = ChildRepository()
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        await repo.submit_found_child(FoundChildReport(found_location="Market"))
