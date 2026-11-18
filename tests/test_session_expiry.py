import pytest

from app.session import SessionStore


@pytest.mark.asyncio
async def test_touch_does_not_recreate_expired_memory_session():
    store = SessionStore("memory://demo")
    session_id = await store.create()
    assert await store.touch(session_id)
    del store._memory_store[session_id]
    assert not await store.touch(session_id)
    assert not await store.exists(session_id)
