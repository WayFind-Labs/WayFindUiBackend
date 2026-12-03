"""Durable storage for report-only missing-child and advance-registration intakes."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from schemas.report_intake import AdvanceChildRegistrationV1, IntakeReceipt, MissingChildReportV1


class ReportIntakeRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.pool = None

    async def _db(self):
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is required to record a report")
        if self.pool is None:
            import asyncpg

            self.pool = await asyncpg.create_pool(
                self.database_url, min_size=1, max_size=5, timeout=5, command_timeout=10
            )
        return self.pool

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()

    async def submit_missing(self, report: MissingChildReportV1) -> IntakeReceipt:
        return await self._submit(
            "missing_child_reports", "WF-MISSING", "recorded", report
        )

    async def submit_registration(self, report: AdvanceChildRegistrationV1) -> IntakeReceipt:
        return await self._submit(
            "advance_child_registrations", "WF-REGISTER", "registered_safe", report
        )

    async def _submit(self, table: str, prefix: str, status: str, report) -> IntakeReceipt:
        # Table identifiers are chosen only by the two methods above, never from a request.
        pool = await self._db()
        now = datetime.now(UTC)
        reference = f"{prefix}-{uuid.uuid4().hex[:8].upper()}"
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""INSERT INTO {table}(case_reference, submission_id, payload, submitted_at, status)
                    VALUES($1, $2, $3::jsonb, $4, $5)
                    ON CONFLICT (submission_id) DO UPDATE SET submission_id=EXCLUDED.submission_id
                    WHERE {table}.payload = EXCLUDED.payload
                    RETURNING case_reference, submitted_at, status""",
                reference,
                report.submission_id,
                json.dumps(report.model_dump(mode="json")),
                now,
                status,
            )
        if row is None:
            raise ValueError("This submission ID belongs to different report details")
        return IntakeReceipt(
            case_reference=row["case_reference"],
            submitted_at=row["submitted_at"],
            status=row["status"],
            message="Wayfind recorded this information. Keep the reference for follow-up. Wayfind has not contacted authorities or searched for a match.",
        )

    async def readback(self, kind: str, reference: str) -> dict | None:
        table = {
            "missing": "missing_child_reports",
            "registration": "advance_child_registrations",
        }.get(kind)
        if table is None:
            raise ValueError("Unknown report kind")
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT case_reference, payload, submitted_at, status FROM {table} WHERE case_reference=$1",
                reference.strip().upper(),
            )
        if row is None:
            return None
        payload = row["payload"]
        return {
            "case_reference": row["case_reference"],
            "report": json.loads(payload) if isinstance(payload, str) else payload,
            "submitted_at": row["submitted_at"].isoformat(),
            "status": row["status"],
        }

    async def list_active(self, kind: str, limit: int = 50) -> list[dict]:
        table = {"missing": "missing_child_reports",
                 "registration": "advance_child_registrations"}.get(kind)
        if table is None or not 1 <= limit <= 100:
            raise ValueError("Invalid report list request")
        active = "recorded" if kind == "missing" else "registered_safe"
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT case_reference, submitted_at, status FROM {table}
                    WHERE status=$1 ORDER BY submitted_at DESC, case_reference DESC LIMIT $2""",
                active, limit,
            )
        return [{"case_reference": row["case_reference"],
                 "submitted_at": row["submitted_at"].isoformat(),
                 "status": row["status"]} for row in rows]

    async def status_history(self, kind: str, reference: str) -> list[dict]:
        if kind not in {"found", "missing", "registration"}:
            raise ValueError("Unknown case kind")
        pool = await self._db()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT status, occurred_at FROM case_status_events
                   WHERE case_kind=$1 AND case_reference=$2 ORDER BY event_id""",
                kind, reference.strip().upper(),
            )
        return [{"status": row["status"], "occurred_at": row["occurred_at"].isoformat()}
                for row in rows]

    async def begin_closure(self, kind: str, reference: str) -> bool:
        table = {"missing": "missing_child_reports", "registration": "advance_child_registrations"}.get(kind)
        if table is None:
            raise ValueError("Unknown report kind")
        active = "recorded" if kind == "missing" else "registered_safe"
        pool = await self._db()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""UPDATE {table} SET status='closing' WHERE case_reference=$1
                    AND status IN ($2,'closing') RETURNING case_reference""",
                reference.strip().upper(), active,
            )
        return row is not None

    async def finish_closure(self, kind: str, reference: str, outcome: str) -> bool:
        table = {"missing": "missing_child_reports", "registration": "advance_child_registrations"}.get(kind)
        if table is None:
            raise ValueError("Unknown report kind")
        pool = await self._db()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    f"DELETE FROM {table} WHERE case_reference=$1 AND status='closing' RETURNING case_reference",
                    reference.strip().upper(),
                )
                if row:
                    await conn.execute(
                        """INSERT INTO report_only_closures(case_kind, case_reference, outcome)
                           VALUES($1,$2,$3)""",
                        kind, row["case_reference"], outcome,
                    )
        return row is not None
