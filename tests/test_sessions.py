from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from redis.exceptions import RedisError

from app.auth import create_session_token, verify_session_token
from app.routes.sessions import create_session
from app.session import SessionStore
from app.rate_limit import RateLimiter


@pytest.mark.asyncio
async def test_create_session_returns_session_and_token(monkeypatch) -> None:
    session_id = "session-123"

    class FakeStore:
        async def create(self) -> str:
            return session_id

    class FakeLimiter:
        async def check_session_creation(self, client_ip: str) -> None:
            assert client_ip == "203.0.113.10"

    monkeypatch.setattr(
        "app.routes.sessions.create_session_token", lambda value: f"token-{value}"
    )
    response = await create_session(
        SimpleNamespace(
            client=SimpleNamespace(host="203.0.113.10"),
            app=SimpleNamespace(state=SimpleNamespace(session_store=FakeStore(), rate_limiter=FakeLimiter())),
        )
    )

    assert response.session_id == session_id
    assert response.token == "token-session-123"


def test_session_token_round_trip() -> None:
    session_id = "session-456"
    token = create_session_token(session_id, expiry_hours=1)

    assert verify_session_token(token) == session_id


@pytest.mark.asyncio
async def test_demo_turn_lock_rejects_overlap():
    store = SessionStore("memory://demo")
    async with store.turn_lock("session-123") as first:
        async with store.turn_lock("session-123") as second:
            assert first is True
            assert second is False
        async with store.turn_lock("other-session") as independent:
            assert independent is True
    async with store.turn_lock("session-123") as released:
        assert released is True


@pytest.mark.asyncio
async def test_new_session_rotation_is_rate_limited_by_caller():
    limiter = RateLimiter("memory://demo", message_limit=20, image_limit=10, session_limit=2)
    await limiter.check_session_creation("203.0.113.10")
    await limiter.check_session_creation("203.0.113.10")
    with pytest.raises(HTTPException) as error:
        await limiter.check_session_creation("203.0.113.10")
    assert error.value.status_code == 429


@pytest.mark.asyncio
async def test_configured_redis_failure_never_creates_local_session():
    store = SessionStore("redis://synthetic.invalid:6379/0")

    class FailedRedis:
        async def hset(self, *args, **kwargs):
            raise RedisError("synthetic outage")

    store._redis = FailedRedis()
    with pytest.raises(RedisError):
        await store.create()
    assert store._memory_store == {}


@pytest.mark.asyncio
async def test_configured_rate_limit_failure_never_uses_local_counts():
    limiter = RateLimiter("redis://synthetic.invalid:6379/0", message_limit=20, image_limit=10)

    class FailedRedis:
        async def incr(self, *args, **kwargs):
            raise RedisError("synthetic outage")

    limiter._redis = FailedRedis()
    with pytest.raises(RedisError):
        await limiter.check_message("session-123")
    assert limiter._memory_counts == {}


@pytest.mark.asyncio
async def test_transient_rate_limit_redis_error_retries_once():
    limiter = RateLimiter("redis://synthetic.invalid:6379/0", message_limit=20, image_limit=10)

    class FlakyRedis:
        calls = 0
        expired = False

        async def incr(self, _key):
            self.calls += 1
            if self.calls == 1:
                raise RedisError("synthetic transient outage")
            return 1

        async def expire(self, _key, _seconds):
            self.expired = True

    fake = FlakyRedis()
    limiter._redis = fake
    await limiter.check_message("session-123")
    assert fake.calls == 2
    assert fake.expired is True
    assert limiter._memory_counts == {}
