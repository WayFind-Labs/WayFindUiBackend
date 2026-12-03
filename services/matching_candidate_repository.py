"""Private, contact-free candidate pages from active durable reports."""

from __future__ import annotations

import json
from datetime import datetime

import asyncpg


MISSING_FIELDS = (
    "child_name", "child_description", "age", "clothing",
    "identifying_features", "last_seen_location", "last_seen_at",
    "last_seen_time_description", "last_seen_time_unknown",
)
FOUND_FIELDS = (
    "approx_age", "gender", "height", "hair_color", "clothing",
    "identifying_features", "found_location", "found_at", "description",
)


def _project(payload: dict | str, fields: tuple[str, ...]) -> dict:
    data = json.loads(payload) if isinstance(payload, str) else payload
    return {field: data.get(field) for field in fields}


class MatchingCandidateRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.pool = None

    async def _db(self):
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is required for candidate retrieval")
        if self.pool is None:
            self.pool = await asyncpg.create_pool(
                self.database_url, min_size=1, max_size=5, timeout=5, command_timeout=10
            )
        return self.pool

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()

    async def page_for_missing(
        self, reference: str, *, limit: int = 50,
        after_submitted_at: datetime | None = None, after_reference: str | None = None,
    ) -> dict | None:
        pool = await self._db()
        async with pool.acquire() as conn:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                missing = await conn.fetchrow(
                    """SELECT case_reference, payload FROM missing_child_reports
                       WHERE case_reference=$1 AND status='recorded'""",
                    reference.strip().upper(),
                )
                if missing is None:
                    return None
                rows = await conn.fetch(
                    """SELECT case_reference, payload, submitted_at FROM found_child_reports
                       WHERE status='recorded'
                         AND ($1::timestamptz IS NULL OR
                              (submitted_at, case_reference) < ($1::timestamptz, $2::text))
                       ORDER BY submitted_at DESC, case_reference DESC LIMIT $3""",
                    after_submitted_at, after_reference, limit + 1,
                )
        page = rows[:limit]
        last = page[-1] if page and len(rows) > limit else None
        return {
            "missing_reference": missing["case_reference"],
            "missing_child": _project(missing["payload"], MISSING_FIELDS),
            "found_candidates": [
                {
                    "case_reference": row["case_reference"],
                    "submitted_at": row["submitted_at"].isoformat(),
                    "child": _project(row["payload"], FOUND_FIELDS),
                }
                for row in page
            ],
            "next_cursor": {
                "submitted_at": last["submitted_at"].isoformat(),
                "case_reference": last["case_reference"],
            } if last else None,
        }
