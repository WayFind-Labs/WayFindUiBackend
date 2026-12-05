from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.routes.private_media import (
    delete_private_image, list_private_image_slots, read_private_image,
    upload_private_image,
)
from services.private_media import encrypt_image


KEY = b64encode(bytes(range(32))).decode("ascii")


def photo() -> bytes:
    out = BytesIO()
    Image.new("RGB", (100, 100), color="blue").save(out, format="PNG")
    return out.getvalue()


def request_state(*, snapshot=None, exists=True, configured=True):
    settings = Settings(
        _env_file=None,
        media_encryption_key=KEY if configured else "",
        media_encryption_key_id="test-key", media_s3_endpoint="https://example.invalid",
        media_s3_bucket="test", media_s3_access_key="test",
        media_s3_secret_key="test",
    )
    state = SimpleNamespace(
        settings=settings,
        session_store=SimpleNamespace(exists=AsyncMock(return_value=exists),
                                      touch=AsyncMock(return_value=exists)),
        rate_limiter=SimpleNamespace(check_image=AsyncMock()),
        agent_client=SimpleNamespace(get_snapshot=AsyncMock(return_value=snapshot or [])),
        private_media_repository=SimpleNamespace(
            case_accepts_media=AsyncMock(return_value=True), record=AsyncMock(),
            get_active=AsyncMock(return_value=None), mark_deleted=AsyncMock(),
            list_active_kinds_for_case=AsyncMock(return_value=[]),
        ),
    )
    return SimpleNamespace(
        app=SimpleNamespace(state=state), headers={"content-type": "image/png"},
        body=AsyncMock(return_value=photo()),
    ), state


