"""Private image normalization, authenticated encryption, and object storage.

No public URL or plaintext image is persisted by this module. Callers must
authorize the case and record the upload before invoking the store.
"""

from __future__ import annotations

from base64 import b64decode
from dataclasses import dataclass
from io import BytesIO
from secrets import token_bytes
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageOps, UnidentifiedImageError


MAX_PIXELS = 12_000_000
MAX_BYTES = 10 * 1024 * 1024
ENVELOPE_VERSION = 1


class PrivateMediaError(ValueError):
    """Image, encryption, or storage setup is invalid."""


@dataclass(frozen=True)
class EncryptedImage:
    ciphertext: bytes
    nonce: bytes
    version: int
    width: int
    height: int


def decode_key(encoded_key: str) -> bytes:
    try:
        key = b64decode(encoded_key, validate=True)
    except ValueError as exc:
        raise PrivateMediaError("MEDIA_ENCRYPTION_KEY must be base64") from exc
    if len(key) != 32:
        raise PrivateMediaError("MEDIA_ENCRYPTION_KEY must decode to 32 bytes")
    return key


def normalize_image(data: bytes) -> tuple[bytes, int, int]:
    """Decode image bytes and re-encode one still frame without source metadata."""
    if not data or len(data) > MAX_BYTES:
        raise PrivateMediaError("Image is empty or too large")
    try:
        with Image.open(BytesIO(data)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"} or getattr(source, "n_frames", 1) != 1:
                raise PrivateMediaError("Only still JPEG, PNG, or WebP images are accepted")
            width, height = source.size
            if width < 64 or height < 64 or width * height > MAX_PIXELS:
                raise PrivateMediaError("Image dimensions are outside allowed limits")
            source.load()
            oriented = ImageOps.exif_transpose(source)
            rgb = oriented.convert("RGB")
            output = BytesIO()
            rgb.save(output, format="JPEG", quality=90, optimize=True)
            return output.getvalue(), rgb.width, rgb.height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise PrivateMediaError("Image bytes could not be decoded safely") from exc


def encrypt_image(data: bytes, encoded_key: str, asset_id: str) -> EncryptedImage:
    normalized, width, height = normalize_image(data)
    nonce = token_bytes(12)
    aad = f"wayfind-private-image:v{ENVELOPE_VERSION}:{asset_id}".encode("utf-8")
    ciphertext = AESGCM(decode_key(encoded_key)).encrypt(nonce, normalized, aad)
    return EncryptedImage(ciphertext, nonce, ENVELOPE_VERSION, width, height)


def decrypt_image(image: EncryptedImage, encoded_key: str, asset_id: str) -> bytes:
    if image.version != ENVELOPE_VERSION:
        raise PrivateMediaError("Unsupported image encryption version")
    aad = f"wayfind-private-image:v{image.version}:{asset_id}".encode("utf-8")
    return AESGCM(decode_key(encoded_key)).decrypt(image.nonce, image.ciphertext, aad)


class S3EncryptedImageStore:
    """Store ciphertext only; the caller persists the private asset metadata."""

    def __init__(self, *, endpoint: str, bucket: str, access_key: str, secret_key: str) -> None:
        if not all((endpoint, bucket, access_key, secret_key)):
            raise PrivateMediaError("Private object storage is not configured")
        if not endpoint.startswith("https://"):
            raise PrivateMediaError("Private object storage requires HTTPS")
        import boto3
        from botocore.config import Config

        parsed = urlsplit(endpoint)
        is_r2 = bool(parsed.hostname and parsed.hostname.endswith(".r2.cloudflarestorage.com"))
        if is_r2 and parsed.path not in {"", "/"}:
            raise PrivateMediaError("R2 endpoint must omit the bucket path; set MEDIA_S3_BUCKET separately")

        self._bucket = bucket
        options = ({"region_name": "auto", "config": Config(s3={"addressing_style": "path"})}
                   if is_r2 else {})
        self._client = boto3.client(
            "s3", endpoint_url=endpoint, aws_access_key_id=access_key,
            aws_secret_access_key=secret_key, **options,
        )

    def put(self, object_key: str, image: EncryptedImage) -> None:
        self._client.put_object(
            Bucket=self._bucket, Key=object_key, Body=image.ciphertext,
            ContentType="application/octet-stream",
            Metadata={"encryption-version": str(image.version)},
        )

    def delete(self, object_key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=object_key)

    def get(self, object_key: str) -> bytes:
        response = self._client.get_object(Bucket=self._bucket, Key=object_key)
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()
