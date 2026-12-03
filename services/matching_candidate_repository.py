"""Private, contact-free candidate pages from active durable reports."""

from __future__ import annotations

import json
from datetime import datetime
from math import isfinite

import asyncpg

from services.matching_evidence import score_evidence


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

    async def evaluate(
        self, reference: str, found_references: list[str], *, face_repository=None,
    ) -> list[dict] | None:
        found_references = [value.strip().upper() for value in found_references]
        if (not 1 <= len(found_references) <= 20 or len(set(found_references)) != len(found_references)
                or any(not value.startswith("WF-FOUND-") or len(value) > 64 for value in found_references)):
            raise ValueError("Provide 1 to 20 distinct found references")
        reference = reference.strip().upper()
        pool = await self._db()
        async with pool.acquire() as conn:
            missing = await conn.fetchrow(
                "SELECT payload FROM missing_child_reports WHERE case_reference=$1 AND status='recorded'",
                reference,
            )
            if missing is None:
                return None
            found_rows = await conn.fetch(
                """SELECT case_reference, payload FROM found_child_reports
                   WHERE case_reference=ANY($1::text[]) AND status='recorded'""",
                found_references,
            )
            if len(found_rows) != len(found_references):
                raise ValueError("Every found reference must identify an active report")
            face_assets = []
            if face_repository is not None:
                face_assets = await conn.fetch(
                    """SELECT DISTINCT ON (case_kind, case_reference)
                              asset_id, case_kind, case_reference
                       FROM private_media_assets
                       WHERE deleted_at IS NULL AND image_kind='face'
                         AND ((case_kind='missing' AND case_reference=$1)
                          OR (case_kind='found' AND case_reference=ANY($2::text[])))
                       ORDER BY case_kind, case_reference, recorded_at DESC""",
                    reference, found_references,
                )
        vectors = {}
        if face_repository is not None and face_assets:
            asset_ids = [str(row["asset_id"]) for row in face_assets]
            stored = []
            for start in range(0, len(asset_ids), 20):
                stored.extend(await face_repository.candidates(asset_ids[start:start + 20]))
            by_asset = {row["asset_id"]: row["values"] for row in stored}
            vectors = {(row["case_kind"], row["case_reference"]): by_asset[str(row["asset_id"])]
                       for row in face_assets if str(row["asset_id"]) in by_asset}
        missing_payload = _project(missing["payload"], MISSING_FIELDS)
        found_by_ref = {row["case_reference"]: row for row in found_rows}
        evaluations = []
        for found_reference in found_references:
            missing_vector = vectors.get(("missing", reference))
            found_vector = vectors.get(("found", found_reference))
            cosine = None
            if missing_vector and found_vector:
                cosine = sum(a * b for a, b in zip(missing_vector, found_vector))
                if not isfinite(cosine):
                    raise ValueError("Invalid face vector comparison")
                cosine = max(-1.0, min(1.0, cosine))
            evidence = score_evidence(
                missing_payload, _project(found_by_ref[found_reference]["payload"], FOUND_FIELDS),
                face_cosine=cosine,
            )
            evaluations.append((found_reference, evidence))
        results = []
        async with pool.acquire() as conn:
            async with conn.transaction():
                for found_reference, evidence in evaluations:
                    row = await conn.fetchrow(
                    """INSERT INTO private_match_evaluations(
                           missing_reference, found_reference, evidence_version, evidence)
                       SELECT $1, $2, $3, $4::jsonb
                       WHERE EXISTS(SELECT 1 FROM missing_child_reports
                                    WHERE case_reference=$1 AND status='recorded')
                         AND EXISTS(SELECT 1 FROM found_child_reports
                                    WHERE case_reference=$2 AND status='recorded')
                       ON CONFLICT (missing_reference, found_reference, evidence_version)
                       DO UPDATE SET evidence=EXCLUDED.evidence, evaluated_at=NOW()
                       WHERE private_match_evaluations.review_status='pending'
                       RETURNING evaluated_at""",
                        reference, found_reference, evidence["evidence_version"], json.dumps(evidence),
                    )
                    if row is None:
                        raise ValueError("A report closed or was reviewed during evaluation")
                    results.append({"found_reference": found_reference, "evidence": evidence,
                                    "evaluated_at": row["evaluated_at"].isoformat()})
        return results

    async def list_review(self, status: str, limit: int = 50) -> list[dict]:
        if status not in {"pending", "potential", "dismissed"} or not 1 <= limit <= 100:
            raise ValueError("Invalid review filter")
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT e.missing_reference, e.found_reference, e.evidence_version,
                          e.evidence, e.review_status, e.evaluated_at
                   FROM private_match_evaluations e
                   JOIN missing_child_reports m ON m.case_reference=e.missing_reference
                   JOIN found_child_reports f ON f.case_reference=e.found_reference
                   WHERE e.review_status=$1 AND m.status='recorded' AND f.status='recorded'
                   ORDER BY e.evaluated_at DESC LIMIT $2""",
                status, limit,
            )
        return [{"missing_reference": row["missing_reference"],
                 "found_reference": row["found_reference"],
                 "evidence_version": row["evidence_version"],
                 "evidence": json.loads(row["evidence"]) if isinstance(row["evidence"], str) else row["evidence"],
                 "review_status": row["review_status"],
                 "evaluated_at": row["evaluated_at"].isoformat()} for row in rows]

    async def decide(self, missing_reference: str, found_reference: str,
                     evidence_version: str, decision: str) -> dict | None:
        if decision not in {"dismissed", "potential"} or evidence_version != "triage-v1":
            raise ValueError("Invalid review decision")
        pool = await self._db()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """UPDATE private_match_evaluations e SET review_status=$4
                       WHERE e.missing_reference=$1 AND e.found_reference=$2
                         AND e.evidence_version=$3 AND e.review_status='pending'
                         AND EXISTS(SELECT 1 FROM missing_child_reports m
                                    WHERE m.case_reference=$1 AND m.status='recorded')
                         AND EXISTS(SELECT 1 FROM found_child_reports f
                                    WHERE f.case_reference=$2 AND f.status='recorded')
                       RETURNING e.missing_reference, e.found_reference, e.review_status""",
                    missing_reference.strip().upper(), found_reference.strip().upper(),
                    evidence_version, decision,
                )
                if row is None:
                    return None
                await conn.execute(
                    """INSERT INTO private_match_review_events(
                           missing_reference, found_reference, evidence_version, decision)
                       VALUES($1,$2,$3,$4)""",
                    row["missing_reference"], row["found_reference"], evidence_version, decision,
                )
        return {"missing_reference": row["missing_reference"],
                "found_reference": row["found_reference"], "review_status": row["review_status"],
                "identity_verified": False, "contacts_released": False}
