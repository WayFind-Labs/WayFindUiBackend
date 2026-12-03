"""Internal matching input; never exposed to the public browser."""

import hmac
from datetime import datetime

from fastapi import APIRouter, Header, HTTPException, Query, Request


router = APIRouter(prefix="/internal/matching", tags=["Internal"])


@router.get("/missing/{reference}/found-candidates")
async def found_candidates(
    reference: str, request: Request,
    x_internal_key: str | None = Header(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    after_submitted_at: datetime | None = None,
    after_reference: str | None = None,
) -> dict:
    key = request.app.state.settings.shelter_backend_api_key
    if not key or key == "changeme-dev-secret" or not x_internal_key or not hmac.compare_digest(x_internal_key, key):
        raise HTTPException(status_code=403, detail="Internal service authorization required")
    if (after_submitted_at is None) != (after_reference is None):
        raise HTTPException(status_code=422, detail="Both cursor fields are required")
    if after_submitted_at is not None and after_submitted_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="Cursor timestamp needs a timezone")
    result = await request.app.state.matching_candidate_repository.page_for_missing(
        reference, limit=limit, after_submitted_at=after_submitted_at,
        after_reference=after_reference,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Active missing report not found")
    return result
