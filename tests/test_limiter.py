import asyncio
import socket
import time

import pytest

from ratelimiter import Limit, RateLimiter, connect
from scripts import race
from tests.conftest import URL

pytestmark = pytest.mark.anyio
SLOW = Limit("slow", capacity=5, per_second=0.01)  # no visible refill during a test


async def test_burst_then_refused(limiter):
    results = [await limiter.check(SLOW, "ann") for _ in range(6)]
    assert [r.allowed for r in results] == [True] * 5 + [False]
    assert [r.remaining for r in results] == [4, 3, 2, 1, 0, 0]
    assert results[-1].retry_after == pytest.approx(100, abs=1)  # one token at 0.01 per second


async def test_waiting_retry_after_is_enough(limiter):
    limit = Limit("fast", capacity=2, per_second=10)
    for _ in range(2):
        await limiter.check(limit, "ann")
    refused = await limiter.check(limit, "ann")
    assert not refused.allowed and 0 < refused.retry_after <= 0.1
    await asyncio.sleep(refused.retry_after)
    assert (await limiter.check(limit, "ann")).allowed


async def test_refill_stops_at_capacity(limiter):
    limit = Limit("cap", capacity=3, per_second=100)
    await limiter.check(limit, "ann")
    await asyncio.sleep(0.2)  # time for 20 tokens
    assert (await limiter.check(limit, "ann")).remaining == 2


async def test_steady_rate_over_time(limiter, redis):
    async def redis_time() -> float:  # the limiter goes by Redis's clock, so the test does too
        seconds, micros = await redis.time()
        return seconds + micros / 1_000_000

    limit = Limit("steady", capacity=5, per_second=20)
    allowed, start = 0, await redis_time()
    while (seconds := await redis_time() - start) < 1:
        result = await limiter.check(limit, "ann")
        assert result.redis_ok
        allowed += result.allowed
    seconds = await redis_time() - start
    assert 15 <= allowed <= 5 + 20 * seconds


async def test_customers_and_limits_are_separate(limiter):
    for _ in range(5):
        await limiter.check(SLOW, "ann")
    assert not (await limiter.check(SLOW, "ann")).allowed
    assert (await limiter.check(SLOW, "bob")).allowed
    assert (await limiter.check(Limit("other", 5, 0.01), "ann")).allowed


async def test_cost(limiter):
    assert (await limiter.check(SLOW, "ann", cost=4)).remaining == 1
    assert not (await limiter.check(SLOW, "ann", cost=2)).allowed
    assert (await limiter.check(SLOW, "ann", cost=1)).allowed  # a refusal takes nothing
    for bad in (0, -1, 6):
        with pytest.raises(ValueError):
            await limiter.check(SLOW, "ann", cost=bad)


@pytest.mark.parametrize("capacity,rate", [(0, 1), (5, 0), (5, -1)])
async def test_impossible_limits_are_rejected(capacity, rate):
    with pytest.raises(ValueError):
        Limit("bad", capacity, rate)


async def test_idle_buckets_expire_and_hide_the_customer(limiter, redis):
    limit = Limit("ttl", capacity=10, per_second=10)
    await limiter.check(limit, "secret-key")
    [key] = await redis.keys("*")
    assert b"secret-key" not in key
    assert 1000 <= await redis.pttl(key) <= 1100  # 0.1 s to refill, plus a second


async def test_clock_moved_back(limiter, redis):
    await limiter.check(SLOW, "ann")
    future = int((time.time() + 3600) * 1_000_000)
    await redis.hset(limiter.key(SLOW, "ann"), "ts", future)
    result = await limiter.check(SLOW, "ann")
    assert result.allowed and result.remaining == 3


async def test_works_after_redis_forgets_the_script(limiter, redis):
    await limiter.check(SLOW, "ann")
    await redis.script_flush()
    result = await limiter.check(SLOW, "ann")
    assert result.redis_ok and result.remaining == 3


async def test_500_requests_at_once(limiter):
    limit = Limit("crowd", capacity=100, per_second=0.001)
    results = await asyncio.gather(*(limiter.check(limit, "ann") for _ in range(500)))
    assert all(r.redis_ok for r in results)
    assert sum(r.allowed for r in results) == 100


async def test_separate_processes_share_the_limit(redis):
    assert await asyncio.to_thread(race.run, URL, "lua") == race.LIMIT.capacity


async def test_without_lua_the_limit_breaks(redis):
    assert await asyncio.to_thread(race.run, URL, "naive") > race.LIMIT.capacity


async def test_redis_down(caplog):
    limiter = RateLimiter(connect("redis://127.0.0.1:1/0"))
    opened = [await limiter.check(SLOW, "ann") for _ in range(3)]
    assert all(r.allowed and not r.redis_ok for r in opened)
    closed = await limiter.check(SLOW, "ann", fail_open=False)
    assert not closed.allowed and closed.retry_after > 0
    assert len(caplog.records) == 1  # logged once, not once per request


async def test_no_free_connection_follows_the_fallback_rule(redis):
    tiny = connect(URL, timeout=2, connections=1, wait=0.05)
    busy = await tiny.connection_pool.get_connection()  # the only connection is taken
    limiter = RateLimiter(tiny)
    assert (await limiter.check(SLOW, "ann")).allowed
    assert not (await limiter.check(SLOW, "ann", fail_open=False)).allowed
    await tiny.connection_pool.release(busy)
    result = await limiter.check(SLOW, "ann")
    assert result.redis_ok and result.remaining == 4  # the two above were never counted
    await tiny.aclose()


async def test_redis_that_never_answers_doesnt_hold_requests():
    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts, then says nothing
        port = silent.getsockname()[1]
        limiter = RateLimiter(connect(f"redis://127.0.0.1:{port}/0", timeout=0.1))
        start = time.perf_counter()
        result = await limiter.check(SLOW, "ann")
        assert not result.redis_ok
        assert time.perf_counter() - start < 1
