"""Internal report-only intake endpoints; private fields never enter public routes."""

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from schemas.report_intake import AdvanceChildRegistrationV1, IntakeReceipt, MissingChildReportV1
from services.report_intake_repository import ReportIntakeRepository

router = APIRouter(prefix="/internal/intake", tags=["Internal"])


def authorized_repository(request: Request, x_internal_key: str | None = Header(default=None)) -> ReportIntakeRepository:
    key = request.app.state.settings.shelter_backend_api_key
    if not key or key == "changeme-dev-secret" or not x_internal_key or not hmac.compare_digest(x_internal_key, key):
        raise HTTPException(status_code=403, detail="Internal service authorization required")
    return request.app.state.report_intake_repository


@router.post("/missing", response_model=IntakeReceipt)
async def submit_missing(
    report: MissingChildReportV1,
    repo: ReportIntakeRepository = Depends(authorized_repository),
) -> IntakeReceipt:
    try:
        return await repo.submit_missing(report)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/registration", response_model=IntakeReceipt)
async def submit_registration(
    report: AdvanceChildRegistrationV1,
    repo: ReportIntakeRepository = Depends(authorized_repository),
) -> IntakeReceipt:
    try:
        return await repo.submit_registration(report)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{kind}/{reference}")
async def readback(
    kind: str,
    reference: str,
    repo: ReportIntakeRepository = Depends(authorized_repository),
) -> dict:
    if kind not in {"missing", "registration"}:
        raise HTTPException(status_code=404, detail="Report not found")
    report = await repo.readback(kind, reference)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return report
