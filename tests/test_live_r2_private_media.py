"""Opt-in synthetic encrypted image round trip against private R2 storage."""

import os
from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from botocore.exceptions import ClientError
from PIL import Image

from app.config import get_settings
from services.private_media import EncryptedImage, S3EncryptedImageStore, decrypt_image, encrypt_image


def test_live_r2_encrypted_upload_private_readback_and_deletion():
    if os.environ.get("WAYFIND_RUN_R2_TESTS") != "1":
        pytest.skip("Set WAYFIND_RUN_R2_TESTS=1 for real R2 checks")
    settings = get_settings()
    public_url = os.environ.get("WAYFIND_R2_PUBLIC_DEV_URL", "")
    if not all((settings.media_s3_endpoint, settings.media_s3_bucket,
                settings.media_s3_access_key, settings.media_s3_secret_key,
                settings.media_encryption_key, public_url)):
        pytest.skip("Private R2 config and former public URL are required")

    asset_id = str(uuid4())
    object_key = f"synthetic-check/{asset_id}.bin"
    source = BytesIO()
    Image.new("RGB", (80, 80), color="blue").save(source, format="PNG")
    encrypted = encrypt_image(source.getvalue(), settings.media_encryption_key, asset_id)
    store = S3EncryptedImageStore(
        endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
        access_key=settings.media_s3_access_key, secret_key=settings.media_s3_secret_key,
    )
    uploaded = False
    try:
        store.put(object_key, encrypted)
        uploaded = True
        ciphertext = store.get(object_key)
        assert ciphertext == encrypted.ciphertext
        assert source.getvalue() not in ciphertext
        restored = decrypt_image(
            EncryptedImage(ciphertext, encrypted.nonce, encrypted.version,
                           encrypted.width, encrypted.height),
            settings.media_encryption_key, asset_id,
        )
        with Image.open(BytesIO(restored)) as image:
            assert image.size == (80, 80)

        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            public = client.get(f"{public_url.rstrip('/')}/{object_key}")
        assert public.status_code in {401, 403, 404}, "Former public URL still exposes the test object"
    finally:
        if uploaded:
            store.delete(object_key)
    with pytest.raises(ClientError) as exc:
        store.get(object_key)
    assert exc.value.response["Error"]["Code"] in {"NoSuchKey", "404"}
