"""The same token bucket without Lua, to show what goes wrong. Don't use this."""

import time

from ratelimiter import Limit


async def check(redis, limit: Limit, key: str) -> bool:
    now = time.time()
    saved = await redis.hmget(key, "tokens", "ts")                      # 1. read
    tokens = float(saved[0]) if saved[0] else limit.capacity
    ts = float(saved[1]) if saved[1] else now
    tokens = min(limit.capacity, tokens + max(0, now - ts) * limit.per_second)
    if tokens < 1:                                                      # 2. decide
        return False
    # Between 1 and 3, other servers read the same old number and also say yes.
    await redis.hset(key, mapping={"tokens": tokens - 1, "ts": now})    # 3. write
    return True
