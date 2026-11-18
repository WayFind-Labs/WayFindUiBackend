"""Opt-in shared Redis contract rehearsal against the sibling agent checkout."""

import importlib.util
import os
from pathlib import Path

import pytest

from app.config import get_settings
from app.session import SessionStore


@pytest.mark.asyncio
async def test_live_gateway_and_agent_state_share_redis_without_key_collision():
    if os.environ.get("RUN_LIVE_REDIS") != "1":
        pytest.skip("Set RUN_LIVE_REDIS=1 for the synthetic shared Redis rehearsal")

    agent_session_path = Path(__file__).parents[2] / "WayFindMCPClient" / "app" / "session.py"
    if not agent_session_path.exists():
        pytest.skip("Sibling agent checkout is unavailable")
    spec = importlib.util.spec_from_file_location("wayfind_agent_session_contract", agent_session_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    redis_url = get_settings().redis_url
    assert redis_url.startswith("rediss://")
    gateway = SessionStore(redis_url)
    agent = module.RedisSessionStore(redis_url)
    session_id = None
    other_id = None
    try:
        session_id = await gateway.create()
        other_id = await gateway.create()
        await agent.set(session_id, {"session_id": session_id, "turn_count": 1})
        await agent.set(other_id, {"session_id": other_id, "turn_count": 1})
        assert await gateway.exists(session_id)
        await gateway.touch(session_id)
        assert (await agent.get(session_id))["turn_count"] == 1
        assert (await agent.get(other_id))["session_id"] == other_id

        await agent.set(session_id, {"session_id": session_id, "turn_count": 2})
        await gateway.touch(session_id)
        assert (await agent.get(session_id))["turn_count"] == 2
        redis = await agent._ensure_client()
        assert await redis.type(gateway._key(session_id)) == "hash"
        assert await redis.type(agent._key(session_id)) == "string"
    finally:
        if session_id:
            await agent.delete(session_id)
            if gateway._redis is not None:
                await gateway._redis.delete(gateway._key(session_id))
        if other_id:
            await agent.delete(other_id)
            if gateway._redis is not None:
                await gateway._redis.delete(gateway._key(other_id))
        await agent.close()
        await gateway.close()
