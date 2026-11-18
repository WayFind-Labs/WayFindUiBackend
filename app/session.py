import logging
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

logger = logging.getLogger(__name__)


class SessionStore:
    _key_prefix = "wayfind:session:"

    def __init__(self, redis_url: str, ttl_seconds: int = 24 * 60 * 60) -> None:
        self._ttl_seconds = ttl_seconds
        self._memory_store: dict[str, dict[str, str]] = {}
        self._redis = None
        self._turn_locks: dict[str, asyncio.Lock] = {}

        if redis_url and not redis_url.startswith("memory"):
            from redis.asyncio import Redis
            self._redis = Redis.from_url(redis_url, decode_responses=True)

    def _key(self, session_id: str) -> str:
        return f"{self._key_prefix}{session_id}"

    @asynccontextmanager
    async def turn_lock(self, session_id: str):
        """Serialize turns across workers with Redis, or locally in demo mode."""
        if self._redis is not None:
            lock = self._redis.lock(f"wayfind:turn:{session_id}", timeout=90, blocking=False)
            acquired = await lock.acquire(blocking=False)
            try:
                yield acquired
            finally:
                if acquired:
                    await lock.release()
            return
        lock = self._turn_locks.setdefault(session_id, asyncio.Lock())
        if lock.locked():
            yield False
            return
        await lock.acquire()
        try:
            yield True
        finally:
            lock.release()

    async def create(self) -> str:
        session_id = str(uuid4())
        timestamp = datetime.now(timezone.utc).isoformat()
        mapping = {"created_at": timestamp, "last_active": timestamp}

        if self._redis is not None:
            await self._redis.hset(self._key(session_id), mapping=mapping)
            await self._redis.expire(self._key(session_id), self._ttl_seconds)
            return session_id

        self._memory_store[session_id] = mapping
        return session_id

    async def exists(self, session_id: str) -> bool:
        if self._redis is not None:
            return bool(await self._redis.exists(self._key(session_id)))

        return session_id in self._memory_store

    async def touch(self, session_id: str) -> bool:
        timestamp = datetime.now(timezone.utc).isoformat()
        if self._redis is not None:
            return bool(await self._redis.eval(
                "if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end "
                "redis.call('HSET', KEYS[1], 'last_active', ARGV[1]) "
                "redis.call('EXPIRE', KEYS[1], ARGV[2]) return 1",
                1, self._key(session_id), timestamp, self._ttl_seconds,
            ))

        if session_id in self._memory_store:
            self._memory_store[session_id]["last_active"] = timestamp
            return True
        return False

    async def close(self) -> None:
        if self._redis:
            try:
                await self._redis.aclose()
            except Exception:
                pass
