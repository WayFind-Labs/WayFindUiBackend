"""Private report review for the sole MVP administrator."""

import hmac
from typing import Literal

import anyio

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from services.private_media import S3EncryptedImageStore

router = APIRouter(prefix="/admin/reports", tags=["Admin"])
intake_router = APIRouter(prefix="/admin/intake", tags=["Admin"])
matches_router = APIRouter(prefix="/admin/matches", tags=["Admin"])
history_router = APIRouter(prefix="/admin/cases", tags=["Admin"])


class Resolution(BaseModel):
    outcome: Literal["relocated", "reunited"]


class IntakeResolution(BaseModel):
    outcome: Literal["reunited", "closed", "withdrawn"]


class MatchDecision(BaseModel):
    decision: Literal["dismissed", "potential"]


def _require_admin(request: Request, key: str | None) -> None:
    configured = request.app.state.settings.admin_api_key
    if not configured or not key or not hmac.compare_digest(configured, key):
        raise HTTPException(status_code=403, detail="Admin authorization required")


async def _purge_images(request: Request, kind: str, reference: str) -> None:
    assets = await request.app.state.private_media_repository.list_active_for_case(kind, reference)
    if not assets:
        return
    settings = request.app.state.settings
    if not all((settings.media_s3_endpoint, settings.media_s3_bucket,
                settings.media_s3_access_key, settings.media_s3_secret_key)):
        raise HTTPException(status_code=503, detail="Private image cleanup is unavailable")
    try:
        store = S3EncryptedImageStore(
            endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
            access_key=settings.media_s3_access_key,
            secret_key=settings.media_s3_secret_key,
        )
        for asset in assets:
            await anyio.to_thread.run_sync(store.delete, asset["object_key"])
            await request.app.state.private_media_repository.mark_deleted(str(asset["asset_id"]))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Private image cleanup failed; retry closure") from exc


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
    reference = case_reference.strip().upper()
    if not await request.app.state.child_repository.begin_found_closure(reference):
        raise HTTPException(status_code=404, detail="Report not found")
    await _purge_images(request, "found", reference)
    if not await request.app.state.child_repository.close_found_report(case_reference, resolution.outcome):
        raise HTTPException(status_code=404, detail="Report not found")
    return {"status": resolution.outcome, "case_reference": case_reference.strip().upper()}


@intake_router.delete("/{kind}/{case_reference}")
async def close_report_only_intake(
    kind: Literal["missing", "registration"], case_reference: str,
    resolution: IntakeResolution, request: Request,
    x_admin_key: str | None = Header(default=None),
) -> dict:
    _require_admin(request, x_admin_key)
    allowed = {"missing": {"reunited", "closed"}, "registration": {"withdrawn"}}
    if resolution.outcome not in allowed[kind]:
        raise HTTPException(status_code=422, detail="Outcome is invalid for this record type")
    reference = case_reference.strip().upper()
    repo = request.app.state.report_intake_repository
    if not await repo.begin_closure(kind, reference):
        raise HTTPException(status_code=404, detail="Report not found")
    await _purge_images(request, kind, reference)
    if not await repo.finish_closure(kind, reference, resolution.outcome):
        raise HTTPException(status_code=404, detail="Report not found")
    return {"status": resolution.outcome, "case_reference": reference}


@intake_router.get("/{kind}")
async def list_report_only_intakes(
    kind: Literal["missing", "registration"], request: Request,
    x_admin_key: str | None = Header(default=None),
) -> list[dict]:
    _require_admin(request, x_admin_key)
    return await request.app.state.report_intake_repository.list_active(kind)


@intake_router.get("/{kind}/{case_reference}")
async def read_report_only_intake(
    kind: Literal["missing", "registration"], case_reference: str, request: Request,
    x_admin_key: str | None = Header(default=None),
) -> dict:
    _require_admin(request, x_admin_key)
    report = await request.app.state.report_intake_repository.readback(kind, case_reference)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return report


@history_router.get("/{kind}/{case_reference}/history")
async def case_history(
    kind: Literal["found", "missing", "registration"], case_reference: str,
    request: Request, x_admin_key: str | None = Header(default=None),
) -> dict:
    _require_admin(request, x_admin_key)
    events = await request.app.state.report_intake_repository.status_history(kind, case_reference)
    if not events:
        raise HTTPException(status_code=404, detail="Case history not found")
    return {"case_kind": kind, "case_reference": case_reference.strip().upper(),
            "events": events}


@matches_router.get("")
async def list_match_reviews(
    request: Request, status: Literal["pending", "potential", "dismissed"] = "pending",
    x_admin_key: str | None = Header(default=None),
) -> list[dict]:
    _require_admin(request, x_admin_key)
    return await request.app.state.matching_candidate_repository.list_review(status)


@matches_router.post("/{missing_reference}/{found_reference}/{evidence_version}/decision")
async def decide_match_review(
    missing_reference: str, found_reference: str, evidence_version: str,
    body: MatchDecision, request: Request, x_admin_key: str | None = Header(default=None),
) -> dict:
    _require_admin(request, x_admin_key)
    try:
        result = await request.app.state.matching_candidate_repository.decide(
            missing_reference, found_reference, evidence_version, body.decision,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=409, detail="Pending evaluation not found")
    return result
