"""Asks Redis whether a request may go ahead."""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

log = logging.getLogger(__name__)
SCRIPT = (Path(__file__).parent / "token_bucket.lua").read_text(encoding="utf-8")


@dataclass(frozen=True)
class Limit:
    """A bucket of `capacity` tokens (the biggest burst) that refills at `per_second`."""

    name: str
    capacity: int
    per_second: float

    def __post_init__(self):
        if self.capacity < 1 or self.per_second <= 0:
            raise ValueError("capacity must be at least 1 and per_second above 0")


@dataclass(frozen=True)
class Decision:
    allowed: bool
    remaining: int
    retry_after: float  # seconds; 0 when allowed
    reset_after: float  # seconds until the bucket is full
    redis_ok: bool = True  # False: Redis didn't answer, and the fallback rule decided


def connect(url: str, timeout: float = 0.1, connections: int = 50, wait: float = 1) -> Redis:
    """A client that gives up quickly: a limiter must never be slower than what it protects.

    When all `connections` are busy, requests wait up to `wait` seconds for a free one. (The
    ordinary pool raises an error at once.) After that it counts as Redis not answering, so
    a server overloaded that badly follows the fallback rule.
    """
    pool = BlockingConnectionPool.from_url(
        url, max_connections=connections, timeout=wait, socket_timeout=timeout,
        socket_connect_timeout=timeout, retry=Retry(NoBackoff(), 0))
    return Redis.from_pool(pool)


class RateLimiter:
    def __init__(self, redis: Redis, prefix: str = "ratelimit"):
        self.prefix = prefix
        # Sends only the script's hash; if Redis has forgotten the script, sends it again.
        self._script = redis.register_script(SCRIPT)
        self._redis_ok = True

    def key(self, limit: Limit, who: str) -> str:
        # Hashed, so API keys and IP addresses aren't readable in Redis.
        return f"{self.prefix}:{limit.name}:{hashlib.sha256(who.encode()).hexdigest()[:32]}"

    async def check(self, limit: Limit, who: str, cost: int = 1, fail_open: bool = True) -> Decision:
        """Take `cost` tokens from this customer's bucket, if there are enough.

        When Redis doesn't answer, `fail_open` decides: True lets the request through,
        False blocks it (for logins and other things worth protecting more than uptime).
        """
        if not 1 <= cost <= limit.capacity:
            raise ValueError(f"cost must be between 1 and the capacity ({limit.capacity})")
        try:
            allowed, remaining, retry_ms, reset_ms = await self._script(
                keys=[self.key(limit, who)], args=[limit.capacity, limit.per_second, cost])
        except (RedisError, OSError) as exc:
            self._report(False, exc)
            return Decision(fail_open, 0, 0.0 if fail_open else 1.0, 0.0, redis_ok=False)
        self._report(True)
        return Decision(allowed == 1, remaining, retry_ms / 1000, reset_ms / 1000)

    def _report(self, ok: bool, exc: Exception | None = None):
        """Log when Redis goes away and when it's back, not once per request."""
        if ok != self._redis_ok:
            self._redis_ok = ok
            if ok:
                log.warning("Redis is back, limits apply again")
            else:
                log.error("Redis isn't answering, using the fallback rule: %s: %s",
                          type(exc).__name__, exc)
