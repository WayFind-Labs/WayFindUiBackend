"""Internal matching input; never exposed to the public browser."""

import hmac
from datetime import datetime

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field


router = APIRouter(prefix="/internal/matching", tags=["Internal"])


class EvaluationRequest(BaseModel):
    found_references: list[str] = Field(min_length=1, max_length=20)


def _require_internal(request: Request, key: str | None) -> None:
    expected = request.app.state.settings.shelter_backend_api_key
    if not expected or expected == "changeme-dev-secret" or not key or not hmac.compare_digest(key, expected):
        raise HTTPException(status_code=403, detail="Internal service authorization required")


@router.get("/missing/{reference}/found-candidates")
async def found_candidates(
    reference: str, request: Request,
    x_internal_key: str | None = Header(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    after_submitted_at: datetime | None = None,
    after_reference: str | None = None,
) -> dict:
    _require_internal(request, x_internal_key)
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


@router.post("/missing/{reference}/evaluate")
async def evaluate_candidates(
    reference: str, body: EvaluationRequest, request: Request,
    x_internal_key: str | None = Header(default=None),
) -> dict:
    _require_internal(request, x_internal_key)
    face_repository = (request.app.state.face_embedding_repository
                       if request.app.state.settings.enable_biometric_embeddings else None)
    try:
        results = await request.app.state.matching_candidate_repository.evaluate(
            reference, body.found_references, face_repository=face_repository,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if results is None:
        raise HTTPException(status_code=404, detail="Active missing report not found")
    return {"missing_reference": reference.strip().upper(), "evaluations": results}
