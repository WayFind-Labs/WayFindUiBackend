"""Private embedding writes and candidate-limited readback for later case review."""

import hmac
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from services.face_embedding_repository import MODEL_ID, VECTOR_FORMAT

router = APIRouter(prefix="/internal/embeddings/face", tags=["Internal"])


class FaceVectorWrite(BaseModel):
    asset_id: UUID
    model_id: Literal[MODEL_ID]
    vector_format: Literal[VECTOR_FORMAT]
    values: list[float] = Field(min_length=128, max_length=128)


class CandidateVectorRequest(BaseModel):
    asset_ids: list[UUID] = Field(min_length=1, max_length=20)


def _require_internal(request: Request, key: str | None) -> None:
    expected = request.app.state.settings.biometric_worker_key
    if not expected or not key or not hmac.compare_digest(expected, key):
        raise HTTPException(status_code=403, detail="Internal authorization required")


@router.post("")
async def store_face_vector(
    body: FaceVectorWrite, request: Request, x_internal_key: str | None = Header(default=None),
) -> dict[str, str]:
    _require_internal(request, x_internal_key)
    try:
        await request.app.state.face_embedding_repository.save(
            str(body.asset_id), body.model_id, body.vector_format, body.values,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Private vector storage is unavailable") from exc
    return {"status": "stored_encrypted", "asset_id": str(body.asset_id)}


@router.post("/candidates")
async def read_candidate_vectors(
    body: CandidateVectorRequest, request: Request,
    x_internal_key: str | None = Header(default=None),
) -> dict:
    _require_internal(request, x_internal_key)
    try:
        vectors = await request.app.state.face_embedding_repository.candidates(
            [str(asset_id) for asset_id in body.asset_ids]
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Private vector readback is unavailable") from exc
    return {"model_id": MODEL_ID, "vectors": vectors}
