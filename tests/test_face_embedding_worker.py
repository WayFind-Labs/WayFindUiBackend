from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image

from app.config import Settings
from services.face_embedding_repository import MODEL_ID, VECTOR_FORMAT
from services.face_embedding_worker import FaceEmbeddingWorker
from services.private_media import encrypt_image


ASSET_ID = "00000000-0000-0000-0000-000000000020"
KEY = b64encode(bytes(range(32))).decode()


def private_asset():
    buffer = BytesIO()
    Image.new("RGB", (100, 100), color="blue").save(buffer, format="JPEG")
    encrypted = encrypt_image(buffer.getvalue(), KEY, ASSET_ID)
    return encrypted, {
        "image_kind": "face", "object_key": "synthetic/face",
        "key_id": "synthetic-key", "nonce": encrypted.nonce,
        "encryption_version": encrypted.version, "width": encrypted.width,
        "height": encrypted.height,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("model_status,expected_code", [(200, None), (422, "no_face"), (503, "model")])
async def test_worker_records_success_or_retry_without_plaintext_storage(model_status, expected_code):
    encrypted, asset = private_asset()
    settings = Settings(
        _env_file=None, media_encryption_key=KEY,
        media_encryption_key_id="synthetic-key",
        biometric_service_url="http://model.test", biometric_api_key="synthetic-model-key",
    )
    media = SimpleNamespace(get_active=AsyncMock(return_value=asset))
    embeddings = SimpleNamespace(
        claim_job=AsyncMock(return_value={"asset_id": ASSET_ID, "lease_token": "lease", "attempts": 1}),
        save=AsyncMock(), finish_job=AsyncMock(return_value=True),
    )
    store = SimpleNamespace(get=lambda _key: encrypted.ciphertext)

    def respond(request):
        assert request.headers["x-internal-key"] == "synthetic-model-key"
        assert request.content[:3] == b"\xff\xd8\xff"
        if model_status == 200:
            return httpx.Response(200, json={
                "model_id": MODEL_ID, "vector_format": VECTOR_FORMAT,
                "values": [0.0] * 127 + [1.0], "face_pixels": [100, 100],
            })
        return httpx.Response(model_status, json={"detail": "unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        worker = FaceEmbeddingWorker(settings, media, embeddings, store, client)
        assert await worker.process_one()
    if model_status == 200:
        embeddings.save.assert_awaited_once()
        assert embeddings.finish_job.await_args.kwargs["success"] is True
    else:
        embeddings.save.assert_not_awaited()
        assert embeddings.finish_job.await_args.kwargs["error_code"] == expected_code
        assert embeddings.finish_job.await_args.kwargs["permanent"] is (model_status == 422)
