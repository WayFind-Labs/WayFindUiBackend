"""Opt-in encrypted uploads tied to the current session's committed report."""

from __future__ import annotations

from typing import Literal
from uuid import uuid4
import hmac

import anyio
import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from app.routes.messages import get_current_session
from services.agent_client import AgentClientError
from services.private_media import (
    EncryptedImage, PrivateMediaError, S3EncryptedImageStore,
    decode_key, decrypt_image, encrypt_image,
)

router = APIRouter(tags=["Private media"])


class PrivateImageReceipt(BaseModel):
    asset_id: str
    status: Literal["stored_encrypted"] = "stored_encrypted"


class PrivateImageSlots(BaseModel):
    stored: list[Literal["face", "left_hand", "right_hand"]]


SCHEMA_TO_KIND = {
    "FoundChildIntakeV1": "found",
    "MissingChildReportV1": "missing",
    "AdvanceChildRegistrationV1": "registration",
}


async def _current_case(request: Request, session_id: str, case_reference: str) -> tuple[str, str]:
    if not await request.app.state.session_store.exists(session_id):
        raise HTTPException(status_code=410, detail="This conversation has expired")
    try:
        snapshot = await request.app.state.agent_client.get_snapshot(session_id)
    except AgentClientError as exc:
        raise HTTPException(status_code=502, detail="Report verification is unavailable") from exc
    committed = next((item for item in snapshot if item.type == "submission_complete"
                      and item.record_id == case_reference and item.schema_version in SCHEMA_TO_KIND), None)
    if committed is None:
        raise HTTPException(status_code=409, detail="Confirm a report before adding a private image")
    return SCHEMA_TO_KIND[committed.schema_version], committed.record_id


@router.get("/sessions/{session_id}/private/images", response_model=PrivateImageSlots)
async def list_private_image_slots(
    session_id: str, request: Request, response: Response, case_reference: str,
    current_session: str = Depends(get_current_session),
) -> PrivateImageSlots:
    if session_id != current_session:
        raise HTTPException(status_code=403, detail="Session does not match the access token")
    case_kind, reference = await _current_case(request, session_id, case_reference)
    stored = await request.app.state.private_media_repository.list_active_kinds_for_case(case_kind, reference)
    response.headers["Cache-Control"] = "no-store"
    return PrivateImageSlots(stored=stored)


@router.post("/sessions/{session_id}/private/images", response_model=PrivateImageReceipt)
async def upload_private_image(
    session_id: str,
    request: Request,
    image_kind: Literal["face", "left_hand", "right_hand"],
    case_reference: str,
    acknowledged: bool = Header(False, alias="X-Privacy-Acknowledged"),
    current_session: str = Depends(get_current_session),
) -> PrivateImageReceipt:
    if session_id != current_session:
        raise HTTPException(status_code=403, detail="Session does not match the access token")
    if not acknowledged:
        raise HTTPException(status_code=422, detail="Image privacy acknowledgement is required")
    settings = request.app.state.settings
    if not all((settings.media_encryption_key, settings.media_encryption_key_id,
                settings.media_s3_endpoint, settings.media_s3_bucket,
                settings.media_s3_access_key, settings.media_s3_secret_key)):
        raise HTTPException(status_code=503, detail="Private image storage is unavailable")
    try:
        decode_key(settings.media_encryption_key)
    except PrivateMediaError as exc:
        raise HTTPException(status_code=503, detail="Private image storage is unavailable") from exc
    await request.app.state.rate_limiter.check_image(session_id)
    case_kind, reference = await _current_case(request, session_id, case_reference)
    if not await request.app.state.private_media_repository.case_accepts_media(case_kind, reference):
        raise HTTPException(status_code=409, detail="This report cannot accept images")
    if image_kind in await request.app.state.private_media_repository.list_active_kinds_for_case(case_kind, reference):
        raise HTTPException(status_code=409, detail="This image slot has already been filled")
    if request.headers.get("content-type", "") not in settings.allowed_image_types:
        raise HTTPException(status_code=422, detail="Unsupported image type")
    raw = await request.body()
    asset_id = str(uuid4())
    try:
        encrypted = encrypt_image(raw, settings.media_encryption_key, asset_id)
        store = S3EncryptedImageStore(
            endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
            access_key=settings.media_s3_access_key,
            secret_key=settings.media_s3_secret_key,
        )
    except PrivateMediaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not await request.app.state.session_store.touch(session_id):
        raise HTTPException(status_code=410, detail="This conversation has expired")
    object_key = f"private-media/v1/{asset_id}"
    try:
        await anyio.to_thread.run_sync(store.put, object_key, encrypted)
        try:
            await request.app.state.private_media_repository.record(
                asset_id=asset_id, case_kind=case_kind, case_reference=reference,
                image_kind=image_kind, object_key=object_key,
                encryption_version=encrypted.version, key_id=settings.media_encryption_key_id,
                nonce=encrypted.nonce, width=encrypted.width, height=encrypted.height,
                schedule_embedding=settings.enable_biometric_embeddings,
            )
        except Exception as exc:
            await anyio.to_thread.run_sync(store.delete, object_key)
            if isinstance(exc, asyncpg.UniqueViolationError):
                raise HTTPException(status_code=409, detail="This image slot has already been filled") from exc
            raise
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not store the private image") from exc
    return PrivateImageReceipt(asset_id=asset_id)


