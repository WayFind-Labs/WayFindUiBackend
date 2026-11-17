"""
app/routes/children.py
Public endpoints for searching missing child candidates and submitting found child reports.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from schemas.child import (
    CandidateSearchResult,
    FoundChildReport,
    FoundChildSubmissionResult,
    SearchChildrenRequest,
)
from services.child_repository import ChildRepository

router = APIRouter(prefix="/children", tags=["Children"])
found_router = APIRouter(prefix="/internal/children", tags=["Internal"])


def get_child_repository(request: Request) -> ChildRepository:
    return request.app.state.child_repository


@router.post("/search", response_model=CandidateSearchResult)
async def search_children(
    body: SearchChildrenRequest,
    repo: ChildRepository = Depends(get_child_repository),
) -> CandidateSearchResult:
    """Search for matching candidate records using temporal windowing and attribute scoring."""
    return await repo.search_candidates(
        criteria=body.criteria,
        max_results=body.max_results,
    )


@found_router.post("/found", response_model=FoundChildSubmissionResult)
async def submit_found_child(
    body: FoundChildReport,
    request: Request,
    x_internal_key: str | None = Header(default=None),
    repo: ChildRepository = Depends(get_child_repository),
) -> FoundChildSubmissionResult:
    """Submit a report for a found unaccompanied child."""
    configured_key = request.app.state.settings.shelter_backend_api_key
    if configured_key == "changeme-dev-secret" or not x_internal_key or x_internal_key != configured_key:
        raise HTTPException(status_code=403, detail="Internal service authorization required")
    return await repo.submit_found_child(report=body)
