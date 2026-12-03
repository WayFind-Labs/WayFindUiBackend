"""Durable private image-to-vector worker, separate from public HTTP handling."""

from __future__ import annotations

import asyncio
import logging

import anyio
import httpx

from app.config import Settings, get_settings
from services.face_embedding_repository import FaceEmbeddingRepository, MODEL_ID, VECTOR_FORMAT
from services.private_media import EncryptedImage, S3EncryptedImageStore, decrypt_image
from services.private_media_repository import PrivateMediaRepository


logger = logging.getLogger(__name__)


class FaceEmbeddingWorker:
    def __init__(self, settings: Settings, media: PrivateMediaRepository,
                 embeddings: FaceEmbeddingRepository, store: S3EncryptedImageStore,
                 client: httpx.AsyncClient) -> None:
        self.settings = settings
        self.media = media
        self.embeddings = embeddings
        self.store = store
        self.client = client

    async def process_one(self) -> bool:
        job = await self.embeddings.claim_job()
        if job is None:
            return False
        asset_id = job["asset_id"]
        lease_token = job["lease_token"]
        attempts = job["attempts"]
        error_code = "storage"
        permanent = False
        completed = False
        try:
            asset = await self.media.get_active(asset_id)
            if asset is None or asset["image_kind"] != "face":
                permanent = True
                error_code = "storage"
                return True
            key_text = (
                self.settings.media_encryption_key
                if asset["key_id"] == self.settings.media_encryption_key_id
                else self.settings.media_decryption_keys.get(asset["key_id"])
            )
            if not key_text:
                raise RuntimeError("Media decryption key unavailable")
            ciphertext = await anyio.to_thread.run_sync(self.store.get, asset["object_key"])
            image = EncryptedImage(
                ciphertext=ciphertext, nonce=bytes(asset["nonce"]),
                version=asset["encryption_version"], width=asset["width"],
                height=asset["height"],
            )
            jpeg = decrypt_image(image, key_text, asset_id)
            error_code = "model"
            response = await self.client.post(
                f"{self.settings.biometric_service_url.rstrip('/')}/internal/embeddings/face",
                content=jpeg,
                headers={"Content-Type": "image/jpeg", "X-Internal-Key": self.settings.biometric_api_key},
            )
            if response.status_code == 422:
                permanent = True
                error_code = "no_face"
                return True
            response.raise_for_status()
            result = response.json()
            if result.get("model_id") != MODEL_ID or result.get("vector_format") != VECTOR_FORMAT:
                raise RuntimeError("Face model version mismatch")
            await self.embeddings.save(asset_id, result["model_id"], result["vector_format"], result["values"])
            await self.embeddings.finish_job(asset_id, lease_token, success=True, attempts=attempts)
            completed = True
            return True
        except Exception:
            logger.warning("Private face embedding job failed at %s stage", error_code)
            return True
        finally:
            if not completed:
                await self.embeddings.finish_job(
                    asset_id, lease_token, success=False, permanent=permanent,
                    error_code=error_code, attempts=attempts,
                )


async def main() -> None:
    settings = get_settings()
    if not settings.enable_biometric_embeddings:
        raise RuntimeError("ENABLE_BIOMETRIC_EMBEDDINGS must be enabled for the worker")
    if not all((settings.database_url, settings.media_encryption_key,
                settings.media_encryption_key_id, settings.media_s3_endpoint,
                settings.media_s3_bucket, settings.media_s3_access_key,
                settings.media_s3_secret_key, settings.biometric_service_url,
                settings.biometric_api_key)):
        raise RuntimeError("Private face embedding worker configuration is incomplete")
    media = PrivateMediaRepository(settings.database_url)
    embeddings = FaceEmbeddingRepository(settings)
    store = S3EncryptedImageStore(
        endpoint=settings.media_s3_endpoint, bucket=settings.media_s3_bucket,
        access_key=settings.media_s3_access_key, secret_key=settings.media_s3_secret_key,
    )
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            worker = FaceEmbeddingWorker(settings, media, embeddings, store, client)
            while True:
                if not await worker.process_one():
                    await asyncio.sleep(5)
    finally:
        await media.close()
        await embeddings.close()


if __name__ == "__main__":
    asyncio.run(main())
