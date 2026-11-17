"""Private report review for the sole MVP administrator."""

import hmac
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

router = APIRouter(prefix="/admin/reports", tags=["Admin"])


class Resolution(BaseModel):
    outcome: Literal["relocated", "reunited"]


def _require_admin(request: Request, key: str | None) -> None:
    configured = request.app.state.settings.admin_api_key
    if not configured or not key or not hmac.compare_digest(configured, key):
        raise HTTPException(status_code=403, detail="Admin authorization required")


@router.get("")
async def list_reports(request: Request, x_admin_key: str | None = Header(default=None)) -> list[dict]:
    _require_admin(request, x_admin_key)
    return await request.app.state.child_repository.list_found_reports()


@router.delete("/{case_reference}")
async def close_report(
    case_reference: str, resolution: Resolution, request: Request,
    x_admin_key: str | None = Header(default=None)
) -> dict:
    _require_admin(request, x_admin_key)
    if not await request.app.state.child_repository.close_found_report(case_reference, resolution.outcome):
        raise HTTPException(status_code=404, detail="Report not found")
    return {"status": resolution.outcome, "case_reference": case_reference.strip().upper()}