@pytest.mark.asyncio
async def test_private_image_route_is_off_by_default():
    app = create_app(Settings(_env_file=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/sessions/s/private/images")
    assert response.status_code == 404
    enabled = create_app(Settings(_env_file=None, enable_private_media_uploads=True))
    async with AsyncClient(transport=ASGITransport(app=enabled), base_url="http://test") as client:
        response = await client.post("/api/sessions/s/private/images")
    assert response.status_code in {401, 403, 422}


@pytest.mark.asyncio
async def test_private_upload_requires_session_receipt_and_acknowledgement(monkeypatch):
    request, state = request_state(snapshot=[SimpleNamespace(
        type="submission_complete", record_id="WF-MISSING-TEST",
        schema_version="MissingChildReportV1",
    )])
    calls = []

    class FakeStore:
        def __init__(self, **_kwargs):
            pass

        def put(self, key, image):
            calls.append((key, image))

        def delete(self, key):
            calls.append(("delete", key))

    monkeypatch.setattr("app.routes.private_media.S3EncryptedImageStore", FakeStore)
    receipt = await upload_private_image(
        "session", request, image_kind="face", case_reference="WF-MISSING-TEST", acknowledged=True,
        current_session="session",
    )
    assert receipt.status == "stored_encrypted"
    assert calls[0][1].ciphertext
    assert calls[0][1].ciphertext[:8] != b"\x89PNG\r\n\x1a\n"
    assert state.private_media_repository.record.await_args.kwargs["case_reference"] == "WF-MISSING-TEST"
    assert state.private_media_repository.record.await_args.kwargs["image_kind"] == "face"

    with pytest.raises(HTTPException) as unacknowledged:
        await upload_private_image(
            "session", request, image_kind="left_hand", case_reference="WF-MISSING-TEST", acknowledged=False,
            current_session="session",
        )
    assert unacknowledged.value.status_code == 422
    assert len(calls) == 1

    state.agent_client.get_snapshot.return_value = []
    with pytest.raises(HTTPException) as no_report:
        await upload_private_image(
            "session", request, image_kind="face", case_reference="WF-MISSING-TEST", acknowledged=True,
            current_session="session",
        )
    assert no_report.value.status_code == 409
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_private_image_slots_resume_and_reject_duplicate(monkeypatch):
    request, state = request_state(snapshot=[SimpleNamespace(
        type="submission_complete", record_id="WF-FOUND-TEST",
        schema_version="FoundChildIntakeV1",
    )])
    state.private_media_repository.list_active_kinds_for_case.return_value = ["face", "left_hand"]
    response = SimpleNamespace(headers={})
    slots = await list_private_image_slots("session", request, response, "WF-FOUND-TEST", current_session="session")
    assert slots.stored == ["face", "left_hand"]
    assert response.headers["Cache-Control"] == "no-store"

    class FakeStore:
        def __init__(self, **_kwargs):
            pass
        def put(self, *_args):
            raise AssertionError("duplicate slot reached storage")

    monkeypatch.setattr("app.routes.private_media.S3EncryptedImageStore", FakeStore)
    with pytest.raises(HTTPException) as duplicate:
        await upload_private_image(
            "session", request, image_kind="left_hand", case_reference="WF-FOUND-TEST", acknowledged=True,
            current_session="session",
        )
    assert duplicate.value.status_code == 409
    state.private_media_repository.record.assert_not_awaited()
    with pytest.raises(HTTPException) as wrong_case:
        await upload_private_image(
            "session", request, image_kind="right_hand", case_reference="WF-OTHER",
            acknowledged=True, current_session="session",
        )
    assert wrong_case.value.status_code == 409


@pytest.mark.asyncio
async def test_private_upload_rejects_unconfigured_storage_and_rolls_back_metadata_failure(monkeypatch):
    request, state = request_state(snapshot=[SimpleNamespace(
        type="submission_complete", record_id="WF-FOUND-TEST",
        schema_version="FoundChildIntakeV1",
    )])
    calls = []

    class FakeStore:
        def __init__(self, **_kwargs):
            pass
        def put(self, key, image):
            calls.append(("put", key))
        def delete(self, key):
            calls.append(("delete", key))

    monkeypatch.setattr("app.routes.private_media.S3EncryptedImageStore", FakeStore)
    state.private_media_repository.record.side_effect = RuntimeError("database unavailable")
    with pytest.raises(HTTPException) as failed:
        await upload_private_image(
            "session", request, image_kind="right_hand", case_reference="WF-FOUND-TEST", acknowledged=True,
            current_session="session",
        )
    assert failed.value.status_code == 503
    assert calls[0][0] == "put" and calls[1] == ("delete", calls[0][1])

    request, _ = request_state(configured=False)
    with pytest.raises(HTTPException) as unavailable:
        await upload_private_image(
            "session", request, image_kind="face", case_reference="WF-FOUND-TEST", acknowledged=True,
            current_session="session",
        )
    assert unavailable.value.status_code == 503


@pytest.mark.asyncio
async def test_admin_can_delete_encrypted_object_without_public_access(monkeypatch):
    request, state = request_state()
    state.settings.admin_api_key = "synthetic-admin-key"
    asset_id = "00000000-0000-0000-0000-000000000001"
    state.private_media_repository.get_active.return_value = {"object_key": "private-media/v1/one"}
    calls = []

    class FakeStore:
        def __init__(self, **_kwargs):
            pass
        def delete(self, key):
            calls.append(key)

    monkeypatch.setattr("app.routes.private_media.S3EncryptedImageStore", FakeStore)
    with pytest.raises(HTTPException) as unauthorized:
        await delete_private_image(asset_id, request, x_admin_key=None)
    assert unauthorized.value.status_code == 403
    assert not calls
    result = await delete_private_image(asset_id, request, x_admin_key="synthetic-admin-key")
    assert result == {"status": "deleted"}
    assert calls == ["private-media/v1/one"]
    state.private_media_repository.mark_deleted.assert_awaited_once_with(asset_id)


@pytest.mark.asyncio
async def test_admin_readback_decrypts_in_memory_and_disables_caching(monkeypatch):
    request, state = request_state()
    state.settings.admin_api_key = "synthetic-admin-key"
    asset_id = "00000000-0000-0000-0000-000000000002"
    encrypted = encrypt_image(photo(), KEY, asset_id)
    state.private_media_repository.get_active.return_value = {
        "object_key": "private-media/v1/two", "key_id": "test-key",
        "nonce": encrypted.nonce, "encryption_version": encrypted.version,
        "width": encrypted.width, "height": encrypted.height,
    }

    class FakeStore:
        def __init__(self, **_kwargs):
            pass
        def get(self, _key):
            return encrypted.ciphertext

    monkeypatch.setattr("app.routes.private_media.S3EncryptedImageStore", FakeStore)
    with pytest.raises(HTTPException) as unauthorized:
        await read_private_image(asset_id, request, x_admin_key=None)
    assert unauthorized.value.status_code == 403
    response = await read_private_image(asset_id, request, x_admin_key="synthetic-admin-key")
    assert response.media_type == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    with Image.open(BytesIO(response.body)) as normalized:
        assert normalized.size == (100, 100)
    state.settings.media_encryption_key_id = "new-key"
    state.settings.media_encryption_key = b64encode(bytes(reversed(range(32)))).decode()
    state.settings.media_decryption_keys = {"test-key": KEY}
    old_key_response = await read_private_image(asset_id, request, x_admin_key="synthetic-admin-key")
    assert old_key_response.body == response.body
    state.settings.media_decryption_keys = {}
    with pytest.raises(HTTPException) as missing_old_key:
        await read_private_image(asset_id, request, x_admin_key="synthetic-admin-key")
    assert missing_old_key.value.status_code == 503