@router.delete("/admin/private-media/{asset_id}")
async def delete_private_image(
    asset_id: str, request: Request, x_admin_key: str | None = Header(default=None),
) -> dict[str, str]:
    settings = request.app.state.settings
    if not settings.admin_api_key or not x_admin_key or not hmac.compare_digest(settings.admin_api_key, x_admin_key):
        raise HTTPException(status_code=403, detail="Admin authorization required")
    try:
        from uuid import UUID
        UUID(asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Image not found") from exc
    asset = await request.app.state.private_media_repository.get_active(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Image not found")
    if not all((settings.media_s3_endpoint, settings.media_s3_bucket,
                settings.media_s3_access_key, settings.media_s3_secret_key)):
        raise HTTPException(status_code=503, detail="Private image storage is unavailable")
    try:
        store = S3EncryptedImageStore(
            endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
            access_key=settings.media_s3_access_key,
            secret_key=settings.media_s3_secret_key,
        )
        await anyio.to_thread.run_sync(store.delete, asset["object_key"])
        await request.app.state.private_media_repository.mark_deleted(asset_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not delete the private image") from exc
    return {"status": "deleted"}


@router.get("/admin/private-media/{asset_id}")
async def read_private_image(
    asset_id: str, request: Request, x_admin_key: str | None = Header(default=None),
) -> Response:
    settings = request.app.state.settings
    if not settings.admin_api_key or not x_admin_key or not hmac.compare_digest(settings.admin_api_key, x_admin_key):
        raise HTTPException(status_code=403, detail="Admin authorization required")
    try:
        from uuid import UUID
        UUID(asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Image not found") from exc
    asset = await request.app.state.private_media_repository.get_active(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Image not found")
    decryption_key = (
        settings.media_encryption_key if asset["key_id"] == settings.media_encryption_key_id
        else settings.media_decryption_keys.get(asset["key_id"])
    )
    if not decryption_key:
        raise HTTPException(status_code=503, detail="Image encryption key is unavailable")
    try:
        store = S3EncryptedImageStore(
            endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
            access_key=settings.media_s3_access_key,
            secret_key=settings.media_s3_secret_key,
        )
        ciphertext = await anyio.to_thread.run_sync(store.get, asset["object_key"])
        image = EncryptedImage(
            ciphertext=ciphertext, nonce=bytes(asset["nonce"]),
            version=asset["encryption_version"], width=asset["width"],
            height=asset["height"],
        )
        plaintext = decrypt_image(image, decryption_key, asset_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not read the private image") from exc
    return Response(
        content=plaintext, media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
