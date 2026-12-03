"""Encrypted face vectors, never exposed through public report responses."""

from __future__ import annotations

import math
import struct
from secrets import token_bytes
from uuid import UUID, uuid4

import asyncpg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import Settings
from services.private_media import decode_key


MODEL_ID = "opencv-yunet-sface-int8-2021dec-v1"
VECTOR_FORMAT = "float32-l2-128-v1"
VECTOR_DIMENSION = 128
MAX_CANDIDATES = 20


def _aad(asset_id: str, model_id: str) -> bytes:
    return f"wayfind-face-vector:v1:{asset_id}:{model_id}".encode()


def _validate_vector(values: list[float]) -> None:
    if len(values) != VECTOR_DIMENSION or not all(math.isfinite(value) for value in values):
        raise ValueError("Face vector must contain 128 finite values")
    norm = sum(value * value for value in values)
    if not 0.98 <= norm <= 1.02:
        raise ValueError("Face vector must be L2 normalized")


class FaceEmbeddingRepository:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.pool = None

    async def _db(self):
        if not self.settings.database_url:
            raise RuntimeError("DATABASE_URL is required for face embeddings")
        if self.pool is None:
            self.pool = await asyncpg.create_pool(
                self.settings.database_url, min_size=1, max_size=3, timeout=5, command_timeout=10,
            )
        return self.pool

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()

    async def claim_job(self) -> dict | None:
        pool = await self._db()
        token = uuid4()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """UPDATE private_face_embedding_jobs SET
                     lease_token=$1::uuid, leased_until=NOW()+INTERVAL '5 minutes',
                     attempts=attempts+1, updated_at=NOW()
                   WHERE asset_id=(
                     SELECT j.asset_id FROM private_face_embedding_jobs j
                     JOIN private_media_assets m ON m.asset_id=j.asset_id
                     WHERE j.status='pending' AND j.next_attempt_at<=NOW()
                       AND (j.leased_until IS NULL OR j.leased_until<NOW())
                       AND m.deleted_at IS NULL
                     ORDER BY j.created_at FOR UPDATE OF j SKIP LOCKED LIMIT 1
                   ) RETURNING asset_id, attempts""",
                str(token),
            )
        return {"asset_id": str(row["asset_id"]), "lease_token": str(token),
                "attempts": row["attempts"]} if row else None

    async def finish_job(self, asset_id: str, lease_token: str, *, success: bool,
                         permanent: bool = False, error_code: str | None = None,
                         attempts: int = 1) -> bool:
        if error_code not in {None, "no_face", "model", "storage"}:
            raise ValueError("Unsupported error code")
        status = "done" if success else "failed" if permanent or attempts >= 5 else "pending"
        delay_seconds = 0 if success or status == "failed" else min(3600, 30 * 2 ** (attempts - 1))
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """UPDATE private_face_embedding_jobs SET status=$3,
                     lease_token=NULL, leased_until=NULL, error_code=$4,
                     next_attempt_at=NOW()+($5::int * INTERVAL '1 second'),
                     updated_at=NOW()
                   WHERE asset_id=$1::uuid AND lease_token=$2::uuid
                   RETURNING asset_id""",
                asset_id, lease_token, status, error_code, delay_seconds,
            )
        return row is not None

    async def save(self, asset_id: str, model_id: str, vector_format: str, values: list[float]) -> None:
        if model_id != MODEL_ID or vector_format != VECTOR_FORMAT:
            raise ValueError("Unsupported face vector model or format")
        _validate_vector(values)
        if not self.settings.media_encryption_key_id:
            raise RuntimeError("MEDIA_ENCRYPTION_KEY_ID is required")
        key = decode_key(self.settings.media_encryption_key)
        asset_id = str(UUID(asset_id))
        nonce = token_bytes(12)
        packed = struct.pack("<128f", *values)
        ciphertext = AESGCM(key).encrypt(nonce, packed, _aad(asset_id, model_id))
        pool = await self._db()
        async with pool.acquire() as conn:
            async with conn.transaction():
                active = await conn.fetchval(
                    """SELECT image_kind='face' AND deleted_at IS NULL
                       FROM private_media_assets WHERE asset_id=$1::uuid FOR SHARE""",
                    asset_id,
                )
                if not active:
                    raise ValueError("A live face image asset is required")
                await conn.execute(
                    """INSERT INTO private_face_embeddings(
                       asset_id, model_id, vector_format, dimension, ciphertext, nonce, key_id)
                       VALUES($1::uuid,$2,$3,128,$4,$5,$6)
                       ON CONFLICT (asset_id) DO UPDATE SET model_id=EXCLUDED.model_id,
                       vector_format=EXCLUDED.vector_format, ciphertext=EXCLUDED.ciphertext,
                       nonce=EXCLUDED.nonce, key_id=EXCLUDED.key_id, created_at=NOW()""",
                    asset_id, model_id, vector_format, ciphertext, nonce,
                    self.settings.media_encryption_key_id,
                )

    async def candidates(self, asset_ids: list[str]) -> list[dict]:
        if not asset_ids or len(asset_ids) > MAX_CANDIDATES or len(set(asset_ids)) != len(asset_ids):
            raise ValueError("Provide 1 to 20 distinct candidate asset IDs")
        normalized_ids = [str(UUID(value)) for value in asset_ids]
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT e.asset_id, e.model_id, e.vector_format, e.dimension,
                          e.ciphertext, e.nonce, e.key_id
                   FROM private_face_embeddings e JOIN private_media_assets m
                   ON m.asset_id=e.asset_id
                   WHERE e.asset_id=ANY($1::uuid[]) AND m.deleted_at IS NULL
                     AND m.image_kind='face' AND e.model_id=$2
                     AND e.vector_format=$3""",
                normalized_ids, MODEL_ID, VECTOR_FORMAT,
            )
        results = []
        for row in rows:
            key_text = (
                self.settings.media_encryption_key
                if row["key_id"] == self.settings.media_encryption_key_id
                else self.settings.media_decryption_keys.get(row["key_id"])
            )
            if not key_text:
                raise RuntimeError("Face vector encryption key is unavailable")
            asset_id = str(row["asset_id"])
            packed = AESGCM(decode_key(key_text)).decrypt(
                bytes(row["nonce"]), bytes(row["ciphertext"]), _aad(asset_id, row["model_id"]),
            )
            if row["dimension"] != VECTOR_DIMENSION or len(packed) != VECTOR_DIMENSION * 4:
                raise RuntimeError("Face vector storage is malformed")
            values = list(struct.unpack("<128f", packed))
            _validate_vector(values)
            results.append({"asset_id": asset_id, "model_id": row["model_id"],
                            "vector_format": row["vector_format"], "values": values})
        return results
