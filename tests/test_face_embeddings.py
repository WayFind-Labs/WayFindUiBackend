from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from services.face_embedding_repository import MODEL_ID, VECTOR_FORMAT, _validate_vector


ASSET_ID = "00000000-0000-0000-0000-000000000010"
VECTOR = [0.0] * 127 + [1.0]


def test_face_vector_validation_rejects_empty_and_nonfinite_values():
    _validate_vector(VECTOR)
    with pytest.raises(ValueError):
        _validate_vector([0.0] * 128)
    with pytest.raises(ValueError):
        _validate_vector([float("nan")] + VECTOR[1:])


@pytest.mark.asyncio
async def test_face_vector_routes_are_disabled_then_private_and_candidate_limited():
    off = create_app(Settings(_env_file=None))
    async with AsyncClient(transport=ASGITransport(app=off), base_url="http://test") as client:
        assert (await client.post("/api/internal/embeddings/face")).status_code == 404
    app = create_app(Settings(
        _env_file=None, enable_biometric_embeddings=True,
        biometric_worker_key="synthetic-internal-key",
    ))
    app.state.face_embedding_repository.save = AsyncMock()
    app.state.face_embedding_repository.candidates = AsyncMock(return_value=[{
        "asset_id": ASSET_ID, "model_id": MODEL_ID,
        "vector_format": VECTOR_FORMAT, "values": VECTOR,
    }])
    body = {"asset_id": ASSET_ID, "model_id": MODEL_ID,
            "vector_format": VECTOR_FORMAT, "values": VECTOR}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/internal/embeddings/face", json=body)).status_code == 403
        saved = await client.post(
            "/api/internal/embeddings/face", json=body,
            headers={"X-Internal-Key": "synthetic-internal-key"},
        )
        assert saved.status_code == 200
        assert saved.json() == {"status": "stored_encrypted", "asset_id": ASSET_ID}
        assert (await client.post(
            "/api/internal/embeddings/face/candidates", json={"asset_ids": [ASSET_ID]},
        )).status_code == 403
        candidates = await client.post(
            "/api/internal/embeddings/face/candidates", json={"asset_ids": [ASSET_ID]},
            headers={"X-Internal-Key": "synthetic-internal-key"},
        )
        assert candidates.status_code == 200
        assert candidates.json()["vectors"][0]["asset_id"] == ASSET_ID
        assert (await client.post(
            "/api/internal/embeddings/face/candidates",
            json={"asset_ids": [str(uuid4()) for _ in range(21)]},
            headers={"X-Internal-Key": "synthetic-internal-key"},
        )).status_code == 422
