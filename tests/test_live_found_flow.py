"""Opt-in synthetic public rehearsal through Groq, Layerbase, Neon and admin readback."""

import os

import httpx
import pytest

from app.config import get_settings


@pytest.mark.asyncio
async def test_live_found_report_retry_and_new_draft():
    if os.environ.get("RUN_LIVE_FOUND_FLOW") != "1":
        pytest.skip("Set RUN_LIVE_FOUND_FLOW=1 with local services running")

    settings = get_settings()
    assert settings.admin_api_key
    admin_headers = {"X-Admin-Key": settings.admin_api_key}
    recorded: list[str] = []

    async with httpx.AsyncClient(base_url="http://127.0.0.1:8001", timeout=90) as client:
        created = await client.post("/api/sessions")
        created.raise_for_status()
        session = created.json()
        route = f"/api/sessions/{session['session_id']}/messages"
        headers = {"Authorization": f"Bearer {session['token']}"}

        async def send(payload: dict) -> list[dict]:
            response = await client.post(route, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

        async def record(location: str) -> tuple[str, str, str]:
            first = await send({"content": f"I found an unaccompanied child at {location}. This is a synthetic test report only."})
            assert first[0]["type"] == "assistant_message"
            assert "immediate danger" in first[0]["content"].lower()
            events = first
            for _ in range(5):
                review = next((event for event in events if event["type"] == "request_confirmation"), None)
                if review:
                    break
                requested = next(event for event in events if event["type"] == "request_information")
                field = requested["fields"][0]
                events = await send({"form_data": {field: None, "_field_statuses": {field: "unknown"}}})
            assert review is not None
            draft_id = review["draft_id"]
            assert draft_id
            restored_draft = await client.get(
                f"/api/sessions/{session['session_id']}/snapshot", headers=headers,
            )
            restored_draft.raise_for_status()
            assert restored_draft.json()[0]["draft_id"] == draft_id
            saved = await send({"form_data": {"confirm_found_report": True, "draft_id": draft_id}})
            receipt = next(event for event in saved if event["type"] == "submission_complete")
            recorded.append(receipt["record_id"])
            assert receipt["submitted_at"]
            restored_receipt = await client.get(
                f"/api/sessions/{session['session_id']}/snapshot", headers=headers,
            )
            restored_receipt.raise_for_status()
            assert restored_receipt.json()[0]["record_id"] == receipt["record_id"]
            return draft_id, receipt["record_id"], receipt["submitted_at"]

        try:
            first_draft, first_ref, first_time = await record("Synthetic Wayfind QA Market A")
            # A repeated confirmation after a lost response must return the
            # same receipt and never create another database row.
            retry = await send({"form_data": {"confirm_found_report": True, "draft_id": first_draft}})
            retry_receipt = next(event for event in retry if event["type"] == "submission_complete")
            assert retry_receipt["record_id"] == first_ref
            assert retry_receipt["submitted_at"] == first_time

            reports = await client.get("/api/admin/reports", headers=admin_headers)
            reports.raise_for_status()
            assert sum(item["case_reference"] == first_ref for item in reports.json()) == 1

            new_report = await send({"form_data": {"new_found_report": True}})
            assert new_report[0]["type"] == "assistant_message"
            second_draft, second_ref, _ = await record("Synthetic Wayfind QA Market B")
            assert second_draft != first_draft
            assert second_ref != first_ref
        finally:
            for reference in recorded:
                closed = await client.request(
                    "DELETE", f"/api/admin/reports/{reference}",
                    headers=admin_headers, json={"outcome": "relocated"},
                )
                closed.raise_for_status()
