from types import SimpleNamespace
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException

from app.routes.messages import get_snapshot, send_message
from schemas.message import AgentEvent, MessageRequest


class FakeAgentClient:
    def __init__(self) -> None:
        self.calls = []

    async def send_event(self, session_id: str, event: dict) -> list[AgentEvent]:
        self.calls.append((session_id, event))
        return [AgentEvent(type="assistant_message", content="Received")]

    async def get_snapshot(self, session_id: str) -> list[AgentEvent]:
        self.calls.append((session_id, "snapshot"))
        return [AgentEvent(type="request_confirmation", draft_id="draft-current")]


class FakeLimiter:
    async def check_message(self, _session_id: str) -> None:
        return None

    async def check_message_ip(self, _client_ip: str) -> None:
        return None


class FakeStore:
    def __init__(self) -> None:
        self.touched = []
        self.present = True

    async def exists(self, _session_id: str) -> bool:
        return self.present

    async def touch(self, session_id: str) -> bool:
        self.touched.append(session_id)
        return self.present

    @asynccontextmanager
    async def turn_lock(self, _session_id: str):
        yield True


class FakeBroker:
    async def push(self, session_id: str, event: AgentEvent) -> None:
        pass


@pytest.mark.asyncio
async def test_message_forwards_media_id_and_touches_session() -> None:
    agent = FakeAgentClient()
    store = FakeStore()
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                rate_limiter=FakeLimiter(),
                session_store=store,
                event_broker=FakeBroker(),
            )
        )
    )

    events = await send_message(
        "session-123",
        MessageRequest(content="Found a child", media_id="media-1"),
        request,
        current_session="session-123",
        agent_client=agent,
    )

    assert events[0].type == "assistant_message"
    assert agent.calls == [
        (
            "session-123",
            {"type": "user_message", "content": "Found a child", "media_id": "media-1"},
        )
    ]
    assert store.touched == ["session-123"]


@pytest.mark.asyncio
async def test_message_rejects_different_session() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))

    with pytest.raises(HTTPException) as error:
        await send_message(
            "session-123",
            MessageRequest(content="Hello"),
            request,
            current_session="session-999",
            agent_client=FakeAgentClient(),
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_message_rejects_concurrent_turn() -> None:
    class BusyStore(FakeStore):
        @asynccontextmanager
        async def turn_lock(self, _session_id: str):
            yield False

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        rate_limiter=FakeLimiter(), session_store=BusyStore(), event_broker=FakeBroker(),
    )))
    with pytest.raises(HTTPException) as error:
        await send_message("session-123", MessageRequest(content="Hello"), request,
                           current_session="session-123", agent_client=FakeAgentClient())
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_expired_session_never_reaches_agent_or_resurrects() -> None:
    store = FakeStore()
    store.present = False
    agent = FakeAgentClient()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        rate_limiter=FakeLimiter(), session_store=store, event_broker=FakeBroker(),
    )))
    with pytest.raises(HTTPException) as error:
        await send_message("expired", MessageRequest(content="Found a child"), request,
                           current_session="expired", agent_client=agent)
    assert error.value.status_code == 410
    assert agent.calls == []
    assert store.touched == []


@pytest.mark.asyncio
async def test_snapshot_requires_own_live_session() -> None:
    store = FakeStore()
    agent = FakeAgentClient()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_store=store)))
    with pytest.raises(HTTPException) as forbidden:
        await get_snapshot("other", request, current_session="owned", agent_client=agent)
    assert forbidden.value.status_code == 403
    store.present = False
    with pytest.raises(HTTPException) as expired:
        await get_snapshot("owned", request, current_session="owned", agent_client=agent)
    assert expired.value.status_code == 410
    assert agent.calls == []
    store.present = True
    snapshot = await get_snapshot("owned", request, current_session="owned", agent_client=agent)
    assert snapshot[0].draft_id == "draft-current"
    assert agent.calls == [("owned", "snapshot")]
