"""Private image metadata and case membership checks."""

from __future__ import annotations

import asyncpg


class PrivateMediaRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.pool = None

    async def _db(self):
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is required for private media")
        if self.pool is None:
            self.pool = await asyncpg.create_pool(
                self.database_url, min_size=1, max_size=3, timeout=5, command_timeout=10,
            )
        return self.pool

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()

    async def case_accepts_media(self, kind: str, reference: str) -> bool:
        if kind not in {"found", "missing", "registration"}:
            return False
        pool = await self._db()
        async with pool.acquire() as conn:
            if kind == "found":
                return bool(await conn.fetchval(
                    """SELECT EXISTS(SELECT 1 FROM found_child_reports f
                       WHERE f.case_reference=$1 AND f.status='recorded' AND NOT EXISTS(
                         SELECT 1 FROM found_report_closures c WHERE c.case_reference=f.case_reference))""",
                    reference,
                ))
            table = "missing_child_reports" if kind == "missing" else "advance_child_registrations"
            status = "recorded" if kind == "missing" else "registered_safe"
            return bool(await conn.fetchval(
                f"SELECT EXISTS(SELECT 1 FROM {table} WHERE case_reference=$1 AND status=$2)",
                reference, status,
            ))

    async def record(self, *, asset_id: str, case_kind: str, case_reference: str,
                     image_kind: str, object_key: str, encryption_version: int,
                     key_id: str, nonce: bytes, width: int, height: int,
                     schedule_embedding: bool = False) -> None:
        pool = await self._db()
        async with pool.acquire() as conn:
            table, expected_status = {
                "found": ("found_child_reports", "recorded"),
                "missing": ("missing_child_reports", "recorded"),
                "registration": ("advance_child_registrations", "registered_safe"),
            }[case_kind]
            async with conn.transaction():
                active = await conn.fetchval(
                    f"SELECT status=$2 FROM {table} WHERE case_reference=$1 FOR SHARE",
                    case_reference, expected_status,
                )
                if not active:
                    raise ValueError("Case is no longer accepting images")
                await conn.execute(
                    """INSERT INTO private_media_assets(
                       asset_id, case_kind, case_reference, image_kind, object_key,
                       encryption_version, key_id, nonce, width, height, acknowledgement_version)
                       VALUES($1::uuid,$2,$3,$4,$5,$6,$7,$8,$9,$10,'v1')""",
                    asset_id, case_kind, case_reference, image_kind, object_key,
                    encryption_version, key_id, nonce, width, height,
                )
                if image_kind == "face" and schedule_embedding:
                    await conn.execute(
                        "INSERT INTO private_face_embedding_jobs(asset_id) VALUES($1::uuid)",
                        asset_id,
                    )

    async def list_active_for_case(self, case_kind: str, case_reference: str) -> list[dict]:
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT asset_id, object_key FROM private_media_assets
                   WHERE case_kind=$1 AND case_reference=$2 AND deleted_at IS NULL""",
                case_kind, case_reference,
            )
        return [dict(row) for row in rows]

    async def list_active_kinds_for_case(self, case_kind: str, case_reference: str) -> list[str]:
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT image_kind FROM private_media_assets
                   WHERE case_kind=$1 AND case_reference=$2 AND deleted_at IS NULL
                     AND image_kind IN ('face', 'left_hand', 'right_hand')""",
                case_kind, case_reference,
            )
        return [row["image_kind"] for row in rows]

    async def get_active(self, asset_id: str) -> dict | None:
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT asset_id, case_kind, case_reference, image_kind, object_key,
                          encryption_version, key_id, nonce, width, height
                   FROM private_media_assets
                   WHERE asset_id=$1::uuid AND deleted_at IS NULL""",
                asset_id,
            )
        return dict(row) if row else None

    async def mark_deleted(self, asset_id: str) -> None:
        pool = await self._db()
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM private_face_embedding_jobs WHERE asset_id=$1::uuid", asset_id,
                )
                await conn.execute(
                    "DELETE FROM private_face_embeddings WHERE asset_id=$1::uuid", asset_id,
                )
                await conn.execute(
                    "UPDATE private_media_assets SET deleted_at=NOW() WHERE asset_id=$1::uuid",
                    asset_id,
                )
