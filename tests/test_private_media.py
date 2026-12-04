from base64 import b64encode
from io import BytesIO

import pytest
from cryptography.exceptions import InvalidTag
from PIL import Image

from services.private_media import (
    EncryptedImage, PrivateMediaError, S3EncryptedImageStore,
    decrypt_image, encrypt_image, normalize_image,
)


KEY = b64encode(bytes(range(32))).decode("ascii")


def sample_image(*, exif: bool = False) -> bytes:
    image = Image.new("RGB", (100, 80), color="blue")
    out = BytesIO()
    metadata = {"exif": Image.Exif()} if exif else {}
    if exif:
        metadata["exif"][270] = "synthetic private description"
    image.save(out, format="JPEG", **metadata)
    return out.getvalue()


def test_normalization_removes_exif_and_encrypts_with_asset_binding():
    raw = sample_image(exif=True)
    image = encrypt_image(raw, KEY, "asset-one")
    assert raw not in image.ciphertext
    assert b"synthetic private description" not in image.ciphertext
    decoded = decrypt_image(image, KEY, "asset-one")
    with Image.open(BytesIO(decoded)) as normalized:
        assert normalized.size == (100, 80)
        assert not normalized.getexif()
    with pytest.raises(InvalidTag):
        decrypt_image(image, KEY, "asset-two")
    with pytest.raises(InvalidTag):
        decrypt_image(image, b64encode(bytes(reversed(range(32)))).decode(), "asset-one")


def test_rejects_invalid_key_bytes_and_animated_media():
    with pytest.raises(PrivateMediaError):
        encrypt_image(sample_image(), "short", "asset")
    with pytest.raises(PrivateMediaError):
        normalize_image(b"not an image")
    first = Image.new("RGB", (100, 80), color="red")
    second = Image.new("RGB", (100, 80), color="blue")
    out = BytesIO()
    first.save(out, format="WEBP", save_all=True, append_images=[second], duration=100)
    with pytest.raises(PrivateMediaError):
        normalize_image(out.getvalue())


def test_s3_store_requires_private_configuration_and_writes_ciphertext(monkeypatch):
    with pytest.raises(PrivateMediaError):
        S3EncryptedImageStore(endpoint="", bucket="b", access_key="a", secret_key="s")
    with pytest.raises(PrivateMediaError):
        S3EncryptedImageStore(endpoint="http://example.invalid", bucket="b", access_key="a", secret_key="s")
    calls = []
    class FakeClient:
        def put_object(self, **kwargs):
            calls.append(kwargs)
        def delete_object(self, **kwargs):
            calls.append(kwargs)
        def get_object(self, **kwargs):
            calls.append(kwargs)
            return {"Body": BytesIO(b"ciphertext")}
    monkeypatch.setattr("boto3.client", lambda *_args, **_kwargs: FakeClient())
    store = S3EncryptedImageStore(endpoint="https://example.invalid", bucket="private", access_key="a", secret_key="s")
    asset = EncryptedImage(b"ciphertext", b"nonce", 1, 100, 80)
    store.put("assets/one", asset)
    assert calls[0]["Body"] == b"ciphertext"
    assert calls[0]["ContentType"] == "application/octet-stream"
    assert "ACL" not in calls[0]
    store.delete("assets/one")
    assert calls[1] == {"Bucket": "private", "Key": "assets/one"}
    assert store.get("assets/one") == b"ciphertext"


def test_cloudflare_r2_uses_account_endpoint_bucket_and_auto_region(monkeypatch):
    options = {}
    def fake_client(*_args, **kwargs):
        options.update(kwargs)
        return object()
    monkeypatch.setattr("boto3.client", fake_client)
    with pytest.raises(PrivateMediaError, match="omit the bucket path"):
        S3EncryptedImageStore(
            endpoint="https://account.r2.cloudflarestorage.com/wayfind",
            bucket="wayfind", access_key="synthetic", secret_key="synthetic",
        )
    S3EncryptedImageStore(
        endpoint="https://account.r2.cloudflarestorage.com",
        bucket="wayfind", access_key="synthetic", secret_key="synthetic",
    )
    assert options["region_name"] == "auto"
    assert options["config"].s3["addressing_style"] == "path"
    assert options["endpoint_url"] == "https://account.r2.cloudflarestorage.com"
