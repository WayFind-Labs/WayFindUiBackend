"""The private lookup is durable, paged, and never returns reporter details."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from services.matching_candidate_repository import MatchingCandidateRepository


class _Context:
    def __init__(self, value=None):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *_):
        return False


class _Connection:
    def __init__(self, missing=True):
        self.missing = missing
        self.queries = []
        self.now = datetime.now(UTC)

    def transaction(self, **kwargs):
        assert kwargs in ({"isolation": "repeatable_read", "readonly": True}, {})
        return _Context()

    async def fetchrow(self, query, *args):
        self.queries.append(query)
        return {
            "case_reference": "WF-MISSING-TEST",
            "payload": {"child_name": "Synthetic Child", "reporter_phone": "SECRET"},
        } if self.missing else None

    async def fetch(self, query, *args):
        self.queries.append(query)
        assert args[-1] == 2  # limit + one for cursor detection
        return [
            {"case_reference": "WF-FOUND-NEW", "submitted_at": self.now,
             "payload": {"found_location": "Synthetic park", "reporter_contact": "SECRET"}},
            {"case_reference": "WF-FOUND-OLD", "submitted_at": self.now - timedelta(seconds=1),
             "payload": {"found_location": "Synthetic street", "reporter_contact": "SECRET"}},
        ]


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Context(self.conn)


@pytest.mark.asyncio
async def test_candidate_repository_limits_private_fields_and_uses_active_tables():
    conn = _Connection()
    repo = MatchingCandidateRepository("synthetic")
    repo.pool = _Pool(conn)
    page = await repo.page_for_missing("wf-missing-test", limit=1)
    assert page["missing_child"]["child_name"] == "Synthetic Child"
    assert len(page["found_candidates"]) == 1
    assert page["next_cursor"]["case_reference"] == "WF-FOUND-NEW"
    assert "SECRET" not in str(page)
    assert "advance_child_registrations" not in str(conn.queries)
    assert all("status='recorded'" in query for query in conn.queries)
    conn.missing = False
    assert await repo.page_for_missing("wf-missing-test") is None


@pytest.mark.asyncio
async def test_candidate_route_is_flagged_and_private():
    disabled = create_app(Settings(_env_file=None, shelter_backend_api_key="synthetic-key"))
    enabled = create_app(Settings(
        _env_file=None, shelter_backend_api_key="synthetic-key",
        enable_candidate_retrieval=True,
    ))
    enabled.state.matching_candidate_repository.page_for_missing = AsyncMock(return_value={
        "missing_reference": "WF-MISSING-TEST", "missing_child": {},
        "found_candidates": [], "next_cursor": None,
    })
    path = "/api/internal/matching/missing/WF-MISSING-TEST/found-candidates"
    async with AsyncClient(transport=ASGITransport(app=disabled), base_url="http://test") as client:
        assert (await client.get(path)).status_code == 404
    async with AsyncClient(transport=ASGITransport(app=enabled), base_url="http://test") as client:
        assert (await client.get(path)).status_code == 403
        headers = {"X-Internal-Key": "synthetic-key"}
        assert (await client.get(path, headers=headers)).status_code == 200
        assert (await client.get(path, headers=headers, params={"after_reference": "WF-FOUND-X"})).status_code == 422
        assert (await client.get(path, headers=headers, params={"limit": 101})).status_code == 422
        enabled.state.matching_candidate_repository.page_for_missing.return_value = None
        assert (await client.get(path, headers=headers)).status_code == 404


@pytest.mark.asyncio
async def test_evaluation_route_requires_key_and_returns_only_evidence():
    app = create_app(Settings(_env_file=None, shelter_backend_api_key="synthetic-key",
                              enable_candidate_retrieval=True))
    app.state.matching_candidate_repository.evaluate = AsyncMock(return_value=[{
        "found_reference": "WF-FOUND-TEST", "evidence": {"support_points": 0,
        "calibrated_probability": None}, "evaluated_at": datetime.now(UTC).isoformat(),
    }])
    path = "/api/internal/matching/missing/WF-MISSING-TEST/evaluate"
    body = {"found_references": ["WF-FOUND-TEST"]}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(path, json=body)).status_code == 403
        response = await client.post(path, json=body, headers={"X-Internal-Key": "synthetic-key"})
        assert response.status_code == 200
        assert "reporter" not in response.text


@pytest.mark.asyncio
async def test_evaluation_limits_face_comparison_to_selected_active_pair():
    missing_asset, found_asset = uuid4(), uuid4()
    class Connection(_Connection):
        async def fetchrow(self, query, *args):
            self.queries.append(query)
            if "INSERT INTO private_match_evaluations" in query:
                return {"evaluated_at": self.now}
            return {"payload": {"age": 9, "reporter_phone": "SECRET"}}

        async def fetch(self, query, *args):
            self.queries.append(query)
            if "FROM private_media_assets" in query:
                return [
                    {"asset_id": missing_asset, "case_kind": "missing", "case_reference": "WF-MISSING-TEST"},
                    {"asset_id": found_asset, "case_kind": "found", "case_reference": "WF-FOUND-TEST"},
                ]
            return [{"case_reference": "WF-FOUND-TEST", "payload": {
                "approx_age": {"exact": 9}, "reporter_contact": "SECRET"}}]

    repo = MatchingCandidateRepository("synthetic")
    conn = Connection()
    repo.pool = _Pool(conn)
    vector = [1.0] + [0.0] * 127
    face_repo = type("FaceRepository", (), {})()
    face_repo.candidates = AsyncMock(return_value=[
        {"asset_id": str(asset), "values": vector} for asset in (missing_asset, found_asset)
    ])
    result = await repo.evaluate("WF-MISSING-TEST", ["WF-FOUND-TEST"], face_repository=face_repo)
    assert result[0]["evidence"]["face_cosine"] == 1.0
    assert result[0]["evidence"]["decision"] == "human_review_required"
    assert "SECRET" not in str(result)
    face_repo.candidates.assert_awaited_once()
    assert len(face_repo.candidates.await_args.args[0]) == 2
    assert "status='recorded'" in str(conn.queries)


@pytest.mark.asyncio
async def test_match_review_is_admin_only_and_never_claims_verified_identity():
    app = create_app(Settings(_env_file=None, admin_api_key="synthetic-admin-key",
                              enable_candidate_retrieval=True))
    repo = app.state.matching_candidate_repository
    repo.list_review = AsyncMock(return_value=[{
        "missing_reference": "WF-MISSING-TEST", "found_reference": "WF-FOUND-TEST",
        "evidence": {"support_points": 1}, "review_status": "pending",
    }])
    repo.decide = AsyncMock(return_value={
        "missing_reference": "WF-MISSING-TEST", "found_reference": "WF-FOUND-TEST",
        "review_status": "potential", "identity_verified": False, "contacts_released": False,
    })
    path = "/api/admin/matches"
    decision_path = path + "/WF-MISSING-TEST/WF-FOUND-TEST/triage-v1/decision"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(path)).status_code == 403
        assert (await client.post(decision_path, json={"decision": "potential"})).status_code == 403
        headers = {"X-Admin-Key": "synthetic-admin-key"}
        assert (await client.get(path, headers=headers)).status_code == 200
        response = await client.post(decision_path, json={"decision": "potential"}, headers=headers)
        assert response.status_code == 200
        assert response.json()["identity_verified"] is False
        assert response.json()["contacts_released"] is False
        assert "phone" not in response.text
